"""
Internal stock adapter — delegates to Stockman (Core).

Core: StockService (holds, movements, queries)
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from shopman.shop.policies.promise_expiry_margin import expiry_margin_for_target
from shopman.shop.protocols import ReserveRefusal

logger = logging.getLogger(__name__)


def _get_product(sku: str):
    """Resolve SKU to Product via Offerman."""
    from shopman.offerman.models import Product

    return Product.objects.get(sku=sku)


def create_hold(
    sku: str,
    qty: Decimal,
    ttl_minutes: int = 30,
    *,
    target_date: date | None = None,
    reference: str | None = None,
    channel_ref: str | None = None,
    apply_safety_margin: bool = True,
    allow_demand: bool = False,
    **metadata,
) -> dict:
    """
    Create a stock hold for a SKU.

    When ``channel_ref`` is provided, the channel's stock scope
    (``allowed_positions`` / ``excluded_positions`` from ``ChannelConfig.stock``)
    is resolved and passed through to the Stockman hold so eligibility matches
    the availability read.

    ``apply_safety_margin`` liga a margem de segurança do canal. É True na
    RESERVA de carrinho (a margem protege a vitrine do oversell), mas deve ser
    False no hold de COMMIT: um pedido já colocado pode consumir o buffer —
    bloqueá-lo sub-reservaria uma venda real.

    ``allow_demand=True`` autoriza o fallback de DEMANDA do Stockman
    (hold ``quant=None``) quando nenhum quant satisfaz — encomenda para data
    sem plano registra a demanda em vez de recusar. Produto pausado continua
    recusando.

    Returns:
        {"success": bool, "hold_id": str | None,
         "error_code": ReserveRefusal | None,
         "message": str | None, "expires_at": datetime | None, "is_planned": bool}

    A recusa sai SEMPRE do vocabulário fechado ``ReserveRefusal``. Erro que não
    é recusa (banco, bug, código do Stockman que a reserva não conhece) sobe:
    engolido aqui, ele virava "faltou estoque" na tela do cliente.
    """
    from shopman.stockman.exceptions import StockError
    from shopman.stockman.service import Stock as stock

    try:
        product = _get_product(sku)
    except ObjectDoesNotExist:
        return {
            "success": False,
            "hold_id": None,
            "error_code": ReserveRefusal.PRODUCT_NOT_FOUND,
            "message": f"Produto não encontrado: {sku}",
            "expires_at": None,
            "is_planned": False,
        }

    expires_at = timezone.now() + timedelta(minutes=ttl_minutes)

    hold_kwargs = dict(metadata)
    if reference:
        hold_kwargs["reference"] = reference

    scope = get_channel_scope(channel_ref) if channel_ref else {}
    allowed_positions = scope.get("allowed_positions")
    excluded_positions = scope.get("excluded_positions")
    safety_margin = int(scope.get("safety_margin") or 0) if apply_safety_margin else 0
    target = target_date or timezone.localdate()

    def held(positions):
        return stock.hold(
            qty,
            product,
            target_date=target,
            expires_at=expires_at,
            allowed_positions=positions,
            excluded_positions=excluded_positions,
            safety_margin=safety_margin,
            # Gates de LOTE do canal (C2): a reserva respeita o mesmo escopo
            # da leitura — vitrine e hold nunca discordam. A margem é a do
            # ALVO: a reserva para data futura não ancora na sobra de hoje.
            expiry_margin_days=expiry_margin_for_target(scope.get("expiry_margin_days", 0), target),
            include_nonconforming=scope.get("sells_nonconforming", True),
            allowed_quality_grade_refs=scope.get("allowed_quality_grade_refs"),
            allow_demand=allow_demand,
            **hold_kwargs,
        )

    try:
        from shopman.stockman.models import Hold

        with transaction.atomic():
            hold_id = held(allowed_positions)
            hold = Hold.objects.get(pk=int(hold_id.split(":")[1]))
            if target > timezone.localdate() and hold.quant and hold.quant.batch and _lots_after(sku, target).filter(
                ref=hold.quant.batch,
            ).exists():
                # O Stockman prende em qualquer saldo que valha na data, e este é das encomendas de outro dia
                # (``_quants_in_reach``). Sem saldo nenhum ele responde a demanda, se ela é aceita, ou a falta.
                stock.release(hold_id, reason="Lote de um dia posterior")
                hold_id = held([])
                hold = Hold.objects.get(pk=int(hold_id.split(":")[1]))

        # Duas reservas SEM PRAZO, e elas não são a mesma coisa (AVAILABILITY-PLAN §8):
        #
        #   • **fornada planejada** (``quant.target_date`` preenchido) — o pão ainda
        #     não existe; a pessoa espera o lote sair. Isto É fila de espera.
        #   • **demanda** (``quant is None``, política ``demand_ok``) — café,
        #     Jambon-Beurre, croque: montado na hora, não sai de lote nenhum. Não
        #     existe fila em que entrar, porque não existe lote a esperar.
        #
        # Nas duas o TTL fica desligado (a fornada porque o relógio só começa na
        # materialização, a demanda porque não há o que materializar), e por isso
        # elas pareciam iguais. Mas só a primeira é fila.
        #
        # ⚠️ Enquanto ``metadata.planned`` carimbava as DUAS, um café na sacola lia
        # "Lista de espera", a revisão do pedido dizia "avisamos quando ficarem
        # prontos", e o acompanhamento abria o painel de fila (``state_for`` →
        # ``fermata``) — três telas mentindo a partir de um carimbo só. E o próprio
        # código já sabia distinguir: ``is_planned`` saía ``False`` para a demanda, e
        # a distinção era jogada fora na linha seguinte.
        #
        # Agora cada uma tem a sua marca. Quem pergunta "isto é fila?" lê
        # ``planned``; quem pergunta "isto é preparado na hora?" lê ``on_demand``.
        is_planned = False
        is_on_demand = hold.quant is None
        is_indefinite = is_on_demand or hold.quant.target_date is not None
        if is_indefinite:
            is_planned = not is_on_demand
            marker = "on_demand" if is_on_demand else "planned"
            hold.expires_at = None
            hold.metadata = {**(hold.metadata or {}), marker: True}
            hold.save(update_fields=["expires_at", "metadata"])

        return {
            "success": True,
            "hold_id": hold_id,
            "error_code": None,
            "message": None,
            "expires_at": hold.expires_at,
            "is_planned": is_planned,
        }
    except StockError as e:
        return {
            "success": False,
            "hold_id": None,
            "error_code": stock_error_code(e),
            "message": str(e),
            "expires_at": None,
            "is_planned": False,
        }


def stock_error_code(error) -> ReserveRefusal:
    """A recusa do ``Stock.hold`` no vocabulário do orquestrador.

    O Stockman recusa a reserva com dois códigos: ``INVALID_QUANTITY`` e
    ``INSUFFICIENT_AVAILABLE``, este carregando o ``reason_code`` da promessa
    (pausado ou falta). Qualquer outro código não é recusa de reserva, é
    defeito, e sobe com o erro original.
    """
    if error.code == "INVALID_QUANTITY":
        return ReserveRefusal.INVALID_QUANTITY
    if error.code == "INSUFFICIENT_AVAILABLE":
        reason = error.data.get("reason_code")
        if reason == ReserveRefusal.PAUSED:
            return ReserveRefusal.PAUSED
        return ReserveRefusal.INSUFFICIENT_SUPPLY
    raise error


def create_holds_up_to(
    sku: str,
    qty: Decimal,
    ttl_minutes: int = 30,
    *,
    target_date: date | None = None,
    reference: str | None = None,
    channel_ref: str | None = None,
    apply_safety_margin: bool = True,
    **metadata,
) -> list[tuple[str, Decimal]]:
    """Reserva ATÉ ``qty``, em quantas reservas forem precisas.

    O Stockman ancora cada reserva em UM quant (1:1 por desenho), e
    ``create_hold`` falha quando nenhum quant sozinho cobre o pedido inteiro.
    Aqui a reserva vai em pedaços: a cada volta, o maior saldo livre de um
    quant elegível (no escopo do canal) vira uma reserva, até cobrir ``qty``
    ou acabar o livre. Nunca reserva além do que está livre — reserva alheia
    continua valendo.

    Cada volta precisa PROVAR progresso: a reserva tem de cair num quant (não
    em demanda, ``quant=None``) e o livre do escopo tem de baixar. Se não
    baixou, a reserva não segura nada — é desfeita e o laço para. Mais um teto
    de voltas, para que nenhum desencontro entre a leitura do livre e a
    escolha do quant no Stockman vire laço longo.

    Returns:
        ``[(hold_id, qty), ...]`` do que foi reservado (vazia se nada coube).
    """
    from shopman.stockman.models import Hold

    def _free_by_quant() -> dict[int, Decimal]:
        return _free_by_eligible_quant(sku, target_date=target_date, channel_ref=channel_ref)

    reserved: list[tuple[str, Decimal]] = []
    remaining = Decimal(str(qty))
    free = _free_by_quant()
    for _ in range(_MAX_PARTIAL_HOLDS):
        if remaining <= 0:
            break
        largest_free = max(free.values(), default=Decimal("0"))
        piece = min(largest_free, remaining)
        if piece <= 0:
            break
        result = create_hold(
            sku,
            piece,
            ttl_minutes,
            target_date=target_date,
            reference=reference,
            channel_ref=channel_ref,
            apply_safety_margin=apply_safety_margin,
            **metadata,
        )
        if not result.get("success"):
            break
        hold = Hold.objects.filter(pk=int(result["hold_id"].split(":")[1])).only("quant").first()
        free_after = _free_by_quant()
        consumed = sum(free.values(), Decimal("0")) - sum(free_after.values(), Decimal("0"))
        if hold is None or hold.quant_id is None or consumed < piece:
            # Sem progresso real (demanda, ou o livre não baixou): a reserva não
            # garante baixa nenhuma. Desfaz e para — o resto vira alerta.
            logger.warning(
                "create_holds_up_to: reserva sem progresso sku=%s hold=%s piece=%s consumed=%s",
                sku, result["hold_id"], piece, consumed,
            )
            release_holds([result["hold_id"]])
            break
        reserved.append((result["hold_id"], piece))
        remaining -= piece
        free = free_after
    return reserved


def _quants_in_reach(sku: str, *, target_date: date | None, channel_ref: str | None):
    """Os quants elegíveis no escopo do canal (a mesma régua da reserva).

    Encomenda não leva o lote de um dia posterior ao dela, mesmo já pronto e dentro da validade: o pão é do dia
    do LOTE (``Batch.production_date``), e aquele é das encomendas do dia dele.
    """
    from shopman.stockman.services.scope import quants_eligible_for

    scope = get_channel_scope(channel_ref) if channel_ref else {}
    target = target_date or timezone.localdate()
    eligible = quants_eligible_for(
        sku,
        target_date=target,
        allowed_positions=scope.get("allowed_positions"),
        excluded_positions=scope.get("excluded_positions"),
        expiry_margin_days=expiry_margin_for_target(scope.get("expiry_margin_days", 0), target),
        include_nonconforming=scope.get("sells_nonconforming", True),
        allowed_quality_grade_refs=scope.get("allowed_quality_grade_refs"),
    )
    return eligible.exclude(batch__in=_lots_after(sku, target)) if target > timezone.localdate() else eligible


def _lots_after(sku: str, day: date):
    """Os lotes de um dia posterior a ``day``."""
    from shopman.stockman.models import Batch

    return Batch.objects.filter(sku=sku, production_date__gt=day).values("ref")


def _free_by_eligible_quant(sku: str, *, target_date: date | None, channel_ref: str | None) -> dict[int, Decimal]:
    """Livre de cada quant elegível no escopo do canal."""
    return {quant.pk: quant.available for quant in _quants_in_reach(sku, target_date=target_date, channel_ref=channel_ref)}


def free_of_closed_lot(sku: str, *, day: date, channel_ref: str | None, lock: bool = False) -> tuple[Decimal, Decimal]:
    """``(livre, à mão)`` do lote já produzido de ``day``: o que ele ainda vende, e quanto disso o Stockman reserva sozinho.

    O lote de ``day`` conta mesmo quando o item vale só no dia em que sai e saiu na véspera: esse o Stockman não
    reserva para ``day``, e quem reserva é ``hold_closed_lot``. A demanda viva, e a reserva de ``day`` presa num saldo
    que não conta aqui, já levaram a parte delas. O livre pode ser negativo, quando se prometeu mais do que saiu.

    ``lock`` trava os saldos antes de medir (dentro da transação de quem chama): a medida vale até ela terminar.
    """
    from shopman.stockman.models import Hold, Quant

    counted, at_hand = _closed_lot(sku, day=day, channel_ref=channel_ref)
    if lock and counted:
        list(Quant.objects.select_for_update().filter(pk__in=counted).order_by("pk").values_list("pk", flat=True))
        counted, at_hand = _closed_lot(sku, day=day, channel_ref=channel_ref)
    elsewhere = Hold.objects.filter(sku=sku, target_date=day).active().filter(
        Q(quant=None) | Q(quant__batch__in=_lots_after(sku, day)) | Q(quant__target_date=day, quant___quantity__lte=0),
    )
    free = sum(counted.values(), Decimal("0")) - (elsewhere.aggregate(all=Sum("quantity"))["all"] or Decimal("0"))
    return free, sum(at_hand.values(), Decimal("0"))


def _closed_lot(sku: str, *, day: date, channel_ref: str | None) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
    """``({quant: livre}, {quant: livre})``: os saldos que vendem para ``day``, e quais deles o Stockman reserva sozinho."""
    from shopman.stockman.models import Batch, Quant

    at_hand = _free_by_eligible_quant(sku, target_date=day, channel_ref=channel_ref)
    counted = dict(at_hand)
    lot = Batch.objects.filter(sku=sku, production_date=day).exclude(expiry_date__lt=day).values("ref")
    entered = Quant.objects.filter(sku=sku, batch__in=lot, target_date=None, _quantity__gt=0).values_list("created_at", flat=True)
    # No dia em que saiu do forno o lote é elegível: é ali que o canal, a posição e a qualidade dele se conferem.
    for made in {timezone.localdate(created_at) for created_at in entered}:
        fresh = _quants_in_reach(sku, target_date=made, channel_ref=channel_ref).filter(batch__in=lot)
        counted.update({quant.pk: quant.available for quant in fresh})
    return counted, at_hand


def hold_closed_lot(
    sku: str, qty: Decimal, ttl_minutes: int = 30, *, target_date: date, channel_ref: str | None = None, **hold_kwargs,
) -> list[tuple[str, Decimal]]:
    """Reserva ``qty`` do livre do lote já produzido de ``target_date``, ou nada. ``[(hold_id, qty), ...]``.

    O que o Stockman não reserva sozinho (ver ``free_of_closed_lot``) entra como demanda e é presa ao pão do lote aqui,
    como a Produção faz quando reparte um lote: sem isso a entrega não daria baixa.
    """
    from shopman.stockman.models import Hold

    qty = Decimal(str(qty))
    common = {"target_date": target_date, "channel_ref": channel_ref, **hold_kwargs}
    with transaction.atomic():
        free, _at_hand = free_of_closed_lot(sku, day=target_date, channel_ref=channel_ref, lock=True)
        if qty > free:
            return []
        parts = create_holds_up_to(sku, qty, ttl_minutes, **common)
        rest = qty - sum((part_qty for _hold_id, part_qty in parts), Decimal("0"))
        counted, _at_hand = _closed_lot(sku, day=target_date, channel_ref=channel_ref)
        for quant_id, left in sorted(counted.items()):
            piece = min(left, rest)
            if piece <= 0:
                continue
            demand = create_hold(sku, piece, ttl_minutes, allow_demand=True, **common)
            if not demand["success"]:
                break
            hold = Hold.objects.get(pk=int(demand["hold_id"].split(":")[1]))
            if hold.quant_id is None:
                hold.quant_id = quant_id
                hold.expires_at = timezone.now() + timedelta(minutes=ttl_minutes)
                hold.metadata = {key: value for key, value in hold.metadata.items() if key != "on_demand"}
                hold.save(update_fields=["quant", "expires_at", "metadata"])
            parts.append((demand["hold_id"], piece))
            rest -= piece
        if rest > 0:
            release_holds([hold_id for hold_id, _part_qty in parts])
            return []
    return parts


# Teto de reservas parciais por item: cada uma exige um quant com livre, e uma
# vitrine real tem poucos. 20 é folga larga e ainda mantém o pior caso barato.
_MAX_PARTIAL_HOLDS = 20


# Carimbos que o Stockman e o ciclo do hold escrevem no metadata; a reserva que
# devolve o troco ao carrinho nasce com os seus próprios, nunca com os da cedida.
_HOLD_LIFECYCLE_METADATA = frozenset({
    "reference", "release_reason", "released_by", "confirmed_by", "ceded_to", "ceded_remainder_of",
    "remainder_of",
})


def is_held_by_a_cart(hold) -> bool:
    """A reserva é de uma SACOLA (sessão aberta), e não de um compromisso?

    A régua é a ``reference`` do hold, a mesma do ``is_cart_hold`` e da
    varredura de órfãos: sacola é a chave da sessão; pedido é ``order:<ref>``
    desde o commit. Não são de sacola o pedido, a reserva manual do operador
    (sem referência) e a reserva de insumo da produção (``purpose=workorder``).

    Diferente do ``is_cart_hold``, aqui a sacola na fila da fornada (``planned``,
    sem prazo) também conta como sacola: ela é intenção de compra, não palavra
    da casa, e só vira compromisso quando a sessão vira pedido.
    """
    metadata = hold.metadata or {}
    reference = str(metadata.get("reference") or "")
    if not reference or reference.startswith("order:"):
        return False
    return metadata.get("purpose") != "workorder"


def is_cart_hold(hold) -> bool:
    """A reserva é de CARRINHO — pode ceder à venda já consumada?

    O critério é o que a casa já usa para ordenar quem sai primeiro quando a
    fornada encolhe (``handlers/_stock_receivers``) e para varrer órfãos
    (``sweep_orphan_holds``): a ``reference`` do hold. Sacola é a chave da
    sessão; pedido é ``order:<ref>`` desde o commit (``_retag_hold_for_order``
    ou a reserva nascida no pedido). Não há campo novo.

    Ficam de fora, por serem promessa e não intenção de compra:

    - pedido (``order:``) — comprometido/pago, nunca cede;
    - hold sem referência — reserva manual do operador, decisão humana;
    - reserva de produção (``purpose=workorder``) — insumo, não venda;
    - fila de fornada e demanda (``planned``/``on_demand``) e todo hold sem
      prazo: quem está na fila recebeu a palavra da casa, inclusive nos 15 min
      de confirmação depois que o lote sai.
    """
    if not is_held_by_a_cart(hold):
        return False
    metadata = hold.metadata or {}
    if metadata.get("planned") or metadata.get("on_demand"):
        return False
    return hold.expires_at is not None


def reserve_ceding_cart_holds(
    sku: str,
    qty: Decimal,
    ttl_minutes: int = 30,
    *,
    beneficiary: str,
    target_date: date | None = None,
    reference: str | None = None,
    channel_ref: str | None = None,
    exclude_references: tuple[str, ...] = (),
    **metadata,
) -> tuple[list[tuple[str, Decimal]], list[dict]]:
    """Reserva ``qty`` para uma venda já consumada, cedendo reservas de CARRINHO.

    Para o caminho otimista (balcão, marketplace pago): o pão já saiu pela
    porta, e a sacola de alguém na loja online é só intenção de compra. Quando
    o livre não basta, cedem as reservas de carrinho (``is_cart_hold``) nos
    quants elegíveis da venda — as mais recentes primeiro, e só o que falta.
    Reserva de pedido não cede: o que nem assim couber volta ao chamador, que
    alerta o operador.

    Uma reserva maior que a falta é solta inteira (o Stockman não parte hold)
    e o troco volta ao carrinho numa reserva nova, na mesma sessão e com o
    mesmo prazo, DEPOIS que a venda reservou a sua parte.

    Concorrência: tudo numa transação. Os holds candidatos são travados
    (``select_for_update``) antes de qualquer quant — a mesma ordem hold→quant
    do commit da loja, que trava o hold no ``retag`` e o quant ao reservar o
    resto. Um hold que o checkout adotou no mesmo instante já tem
    ``order:<ref>`` quando o lock sai e não cede; um hold que cedeu primeiro
    deixa de estar ativo, e o ``retag`` do checkout devolve ``False``.

    Returns:
        ``(reserved, ceded)`` — ``reserved`` como em ``create_holds_up_to``;
        ``ceded`` com uma entrada por reserva cedida: ``{hold_id, reference,
        qty, ceded_qty, remainder_hold_id}``.
    """
    from shopman.stockman.models import Hold
    from shopman.stockman.service import Stock as stock

    qty = Decimal(str(qty))
    ceded: list[dict] = []
    remainders: list[tuple[Hold, Decimal, dict]] = []
    with transaction.atomic():
        quant_ids = list(_free_by_eligible_quant(sku, target_date=target_date, channel_ref=channel_ref))
        # Trava os candidatos ANTES de medir o livre: a medida vale até o fim.
        candidates = list(
            Hold.objects.select_for_update()
            .filter(quant_id__in=quant_ids)
            .active()
            .exclude(metadata__reference__startswith="order:")
            .order_by("-created_at", "-pk")
        ) if quant_ids else []
        free = _free_by_eligible_quant(sku, target_date=target_date, channel_ref=channel_ref)
        shortfall = qty - sum(free.values(), Decimal("0"))
        for hold in candidates:
            if shortfall <= 0:
                break
            cart_reference = str((hold.metadata or {}).get("reference") or "")
            if not is_cart_hold(hold) or cart_reference in exclude_references:
                continue
            take = min(hold.quantity, shortfall)
            released = stock.release(hold.hold_id, reason=f"Cedida à venda {beneficiary}")
            # O destino fica no próprio hold, para quem abrir a reserva depois.
            released.metadata = {**(released.metadata or {}), "ceded_to": beneficiary}
            released.save(update_fields=["metadata"])
            logger.info(
                # A sacola se identifica pelo hold (a chave da sessão fica no
                # próprio hold, ``metadata.reference``), não no log.
                "stock.cart_hold_ceded hold=%s qty=%s ceded=%s to=%s",
                hold.hold_id, hold.quantity, take, beneficiary,
            )
            shortfall -= take
            entry = {
                "hold_id": hold.hold_id,
                "reference": cart_reference,
                "qty": float(hold.quantity),
                "ceded_qty": float(take),
                "remainder_hold_id": None,
            }
            ceded.append(entry)
            if hold.quantity > take:
                remainders.append((hold, hold.quantity - take, entry))

        reserved = create_holds_up_to(
            sku,
            qty,
            ttl_minutes,
            target_date=target_date,
            reference=reference,
            channel_ref=channel_ref,
            **metadata,
        )

        for hold, remainder, entry in remainders:
            entry["remainder_hold_id"] = _return_remainder_to_cart(hold, remainder)
    return reserved, ceded


# Carimbos do TIPO de reserva: quem os escreve é ``create_hold``, a partir do
# quant em que a reserva caiu (fornada → ``planned``, demanda → ``on_demand``).
# Herdá-los de outra reserva carimbaria pão pronto como fila.
_HOLD_KIND_METADATA = frozenset({"planned", "on_demand"})


def return_hold_remainder(
    hold_id: str,
    remainder: Decimal,
    *,
    channel_ref: str | None = None,
    ttl_minutes: int = 30,
) -> list[tuple[str, Decimal]]:
    """Devolve à sacola ``remainder`` de uma reserva dela que acabou de ser solta.

    Para a sacola que DIMINUI uma linha: o Stockman não parte hold, então o
    último hold solto cobria mais do que a redução e a sobra precisa voltar.

    1. **A mesma reserva**, quando a sobra volta ao MESMO quant do hold original:
       mesma data, mesmo prazo (inclusive o "sem prazo" da fila), mesmos
       carimbos, e sem a margem da vitrine, porque é a sacola recebendo de
       volta o que já era dela.
    2. **Uma reserva comum de sacola**, quando a sobra cairia em OUTRO quant (o
       Stockman escolhe por validade, não por origem: a sobra de uma reserva da
       fornada de amanhã pode cair no pão pronto que chegou hoje). Aí não é a
       mesma reserva: os carimbos de tipo e o prazo saem do quant onde ela cai
       (``create_hold``), e a margem da vitrine vale como em qualquer reserva.
    3. **O que couber**, se nem isso couber inteiro (o quant encolheu por perda
       ou ajuste): reduzir a sacola nunca falha, e a reserva fica com o que
       existe. Primeiro no quant ORIGINAL, sem a margem, até o livre dele: é
       estoque que a sacola já segurava, e a margem barraria justamente a
       unidade que é dela (margem 2, quant que a perda deixou com 1: sem isso a
       sacola ficava com zero). O resto, nos outros quants, com a margem
       valendo, porque ali o estoque nunca foi da sacola.

    Returns:
        ``[(hold_id, qty), ...]`` do que voltou (vazia se nada coube).
    """
    from shopman.stockman.models import Hold

    try:
        original = Hold.objects.get(pk=int(str(hold_id).split(":")[-1]))
    except (Hold.DoesNotExist, ValueError):
        logger.warning("stock.hold_remainder_unknown_hold hold=%s", hold_id)
        return []
    remainder = Decimal(str(remainder))
    reference = str((original.metadata or {}).get("reference") or "")
    carried = {
        key: value
        for key, value in (original.metadata or {}).items()
        if not key.startswith("_")
        and key not in _HOLD_LIFECYCLE_METADATA
        and key not in _HOLD_KIND_METADATA
    }
    carried["remainder_of"] = original.hold_id

    def _hold(hold_id_: str):
        return Hold.objects.get(pk=int(hold_id_.split(":")[1]))

    def _back_on_original_quant(qty: Decimal) -> str | None:
        """Reserva ``qty`` sem margem e a mantém só se caiu no quant original.

        Caindo lá, é a mesma reserva: carimbos de tipo e prazo da original. O
        Stockman escolhe o quant por validade, então pode cair em outro; aí é
        estoque que nunca foi da sacola, e a reserva sem margem é desfeita.
        """
        result = create_hold(
            original.sku,
            qty,
            ttl_minutes,
            target_date=original.target_date,
            reference=reference,
            channel_ref=channel_ref,
            apply_safety_margin=False,
            **carried,
        )
        if not result.get("success"):
            return None
        created = _hold(result["hold_id"])
        if created.quant_id != original.quant_id:
            release_holds([result["hold_id"]])
            return None
        kind = {k: v for k, v in (original.metadata or {}).items() if k in _HOLD_KIND_METADATA}
        created.metadata = {
            **{k: v for k, v in (created.metadata or {}).items() if k not in _HOLD_KIND_METADATA},
            **kind,
        }
        created.expires_at = original.expires_at
        created.save(update_fields=["metadata", "expires_at"])
        return result["hold_id"]

    # 1. A mesma reserva, no mesmo quant.
    same = _back_on_original_quant(remainder)
    if same:
        return [(same, remainder)]

    # 2. Uma reserva comum de sacola, onde ela couber, com a margem valendo.
    fresh = create_hold(
        original.sku,
        remainder,
        ttl_minutes,
        target_date=original.target_date,
        reference=reference,
        channel_ref=channel_ref,
        **carried,
    )
    if fresh.get("success"):
        return [(fresh["hold_id"], remainder)]

    # 3. O que couber: primeiro o livre do quant original, sem a margem (era
    #    da sacola); o resto nos outros quants, com a margem valendo.
    partial: list[tuple[str, Decimal]] = []
    left = remainder
    if original.quant_id is not None:
        own_free = _free_by_eligible_quant(
            original.sku, target_date=original.target_date, channel_ref=channel_ref,
        ).get(original.quant_id, Decimal("0"))
        piece = min(left, own_free)
        if piece > 0:
            own = _back_on_original_quant(piece)
            if own:
                partial.append((own, piece))
                left -= piece
    if left > 0:
        partial += create_holds_up_to(
            original.sku,
            left,
            ttl_minutes,
            target_date=original.target_date,
            reference=reference,
            channel_ref=channel_ref,
            **carried,
        )
    logger.info(
        "stock.hold_remainder_partial hold=%s session=%s asked=%s returned=%s",
        original.hold_id, reference, remainder, sum((q for _, q in partial), Decimal("0")),
    )
    return partial


def _return_remainder_to_cart(hold, remainder: Decimal) -> str | None:
    """Devolve à sacola o que a reserva cedida tinha além da falta."""
    from shopman.orderman.models import Session

    cart_reference = str((hold.metadata or {}).get("reference") or "")
    session_channel = (
        Session.objects.filter(session_key=cart_reference).values_list("channel_ref", flat=True).first()
    )
    carried = {
        key: value
        for key, value in (hold.metadata or {}).items()
        if not key.startswith("_") and key not in _HOLD_LIFECYCLE_METADATA
    }
    result = create_hold(
        hold.sku,
        remainder,
        target_date=hold.target_date,
        reference=cart_reference,
        channel_ref=session_channel,
        # Não é reserva nova: é a sacola recebendo de volta o que já era dela.
        # A margem da vitrine barraria justamente esta devolução.
        apply_safety_margin=False,
        ceded_remainder_of=hold.hold_id,
        **carried,
    )
    if not result.get("success"):
        # A sacola descobre na revalidação/checkout, como numa reserva vencida.
        logger.warning(
            "stock.cart_hold_remainder_lost hold=%s session=%s qty=%s code=%s",
            hold.hold_id, cart_reference, remainder, result.get("error_code"),
        )
        return None
    extend_hold(result["hold_id"], expires_at=hold.expires_at)
    return result["hold_id"]


def fulfill_hold(hold_id: str, *, qty: Decimal | None = None) -> dict:
    """
    Fulfill a confirmed hold (decrements stock).

    Handles PENDING → CONFIRMED → FULFILLED transition automatically.

    `qty` overrides the hold's reserved quantity for the Move delta, allowing
    partially-adopted holds (where the session hold exceeded the ordered qty)
    to consume only the needed amount.

    Returns:
        {"success": bool, "error_code": str | None, "message": str | None}
    """
    from shopman.stockman import Hold, HoldStatus, Move, StockError
    from shopman.stockman.service import Stock as stock

    pk = int(hold_id.split(":")[1])
    try:
        hold = Hold.objects.get(pk=pk)
    except Hold.DoesNotExist:
        return {
            "success": False,
            "error_code": "hold_not_found",
            "message": f"Hold {hold_id} não encontrado",
        }

    if hold.status == HoldStatus.FULFILLED:
        return {"success": True, "error_code": None, "message": None}

    try:
        if hold.status == HoldStatus.PENDING:
            try:
                stock.confirm(hold_id)
            except StockError:
                hold.refresh_from_db()
                if hold.status not in (HoldStatus.CONFIRMED, HoldStatus.FULFILLED):
                    raise

        stock.fulfill(hold_id, quantity=qty, kind=Move.Kind.SELL)
        return {"success": True, "error_code": None, "message": None}
    except StockError as e:
        if getattr(e, "code", None) == "INVALID_STATUS":
            # Baixa concorrente do MESMO pedido (on_paid e on_accepted no
            # mesmo instante, sweep re-despachando): a outra chamada baixou
            # entre a leitura acima e a trava do Stockman. Já está feito, e é
            # sucesso; o alerta ``stock_fulfill_failed`` mandaria o operador
            # contar e "corrigir" um estoque que está certo.
            hold.refresh_from_db(fields=["status"])
            if hold.status == HoldStatus.FULFILLED:
                logger.info("fulfill_hold: %s já baixado por chamada concorrente", hold_id)
                return {"success": True, "error_code": None, "message": None}
        return {
            "success": False,
            "error_code": e.code if hasattr(e, "code") else "fulfill_failed",
            "message": str(e),
        }
    except DatabaseError as e:
        # Saldo do sistema ACIMA do físico: o exato caso para o qual o alerta
        # ``stock_fulfill_failed`` foi escrito ("o estoque do sistema está acima
        # do físico") — e o único que nunca chegava nele.
        #
        # ``Move.save()`` tem um guarda Python que levanta
        # ``StockError('INSUFFICIENT_QUANTITY')`` quando o saldo fica negativo,
        # mas ele é CÓDIGO MORTO para o caso negativo: quem estoura primeiro é o
        # ``CheckConstraint`` ``stk_quant_quantity_non_negative``, no próprio
        # UPDATE, uma linha antes. O ``IntegrityError`` não é ``StockError``,
        # atravessava ``fulfill_hold`` e ``stock.fulfill``, e o
        # ``create_operator_alert(severity="critical")`` nunca executava. Pedido
        # pago, sem baixa, sem alerta — e o ``sweep_stuck_orders`` re-despachava
        # a cada 5 min falhando de novo, para sempre.
        #
        # ``DatabaseError`` cobre ``IntegrityError`` (é subclasse) e o resto do
        # que o banco pode recusar aqui. O ``atomic`` de ``StockHolds.fulfill``
        # já desfez o savepoint quando a exceção chega até este ponto, então
        # transformar em resultado (e não em exceção) é seguro.
        logger.error("fulfill_hold: banco recusou a baixa de %s: %s", hold_id, e, exc_info=True)
        return {
            "success": False,
            "error_code": "insufficient_quantity",
            "message": (f"O banco recusou a baixa: o saldo do sistema está acima do físico. ({e})"),
        }


def release_holds(hold_ids: list[str]) -> None:
    """Release multiple holds (cancel reservations)."""
    from shopman.stockman import StockError
    from shopman.stockman.service import Stock as stock

    for hold_id in hold_ids:
        try:
            stock.release(hold_id, reason="Liberado via Shopman")
        except StockError as exc:
            if exc.code == "INVALID_STATUS":
                logger.info("release_holds: Hold %s already terminal", hold_id)
                continue
            # INVALID_HOLD e demais falhas não são idempotência comprovada. O
            # caller decide se pode compensar; a fila depende desta exceção
            # para desfazer atomicamente uma liberação multi-item.
            raise


def release_holds_for_reference(reference: str) -> int:
    """Release all active holds for a given reference (e.g. order ref)."""
    from shopman.stockman import StockError, StockHolds
    from shopman.stockman.service import Stock as stock

    try:
        holds = StockHolds.find_active_by_reference(reference)
        count = 0
        for hold in holds:
            try:
                stock.release(hold.hold_id, reason="Idempotency cleanup")
                count += 1
            except StockError as exc:
                if exc.code != "INVALID_STATUS":
                    raise
                logger.info(
                    "release_holds_for_reference: Hold %s already terminal",
                    hold.hold_id,
                )
        return count
    except Exception:
        logger.warning("release_all_holds: unexpected error", exc_info=True)
        return 0


def receive_return(
    sku: str,
    qty: Decimal,
    *,
    reference: str | None = None,
    reason: str = "Devolução",
) -> None:
    """Receive returned stock back into inventory."""
    from shopman.stockman import Move
    from shopman.stockman.services.movements import StockMovements

    full_reason = f"{reason} (ref: {reference})" if reference else reason
    StockMovements.receive(quantity=qty, sku=sku, reason=full_reason, kind=Move.Kind.RETURN)


# ── Session hold queries ─────────────────────────────────────────────


def find_holds_by_reference(
    reference: str,
    *,
    sku: str | None = None,
    metadata_filters: dict[str, object] | None = None,
) -> list[tuple[str, str, Decimal]]:
    """Find active holds (PENDING/CONFIRMED, não expirados) tagged with `reference`.

    Um hold expirado não protege mais nada — adotá-lo no commit criaria um
    pedido "coberto" por uma reserva que outro cliente já pode ter consumido.

    Returns:
        List of (hold_id, sku, qty) tuples ordered by pk (FIFO).
    """
    from shopman.stockman import StockHolds

    holds = StockHolds.find_active_by_reference(reference)
    if sku:
        holds = holds.filter(sku=sku)
    for key, value in (metadata_filters or {}).items():
        holds = holds.filter(**{f"metadata__{key}": value})
    return [(h.hold_id, h.sku, Decimal(str(h.quantity))) for h in holds]


def retag_hold_reference(hold_id: str, new_reference: str, **extra_metadata) -> bool:
    """Update hold's reference tag (e.g. session_key → order ref).

    Extra metadata (e.g. ``priority``) is merged in the same write.

    Returns True if updated, False if hold not found.
    """
    from shopman.stockman import StockHolds

    return StockHolds.retag_reference(hold_id, new_reference, **extra_metadata)


def extend_hold(hold_id: str, *, expires_at=None) -> bool:
    """Redefine a expiração de um hold ativo (``None`` = nunca expira)."""
    from shopman.stockman import StockHolds

    extended = StockHolds.extend(hold_id, expires_at=expires_at)
    if extended and expires_at is not None:
        # O ``extend`` grava por ``update``, sem ``post_save``: a releitura do novo
        # prazo é agendada aqui, como na criação (#2785).
        from shopman.stockman.models import Hold

        from shopman.shop.services import shelf_recheck

        pk = str(hold_id).rpartition(":")[2]
        sku = Hold.objects.filter(pk=int(pk)).values_list("sku", flat=True).first() if pk.isdigit() else None
        shelf_recheck.schedule([sku or ""], expires_at, scope=f"hold:{pk}")
    return extended


def shrink_demand_hold(hold_id: str, qty: Decimal) -> bool:
    """A demanda sem lote passa a pedir ``qty``. ``False`` quando o hold tem lastro ou não vale mais.

    Demanda não prende saldo nenhum: diminuir é só pedir menos. Soltar e registrar
    de novo passaria outra vez pelo portão da venda, e o produto pausado depois da
    encomenda perderia a promessa que continua de pé.
    """
    from shopman.stockman.models import Hold

    pk = str(hold_id).rpartition(":")[2]
    if not pk.isdigit():
        return False
    with transaction.atomic():
        hold = Hold.objects.select_for_update().active().filter(pk=int(pk), quant__isnull=True).first()
        if hold is None or not 0 < qty < hold.quantity:
            return False
        hold.quantity = qty
        hold.save(update_fields=["quantity"])
    return True


def hold_state(hold_id: str) -> str | None:
    """O estado do hold (``pending``/``confirmed``/``fulfilled``/``released``).

    ``None`` quando o hold não existe mais (ou o id não é de hold). Leitura pura,
    e a pergunta que a reconciliação de itens precisa fazer ANTES de agir: uma
    reserva ainda ativa se LIBERA, uma já baixada se DEVOLVE ao ledger, e
    confundir as duas ou some com pão do sistema ou inventa pão que não existe.

    Descobrir isso por tentativa e erro (chamar ``return_fulfilled_hold`` e ver
    se dá ``False``) funcionaria, mas faz o efeito colateral vir antes da
    decisão — e é o tipo de código que ninguém consegue ler depois.
    """
    from shopman.stockman import Hold

    try:
        pk = int(str(hold_id).split(":")[1])
    except (AttributeError, IndexError, ValueError):  # silêncio-deliberado: id fora de "hold:<pk>" não é hold do Stockman
        return None
    return Hold.objects.filter(pk=pk).values_list("status", flat=True).first()


def hold_target_date(hold_id: str) -> date | None:
    """A data que o hold promete (hoje, ou o dia da fornada). ``None`` se não existe."""
    from shopman.stockman import Hold

    try:
        pk = int(str(hold_id).split(":")[1])
    except (AttributeError, IndexError, ValueError):  # silêncio-deliberado: id fora de "hold:<pk>" não é hold do Stockman
        return None
    return Hold.objects.filter(pk=pk).values_list("target_date", flat=True).first()


def hold_backing(hold_ids: list[str]) -> dict[str, dict]:
    """Por hold: SKU, quantidade e se tem lastro (``backed``) ou é demanda sem saldo.

    Leitura pura. É a pergunta da decisão de disponibilidade e do aviso à
    Produção (#2559): a reserva da encomenda ficou presa a um saldo (vitrine ou
    fornada planejada) ou registrou demanda (``quant=None``)? Id que não é de
    hold some da resposta, como em ``hold_state``.
    """
    from shopman.stockman import Hold

    pks: dict[int, str] = {}
    for hold_id in hold_ids or ():
        try:
            pks[int(str(hold_id).split(":")[1])] = hold_id
        except (AttributeError, IndexError, ValueError):  # silêncio-deliberado: id fora de "hold:<pk>" não é hold do Stockman
            continue
    if not pks:
        return {}
    return {
        pks[row["pk"]]: {"sku": row["sku"], "quantity": row["quantity"], "backed": row["quant_id"] is not None}
        for row in Hold.objects.filter(pk__in=list(pks)).values("pk", "sku", "quantity", "quant_id")
    }


def _fulfilled_hold(hold_id: str):
    """O hold FULFILLED de ``hold_id`` (com o saldo de onde saiu), ou ``None``."""
    from shopman.stockman import Hold, HoldStatus

    try:
        pk = int(str(hold_id).split(":")[1])
    except (AttributeError, IndexError, ValueError):  # silêncio-deliberado: id fora de "hold:<pk>" não é hold do Stockman
        return None
    return Hold.objects.select_related("quant__position").filter(pk=pk, status=HoldStatus.FULFILLED).first()


def planned_on_date(skus: list[str], day: date) -> dict[str, dict[str, Decimal]]:
    """Por SKU, o lote planejado PARA ``day`` e quanto dele já está preso a reservas.

    ``planned_qty``: a soma dos saldos com ``target_date == day`` (o plano da data).
    ``held_qty``: as reservas ativas presas a esses saldos (``Hold.objects.active()``,
    a mesma régua de ``Quant.held``). Saldo com outra data (a sobra de hoje, a
    vitrine) NÃO entra: pão de hoje não lastreia encomenda de amanhã (dono,
    18/11/2026). Leitura pura; SKU sem lote planejado na data some da resposta.
    """
    from django.db.models import Sum
    from shopman.stockman import Hold, Quant

    wanted = [sku for sku in dict.fromkeys(skus or ()) if sku]
    if not wanted:
        return {}
    quants = Quant.objects.filter(sku__in=wanted, target_date=day, _quantity__gt=0)
    planned = {
        row["sku"]: Decimal(str(row["total"]))
        for row in quants.values("sku").annotate(total=Sum("_quantity"))
        if row["total"]
    }
    held = {
        row["quant__sku"]: Decimal(str(row["total"] or 0))
        for row in Hold.objects.active()
        .filter(quant__in=quants)
        .values("quant__sku")
        .annotate(total=Sum("quantity"))
    }
    return {sku: {"planned_qty": qty, "held_qty": held.get(sku, Decimal("0"))} for sku, qty in planned.items()}


def return_fulfilled_hold(hold_id: str, qty: Decimal, *, reference: str, reason: str) -> bool:
    """Devolve ao ledger o estoque de um hold FULFILLED (cancelamento tardio).

    A devolução entra no MESMO saldo de onde o fulfill baixou: mesma posição
    (devolver "sem posição" sumiria da vitrine) e mesmo LOTE. Entrar pela
    coordenada (``receive``) abria o lote do dia para o perecível, e o pão de
    ontem voltava à vitrine com a validade de hoje (#2604).

    Baixa feita contra saldo de produção cujo lote ainda não fechou (#2724): o
    mesmo saldo é esse saldo de produção, e a devolução entra na conta da
    reserva (``Move.metadata.delivery``, que é o que o fechamento lê). Sem a
    chave o fechamento abateria do lote uma entrega que foi desfeita.

    Returns:
        True se devolveu; False se o hold não está FULFILLED.
    """
    from shopman.stockman import Move
    from shopman.stockman.services.holds import DELIVERY_RETURNED, delivery_entry
    from shopman.stockman.services.movements import StockMovements

    hold = _fulfilled_hold(hold_id)
    if hold is None:
        return False

    text = f"{reason} (ref: {reference})"
    if hold.quant is not None:
        # Saldo de produção (lote ainda não fechou): a devolução leva a chave da
        # conta da entrega, que é o que o fechamento lê para não abater do lote
        # o que foi desfeito. No saldo físico não há conta a acertar.
        in_production_balance = hold.quant.target_date is not None
        StockMovements.receive_into(
            quantity=qty,
            quant=hold.quant,
            reason=text,
            kind=Move.Kind.RETURN,
            metadata=delivery_entry(hold.pk, DELIVERY_RETURNED) if in_production_balance else None,
        )
    else:
        # Hold baixado sem saldo ligado não tem lote a que voltar.
        StockMovements.receive(quantity=qty, sku=hold.sku, position=None, reason=text, kind=Move.Kind.RETURN)
    return True


def waste_fulfilled_hold(hold_id: str, qty: Decimal, *, reason: str, metadata: dict) -> bool:
    """Reclassifica como PERDA a saída de um hold FULFILLED (pedido não retirado).

    Par ``RETURN`` + ``WASTE`` no MESMO saldo de onde a venda saiu: o número fica
    como está e a saída deixa de ser venda para virar perda, com motivo (o mesmo
    molde de ``made_to_order.settle_cancellation``). Uma transação; idempotente
    pelo ledger: com ``WASTE`` de mesmo ``metadata["source"]`` + ``hold_id``, a
    perda já foi escrita.

    Returns:
        True se a perda está escrita (agora ou antes); False se o hold não está
        FULFILLED ou não tem saldo ligado.
    """
    from shopman.stockman import Move
    from shopman.stockman.services.movements import StockMovements

    hold = _fulfilled_hold(hold_id)
    if hold is None or hold.quant is None:
        return False
    meta = {**(metadata or {}), "hold_id": hold_id}
    with transaction.atomic():
        if Move.objects.filter(
            kind=Move.Kind.WASTE, metadata__source=meta.get("source"), metadata__hold_id=hold_id
        ).exists():
            return True
        StockMovements.receive_into(
            quantity=qty, quant=hold.quant, kind=Move.Kind.RETURN, reason=reason, metadata=meta,
        )
        StockMovements.issue(
            quantity=qty, quant=hold.quant, kind=Move.Kind.WASTE, reason=reason, metadata=meta,
        )
    return True


def hold_lot_facts(hold_ids: list[str], *, on: date) -> dict[str, dict]:
    """Por hold: SKU, se foi baixado (``fulfilled``) e se o lote dele venceu em ``on``.

    Leitura pura, para quem decide o destino de mercadoria que não saiu (pedido
    não retirado): volta à venda ou é perda? A validade é o fato que existir,
    nesta ordem:

    1. o ``Batch`` do saldo (``Quant.batch`` → ``Batch.expiry_date``, o último
       dia em que o lote pode ser vendido);
    2. sem lote com validade, o prazo do produto (``shelf_life_days``) contado
       do dia do saldo (``target_date``, ou o dia em que ele nasceu);
    3. sem nenhum dos dois, não há como saber: ``expired`` é ``False``.

    Id que não é de hold some da resposta, como em ``hold_backing``.
    """
    from shopman.stockman import Hold, HoldStatus
    from shopman.stockman.models import Batch
    from shopman.stockman.shelflife import shelf_life_days_for

    pks: dict[int, str] = {}
    for hold_id in hold_ids or ():
        try:
            pks[int(str(hold_id).split(":")[1])] = hold_id
        except (AttributeError, IndexError, ValueError):  # silêncio-deliberado: id fora de "hold:<pk>" não é hold do Stockman
            continue
    if not pks:
        return {}
    holds = list(Hold.objects.select_related("quant").filter(pk__in=list(pks)))
    batch_refs = {hold.quant.batch for hold in holds if hold.quant is not None and hold.quant.batch}
    expiry_by_batch = dict(
        Batch.objects.filter(ref__in=batch_refs, expiry_date__isnull=False).values_list("ref", "expiry_date")
    ) if batch_refs else {}
    shelf_by_sku: dict[str, int | None] = {}
    facts: dict[str, dict] = {}
    for hold in holds:
        quant = hold.quant
        expired = False
        if quant is not None:
            last_day = expiry_by_batch.get(quant.batch) if quant.batch else None
            if last_day is None:
                if hold.sku not in shelf_by_sku:
                    shelf_by_sku[hold.sku] = shelf_life_days_for(hold.sku)
                shelf = shelf_by_sku[hold.sku]
                if shelf is not None:
                    born = quant.target_date or timezone.localdate(quant.created_at)
                    last_day = born + timedelta(days=shelf)
            expired = last_day is not None and on > last_day
        facts[pks[hold.pk]] = {
            "sku": hold.sku,
            "fulfilled": hold.status == HoldStatus.FULFILLED and quant is not None,
            "expired": expired,
        }
    return facts


# ── Availability queries ─────────────────────────────────────────────


def get_availability(
    sku: str,
    *,
    target_date: date | None = None,
    safety_margin: int = 0,
    allowed_positions: list[str] | None = None,
    excluded_positions: list[str] | None = None,
    expiry_margin_days: int = 0,
    include_nonconforming: bool = True,
    allowed_quality_grade_refs: list[str] | tuple[str, ...] | None = None,
) -> dict:
    """Return availability info for a SKU.

    Delegates to Stockman's availability_for_sku(). Returns a dict with
    keys: sku, total_available, total_promisable, total_reserved,
    breakdown, is_planned, is_paused, is_tracked, positions.
    """
    from shopman.stockman.services.availability import availability_for_sku

    return availability_for_sku(
        sku,
        target_date=target_date,
        safety_margin=safety_margin,
        allowed_positions=allowed_positions,
        excluded_positions=excluded_positions,
        expiry_margin_days=expiry_margin_days,
        include_nonconforming=include_nonconforming,
        allowed_quality_grade_refs=allowed_quality_grade_refs,
    )
def get_availability_for_skus(
    skus: list[str],
    *,
    target_date: date | None = None,
    safety_margin: int = 0,
    allowed_positions: list[str] | None = None,
    excluded_positions: list[str] | None = None,
    expiry_margin_days: int = 0,
    include_nonconforming: bool = True,
    allowed_quality_grade_refs: list[str] | tuple[str, ...] | None = None,
) -> dict[str, dict]:
    """``get_availability`` de vários SKUs numa leitura só: ``{sku: info}``.

    Delega para ``availability_for_skus`` do Stockman, a versão em lote de
    ``availability_for_sku`` (mesmo recorte, consultas constantes em N).
    """
    from shopman.stockman.services.availability import availability_for_skus

    return availability_for_skus(
        list(skus),
        safety_margin,
        target_date=target_date,
        allowed_positions=allowed_positions,
        excluded_positions=excluded_positions,
        expiry_margin_days=expiry_margin_days,
        include_nonconforming=include_nonconforming,
        allowed_quality_grade_refs=allowed_quality_grade_refs,
    )


def get_channel_scope(channel_ref: str | None) -> dict:
    """Return stock scope for a channel.

    Keys: ``safety_margin`` (int), ``allowed_positions`` (list[str] | None),
    ``excluded_positions`` (list[str] | None), ``expiry_margin_days`` (int),
    ``sells_nonconforming`` (compatibilidade) e a política resolvida
    ``allowed_quality_grade_refs`` — os dois gates de LOTE do C2: a
    posição diz onde o estoque conta; o lote diz o que pode ser oferecido
    (near-expiry fora com margem; não conforme só com decisão explícita).

    The scope is resolved from ``ChannelConfig.stock`` (cascade: defaults →
    Shop.defaults → Channel.config). When no ``channel_ref`` is given the
    Stockman stub is returned so non-channel-scoped callers keep working.
    """
    if not channel_ref:
        from shopman.stockman.services.availability import (
            availability_scope_for_channel,
        )

        return availability_scope_for_channel(channel_ref)

    from shopman.shop.config import quality_grade_refs_for_channel
    from shopman.shop.request_memo import channel_config

    # O config montado é o do request (só leitura): as listas saem copiadas.
    cfg = channel_config(channel_ref)
    allowed_quality_grade_refs = quality_grade_refs_for_channel(
        channel_ref,
        sells_nonconforming=cfg.stock.sells_nonconforming,
    )
    sells_nonconforming = allowed_quality_grade_refs is None
    return {
        "safety_margin": cfg.stock.safety_margin,
        "allowed_positions": _copied(cfg.stock.allowed_positions),
        "excluded_positions": _copied(cfg.stock.excluded_positions),
        "expiry_margin_days": cfg.stock.expiry_margin_days,
        "sells_nonconforming": sells_nonconforming,
        # A configuração continua binária e simples. O orquestrador traduz a
        # política em refs opacas antes de atravessar a fronteira do Stockman.
        # Canais que não permitem markdown aceitam exclusivamente qualidade OK.
        "allowed_quality_grade_refs": (
            None if allowed_quality_grade_refs is None else list(allowed_quality_grade_refs)
        ),
    }


def _copied(values):
    return None if values is None else list(values)


def balance_corrected_since(sku: str, since) -> bool:
    """O saldo do SKU foi acertado depois de ``since``: entrou estoque dele, ou ele foi contado.

    Entrada é movimento positivo que não é só mudança de lugar (a compra lançada, a
    produção do insumo); contagem é o ajuste do inventário, para mais ou para menos,
    que o Stockman grava com o motivo "Ajuste: ..." (``stock.adjust``, a aba Contagem
    do Compras, que grava como perda o vencido do insumo feito aqui). A outra saída
    (consumo, venda, perda, mesmo sem ``kind``) não acerta nada.
    """
    from django.db.models import Q
    from shopman.stockman import Move

    return Move.objects.filter(quant__sku=sku, timestamp__gt=since).filter(
        (Q(delta__gt=0) & ~Q(kind=Move.Kind.TRANSFER)) | Q(kind__in=(Move.Kind.ADJUST, Move.Kind.WASTE), reason__startswith="Ajuste: ")
    ).exists()


def unfulfilled_hold_skus(entries: list[dict]) -> set[str]:
    """Os SKUs das reservas do pedido (``hold_ids``) que não viraram baixa: a que falhou, ou a que ainda espera."""
    from shopman.stockman import Hold, HoldStatus

    refs = [(str(e.get("hold_id") or "").rsplit(":", 1)[-1], str(e.get("sku") or "")) for e in entries]
    pks = {int(ref) for ref, _sku in refs if ref.isdigit()}
    done = set(Hold.objects.filter(pk__in=pks, status=HoldStatus.FULFILLED).values_list("pk", flat=True))
    return {sku for ref, sku in refs if not ref.isdigit() or int(ref) not in done}


def lotless_hold_skus(entries: list[dict]) -> set[str]:
    """Os SKUs em que toda reserva sem baixa do pedido é de demanda: nunca tiveram lote a baixar."""
    from shopman.stockman import Hold, HoldStatus

    refs = [(str(e.get("hold_id") or "").rsplit(":", 1)[-1], str(e.get("sku") or "")) for e in entries]
    pks = {int(ref) for ref, _sku in refs if ref.isdigit()}
    rows = {pk: (status, quant_id) for pk, status, quant_id in Hold.objects.filter(pk__in=pks).values_list(
        "pk", "status", "quant_id"
    )}
    pending = [(rows.get(int(ref)) if ref.isdigit() else None, sku) for ref, sku in refs]
    pending = [(row, sku) for row, sku in pending if row is None or row[0] != HoldStatus.FULFILLED]
    lotless = {sku for row, sku in pending if row is not None and row[1] is None}
    return lotless - {sku for row, sku in pending if row is None or row[1] is not None}


def lot_made_since(sku: str, since) -> bool:
    """Um lote do SKU entrou pela Produção depois de ``since`` (``Move`` de produção, para mais)."""
    from shopman.stockman import Move

    return Move.objects.filter(quant__sku=sku, timestamp__gt=since, kind=Move.Kind.MAKE, delta__gt=0).exists()


def counted_since(sku: str, since) -> bool:
    """Alguém contou o SKU depois de ``since``: o ajuste do inventário com quem contou.

    Só a contagem acerta o saldo que ficou ACIMA da prateleira (``stock_fulfill_failed``);
    entrada não acerta, e o ajuste automático (resíduo de fornada) não é contagem.
    """
    from shopman.stockman import Move

    return Move.objects.filter(
        quant__sku=sku, timestamp__gt=since, kind__in=(Move.Kind.ADJUST, Move.Kind.WASTE),
        reason__startswith="Ajuste: ", user__isnull=False,
    ).exists()
