"""Cart mutation facade.

A superfície cuida de HTTP, sessão e apresentação; este módulo cuida das escritas
contra as sessions do Orderman e os holds do Stockman — e, desde a ADR-019, também
das **portas de validação do cupom**, que moravam na superfície da loja e por isso
deixavam o PDV sem cupom.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from shopman.orderman.exceptions import SessionError
from shopman.orderman.models import Session

from shopman.shop.policies.promotion import PromotionContext, Shopper, promotion_matches
from shopman.shop.protocols import ReserveRefusal
from shopman.shop.services import availability, lot_pricing, waitlist
from shopman.shop.services import sessions as session_service
from shopman.shop.services import substitutes as substitute_suggestions
from shopman.shop.services.order_helpers import parse_commitment_date

logger = logging.getLogger(__name__)


class CartUnavailableError(Exception):
    """Raised when a cart mutation cannot reserve the requested stock."""

    def __init__(
        self,
        sku: str,
        requested_qty: int,
        available_qty: int,
        is_paused: bool,
        substitutes: list[dict],
        error_code: str,
        is_planned: bool = False,
        planned_target_date=None,
        line_qty: int | None = None,
        line_id: str | None = None,
        cart_date=None,
        next_date=None,
    ):
        super().__init__(f"unavailable: sku={sku} qty={requested_qty} avail={available_qty}")
        self.sku = sku
        self.requested_qty = requested_qty
        # O TETO da linha: o máximo que ela pode ter (o que ela já segura + o
        # livre). Absoluto, porque a ação de 1 toque da tela é "levar a linha
        # até N". Na linha nova o teto é o livre; no ajuste de uma linha que já
        # tem reserva, mandar só o livre fazia o botão oferecer o que o cliente
        # já tinha (sacola 2, fornada 4, pediu 6: "Levar 2") ou até encolher a
        # linha (linha 4, pediu 5: "Levar 2").
        self.available_qty = available_qty
        self.is_paused = is_paused
        self.substitutes = substitutes
        self.error_code = error_code
        self.is_planned = is_planned
        self.planned_target_date = planned_target_date
        # Quanto a linha tinha antes do pedido recusado (``None`` = linha nova).
        # A tela só oferece o teto quando ele AVANÇA a linha.
        self.line_qty = line_qty
        # A linha que JÁ passou do teto (recusa do envio, ``line_shortage``): o
        # teto encolhe esta linha. ``None`` no 409 da sacola.
        self.line_id = line_id
        # A encomenda que passou do plano da data (``line_shortage``, #3686): a
        # data da sacola e a próxima em que a sacola inteira cabe. ``None`` fora disso.
        self.cart_date = cart_date
        self.next_date = next_date


class CartDateMismatchError(CartUnavailableError):
    """O item cairia em outra data, e na loja online cada pedido tem uma data só.

    Não é falta de estoque: o item existe, só que para outro dia. A sacola
    recusa e a tela diz que ele é de OUTRO pedido.
    """

    error_code_value = "cart_date_mismatch"

    def __init__(self, *, sku: str, requested_qty: int, cart_date, item_date):
        super().__init__(
            sku=sku,
            requested_qty=requested_qty,
            available_qty=0,
            is_paused=False,
            substitutes=[],
            error_code=self.error_code_value,
        )
        self.cart_date = cart_date
        self.item_date = item_date


class CartDateRefused(Exception):
    """O dia escolhido no cardápio não pode ser combinado: passado, além do máximo, fechado.

    ``message`` é a frase da recusa (``preorder_dates.date_refusal``), para a tela.
    """

    error_code = "date_refused"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _apply_chosen_date(session: Session, chosen: date, *, sku: str, qty: int) -> None:
    """O dia do "Para quando?" do cardápio vira o dia da sacola (OC-33 B1).

    É o mesmo ``delivery_date`` que a concierge grava ao combinar o dia, e o que
    ``_cart_date`` já lê: a reserva cai nesse dia. Escrito na sessão travada, antes
    da reserva, pela mutação da sacola que já existe.

    - Hoje (ou antes) é o cardápio de sempre (X13): a sacola fica sem data
      escolhida, e a reserva segue a régua de sempre.
    - Dia que a casa não combina: recusa com a frase (:class:`CartDateRefused`).
    - Sacola que já tem reserva para OUTRO dia: um pedido, uma data (decisão do
      dono, 01/10/2026): o item é de outro pedido (:class:`CartDateMismatchError`),
      sem reservar nada.
    """
    from shopman.shop.services.preorder_dates import date_refusal

    today = timezone.localdate()
    held = availability.session_hold_dates(session.session_key)
    data = dict(session.data or {})
    if chosen <= today:
        promised = min(held) if held else _open_day_of(session)
        if promised is not None and promised > today:
            raise CartDateMismatchError(sku=sku, requested_qty=qty, cart_date=promised, item_date=today)
        if parse_commitment_date(data.get("delivery_date")) is not None:
            data.pop("delivery_date", None)
            session.data = data
            session.save(update_fields=["data"])
        return
    refusal = date_refusal(chosen, today=today)
    if refusal:
        raise CartDateRefused(refusal)
    promised = min(held) if held else _open_day_of(session)
    if promised is not None and promised != chosen:
        raise CartDateMismatchError(sku=sku, requested_qty=qty, cart_date=promised, item_date=chosen)
    if data.get("delivery_date") != chosen.isoformat():
        data["delivery_date"] = chosen.isoformat()
        session.data = data
        session.save(update_fields=["data"])


def _open_day_of(session: Session) -> date | None:
    """O dia que a sacola já promete por uma linha de dia sem plano, que não tem reserva a mostrar."""
    from shopman.shop.services.stock import unplanned_on

    day = parse_commitment_date((session.data or {}).get("delivery_date"))
    if day is None or not unplanned_on([item.get("sku") for item in session.items or []], day):
        return None
    return day


class CartDayChangeRefused(Exception):
    """A troca de dia deixaria item de fora: nada mudou (OC-33 B1, o "Trocar").

    ``items`` são os que não dão no dia novo, ``[{sku, name, requested_qty,
    available_qty}]``; ``title``/``detail`` são a frase da casa
    (``policies.preorder_date.cart_day_change_refusal``).
    """

    error_code = "cart_day_change_refused"

    def __init__(self, *, day: date, day_label: str, items: list[dict], title: str, detail: str):
        super().__init__(detail)
        self.day = day
        self.day_label = day_label
        self.items = items
        self.title = title
        self.detail = detail


def _is_lot_line(item: dict) -> bool:
    """A linha tem PREÇO de lote: o desconto de lote estampado, ou um lote com desconto.

    É a linha que não muda de dia (a sobra de hoje não lastreia outro dia, e o preço
    do lote não viaja). Linha que só guarda o lote de onde a reserva saiu, sem
    desconto nenhum, muda de dia sem ele (:func:`_without_lot`).
    """
    meta = item.get("meta") or {}
    if (meta.get("_disc") or {}).get("type") == "lot_discount":
        return True
    batch_ref = str(meta.get("batch_ref") or "")
    return bool(batch_ref) and lot_pricing.percent_for_lot(batch_ref) > 0


def _without_lot(items: list[dict]) -> list[dict] | None:
    """As linhas sem a marca de lote da reserva antiga; ``None`` quando nenhuma tinha.

    A reserva do dia novo não é a do lote antigo: a linha não leva o ``batch_ref``
    para o outro dia, e o ``LotDiscountModifier`` nunca o lê lá.
    """
    changed = False
    out: list[dict] = []
    for item in items:
        meta = item.get("meta") or {}
        if meta.get("batch_ref"):
            item = {**item, "meta": {k: v for k, v in meta.items() if k != "batch_ref"}}
            changed = True
        out.append(item)
    return out if changed else None


class _DayChangeRollback(Exception):
    """Interno: desfaz a troca inteira (savepoint) e leva a recusa para fora."""

    def __init__(self, refusal: CartDayChangeRefused):
        super().__init__(str(refusal))
        self.refusal = refusal


@transaction.atomic
def change_cart_day(
    *,
    session_key: str,
    channel_ref: str,
    chosen: date,
    without_skus: tuple[str, ...] | list[str] = (),
    settle: bool = True,
) -> Session | None:
    """Passa a sacola INTEIRA para ``chosen``: um comando, efeito único (OC-33 B1, X4).

    O "Trocar" do cardápio e da sacola. Ou a sacola toda muda de dia (todas as
    reservas soltas e refeitas no dia novo, ``delivery_date`` regravada), ou nada
    muda:

    - dia que a casa não combina: :class:`CartDateRefused`, sacola intacta;
    - item que não dá no dia novo: :class:`CartDayChangeRefused` nomeando cada um,
      sacola intacta (a transação desfaz o que foi solto e refeito);
    - ``without_skus``: "seguir sem esse item". Cada referência é o ``ref`` que a
      recusa devolveu (o SKU, ou a ``line_id`` da linha de lote); esses itens saem
      da sacola na mesma escrita, e o resto vai para o dia novo;
    - linha com preço de lote nunca vai para outro dia (a sobra de hoje não
      lastreia outro dia): ela volta nomeada na recusa, como item que não dá. A
      que só guarda o lote da reserva antiga vai, sem ele.

    Hoje é a régua de sempre para dizer "dá?" (o pronto e a fornada de hoje), e a
    escolha de dia sai da sessão. O horário que o dia novo não tem sai do rascunho
    (:func:`_settled`; ``settle=False``: quem chama assenta no fim). ``None`` = não há sacola aberta.
    """
    from shopman.shop.policies.preorder_date import cart_day_change_refusal, cart_day_refusal
    from shopman.shop.projections.ready_promise import day_label_for

    today = timezone.localdate()
    refusal = cart_day_refusal(chosen, today=today)
    if refusal:
        raise CartDateRefused(refusal)
    session = Session.objects.select_for_update().filter(
        session_key=session_key, channel_ref=channel_ref, state="open",
    ).first()
    if session is None:
        return None

    dropped = {str(ref) for ref in without_skus if ref}
    lines = [
        item for item in (session.items or [])
        if item.get("sku") and item.get("sku") != "__DELIVERY_FEE__"
        and (item.get("meta") or {}).get("type") != "delivery_fee"
    ]

    def leaves(item) -> bool:
        return str(item["sku"]) in dropped or str(item.get("line_id") or "") in dropped

    wanted: dict[str, Decimal] = {}
    names: dict[str, str] = {}
    # A linha de LOTE (o "Ontem" de balcão, ou qualquer preço ou desconto atrelado a
    # lote) nunca vai para outro dia: a sobra de hoje não lastreia outro dia (dono,
    # 18/11/2026), e o preço do lote não viaja. Ela é "não dá nesse dia", nomeada
    # pela linha, e sai em "Seguir sem esse item".
    lot_lines: list[dict] = []
    for item in lines:
        sku = str(item["sku"])
        if leaves(item):
            continue
        if _is_lot_line(item):
            lot_lines.append(item)
            continue
        wanted[sku] = wanted.get(sku, Decimal("0")) + Decimal(str(item.get("qty") or 0))
        names.setdefault(sku, str(item.get("name") or sku))

    try:
        with transaction.atomic():
            availability.release_session_holds(session_key)
            missing: list[dict] = [
                {
                    "ref": str(item.get("line_id") or item["sku"]),
                    "sku": str(item["sku"]),
                    "name": str(item.get("name") or item["sku"]),
                    "requested_qty": _whole(Decimal(str(item.get("qty") or 0))),
                    "available_qty": 0,
                }
                for item in lot_lines
            ]
            for sku, qty in wanted.items():
                if qty <= 0:
                    continue
                result = availability.reserve(
                    sku, qty, session_key=session_key, channel_ref=channel_ref, target_date=chosen,
                )
                if not result["ok"]:
                    missing.append({
                        "ref": sku,
                        "sku": sku,
                        "name": names[sku],
                        "requested_qty": _whole(qty),
                        "available_qty": _whole(Decimal(str(result.get("available_qty") or 0))),
                    })
            if missing:
                label = day_label_for(chosen, today=today)
                copy = cart_day_change_refusal(day_label=label, names=[m["name"] for m in missing])
                raise _DayChangeRollback(CartDayChangeRefused(
                    day=chosen, day_label=label, items=missing, title=copy["title"], detail=copy["detail"],
                ))
            data = dict(session.data or {})
            if chosen > today:
                data["delivery_date"] = chosen.isoformat()
            else:
                data.pop("delivery_date", None)
            session.data = data
            session.save(update_fields=["data"])
            stripped = _without_lot(list(session.items or []))
            if stripped is not None:
                session.update_items(stripped)
    except _DayChangeRollback as rollback:
        raise rollback.refusal from None

    availability.bump_session_hold_expiry(session_key, channel_ref=channel_ref)
    ops = [{"op": "remove_line", "line_id": item["line_id"]} for item in lines if leaves(item)]
    session = session_service.modify_session(session_key=session_key, channel_ref=channel_ref, ops=ops)
    return _settled(session) if settle else session


def _settled(session: Session) -> Session:
    """Limpa do rascunho a escolha que a mudança deixou sem valer (o horário que o dia ou a retirada não tem).

    A régua é a do envio (``checkout_requirements.settle``). Rascunho sem dia é o de hoje.
    """
    from shopman.shop.config import ChannelConfig
    from shopman.shop.policies import checkout_requirements
    from shopman.shop.services import business_calendar

    data = session.data or {}
    if not (data.get("delivery_date") or data.get("delivery_time_slot") or data.get("payment")):
        return session
    _refusal, drops, _told = checkout_requirements.settle(
        {**data, "delivery_date": data.get("delivery_date") or business_calendar.today().isoformat()}, session.items,
        channel_ref=session.channel_ref, session_key=session.session_key,
        payment_methods=ChannelConfig.for_channel(session.channel_ref).payment.available_methods,
    )
    ops = [{"op": "set_data", "path": key, "value": value} for key, value in drops.items() if data.get(key)]
    if not ops:
        return session
    return session_service.modify_session(session_key=session.session_key, channel_ref=session.channel_ref, ops=ops)


def _refuse_a_second_date(*, session_key: str, sku: str, requested_qty: int, new_hold_id: str | None) -> None:
    """Loja online: um pedido, uma data (decisão do dono, 01/10/2026).

    A reserva da fila ancora na data da FORNADA e a de pronta-entrega em HOJE;
    sem esta régua a sacola juntava as duas e o pedido nascia com duas
    promessas. A data da sacola é a das reservas que ela já tinha; a mutação
    que acabou de reservar para OUTRA data levanta, e o ``transaction.atomic``
    de quem chamou desfaz a reserva recém-criada. Sacola sem reserva datada
    (vazia, só café sob demanda, só SKU não rastreado) aceita qualquer data.

    Este módulo é a sacola dos canais REMOTOS (loja, concierge, recompra,
    oferta). O balcão não passa por aqui.
    """
    before, new = availability.session_hold_dates_around(session_key, new_hold_id)
    if before and new - before:
        raise CartDateMismatchError(
            sku=sku,
            requested_qty=requested_qty,
            cart_date=min(before),
            item_date=min(new - before),
        )


def lock_cart_session(*, session_key: str, channel_ref: str):
    return Session.objects.select_for_update().filter(session_key=session_key, channel_ref=channel_ref).first()


def get_open_session(*, session_key: str, channel_ref: str) -> Session | None:
    """Return an open cart session, if it still exists."""
    return Session.objects.filter(
        session_key=session_key,
        channel_ref=channel_ref,
        state="open",
    ).first()


def reprice(*, session_key: str, channel_ref: str) -> Session | None:
    """Re-run session modifiers without mutating lines.

    Used after a non-line change to ``session.data`` (e.g. linking the customer)
    so the pricing reflects it — the discount modifier reads customer tier/segment
    from the session. Returns ``None`` if the session is gone.
    """
    session = get_open_session(session_key=session_key, channel_ref=channel_ref)
    if session is None:
        return None
    return session_service.modify_session(
        session_key=session_key,
        channel_ref=channel_ref,
        ops=[],
    )


def get_or_create_session(
    *,
    session_key: str | None,
    channel_ref: str,
    origin_channel: str,
) -> tuple[Session, str]:
    """Return an open session key for cart mutations."""
    if session_key:
        session = get_open_session(session_key=session_key, channel_ref=channel_ref)
        if session is not None:
            return session, session.session_key

    session = session_service.create_session(
        channel_ref,
        data={"origin_channel": origin_channel},
    )
    return session, session.session_key


def _lock_cart_session(*, session_key: str, channel_ref: str) -> Session:
    """O lock da Session precede reserva e escrita; a sessão selada não ganha holds."""
    try:
        session = Session.objects.select_for_update().get(session_key=session_key, channel_ref=channel_ref)
    except Session.DoesNotExist as exc:
        raise SessionError(code="not_found", message="Sacola não encontrada.") from exc
    if session.state != "open":
        raise SessionError(code=f"already_{session.state}", message="Esta sacola foi encerrada; consulte o resultado antes de continuar.")
    return session


@transaction.atomic
def add_item(
    *,
    session_key: str | None,
    channel_ref: str,
    origin_channel: str,
    sku: str,
    qty: int,
    unit_price_q: int,
    name: str = "",
    options: list[dict] | None = None,
    product=None,
    chosen_date: date | None = None,
) -> tuple[Session, str]:
    """Reserve stock and add or merge a cart line.

    ``chosen_date`` é o dia que a cliente escolheu no "Para quando?" do cardápio
    (OC-33 B1): vira o dia da sacola antes da reserva (:func:`_apply_chosen_date`).
    ``None`` = a superfície não escolheu dia, e nada muda.

    ``options`` é a escolha do cliente no produto, ``[{group, ref}]`` e nada
    mais (``shopman.shop.product_options``). Ela é conferida contra o cadastro
    ANTES de reservar: produto com grupo obrigatório recusa sem escolha
    (``OptionSelectionError``). Linha igual = mesmo SKU + mesma escolha; o Croque
    com ovo e o Croque sem ovo são duas linhas. A linha guarda o que foi
    escolhido em ``meta["options"]`` e o nome com o resumo; o preço das opções
    entra pelo modifier de preço (relido do catálogo).
    """
    from shopman.shop import product_options

    # ``product`` é o ``Product`` que o chamador já leu (a loja lê para achar o
    # preço); sem ele, uma consulta.
    if product is None or getattr(product, "sku", None) != sku:
        product = _catalog_product(sku)
    resolved = product_options.resolve_selection(product, options) if product is not None else []
    if product is None and options:
        raise product_options.OptionSelectionError(
            "option_unknown", "Este item não tem escolhas para fazer.",
        )
    wanted = product_options.signature(resolved)

    session, resolved_key = get_or_create_session(
        session_key=session_key,
        channel_ref=channel_ref,
        origin_channel=origin_channel,
    )

    session = _lock_cart_session(session_key=resolved_key, channel_ref=channel_ref)
    if chosen_date is not None:
        _apply_chosen_date(session, chosen_date, sku=sku, qty=qty)
    existing = _line_of(session, sku, wanted)
    hold_ids, lot_hold_id = _reserve_or_raise(
        sku=sku,
        qty=qty,
        session_key=resolved_key,
        channel_ref=channel_ref,
        cart_date=_cart_date(session),
        in_cart=sum((Decimal(str(item.get("qty") or 0)) for item in session.items if item.get("sku") == sku), Decimal("0")),
    )
    _refuse_a_second_date(
        session_key=resolved_key, sku=sku, requested_qty=qty, new_hold_id=hold_ids[0] if hold_ids else None,
    )
    availability.bump_session_hold_expiry(resolved_key, channel_ref=channel_ref)

    if existing:
        new_qty = Decimal(str(existing["qty"])) + Decimal(str(qty))
        return (
            session_service.modify_session(
                session_key=resolved_key,
                channel_ref=channel_ref,
                ops=[{"op": "set_qty", "line_id": existing["line_id"], "qty": new_qty}],
            ),
            resolved_key,
        )

    op: dict = {"op": "add_line", "sku": sku, "qty": qty, "unit_price_q": unit_price_q}
    if resolved:
        # O nome que chega pode já trazer o resumo (a sacola transferida, a
        # recompra): tira antes de pôr, para não sair "Croque (+ Ovo) (+ Ovo)".
        product_name = product_options.base_name(name, resolved) if name else str(getattr(product, "name", "") or sku)
        op["name"] = product_options.line_name(product_name, resolved)
    elif name:
        op["name"] = name
    meta: dict = {}
    if resolved:
        meta[product_options.LINE_OPTIONS_KEY] = resolved
    # O lote que a reserva ancorou vira flag durável de linha (``meta``, único
    # lugar que sobrevive ao ``_normalize_items``). É daqui que o
    # LotDiscountModifier lê o desconto congelado no lote — ADR-017 §7.
    batch_ref = lot_pricing.batch_ref_for_hold(lot_hold_id)
    if batch_ref:
        meta["batch_ref"] = batch_ref
    if meta:
        op["meta"] = meta
    return (
        session_service.modify_session(
            session_key=resolved_key,
            channel_ref=channel_ref,
            ops=[op],
        ),
        resolved_key,
    )


@transaction.atomic
def set_item_qty(
    *,
    session_key: str | None,
    channel_ref: str,
    origin_channel: str,
    sku: str,
    qty: int,
    options: list[dict] | None = None,
    chosen_date: date | None = None,
) -> tuple[Session | None, str | None]:
    """Ficam ``qty`` deste item na sacola, com estas escolhas: põe, muda ou tira (0).

    ``qty`` é o resultado, nunca o acréscimo: pedido outra vez, dá no mesmo. A linha é a do SKU com a mesma escolha,
    contando a parte que o rateio do desconto partiu dela (#3240). ``chosen_date`` (OC-33 B1) só vale para o que
    aumenta: tirar da sacola nunca depende do dia. Tirar o que não está nela não muda nada.
    """
    from shopman.shop import product_options
    from shopman.shop.projections import cart_context

    session = _lock_cart_session(session_key=session_key, channel_ref=channel_ref) if session_key else None
    line = _line_of(session, sku, product_options.signature(options)) if session else None
    if line is None:
        found = cart_context.product_context(sku, channel_ref=channel_ref, qty=qty) if qty else None
        if qty and found is None:
            raise CartUnavailableError(
                sku=sku, requested_qty=qty, available_qty=0, is_paused=False, substitutes=[],
                error_code=ReserveRefusal.PRODUCT_NOT_FOUND,
            )
        return (session, session_key) if found is None else add_item(
            session_key=session_key, channel_ref=channel_ref, origin_channel=origin_channel, sku=sku, qty=qty,
            unit_price_q=found.unit_price_q, name=found.product.name, options=options, product=found.product,
            chosen_date=chosen_date,
        )
    line_id = line["line_id"]
    door = {"session_key": session_key, "channel_ref": channel_ref, "line_id": line_id, "sku": sku, "whole_product": True}
    if not qty:
        return remove_item(**door), session_key
    parts = {line_id, *_split_parts(session, line_id)}
    held = sum(Decimal(str(item.get("qty") or 0)) for item in session.items if item.get("line_id") in parts)
    return update_qty(**door, qty=qty, chosen_date=chosen_date if qty > held else None), session_key


def _line_of(session: Session, sku: str, signature: str) -> dict | None:
    """A linha do SKU com esta escolha (``product_options.signature``); Croque com ovo e sem ovo são duas."""
    from shopman.shop import product_options

    return next((
        item for item in session.items
        if item.get("sku") == sku and product_options.signature(product_options.line_options(item)) == signature
    ), None)


def _catalog_product(sku: str):
    from shopman.offerman.models import Product

    return Product.objects.filter(sku=sku).first()


def _split_parts(session: Session, line_id: str) -> list[str]:
    """As ``line_id`` das partes em que o rateio partiu ``line_id`` (#3240)."""
    from shopman.shop.discount_spread import split_siblings

    return [str(i.get("line_id")) for i in split_siblings(list(session.items or []), line_id)]


def _other_lines_qty(session: Session, *, sku: str, line_id: str, exclude: tuple[str, ...] = ()) -> Decimal:
    """Quanto as OUTRAS linhas do mesmo SKU seguram na sacola.

    A reserva é por (sacola, SKU), não por linha: com escolhas no produto o
    mesmo SKU pode ter duas linhas (Croque com ovo e sem ovo), e mudar uma não
    pode soltar a reserva da outra.
    """
    return sum(
        (
            Decimal(str(item.get("qty") or 0))
            for item in session.items
            if item.get("sku") == sku and item.get("line_id") != line_id and item.get("line_id") not in exclude
        ),
        Decimal("0"),
    )


@transaction.atomic
def update_qty(
    *,
    session_key: str,
    channel_ref: str,
    line_id: str,
    qty: int,
    sku: str | None = None,
    whole_product: bool = False,
    chosen_date: date | None = None,
) -> Session:
    """Reconcile holds and update a cart line quantity in one local commit.

    ``whole_product``: ``qty`` é o total da linha do produto, contando a parte que
    o rateio do desconto partiu dela (#3240); a parte sai na mesma escrita e o
    preço a refaz se ainda couber. É a conta do stepper por SKU, que mostra a soma.

    ``chosen_date``: o dia do "Para quando?" (OC-33 B1), como em :func:`add_item`.
    Quem chama só o passa no acréscimo: tirar da sacola nunca depende do dia.
    """
    session = _lock_cart_session(session_key=session_key, channel_ref=channel_ref)
    if chosen_date is not None:
        _apply_chosen_date(session, chosen_date, sku=str(sku or ""), qty=qty)
    parts = tuple(_split_parts(session, line_id)) if whole_product else ()
    line_sku = sku
    if line_sku is None:
        line = get_line(session_key=session_key, channel_ref=channel_ref, line_id=line_id)
        line_sku = line["sku"] if line is not None else None
    if line_sku is not None:
        others = _other_lines_qty(session, sku=line_sku, line_id=line_id, exclude=parts)
        result = availability.reconcile(
            sku=line_sku,
            new_qty=Decimal(str(qty)) + others,
            session_key=session_key,
            channel_ref=channel_ref,
            target_date=_cart_date(session),
        )
        if not result["ok"]:
            # A recusa não toca na reserva que existia: o teto da linha é o que
            # a sacola segura do SKU mais o livre que o ``check`` do acréscimo
            # leu, menos o que as outras linhas do mesmo SKU já usam.
            free = Decimal(str(result["available_qty"]))
            ceiling = availability.session_line_held_qty(session_key, line_sku) + free - others
            line = get_line(session_key=session_key, channel_ref=channel_ref, line_id=line_id)
            line_qty = Decimal(str(line["qty"])) if line is not None else None
            raise CartUnavailableError(
                sku=line_sku,
                requested_qty=qty,
                available_qty=_whole(ceiling),
                is_paused=result["is_paused"],
                substitutes=result["substitutes"],
                error_code=result["error_code"],
                is_planned=result.get("is_planned", False),
                line_qty=_whole(line_qty) if line_qty is not None else None,
            )
        if result["hold_ids"] and not result["released_ids"]:
            # Só o acréscimo pode trazer data nova; reduzir (que solta antes de
            # devolver a sobra) nunca falha.
            _refuse_a_second_date(
                session_key=session_key, sku=line_sku, requested_qty=qty, new_hold_id=result["hold_ids"][0],
            )

    availability.bump_session_hold_expiry(session_key, channel_ref=channel_ref)
    return session_service.modify_session(
        session_key=session_key,
        channel_ref=channel_ref,
        ops=[
            {"op": "set_qty", "line_id": line_id, "qty": qty},
            *({"op": "remove_line", "line_id": part} for part in parts),
        ],
    )


@transaction.atomic
def remove_item(
    *,
    session_key: str,
    channel_ref: str,
    line_id: str,
    sku: str | None = None,
    whole_product: bool = False,
) -> Session:
    """Reconcile holds and remove a cart line in one local commit.

    ``whole_product``: a parte que o rateio partiu da linha sai junto (#3240).
    """
    session = _lock_cart_session(session_key=session_key, channel_ref=channel_ref)
    parts = tuple(_split_parts(session, line_id)) if whole_product else ()
    line_sku = sku
    if line_sku is None:
        line = get_line(session_key=session_key, channel_ref=channel_ref, line_id=line_id)
        line_sku = line["sku"] if line is not None else None
    if line_sku is not None:
        availability.reconcile(
            sku=line_sku,
            new_qty=_other_lines_qty(session, sku=line_sku, line_id=line_id, exclude=parts),
            session_key=session_key,
            channel_ref=channel_ref,
        )

    availability.bump_session_hold_expiry(session_key, channel_ref=channel_ref)
    return session_service.modify_session(
        session_key=session_key,
        channel_ref=channel_ref,
        ops=[{"op": "remove_line", "line_id": part} for part in (line_id, *parts)],
    )


#: Teto da observação de um item. É o mesmo do PDV (``pos_intent``, 280): as
#: duas portas escrevem o mesmo ``meta["notes"]`` que o card do KDS mostra
#: inteiro, com quebra de linha e sem corte.
LINE_NOTES_MAX_LENGTH = 280


@transaction.atomic
def set_line_notes(*, session_key: str, channel_ref: str, line_id: str, notes: str) -> Session | None:
    """Grava (ou apaga, com texto vazio) a observação de UMA linha da sacola.

    Pela ``line_id``, não pelo SKU: com escolhas no produto o mesmo SKU pode ter
    duas linhas (Croque com ovo e sem ovo), e a nota de uma não vaza para a
    outra. A chave é ``meta["notes"]``, a mesma que o PDV escreve e que o ticket
    da cozinha lê (``kds._order_to_lines``); ``meta`` é o único lugar da linha
    que sobrevive ao ``Session._normalize_items``. A linha é reescrita pelo op
    ``replace_sku`` do Core com o MESMO SKU: é o op que troca o ``meta`` de uma
    linha mantendo ``line_id`` e quantidade, e passa pela mesma cerca de sessão
    anonimizada que o ``add_line`` (observação é texto pessoal).

    Devolve ``None`` quando a sacola não tem essa linha.
    """
    session = _lock_cart_session(session_key=session_key, channel_ref=channel_ref)
    line = next((item for item in session.items if item.get("line_id") == line_id), None)
    if line is None:
        return None
    clean = " ".join(str(notes or "").split())[:LINE_NOTES_MAX_LENGTH]
    meta = dict(line.get("meta") or {})
    if clean:
        meta["notes"] = clean
    else:
        meta.pop("notes", None)
    if meta == (line.get("meta") or {}):
        return session
    op: dict = {"op": "replace_sku", "line_id": line["line_id"], "sku": line["sku"], "meta": meta}
    if session.pricing_policy == "external":
        op["unit_price_q"] = int(line.get("unit_price_q", 0) or 0)
    return session_service.modify_session(
        session_key=session_key,
        channel_ref=channel_ref,
        ops=[op],
    )


def _whole(value: Decimal):
    """Quantidade de sacola como a tela a lê: inteiro quando é inteiro."""
    value = Decimal(str(value))
    return int(value) if value == value.to_integral_value() else value


def line_shortage(*, session_key: str, channel_ref: str, sku: str) -> CartUnavailableError | None:
    """O que dá para fazer com a linha que o ENVIO do pedido recusou por estoque.

    A recusa do commit (``stock._insufficient_supply_error``) sabe só o SKU e a
    quantidade; a folha de alternativas da loja precisa do mesmo que a sacola
    entrega no 409: o teto da linha, os substitutos e se dá para pedir o aviso
    de volta. Aqui só se LÊ: nada é reservado nem solto, e a sacola fica como a
    cliente deixou até ela escolher.

    Diferente do 409 da sacola, a linha já existe e passou do teto: o teto aqui
    ENCOLHE a linha (``line_qty`` sai ``None`` e ``line_id`` diz qual linha
    muda). Com o SKU em duas linhas (escolhas diferentes), quem muda é a
    última, e as outras continuam com o que têm. ``None`` quando a sacola ou a
    linha não existe mais.
    """
    session = get_open_session(session_key=session_key, channel_ref=channel_ref)
    if session is None or not sku:
        return None
    lines = [item for item in session.items if item.get("sku") == sku]
    if not lines:
        return None
    line = lines[-1]
    line_qty = Decimal(str(line.get("qty") or 0))
    others = sum((Decimal(str(item.get("qty") or 0)) for item in lines[:-1]), Decimal("0"))
    held = availability.session_line_held_qty(session_key, sku)
    missing = max(line_qty + others - held, Decimal("1"))
    cart_date = _cart_date(session)
    status = availability.check(sku, missing, channel_ref=channel_ref, target_date=cart_date)
    free = Decimal(str(status.get("available_qty") or 0))
    ceiling = Decimal("0") if status.get("is_paused") else max(held + free - others, Decimal("0"))
    error_code = status.get("error_code") or ReserveRefusal.INSUFFICIENT_SUPPLY
    # Encomenda acima do plano da data (#3686): a folha diz a data e oferece a
    # próxima em que a sacola inteira cabe, para o "Trocar" que já existe.
    over_plan = (
        cart_date is not None
        and not status.get("is_paused")
        and error_code == ReserveRefusal.INSUFFICIENT_SUPPLY
    )
    return CartUnavailableError(
        sku=sku,
        requested_qty=_whole(line_qty),
        available_qty=_whole(min(ceiling, line_qty)),
        is_paused=bool(status.get("is_paused")),
        # Na encomenda, a alternativa é a que serve a DATA dela, não o pronto de hoje.
        substitutes=substitute_suggestions.find(sku, qty=missing, channel=channel_ref, target_date=cart_date),
        error_code=ReserveRefusal(error_code),
        is_planned=bool(status.get("is_planned")),
        line_id=str(line.get("line_id") or "") or None,
        cart_date=cart_date if over_plan else None,
        next_date=_next_day_that_serves(session, channel_ref=channel_ref, after=cart_date) if over_plan else None,
    )


def _next_day_that_serves(session: Session, *, channel_ref: str, after: date) -> date | None:
    """O primeiro dia depois de ``after`` em que a sacola INTEIRA cabe (só leitura).

    É o dia que o "Trocar" (:func:`change_cart_day`) aceitaria: a casa combina o
    dia (``cart_day_refusal``) e cada SKU cabe nele pela mesma régua que recusou
    (``availability.check``), com o que a sacola já reservou de volta. Linha de lote não muda de dia, então sacola com
    ela não tem outro dia. ``None`` = nenhum dia até o máximo da casa.
    """
    from types import SimpleNamespace

    from shopman.shop.policies.preorder_date import cart_day_refusal, preorder_date_errors
    from shopman.shop.services.preorder_dates import max_preorder_days

    wanted: dict[str, Decimal] = {}
    for item in session.items or []:
        if not item.get("sku") or item.get("sku") == "__DELIVERY_FEE__":
            continue
        if (item.get("meta") or {}).get("type") == "delivery_fee":
            continue
        if _is_lot_line(item):
            return None
        sku = str(item["sku"])
        wanted[sku] = wanted.get(sku, Decimal("0")) + Decimal(str(item.get("qty") or 0))
    today = timezone.localdate()
    last = today + timedelta(days=max_preorder_days())
    day = after + timedelta(days=1)
    # A antecedência de cada item (``preorder_date_errors``) é a mesma régua que o
    # checkout aplica à data: um dia que ela recusa não é saída.
    lines = [SimpleNamespace(sku=sku, qty=qty, name=sku) for sku, qty in wanted.items()]
    while day <= last:
        if cart_day_refusal(day, today=today) is None and not preorder_date_errors(
            day.isoformat(), cart_lines=lines, channel_ref=channel_ref, session_key=session.session_key,
        ):
            readings = [
                availability.check(
                    sku, qty, channel_ref=channel_ref, target_date=day, session_key=session.session_key,
                )
                for sku, qty in wanted.items()
            ]
            # Combo divide componente com as outras linhas, e a leitura por SKU
            # não soma isso: a casa não promete um dia que não conferiu.
            if any(reading.get("is_bundle") for reading in readings):
                return None
            if all(reading["ok"] for reading in readings):
                return day
        day += timedelta(days=1)
    return None


def get_line(*, session_key: str, channel_ref: str, line_id: str) -> dict | None:
    """Return the session line dict matching ``line_id``."""
    session = get_open_session(session_key=session_key, channel_ref=channel_ref)
    if session is None:
        return None
    for item in session.items:
        if item.get("line_id") == line_id:
            return item
    return None


class CouponRejected(Exception):
    """Cupom recusado numa das portas. ``code`` é a razão, em vocabulário estável.

    A superfície traduz ``code`` para mensagem no idioma do público e devolve no
    dialeto ``{detail, field, errors}``. O motivo vem daqui porque quem decide é o
    orquestrador; a superfície só interpreta request e formata resposta.
    """

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class CouponNotBetter(CouponRejected):
    """O cupom é válido, mas não vence o desconto que os itens dele já têm.

    Os descontos não se somam e o maior ganha; no empate, fica o que já valia. O
    cupom sai da sacola sem ser gasto, e a superfície diz por quê, com o desconto
    que segue valendo (``standing_label``, ``standing_q``).
    """

    def __init__(self, *, coupon_code: str, standing_label: str, standing_q: int):
        super().__init__("coupon_not_better")
        self.coupon_code = coupon_code
        self.standing_label = standing_label
        self.standing_q = standing_q


def _line_discounts(session) -> dict[str, dict]:
    """O desconto vencedor de cada linha (``meta._disc``), por linha.

    ``{chave da linha: {"type", "label", "total_q"}}``. ``amount_q`` é por unidade;
    a fatia de um desconto de pedido rateado vem em ``line_amount_q``.
    """
    from shopman.utils.monetary import monetary_mult

    out: dict[str, dict] = {}
    for index, item in enumerate(session.items or []):
        disc = (item.get("meta") or {}).get("_disc") or {}
        if not disc:
            continue
        if disc.get("scope") == "order":
            total_q = int(disc.get("line_amount_q") or 0)
        else:
            total_q = monetary_mult(Decimal(str(item.get("qty") or 0)), int(disc.get("amount_q") or 0))
        key = str(item.get("line_id") or f"{item.get('sku', '')}:{index}")
        out[key] = {"type": disc.get("type") or "", "label": str(disc.get("label") or ""), "total_q": int(total_q)}
    return out


def _summarize(discounts: list[dict]) -> tuple[str, int]:
    """Um rótulo e a soma: o rótulo do maior, que é o que a cliente reconhece."""
    if not discounts:
        return "", 0
    biggest = max(discounts, key=lambda d: d["total_q"])
    return biggest["label"], sum(d["total_q"] for d in discounts)


def promotion_shopper(customer) -> Shopper:
    """Os eixos de ``customer`` que uma promoção pode exigir: grupo, RFM e aniversário.

    O aniversário é o de HOJE no fuso da loja. Sem insight calculado (OneToOne
    ausente) o cliente só casa por grupo; o segmento RFM fica vazio.
    """
    from django.core.exceptions import ObjectDoesNotExist
    from django.utils import timezone as tz

    from shopman.shop.services.promotions import birthday_benefit_available

    try:
        rfm_segment = customer.insight.rfm_segment or ""
    except ObjectDoesNotExist:  # silêncio-deliberado: cliente novo ainda sem Insight (RFM roda em lote); casa pelo grupo
        logger.debug("coupon_eligibility_insight_missing")
        rfm_segment = ""
    return Shopper(
        segment=rfm_segment,
        tier_refs=frozenset(tier.ref for tier in customer.price_tiers.all()),
        # Uma vez por ano: o cupom de aniversário segue a mesma régua do desconto.
        is_birthday=birthday_benefit_available(customer, tz.localdate()),
    )


def customer_eligible_for_promotion(customer, promotion) -> bool:
    """``customer`` satisfaz o alvo POR CLIENTE da promoção?

    Só pergunta o que depende de QUEM é o cliente (grupo/RFM e aniversário), porque
    se não bate o desconto seria sempre 0. Restrição por item ou contexto (``skus``,
    ``collections``, ``fulfillment_types``) fica fora da pergunta: ela decide QUAIS
    itens recebem desconto, não se o cliente pode usar o cupom. Quem decide é
    ``promotion_matches``, a mesma regra do carrinho, do PDV e da vitrine.

    ``customer`` é o cliente já resolvido (ou ``None`` para visitante anônimo). O
    banco só é lido quando a promoção tem alvo por cliente.
    """
    if promotion_matches(promotion, PromotionContext()):
        return True  # cupom aberto a todos
    if customer is None:
        return False  # alvo exige identidade; visitante anônimo não qualifica
    return promotion_matches(promotion, PromotionContext(shopper=promotion_shopper(customer)))


def check_coupon(*, code: str, channel_ref: str, customer=None):
    """As cinco portas do cupom, sem aplicar nada. Devolve a promoção dele.

    Uma pergunta só para a loja (``validate_and_apply_coupon``) e o balcão
    (``pos``): duas implementações da mesma régua divergem por construção.
    Levanta ``CouponRejected`` com o código da porta que recusou (os códigos estão
    em ``validate_and_apply_coupon``).
    """
    from django.utils import timezone as tz

    from shopman.shop.models import Coupon

    try:
        coupon = (
            Coupon.objects.select_related("promotion")
            .prefetch_related("promotion__channels")
            .get(code=(code or "").strip().upper(), is_active=True)
        )
    except Coupon.DoesNotExist:
        raise CouponRejected("invalid_coupon") from None

    if not coupon.is_available:
        raise CouponRejected("coupon_exhausted")

    promotion = coupon.promotion
    now = tz.now()
    if not promotion.is_active or now < promotion.valid_from or now > promotion.valid_until:
        raise CouponRejected("coupon_expired")

    if not promotion.applies_to_channel(channel_ref):
        raise CouponRejected("coupon_wrong_channel")

    if not customer_eligible_for_promotion(customer, promotion):
        raise CouponRejected("coupon_not_eligible")
    return promotion


def validate_and_apply_coupon(
    *,
    session_key: str,
    channel_ref: str,
    code: str,
    customer=None,
) -> tuple[Session, str]:
    """As portas do cupom + a aplicação. Devolve ``(session, nome da promoção)``.

    Estas validações moravam em ``storefront/cart.py``, e por isso **o PDV não tinha
    cupom**: para ganhá-lo teria de reimplementar as mesmas cinco portas, e duas
    implementações da mesma pergunta divergem por construção. Agora a superfície só
    interpreta request e formata erro; quem decide é o orquestrador (ADR-019).

    Levanta ``CouponRejected`` com um destes códigos:

    · ``invalid_coupon`` — não existe, ou está inativo
    · ``coupon_exhausted`` — passou de ``max_uses``
    · ``coupon_expired`` — promoção inativa ou fora da janela
    · ``coupon_wrong_channel`` — a promoção não vale neste canal (ADR-019 §4).
      Porta nova: antes ``Promotion.channels`` não existia, então um cupom da web
      era aceito no balcão e descontava mesmo assim.
    · ``coupon_not_eligible`` — o alvo por cliente não bate. Recusar aqui em vez de
      gravar um cupom MUDO (desconto 0) sem avisar — ex.: FUNCIONARIO
      (``customer_segments=["staff"]``) na mão de quem não é staff.
    """
    code = (code or "").strip().upper()
    promotion = check_coupon(code=code, channel_ref=channel_ref, customer=customer)

    # A identidade (ref + grupo) vai para a sessão junto do cupom: um cupom segmentado
    # só desconta se o modifier souber grupo/segmento, e ele resolve isso da sessão a
    # cada reprice. Sem isto o cupom é aceito e desconta zero.
    payload = None
    if customer is not None:
        payload = {
            "ref": getattr(customer, "ref", "") or "",
            "price_tier": customer.primary_price_tier.ref if customer.primary_price_tier_id else "",
            "price_tiers": [tier.ref for tier in customer.price_tiers.all()],
        }

    before = Session.objects.filter(session_key=session_key, channel_ref=channel_ref, state="open").first()
    discounts_before = _line_discounts(before) if before is not None else {}
    session = apply_coupon_code(
        session_key=session_key, channel_ref=channel_ref, code=code, customer=payload
    )
    if session is None:
        raise CouponRejected("no_cart")

    # O maior desconto ganha, e os descontos não se somam. O cupom que não vence o
    # que os itens dele já têm sai da sacola sem ser gasto, e a cliente sabe por quê;
    # o que vence entra no lugar, e a cliente sabe de quê.
    coupon_pricing = (session.pricing or {}).get("coupon") or {}
    discounts_after = _line_discounts(session)
    if int(coupon_pricing.get("discount_q") or 0) <= 0 and coupon_pricing.get("reason") == "already_discounted":
        standing = [d for d in discounts_after.values() if d["type"] != "coupon" and d["total_q"] > 0]
        label, standing_q = _summarize(standing)
        remove_coupon_code(session_key=session_key, channel_ref=channel_ref)
        raise CouponNotBetter(coupon_code=code, standing_label=label, standing_q=standing_q)
    replaced = [
        discounts_before[key]
        for key, disc in discounts_after.items()
        if disc["type"] == "coupon"
        and key in discounts_before
        and discounts_before[key]["type"] not in ("", "coupon")
        and discounts_before[key]["total_q"] > 0
    ]
    if replaced:
        label, replaced_q = _summarize(replaced)
        # Transitório, para a superfície avisar; não vai para o banco.
        session.coupon_replaced = {"label": label, "total_q": replaced_q}
    return session, promotion.name


@transaction.atomic
def apply_coupon_code(
    *,
    session_key: str,
    channel_ref: str,
    code: str,
    customer: dict | None = None,
) -> Session | None:
    """Attach a validated coupon code and re-run session modifiers.

    When ``customer`` (``{"ref", "price_tier"}``) is given, its identity is merged into
    ``session.data["customer"]`` so a coupon gated by customer tier/segment
    computes its discount — the discount modifier resolves the customer's tier
    and RFM segment from the session, and does so on every later reprice too.
    Open (non-segmented) coupons pass ``None``.
    """
    if customer and customer.get("ref"):
        from shopman.shop.services import account as account_service

        try:
            locked_customer = account_service.lock_active_customer(
                customer_ref=str(customer["ref"])
            )
        except account_service.AccountUnavailable as exc:
            raise SessionError(
                code="customer_inactive",
                message="O titular deste cupom não está mais ativo.",
            ) from exc
        # The payload was built before a possible wait on Customer.  Derive the
        # pricing identity again from the locked, active owner.
        customer = {
            "ref": locked_customer.ref,
            "price_tier": (
                locked_customer.primary_price_tier.ref if locked_customer.primary_price_tier_id else ""
            ),
            "price_tiers": [tier.ref for tier in locked_customer.price_tiers.all()],
        }

    session = Session.objects.select_for_update().filter(session_key=session_key, channel_ref=channel_ref, state="open").first()
    if session is None:
        return None
    if customer:
        session.assert_accepts_personal_data("customer")

    data = session.data or {}
    data["coupon_code"] = code
    if customer:
        merged = dict(data.get("customer") or {})
        if customer.get("ref"):
            merged["ref"] = customer["ref"]
        if customer.get("price_tiers") is not None:
            merged["price_tiers"] = list(customer.get("price_tiers") or [])
        if customer.get("price_tier"):
            merged["price_tier"] = customer["price_tier"]
        if merged:
            data["customer"] = merged
    session.data = data
    session.save(update_fields=["data"])

    return session_service.modify_session(
        session_key=session_key,
        channel_ref=channel_ref,
        ops=[],
    )


@transaction.atomic
def remove_coupon_code(*, session_key: str, channel_ref: str) -> Session | None:
    """Remove coupon code and re-run session modifiers."""
    session = Session.objects.select_for_update().filter(session_key=session_key, channel_ref=channel_ref, state="open").first()
    if session is None:
        return None

    data = session.data or {}
    data.pop("coupon_code", None)
    session.data = data
    session.save(update_fields=["data"])

    session = session_service.modify_session(
        session_key=session_key,
        channel_ref=channel_ref,
        ops=[],
    )
    if session.pricing and "coupon" in session.pricing:
        pricing = session.pricing
        pricing.pop("coupon", None)
        session.pricing = pricing
        session.save(update_fields=["pricing"])
    return session


@transaction.atomic
def set_delivery_draft(
    *,
    session_key: str,
    channel_ref: str,
    fulfillment_type: str,
    delivery_address_structured: dict | None = None,
    settle: bool = True,
) -> Session | None:
    """Persist the chosen fulfillment + delivery address to the session and
    re-run modifiers so the cart reflects the delivery fee (and zone coverage)
    *before* the final commit.

    Read-side preview only — no order is created. The ``DeliveryZoneRule``
    remains the authoritative gate at commit. Clearing ``delivery_fee_q`` and
    ``delivery_zone_error`` forces ``DeliveryFeeModifier`` to recompute against
    the (possibly new) address; on pickup the delivery keys are dropped so the
    fee disappears from the total.

    The day that already passed and the time the new choice does not have leave the
    draft too (:func:`_settled`; ``settle=False``: the caller settles at the end).
    """
    from shopman.shop.policies.checkout_requirements import lapsed_day

    session = Session.objects.select_for_update().filter(session_key=session_key, channel_ref=channel_ref, state="open").first()
    if session is None:
        return None
    if delivery_address_structured:
        session.assert_accepts_personal_data("delivery_address_structured")

    data = dict(session.data or {})
    data["fulfillment_type"] = fulfillment_type
    if settle:
        data.update(lapsed_day(data))
    data.pop("delivery_fee_q", None)
    data.pop("delivery_zone_error", None)
    if fulfillment_type == "delivery":
        if delivery_address_structured:
            data["delivery_address_structured"] = delivery_address_structured
    else:
        for key in ("delivery_address_structured", "delivery_address", "saved_address_id"):
            data.pop(key, None)
    session.data = data
    session.save(update_fields=["data"])

    session = session_service.modify_session(session_key=session_key, channel_ref=channel_ref, ops=[])
    return _settled(session) if settle else session


@transaction.atomic
def set_loyalty_redeem(
    *,
    session_key: str,
    channel_ref: str,
    redeem_q: int,
) -> Session | None:
    """Apply (``redeem_q > 0``) or clear loyalty redemption on the session and
    re-run modifiers.

    The session is the single source of truth for loyalty redemption: both the
    cart and the checkout read ``session.data["loyalty"]`` (via the
    ``loyalty_redeem`` pricing key). Toggling here keeps them in sync instead of
    a UI-only flag that diverges from the discount actually applied.
    """
    session = Session.objects.select_for_update().filter(session_key=session_key, channel_ref=channel_ref, state="open").first()
    if session is None:
        return None

    data = dict(session.data or {})
    if redeem_q > 0:
        data["loyalty"] = {"redeem_points_q": int(redeem_q)}
    else:
        data.pop("loyalty", None)
    session.data = data
    session.save(update_fields=["data"])

    return session_service.modify_session(
        session_key=session_key,
        channel_ref=channel_ref,
        ops=[],
    )


def clear_session(*, session_key: str, channel_ref: str) -> None:
    """Abandon the cart session."""
    session_service.abandon_session(session_key=session_key, channel_ref=channel_ref)


def _cart_date(session: Session | None) -> date | None:
    """A data da sacola: a que as reservas dela já prometem, ou a escolhida.

    A reserva manda (P2 do WP-DATA-E-PROMESSA: a data da sacola é a que o
    cliente montou). Sem reserva datada, vale a data que o cliente escolheu e
    que já está na sessão (``delivery_date``: a concierge grava ao combinar a
    retirada ou a entrega; a loja, ao tentar fechar). Data que já passou não
    vale. ``None`` = sacola sem data, e a reserva segue a regra de sempre:
    pronto de hoje primeiro, depois a fornada.
    """
    if session is None:
        return None
    held = availability.session_hold_dates(session.session_key)
    if held:
        return min(held)
    chosen = parse_commitment_date((session.data or {}).get("delivery_date"))
    if chosen is not None and chosen >= timezone.localdate():
        return chosen
    return None


def _date_that_serves(*, sku: str, qty: int, channel_ref: str) -> date | None:
    """A data em que o item caberia inteiro pela regra de sempre (só leitura).

    Pronto de hoje primeiro, depois a fornada da fila. ``None`` = nenhuma.
    """
    qty_d = Decimal(str(qty))
    candidate = waitlist.reserve_target_date(sku, qty_d, channel_ref=channel_ref) or timezone.localdate()
    reading = availability.check(sku, qty_d, channel_ref=channel_ref, target_date=candidate)
    return candidate if reading["ok"] else None


def _reserve_or_raise(
    *, sku: str, qty: int, session_key: str, channel_ref: str, cart_date: date | None = None,
    in_cart: Decimal = Decimal("0"),
):
    """Reserva e devolve ``(reservas criadas, reserva que ancora o LOTE da linha)``.

    A primeira reserva criada é a fronteira que ``session_hold_dates_around``
    usa para separar o que a mutação criou do que a sacola já tinha.

    O lote vira flag da linha (ADR-017/D1-RETIREMENT: o hold ancora num Quant, e
    o Quant carrega a ``Batch.ref``) só quando UMA reserva cobre a linha inteira.
    Reserva fatiada entre quants pode cair em lotes diferentes, e combo reserva
    componentes, que não são o SKU da linha: nos dois casos não há lote da linha.

    Sacola com data (``cart_date``) reserva NESSA data: a encomenda de amanhã
    sai da fornada de amanhã mesmo com o pronto de hoje esgotado, e o pronto de
    hoje não serve a quem pediu amanhã quando a validade não deixa. Sem nada na
    data da sacola e com o item inteiro em outra data, a recusa é "outro
    pedido" sem reserva nenhuma; com um tanto na data, a recusa oferece esse
    tanto ("Levar N").

    ``in_cart``: o que a sacola já tem do item. No dia sem plano não há reserva que o
    segure, e o limite do dia é do total, não de cada toque.
    """
    if in_cart > 0 and cart_date is not None:
        total = availability.check(
            sku, in_cart + qty, channel_ref=channel_ref, target_date=cart_date, session_key=session_key,
        )
        if total.get("without_plan") and not total["ok"]:
            raise CartUnavailableError(
                sku=sku,
                requested_qty=qty,
                available_qty=_whole(max(total["available_qty"] - in_cart, Decimal("0"))),
                is_paused=False,
                substitutes=[],
                error_code=ReserveRefusal.INSUFFICIENT_SUPPLY,
                is_planned=True,
            )
    result = availability.reserve(
        sku,
        Decimal(str(qty)),
        session_key=session_key,
        channel_ref=channel_ref,
        target_date=cart_date,
    )
    if (
        not result["ok"]
        and cart_date is not None
        and not result["is_paused"]
        and not result.get("available_qty")
    ):
        item_date = _date_that_serves(sku=sku, qty=qty, channel_ref=channel_ref)
        if item_date is not None and item_date != cart_date:
            raise CartDateMismatchError(sku=sku, requested_qty=qty, cart_date=cart_date, item_date=item_date)
    if result["ok"]:
        hold_ids = result["hold_ids"]
        lot_hold_id = hold_ids[0] if len(hold_ids) == 1 and not result.get("is_bundle") else None
        return hold_ids, lot_hold_id
    # No ``add`` o número é o livre; na linha nova (o caso da loja) ele é o
    # teto, porque nada é dela ainda. Inteiro quando é inteiro: o ``Decimal``
    # cru saía como "3.000" no JSON, e a folha da loja, que só aceita número,
    # sumia com o botão "Levar N".
    raise CartUnavailableError(
        sku=sku,
        requested_qty=qty,
        available_qty=_whole(result["available_qty"]),
        is_paused=result["is_paused"],
        substitutes=result["substitutes"],
        error_code=result["error_code"],
        is_planned=result.get("is_planned", False),
    )
