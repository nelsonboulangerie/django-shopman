"""Day closing mutation service.

The DayClosing audit record is owned by Backstage, while physical stock
movements are delegated to Stockman. Views call this service so HTTP code does
not manipulate inventory directly.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from shopman.stockman import Quant
from shopman.stockman.models import Move
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.models import DayClosing
from shopman.shop.adapters import get_adapter
from shopman.shop.services import order_composition
from shopman.shop.services.in_house_stock import (
    CLOSING_EXPIRED,
    CLOSING_NONCONFORMING,
    InHouseMaterial,
    expired_off_shelf,
    in_house_materials,
    take_out,
    tell_expired,
)
from shopman.shop.services.production import take_unopened_lots_off_sale
from shopman.shop.services.refusals import OperatorRefusal

logger = logging.getLogger(__name__)


class ClosingDayRefused(OperatorRefusal):
    """O dia pedido não pode ser fechado. A camada HTTP responde 409 com o ``code``."""


def closing_day(raw: date | str | None) -> date:
    """O dia que se pode fechar: o que a tela mostrou, nunca o do relógio na hora do toque.

    A contagem é do dia que estava na tela: a de 23h58 confirmada às 00h02 fecha o dia
    que acabou. Vale hoje ou ontem, ainda sem fechamento.
    """
    today = timezone.localdate()
    try:
        day = raw if isinstance(raw, date) else date.fromisoformat(str(raw or ""))
    except ValueError:
        raise ClosingDayRefused("Atualize a tela antes de fechar o dia.", code="closing_day_refused") from None
    closed = set(DayClosing.objects.filter(date__in=(today, day)).values_list("date", flat=True))
    if day in closed:
        raise _already_closed(day)
    if day not in (today, today - timedelta(days=1)):
        # Só hoje se oferece: é o dia que a tela mostra ao atualizar.
        way_out = (
            "O dia de hoje já foi fechado."
            if today in closed else f"O dia aberto é {today:%d/%m}: atualize a tela e conte de novo."
        )
        raise ClosingDayRefused(f"O dia {day:%d/%m} não pode ser fechado agora. {way_out}", code="closing_day_refused")
    return day


def _already_closed(day: date) -> ClosingDayRefused:
    return ClosingDayRefused(f"Fechamento do dia {day:%d/%m} já foi realizado.", code="day_already_closed")


class PendingProductionBlocksClosing(ValueError):
    """Há ordem de produção aberta e ninguém liberou o fechamento.

    Decisão do dono (05/11/2026): produção aberta IMPEDE selar o dia. Quem fecha
    resolve na Produção (conclui ou cancela as ordens) ou libera ali mesmo com a
    autorização de um gerente escolhido da lista, com PIN e motivo. A camada
    HTTP responde 409 com ``code="pending_production"``.
    """

    code = "pending_production"

    def __init__(self, message: str, *, field: str = "production_release"):
        super().__init__(message)
        self.field = field


class NotPickedUpBatchRefused(ValueError):
    """O "Encerrar todos como não retirado" do fechamento não pôde ser feito.

    Decisão da coordenação em 22/11/2026, reversível (substitui o padrão da
    resposta 5 do mapa do "Não retirado", de 17/11): o fechamento do dia AVISA e
    não trava. Os prontos não retirados aparecem no topo com um gesto em lote,
    opcional, assinado por um Gerente; cada um também se resolve sozinho no Gestor.
    Esta recusa é do gesto (lista mudou, pedido mudou, nada a encerrar), nunca do
    fechamento. A camada HTTP responde 409 com ``code="not_picked_up_refused"``.
    """

    code = "not_picked_up_refused"

    def __init__(self, message: str, *, field: str = "orders"):
        super().__init__(message)
        self.field = field


#: O que cabe a cada pedido pronto não retirado no fechamento. Nenhum segura o dia.
READY_RESOLVE = "resolve"  # o "Não retirado" já pode ser feito (sozinho ou no gesto em lote)
READY_IN_TIME = "in_time"  # ainda no prazo combinado: o Gestor resolve depois
READY_OWNER = "owner"  # o gesto não serve a este pedido (conta acertada, venda mista): fica com o Dono

#: O caminho de cada pedido aberto que não ficou pronto (#3169).
OPEN_CANCEL_OR_RESCHEDULE = "cancel_or_reschedule"
OPEN_CANCEL = "cancel"
OPEN_CONCLUDE_OR_CANCEL = "conclude_or_cancel"
OPEN_CONCLUDE = "conclude"
OPEN_COURIER_BACK = "courier_back"
_OPEN_PATH_SENTENCE = {
    OPEN_CANCEL_OR_RESCHEDULE: "Cancele ou remarque no Gestor.",
    OPEN_CANCEL: "Cancele no Gestor. A data deste pedido não muda por aqui.",
    OPEN_CONCLUDE_OR_CANCEL: "Já está na Cozinha: conclua ou cancele no Gestor.",
    OPEN_CONCLUDE: "Conclua no Gestor quando a entrega chegar.",
    OPEN_COURIER_BACK: "Já foi entregue. Confira o que o entregador trouxe e toque em Entregador voltou, no Gestor.",
}


def pending_ready_orders(closing_date: date, *, now=None) -> list[dict]:
    """Pedidos de retirada prontos, do dia ou de antes, que ninguém veio buscar.

    Cada um com o que o fechamento faz com ele (:data:`READY_RESOLVE`,
    :data:`READY_IN_TIME`, :data:`READY_OWNER`) e, para os que se resolvem agora,
    a prévia do "Não retirado" (a frase do dinheiro e a base que a tela leu). O
    pedido combinado para depois do dia que fecha não entra: ainda não é do dia.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import fulfillment_window, no_show

    now = now or timezone.now()
    rows: list[dict] = []
    for order in Order.objects.filter(status=Order.Status.READY).order_by("ready_at", "ref"):
        if not no_show.is_candidate(order):
            continue
        day = no_show.commitment_day(order)
        if day is not None and day > closing_date:
            continue
        promised = fulfillment_window.promised_at(order)
        customer = (order.data or {}).get("customer") or {}
        row = {
            "ref": order.ref,
            "customer_name": str(customer.get("name") or ""),
            "promised_at": promised.isoformat() if promised is not None else "",
            "state": READY_RESOLVE,
            "reason": "",
            "money_sentence": "",
            "revision": "",
        }
        reason = no_show.eligibility_reason(order)
        if reason:
            row.update(state=READY_OWNER, reason=reason)
        else:
            releases_at, why = no_show.release_gate(order, now=now)
            if releases_at is not None:
                row.update(state=READY_IN_TIME, reason=why)
            else:
                preview = no_show.preview(order, now=now)
                if not preview["allowed"]:
                    row.update(state=READY_OWNER, reason=preview["block_reason"])
                else:
                    row.update(money_sentence=preview["money_sentence"], revision=preview["revision"])
        rows.append(row)
    return rows


def resolve_not_picked_up(*, user, release: dict | None) -> dict:
    """O gesto em lote do fechamento: encerra como não retirado os prontos da lista.

    Opcional (decisão da coordenação em 22/11/2026): fechar o dia não depende dele.
    ``release`` = ``{"closing_date", "orders": [{"ref", "revision"}], "manager_approval":
    {...}}``: o dia que a tela mostrou (hoje ou ontem; a lista conferida é a dele, não a
    do relógio), a base que ela leu de cada pedido e o Gerente, com PIN ou crachá. Cada pedido
    passa pelo mesmo "Não retirado" do Gestor (``no_show.mark_not_picked_up``), numa
    transação só. Pedido novo na lista, que a tela não mostrou, ou pedido que mudou
    depois da leitura recusam o gesto inteiro: ninguém assina o que não viu.
    Devolve quem assinou, quem pediu, quando e quais pedidos.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import no_show
    from shopman.shop.services.pos import validate_manager_override

    today = timezone.localdate()
    shown = {day.isoformat(): day for day in (today, today - timedelta(days=1))}
    day = shown.get(str((release or {}).get("closing_date")))
    if day is None:
        raise ClosingDayRefused(
            "Atualize a tela antes de encerrar os pedidos não retirados.", code="closing_day_refused"
        )
    resolvable = [row for row in pending_ready_orders(day) if row["state"] == READY_RESOLVE]
    if not resolvable:
        raise NotPickedUpBatchRefused("Não há pedido pronto para encerrar como não retirado agora.")
    sent = {
        str(row.get("ref") or ""): str(row.get("revision") or "")
        for row in ((release or {}).get("orders") or [])
        if isinstance(row, dict)
    }
    if any(row["ref"] not in sent for row in resolvable):
        raise NotPickedUpBatchRefused(
            "Há pedido pronto que a tela ainda não mostrava. Confira a lista e assine de novo."
        )
    actor = user.get_username() if user is not None else ""
    approver = validate_manager_override(
        (release or {}).get("manager_approval") or {},
        operator_username=actor,
        action="day_closing_not_picked_up",
    ).get_username()
    resolved = []
    with transaction.atomic():
        for row in resolvable:
            order = Order.objects.get(ref=row["ref"])
            try:
                no_show.mark_not_picked_up(
                    order, actor=actor, approved_by=approver, expected_revision=sent[row["ref"]],
                )
            except no_show.NoShowStale as exc:
                raise NotPickedUpBatchRefused(
                    f"O pedido {row['ref']} mudou depois que a lista foi aberta. Confira e assine de novo."
                ) from exc
            except no_show.NoShowRefused as exc:
                raise NotPickedUpBatchRefused(f"Pedido {row['ref']}: {exc}") from exc
            resolved.append(row["ref"])
    logger.info("closing.not_picked_up_batch approver=%s actor=%s orders=%s", approver, actor, resolved)
    return {"approved_by": approver, "requested_by": actor, "at": timezone.now().isoformat(), "orders": resolved}


class CountCorrectionRefused(ValueError):
    """A correção da contagem de um caixa fechado não pôde ser feita.

    Recusa do gesto (caixa ainda aberto ou sem contagem, valor ilegível, motivo em
    branco, mesmo valor), nunca do fechamento. A camada HTTP responde 409 com
    ``code="count_correction_refused"`` e o ``field`` que a tela destaca.
    """

    code = "count_correction_refused"

    def __init__(self, message: str, *, field: str = "counted"):
        super().__init__(message)
        self.field = field


def correct_shift_count(
    *, user, shift_id, counted_raw, reason: str, manager_approval: dict | None, noncash_raw=None,
) -> dict:
    """Corrige a contagem de um caixa já fechado: quem fecha o dia diz quanto havia de fato.

    O gesto pede o valor RECONTADO, não a diferença: quem conta não conhece o esperado
    (fechamento cego, decisão do dono de 30/11/2026), e "contei R$ 480, eram R$ 500" é
    o que a gerência sabe dizer. A correção entra pelo serviço do Cashman
    (``correct_count``: lançamento ``count_correction`` apontando para a contagem, com
    motivo e a segunda assinatura), e o veredito da tolerância se refaz sozinho
    (``cash_tolerance.on_entry_recorded``), visível só a quem a loja deixa ver.

    Com ``noncash_raw`` (``{"card": [...], "pix": "..."}``), o mesmo gesto corrige a
    conferência às cegas do cartão e do Pix da venda mista (#5278): uma nota
    ``noncash_count`` nova, com o motivo e a assinatura, aponta para a que valia
    (``cash_noncash.record_count``). Esperado, veredito e alerta se refazem; nada se apaga.

    Repetir o mesmo valor é recusa ("nada a corrigir"), e por isso o reenvio do mesmo
    gesto não dobra a correção: a conta é feita com o turno travado, na mesma transação
    que grava.
    """
    from shopman.cashman.models import Shift

    from shopman.shop.services.pos import validate_manager_override

    try:
        shift = Shift.objects.filter(pk=int(shift_id)).select_related("terminal").first()
    except (TypeError, ValueError):
        shift = None
    if shift is None:
        raise CountCorrectionRefused("Este caixa não foi encontrado. Atualize a tela e tente de novo.", field="shift_id")
    if shift.is_open:
        raise CountCorrectionRefused("Este caixa ainda está aberto. A contagem se faz ao fechar o caixa.", field="shift_id")
    reason = str(reason or "").strip()
    if not reason:
        raise CountCorrectionRefused("Diga o motivo da correção.", field="reason")
    # Tudo o que recusa vem antes do PIN: a recusa não gasta a assinatura do gerente.
    if noncash_raw is not None:
        apply = _noncash_correction(shift, noncash_raw)
    else:
        apply = _drawer_correction(shift, counted_raw)

    actor = user.get_username() if user is not None else ""
    approver = validate_manager_override(
        manager_approval or {},
        operator_username=actor,
        action="cash_count_correction",
    )
    with transaction.atomic():
        locked = Shift.objects.select_for_update().select_related("terminal").get(pk=shift.pk)
        entry = apply(locked, user=user, approver=approver, reason=reason[:200])
    logger.info(
        "closing.count_correction shift=%s actor=%s approved_by=%s entry=%s",
        shift.pk, actor, approver.get_username(), entry.pk,
    )
    return {"entry_id": entry.pk, "shift_id": shift.pk, "approved_by": approver.get_username()}


def _drawer_correction(shift, counted_raw):
    """Confere a contagem nova da gaveta e devolve o que a grava, com o turno travado."""
    from shopman.cashman import services as cash
    from shopman.cashman.exceptions import CashError

    from shopman.backstage.services.exceptions import POSError
    from shopman.backstage.services.pos import parse_money_to_q

    # Zero é contagem (a gaveta vazia), não campo em branco: só o ausente e o vazio recusam.
    if counted_raw is None or not str(counted_raw).strip():
        raise CountCorrectionRefused("Informe quanto há de fato na gaveta.")
    try:
        counted_q = parse_money_to_q(counted_raw)
    except POSError as exc:
        raise CountCorrectionRefused("Valor ilegível. Digite o valor recontado, por exemplo 480,00.") from exc
    if counted_q < 0:
        raise CountCorrectionRefused("O valor recontado não pode ser negativo.")
    registered_q = cash.counted(shift)
    if registered_q is None:
        raise CountCorrectionRefused("Este caixa fechou sem contagem. Não há contagem a corrigir.", field="shift_id")
    if counted_q == registered_q:
        raise CountCorrectionRefused("É o mesmo valor da contagem registrada. Nada a corrigir.")

    def apply(locked, *, user, approver, reason):
        delta_q = counted_q - int(cash.counted(locked) or 0)
        if delta_q == 0:
            raise CountCorrectionRefused("É o mesmo valor da contagem registrada. Nada a corrigir.")
        try:
            return cash.correct_count(locked, delta_q=delta_q, actor=user, approved_by=approver, reason=reason)
        except CashError as exc:
            raise CountCorrectionRefused(exc.message, field="shift_id") from exc

    return apply


def _noncash_correction(shift, noncash_raw):
    """Confere os totais novos do cartão e do Pix e devolve o que os grava, com o turno travado."""
    from shopman.cashman.exceptions import CashError

    from shopman.backstage.services import cash_noncash
    from shopman.backstage.services.exceptions import POSError

    if not noncash_raw:
        raise CountCorrectionRefused("Informe os totais do cartão e do Pix.", field="noncash_count")
    try:
        count = cash_noncash.parse_count(noncash_raw)
    except POSError as exc:
        raise CountCorrectionRefused(str(exc), field="noncash_count") from exc
    previous = cash_noncash.last_count(shift)
    if previous is None:
        raise CountCorrectionRefused(
            "Este caixa fechou sem a conferência do cartão e do Pix. Não há conferência a corrigir.",
            field="shift_id",
        )
    same = "São os mesmos totais da conferência registrada. Nada a corrigir."
    if count["counted"] == cash_noncash.counted_of(previous):
        raise CountCorrectionRefused(same, field="noncash_count")

    def apply(locked, *, user, approver, reason):
        current = cash_noncash.last_count(locked)
        if count["counted"] == cash_noncash.counted_of(current):
            raise CountCorrectionRefused(same, field="noncash_count")
        try:
            return cash_noncash.record_count(
                locked, actor=user, count=count, approved_by=approver, reason=reason, corrects=current,
            )
        except CashError as exc:
            raise CountCorrectionRefused(exc.message, field="shift_id") from exc

    return apply


def _open_order_path(order) -> str:
    """O caminho de um pedido aberto que não ficou pronto: o que o Gestor oferece a ele."""
    from shopman.orderman.models import Order

    from shopman.shop.services import reschedule

    if order.status in (Order.Status.READY, Order.Status.DISPATCHED):
        return OPEN_CONCLUDE
    if order.status == Order.Status.DELIVERED:
        return OPEN_COURIER_BACK
    if reschedule.physical_work_started(order):
        return OPEN_CONCLUDE_OR_CANCEL
    # A mesma régua do "Remarcar" do PDV: o pedido do iFood tem a data combinada lá.
    return OPEN_CANCEL if reschedule.state_refusal(order) else OPEN_CANCEL_OR_RESCHEDULE


def _reserved_that_expires(closing_date: date) -> dict[str, dict[str, Decimal]]:
    """Por pedido, o que está reservado na vitrine em lote que não passa do dia que fecha: ``{pedido: {sku: qtd}}``.

    O pedido pronto não aparece aqui: a reserva dele já virou baixa.
    """
    from shopman.stockman.models import Hold

    from shopman.shop.services.production_promise import order_ref_from_hold_reference

    found: dict[str, dict[str, Decimal]] = {}
    lots: dict[str, tuple[set[str], bool]] = {}
    for hold in Hold.objects.active().filter(quant__position__is_saleable=True).select_related("quant"):
        ref, sku = order_ref_from_hold_reference((hold.metadata or {}).get("reference")), hold.quant.sku
        if not ref:
            continue
        if sku not in lots:
            lots[sku] = expired_lot_refs(sku, closing_date), day_product_expires_on_close(sku)
        expired, batchless_dies = lots[sku]
        if hold.quant.batch in expired if hold.quant.batch else batchless_dies:
            by_sku = found.setdefault(ref, {})
            by_sku[sku] = by_sku.get(sku, Decimal("0")) + hold.quantity
    return found


def _expiring_sentence(held: dict[str, Decimal], closing_date: date) -> str:
    """"Tem reserva que vence até 27/12: 2 un. de Croissant." O caminho do pedido vem depois."""
    from shopman.offerman.models import Product

    products = {product.sku: product for product in Product.objects.filter(sku__in=held)}
    parts = []
    for sku, qty in sorted(held.items()):
        product = products.get(sku)
        unit = (product.unit if product else "") or "un"
        amount = f"{qty:.3f}".rstrip("0").rstrip(".").replace(".", ",")
        parts.append(f"{amount} {'un.' if unit == 'un' else unit} de {product.name if product else sku}")
    return f"Tem reserva que vence até {closing_date:%d/%m}: {', '.join(parts)}."


def pending_open_orders(closing_date: date) -> list[dict]:
    """Pedidos abertos que não ficaram prontos, do dia ou de antes (#3169).

    Novo, aceito, em preparo e a entrega (pronta para sair, na rua, ou entregue com
    o entregador ainda por voltar: ``operator_orders.waits_for_courier``). O pronto
    de retirada fica na lista dos não retirados (:func:`pending_ready_orders`). O
    pedido combinado para depois do dia que fecha só entra se tem reserva em lote que
    vence até ele (#5907): sem isso, ainda não é do dia. A frase diz quanto e do quê.
    Cada um com o caminho que o Gestor oferece (cancelar, remarcar ou concluir).
    Nenhum segura o dia: fechar com algo em aberto não apaga nada, e o pedido
    aparece de novo no Gestor no dia seguinte.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import fulfillment_window, no_show, operator_orders

    statuses = (
        Order.Status.NEW, Order.Status.ACCEPTED, Order.Status.PREPARING,
        Order.Status.READY, Order.Status.DISPATCHED, Order.Status.DELIVERED,
    )
    expiring = _reserved_that_expires(closing_date)
    rows: list[dict] = []
    for order in Order.objects.filter(status__in=statuses).order_by("created_at", "ref"):
        if order.status == Order.Status.READY and no_show.is_candidate(order):
            continue
        if order.status == Order.Status.DELIVERED and not operator_orders.waits_for_courier(order):
            continue
        day = no_show.commitment_day(order)
        held = expiring.get(order.ref)
        if day is not None and day > closing_date and not held:
            continue
        promised = fulfillment_window.promised_at(order)
        customer = (order.data or {}).get("customer") or {}
        path = _open_order_path(order)
        rows.append({
            "ref": order.ref,
            "customer_name": str(customer.get("name") or ""),
            "status": str(order.status),
            "status_label": str(order.get_status_display()).capitalize(),
            "promised_at": promised.isoformat() if promised is not None else "",
            "path": path,
            "path_sentence": " ".join(
                [*([_expiring_sentence(held, closing_date)] if held else []), _OPEN_PATH_SENTENCE[path]]
            ),
        })
    return rows


def _authorize_production_release(*, user, pending: list[dict], release: dict | None) -> dict:
    """A liberação do fechamento com produção aberta, assinada e com o porquê.

    O motivo vem ANTES do PIN: conferir o PIN de um pedido que vai ser recusado
    por falta de motivo gastaria uma tentativa do gerente à toa. Quem assina é o
    APROVADOR que o PIN (ou o crachá) resolveu, o mesmo validador da sangria
    (``validate_manager_override``): uma regra de quem pode autorizar, não duas.
    Levanta ``PosIntentError`` quando a assinatura falta ou não confere.
    """
    from shopman.shop.services.pos import validate_manager_override

    quantas = len(pending)
    if not release:
        aberta = "Uma ordem de produção segue aberta" if quantas == 1 else f"{quantas} ordens de produção seguem abertas"
        raise PendingProductionBlocksClosing(
            f"{aberta}. Conclua ou cancele na Produção, ou libere o fechamento com a autorização de um gerente."
        )
    reason = str(release.get("reason") or "").strip()[:200]
    if not reason:
        raise PendingProductionBlocksClosing(
            "Diga por que o dia fecha com produção aberta.",
            field="production_release.reason",
        )
    approver = validate_manager_override(
        release.get("manager_approval") or {},
        operator_username=user.get_username() if user is not None else "",
        action="day_closing_release_production",
    )
    return {
        "approved_by": approver.get_username(),
        "approved_by_id": approver.pk,
        "requested_by": user.get_username() if user is not None else "",
        "reason": reason,
        "at": timezone.now().isoformat(),
        "work_orders": [row["ref"] for row in pending],
    }


def perform_day_closing(
    *,
    user,
    items: Iterable,
    quantities_by_sku: dict[str, str],
    closing_date: date,
    production_release: dict | None = None,
    expired_quantities: dict[str, str] | None = None,
    nothing_to_count: bool = False,
) -> date:
    """Execute day closing and return the closing date.

    Tudo aqui se mede e se carimba com ``closing_date``, inclusive a perda, cujo motivo leva
    a data (``in_house_stock.loss_day``).

    ``nothing_to_count``: a tela não tinha o que perguntar (vendeu tudo, feriado). Se tem
    agora, recusa: a peça que entrou depois passaria por contada em zero. Pela mesma razão,
    item sem resposta em ``quantities_by_sku`` recusa; vitrine vazia se responde com "0".

    A contagem vira o estoque (decisão do dono, 28/12/2026): o que falta e o que sobra na
    vitrine saem e entram como diferença de contagem, com quem contou
    (:func:`_add_counted`, :func:`_take_missing`).

    ``expired_quantities`` é o insumo da casa vencido, fora da vitrine, que quem fecha
    confirmou (:func:`_write_off_expired_materials`).

    Produção aberta (ordem planejada ou em produção com alvo até hoje) impede o
    fechamento, salvo ``production_release`` = ``{"reason": ..., "manager_approval":
    {"username", "pin"} | {"badge"}}``. A liberação fica gravada no próprio
    ``DayClosing`` (``data["pending_production_release"]``): quem pediu, quem
    autorizou, quando, por quê e quais ordens.

    O lote que ninguém abriu sai da venda junto com o dia
    (``shop.services.production.take_unopened_lots_off_sale``).

    Pedido aberto NÃO impede (decisão da coordenação em 22/11/2026, reversível): os
    prontos não retirados e os que não ficaram prontos ficam gravados em
    ``data["pending_ready_orders"]`` e ``data["pending_open_orders"]``, seguem
    abertos e aparecem de novo no Gestor no dia seguinte. O gesto em lote dos não
    retirados é :func:`resolve_not_picked_up`, antes do fechamento e opcional.
    """
    closing_date = closing_day(closing_date)
    items = list(items)
    if nothing_to_count and (items or expired_materials(closing_date)):
        raise OperatorRefusal("Há item para contar que não estava na tela. Conte antes de fechar o dia.")
    if uncounted := [item.name or item.sku for item in items if item.sku not in quantities_by_sku]:
        # A Produção pôs a peça na vitrine depois que a tela abriu. Contada em zero ela
        # viraria diferença num registro que não reabre, e a vencida ficaria no estoque.
        raise OperatorRefusal(
            f"Falta contar {', '.join(uncounted)}: não estava na tela. Conte antes de fechar o dia."
        )

    pending_production = _pending_production_snapshot(closing_date)
    release_record = None
    if pending_production:
        release_record = _authorize_production_release(
            user=user, pending=pending_production, release=production_release
        )

    ready_rows = pending_ready_orders(closing_date)
    open_rows = pending_open_orders(closing_date)

    snapshot = []
    with transaction.atomic():
        for item in items:
            sku = item.sku
            qty_reported = _parse_qty(quantities_by_sku[sku], sku=sku)

            # A conta que tem de fechar, com a fração: antes + diferença = ficou + perda. O
            # saldo é lido aqui, travado, e não da tela que montou a lista.
            shelf = _saleable_quants(sku)
            qty_before = sum((quant.quantity for quant in shelf), Decimal("0"))

            # A sobra NÃO se move (C4 do D1-RETIREMENT): o LOTE decide.
            #   1. Não conforme não vai para o dia seguinte — write-off com o
            #      motivo carimbado (perda_nao_conformidade:<data>).
            #   2. Validade vencida/vencendo hoje (ou produto do dia sem lote)
            #      — write-off perda_vencido:<data>.
            #   3. O resto FICA onde está: o desconto (se houver) e a cerca de
            #      canal já vêm do lote (C1/C2), não de uma posição de véspera.
            # Contagem zero também passa: não baixa peça, mas leva a começada.
            by_piece = _sold_by_piece(sku)
            nonconforming = {"lot_refs": nonconforming_lot_refs(sku)}
            expired = {
                "lot_refs": expired_lot_refs(sku, closing_date),
                "include_batchless": day_product_expires_on_close(sku),
            }
            # A peça começada contada como inteira não é sobra: 10 contra 9,8 é o saldo.
            surplus = max(qty_reported - qty_before, Decimal("0"))
            if surplus < 1:
                surplus = Decimal("0")
            if surplus:
                _add_counted(sku, surplus, leaving=(nonconforming, expired), closing_date=closing_date, user=user)
            qty_unsold = min(qty_reported, int(qty_before + surplus))
            qty_nonconforming = _write_off_lots(
                sku, qty_unsold, by_piece=by_piece, reason=f"{CLOSING_NONCONFORMING}{closing_date}", **nonconforming,
            )
            qty_expired = _write_off_lots(
                sku, qty_unsold - qty_nonconforming, by_piece=by_piece, reason=f"{CLOSING_EXPIRED}{closing_date}", **expired,
            )
            # Quem contou todas as inteiras contou tudo: a peça começada não se conta.
            all_counted = qty_unsold == int(qty_before + surplus)
            lost = qty_expired + qty_nonconforming
            qty_kept = max((qty_before + surplus if all_counted else qty_unsold) - lost, Decimal("0"))
            missing = Decimal("0")
            if not all_counted:
                missing = _take_missing(sku, shelf, keep=qty_kept, counted=qty_unsold, closing_date=closing_date, user=user)

            snapshot.append(
                _snapshot(
                    item,
                    qty_reported=qty_reported,
                    qty_before=qty_before,
                    qty_adjusted=surplus - missing,
                    qty_kept=qty_kept,
                    qty_expired=qty_expired,
                    qty_nonconforming=qty_nonconforming,
                    reserved=_reserved_by_order(
                        {q.pk: q for lots in (nonconforming, expired) for q in _saleable_quants(sku, **lots)}.values()
                    ),
                )
            )

        expired_rows = _write_off_expired_materials(expired_quantities or {}, closing_date, user=user)

        cash_summary = _cash_shift_summary(closing_date)
        _, created = DayClosing.objects.get_or_create(
            date=closing_date,
            defaults={"closed_by": user, "data": {
                "items": snapshot,
                "expired_materials": expired_rows,
                "nothing_to_count": not snapshot and not expired_rows,
                "production_summary": production_summary(closing_date),
                "production_by_version": production_summary_by_version(closing_date),
                "pending_production": pending_production,
                "pending_production_release": release_record,
                "pending_ready_orders": ready_rows,
                "pending_open_orders": open_rows,
                "cash_shift_summary": cash_summary,
                "reconciliation_errors": _reconciliation_errors(
                    closing_date=closing_date,
                    items=snapshot,
                ),
            }},
        )
        if not created:
            # Outro dispositivo fechou no mesmo instante: a recusa desfaz as baixas daqui.
            raise _already_closed(closing_date)

        if pending_production:
            take_unopened_lots_off_sale(closing_date)

    _alert_open_cash_shifts(closing_date, cash_summary.get("open_shifts") or [])
    if any(row["qty_expired"] for row in expired_rows):
        tell_expired()
    if release_record:
        logger.info(
            "day_closing_production_released date=%s requested_by=%s approved_by=%s work_orders=%s",
            closing_date,
            release_record["requested_by"],
            release_record["approved_by"],
            ",".join(release_record["work_orders"]),
        )
    return closing_date


def _alert_open_cash_shifts(closing_date: date, open_shifts: list[dict]) -> None:
    """Avisa que o dia fechou com caixa aberto, dizendo de quem e em qual balcão.

    O turno esquecido aberto já estava no snapshot (``open_shifts``), gravado no
    ``DayClosing`` — o dado existia e ninguém era avisado. O gerente fechava o
    dia e a gaveta continuava sob custódia de alguém que foi embora; a próxima
    notícia era a contagem do dia seguinte, com o dinheiro de dois dias
    misturado.

    ⚠️ Avisar não é fechar. O turno segue aberto e o fechamento supervisório
    continua sendo um gesto humano (``close_blocking_shift``, com contagem):
    fechar a gaveta de outro por conta de um alerta seria contar dinheiro que
    ninguém contou.

    ⚠️ Isto NÃO muda a contabilidade do turno que atravessa a meia-noite: ele
    continua entrando inteiro no dia em que FECHOU (``closed_at__date`` em
    ``_cash_shift_summary``). O alerta só torna visível o que já acontecia.
    """
    if not open_shifts:
        return
    from shopman.shop.services import observability

    quem = "; ".join(
        f"{shift.get('operator') or 'sem operador'} no balcão {shift.get('terminal_ref') or 'sem terminal'}"
        for shift in open_shifts
    )
    observability.create_operator_alert(
        type="cash_shift_open_at_closing",
        # Aviso, não erro: nada quebrou e nenhum dinheiro sumiu. É uma gaveta que
        # ficou sob custódia de alguém que já saiu, e alguém precisa contá-la.
        severity="warning",
        message=(
            f"O dia {closing_date.strftime('%d/%m')} fechou com caixa aberto: {quem}. Conte a gaveta e feche o turno."
        ),
        dedupe_key=f"cash-open-at-closing:{closing_date.isoformat()}",
        debounce_minutes=60,
        open_shift_count=len(open_shifts),
    )


def _parse_qty(raw_qty, *, sku: str = "") -> int:
    """O número que o operador contou. Em branco, negativo ou ilegível **grita**, nunca vira zero.

    A contagem vira o estoque: o zero que ninguém digitou tiraria da venda o pão que está
    na vitrine. Número que o sistema não leu é pergunta ao operador, não um palpite.
    """
    texto = str(raw_qty).strip()
    onde = f" em {sku}" if sku else ""
    if not texto:
        raise OperatorRefusal(
            f"Falta a quantidade{onde}. Se não há nenhuma, digite 0.", recovery="Se não há nenhuma, digite 0."
        )
    try:
        quantidade = int(texto)
        if quantidade >= 0:
            return quantidade
        motivo = None
    except (ValueError, TypeError) as exc:
        motivo = exc
    raise OperatorRefusal(
        f"Quantidade inválida{onde}: {texto!r}. Use um número inteiro.",
        recovery="Use um número inteiro, por exemplo 3.",
    ) from motivo


def _snapshot(
    item,
    *,
    qty_reported: int,
    qty_before: Decimal,
    qty_adjusted: Decimal,
    qty_kept: Decimal,
    qty_expired: Decimal,
    qty_nonconforming: Decimal,
    reserved: list[dict],
) -> dict:
    """O registro do SKU: ``before + adjusted = kept + remaining + expired + nonconforming``, com a fração.

    ``adjusted`` é a diferença de contagem, para mais ou para menos. ``kept`` foi contado e
    fica; ``remaining`` não foi contado e ficou, porque está reservado. A soma dos dois é o
    saldo que ficou na vitrine.
    """
    lost = qty_expired + qty_nonconforming
    return {
        "sku": item.sku,
        "qty_reported": qty_reported,
        "qty_before": _json_qty(qty_before),
        "qty_adjusted": _json_qty(qty_adjusted),
        "qty_remaining": _json_qty(qty_before + qty_adjusted - lost - qty_kept),
        "qty_expired": _json_qty(qty_expired),
        "qty_nonconforming": _json_qty(qty_nonconforming),
        "qty_kept": _json_qty(qty_kept),
        "reserved": reserved,
    }


def _count_reason(closing_date: date) -> str:
    return f"Diferença de contagem no fechamento de {closing_date:%d/%m/%Y}"


def _add_counted(sku: str, surplus: Decimal, *, leaving: Iterable[dict], closing_date: date, user) -> None:
    """A peça contada a mais entra no lote mais novo que ainda vale.

    Se nenhum passa do fechamento, entra no mais novo e a perda logo abaixo a leva junto.
    """
    from shopman.shop.services.made_to_order import in_consumption_order

    on_shelf = Quant.objects.filter(sku=sku, position__is_saleable=True, target_date__isnull=True)
    quants = list(in_consumption_order(sku, on_shelf.filter(_quantity__gt=0))) or list(in_consumption_order(sku, on_shelf))
    dying = {quant.pk for lots in leaving for quant in _saleable_quants(sku, **lots)}
    target = [quant for quant in quants if quant.pk not in dying] or quants
    StockMovements.adjust(target[-1], target[-1].quantity + surplus, _count_reason(closing_date), user=user)


def _take_missing(
    sku: str, shelf: list[Quant], *, keep: Decimal, counted: int, closing_date: date, user,
) -> Decimal:
    """A peça que ninguém contou sai até sobrar livre só ``keep``; devolve quanto saiu.

    Vence antes, sai antes. O reservado para encomenda não sai, e pode já estar separado, fora
    da vitrine: se o contado cobre o que estava livre, não falta nada. Não é perda: é diferença
    de contagem, com o "Ajuste: ..." da Contagem do Compras no motivo.
    """
    from shopman.shop.services.made_to_order import in_consumption_order

    held = {quant.pk: quant.held for quant in shelf}
    if counted >= int(sum((max(quant.quantity - held[quant.pk], Decimal("0")) for quant in shelf), Decimal("0"))):
        return Decimal("0")
    left = in_consumption_order(sku, Quant.objects.filter(pk__in=held, _quantity__gt=0))
    free = [(quant, max(quant.quantity - held[quant.pk], Decimal("0"))) for quant in left]
    missing = max(sum((qty for _quant, qty in free), Decimal("0")) - keep, Decimal("0"))
    taken = Decimal("0")
    for quant, qty in free:
        take = min(missing - taken, qty)
        if take > 0:
            reason = f"Ajuste: {_count_reason(closing_date)}"
            StockMovements.issue(quantity=take, quant=quant, reason=reason, kind=Move.Kind.ADJUST, user=user)
            taken += take
    return taken


def nonconforming_lot_refs(sku: str) -> set[str]:
    """Lotes com markdown congelado — não vão para o dia seguinte."""
    from shopman.stockman.models import Batch

    return set(Batch.objects.for_sku(sku).nonconforming().values_list("ref", flat=True))


def expired_lot_refs(sku: str, closing_date: date) -> set[str]:
    """Lotes que não sobrevivem ao fechamento: vencem hoje ou já venceram."""
    from shopman.stockman.models import Batch

    return set(Batch.objects.for_sku(sku).filter(expiry_date__lte=closing_date).values_list("ref", flat=True))


def day_product_expires_on_close(sku: str) -> bool:
    """Produto do dia SEM rastreio de lote: a validade implícita é o próprio
    dia (shelf_life_days == 0) — quant sem lote morre no fechamento."""
    try:
        from shopman.offerman.models import Product

        product = Product.objects.filter(sku=sku).only("shelf_life_days").first()
        return bool(product) and product.shelf_life_days == 0
    except Exception:
        logger.warning("shelf_life de %s indisponível; produto do dia não expira no fechamento", sku, exc_info=True)
        return False


def _write_off_lots(
    sku: str,
    counted: Decimal | int,
    *,
    lot_refs: set[str],
    reason: str,
    by_piece: bool,
    include_batchless: bool = False,
) -> Decimal:
    """WASTE do que foi contado nos lotes que não passam do fechamento; devolve quanto saiu.

    ``by_piece``: a peça começada (0,8 do pão que virou croque) sai junto, além do
    contado. A contagem é de peça inteira, e sem isto ela ficava para sempre no lote
    vencido. O reservado não sai: o Core recusa, e a recusa travava o dia inteiro.
    """
    remaining = Decimal(counted)
    written_off = Decimal("0")
    for quant in _saleable_quants(sku, lot_refs=lot_refs, include_batchless=include_batchless):
        free = max(quant.available, Decimal("0"))
        take = max(min(remaining, free), Decimal("0"))
        remaining -= take
        if by_piece:
            take += min((quant.quantity - take) % 1, free - take)
        if take > 0:
            # WASTE, não o ADJUST default do issue(): perda de fim de dia é perda.
            # Sem o kind, agrupar o ledger por tipo conta a perda como ajuste de
            # inventário e a métrica que o write-off existe para alimentar nasce torta.
            StockMovements.issue(quantity=take, quant=quant, reason=reason, kind=Move.Kind.WASTE)
            written_off += take
    return written_off


def expired_materials(closing_date: date) -> list[tuple[InHouseMaterial, list[Quant]]]:
    """O insumo da casa vencido fora da vitrine, por nome, com os saldos do mais antigo ao mais novo.

    A régua é a da Contagem do Compras, no dia que fecha: o que vence nele ainda vale nele.
    """
    materials = in_house_materials()
    found: dict[str, list[Quant]] = {}
    for quant, _until in expired_off_shelf(materials, closing_date):
        found.setdefault(quant.sku, []).append(quant)
    return sorted(((materials[sku], quants) for sku, quants in found.items()), key=lambda row: row[0].name)


def _write_off_expired_materials(quantities: dict[str, str], closing_date: date, *, user) -> list[dict]:
    """A massa vencida que quem fecha confirmou sai como perda; devolve o registro por insumo.

    A regra da vitrine: sai o que a pessoa digitou, nunca o saldo do sistema por conta
    própria. Zero, sem resposta ou reservado fica no estoque, dito no registro, e o dia fecha.
    """
    rows = []
    for material, found in expired_materials(closing_date):
        locked = {quant.pk: quant for quant in Quant.objects.filter(pk__in=[q.pk for q in found]).select_for_update()}
        quants = [locked[quant.pk] for quant in found if quant.pk in locked]
        raw = quantities.get(material.sku)
        reported = None if raw is None else _parse_qty(raw, sku=material.name)
        before = sum((quant.quantity for quant in quants), Decimal("0"))
        # Quem confirmou todos os inteiros confirmou tudo: a fração não se digita.
        remaining = before if reported and reported >= int(before) else Decimal(reported or 0)
        reserved = _reserved_by_order(quants)
        written_off = Decimal("0")
        for quant in quants:
            take = min(remaining, max(quant.available, Decimal("0")))
            if take > 0:
                take_out(quant, take, expired=True, reason=f"{CLOSING_EXPIRED}{closing_date}", user=user)
                remaining -= take
                written_off += take
        rows.append({
            "sku": material.sku,
            "name": material.name,
            "unit": material.unit,
            "qty_reported": reported,
            "qty_before": _json_qty(before),
            "qty_expired": _json_qty(written_off),
            "qty_remaining": _json_qty(before - written_off),
            "reserved": reserved,
        })
    return rows


def _saleable_quants(sku: str, *, lot_refs: set[str] | None = None, include_batchless: bool = False) -> list[Quant]:
    """Os saldos na vitrine de ``sku`` (o planejado ainda não existe), travados; com ``lot_refs``, só os desses lotes (e os sem lote, se pedido)."""
    quants = Quant.objects.filter(
        sku=sku, position__is_saleable=True, target_date__isnull=True, _quantity__gt=0,
    ).select_for_update().order_by("pk")
    if lot_refs is None:
        return list(quants)
    return [quant for quant in quants if (quant.batch in lot_refs if quant.batch else include_batchless)]


def _sold_by_piece(sku: str) -> bool:
    """Vendido por unidade. Por peso não (0,5 kg é saldo de verdade), nem o que não está à venda (a massa em grama)."""
    from shopman.offerman.models import Product

    from shopman.shop.services.weighed_sale import is_sold_by_weight

    unit = Product.objects.filter(sku=sku).values_list("unit", flat=True).first()
    return unit is not None and not is_sold_by_weight(unit)


def _reserved_by_order(quants: Iterable[Quant]) -> list[dict]:
    """O que ficou preso por reserva em lote que não passa do fechamento: quanto, e de qual pedido.

    A tela diz o mesmo antes de fechar, na linha do pedido (:func:`pending_open_orders`).
    ``order_ref`` vazio é reserva sem pedido (sacola ainda aberta).
    """
    from shopman.shop.services.production_promise import order_ref_from_hold_reference

    held: dict[str, Decimal] = {}
    for quant in quants:
        for hold in quant.holds.active():
            ref = order_ref_from_hold_reference((hold.metadata or {}).get("reference"))
            held[ref] = held.get(ref, Decimal("0")) + hold.quantity
    return [{"order_ref": ref, "qty": _json_qty(qty)} for ref, qty in sorted(held.items())]


def _pending_production_snapshot(closing_date: date) -> list[dict]:
    """WOs abertas no fechamento: impedem selar sem liberação, e ficam registradas."""
    from shopman.craftsman.models import WorkOrder

    rows = []
    qs = (
        WorkOrder.objects.filter(
            status__in=(WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED),
            target_date__lte=closing_date,
        )
        .select_related("recipe")
        .order_by("status", "target_date", "ref")
    )
    for wo in qs:
        rows.append(
            {
                "ref": wo.ref,
                "output_sku": wo.output_sku,
                "recipe_ref": wo.recipe.ref,
                "status": str(wo.status),
                "quantity": str(wo.quantity),
                "target_date": wo.target_date.isoformat() if wo.target_date else "",
            }
        )
    return rows


def _json_qty(value: Decimal) -> int | float:
    """Quantidade em JSON sem truncar: inteiro quando inteiro, float quando não.

    ``int(...)`` transformava 2,5 kg em 2 — o resumo persistido mentia para
    receitas fracionárias (massa por peso).
    """
    return int(value) if value == value.to_integral_value() else float(value)


def production_summary(closing_date: date) -> dict:
    """Resumo de produção do dia por receita — dono único da pergunta.

    Consumido pelo fechamento (persistido em ``DayClosing.data``) e pela
    projection de pré-fechamento. Uma fonte, dois leitores.
    """
    from shopman.craftsman.models import WorkOrder, WorkOrderItem

    summary: dict[str, dict] = {}
    work_orders = WorkOrder.objects.filter(target_date=closing_date).select_related("recipe")
    by_pk: dict[int, str] = {}
    for wo in work_orders:
        recipe_ref = wo.recipe.ref
        by_pk[wo.pk] = recipe_ref
        row = summary.setdefault(
            recipe_ref,
            {
                "recipe_ref": recipe_ref,
                "output_sku": wo.output_sku,
                "planned": Decimal("0"),
                "finished": Decimal("0"),
                "loss": Decimal("0"),
            },
        )
        row["planned"] += wo.quantity or Decimal("0")
        if wo.finished is not None:
            row["finished"] += wo.finished or Decimal("0")
            started = wo.started_qty or wo.quantity
            row["loss"] += max(Decimal("0"), (started or Decimal("0")) - wo.finished)

    # Consolidação de qualidade do dia (ADR-017 §8): quantas unidades saíram em
    # cada grau, por receita. Linha sem grau (finish escalar) fica de fora — o
    # denominador dela já está em `finished`; grau só aparece quando declarado.
    if by_pk:
        quality_lines = (
            WorkOrderItem.objects.filter(work_order_id__in=by_pk, kind=WorkOrderItem.Kind.OUTPUT)
            .exclude(quality_grade_ref="")
            .values_list("work_order_id", "quality_grade_ref", "quantity")
        )
        for wo_id, grade_ref, quantity in quality_lines:
            row = summary[by_pk[wo_id]]
            grades = row.setdefault("quality", {})
            grades[grade_ref] = grades.get(grade_ref, Decimal("0")) + (quantity or Decimal("0"))

    for row in summary.values():
        for key in ("planned", "finished", "loss"):
            row[key] = _json_qty(row[key])
        if "quality" in row:
            row["quality"] = {ref: _json_qty(qty) for ref, qty in row["quality"].items()}
    return summary


# ── Leitura por VERSÃO da receita (reputação, fatia 1) ───────────────────────
#
# A pergunta "a v3 rende mais que a v2?" já tem o dado: o plano da fornada
# congela ``Recipe.meta["version_ref"]`` em ``WorkOrder.meta["_recipe_snapshot"]``.
# Esta é a segunda chave de agrupamento, ao lado (nunca no lugar) da agregação
# por receita: ``production_summary`` segue intacto para os leitores de hoje.
#
# Os avisos viajam no próprio dado, porque o número sozinho mente de três jeitos:

#: A perda é ``(iniciado ou planejado) − concluído``: resíduo contábil, não
#: medida. Massa na bacia, aparas e peça não anotada entram todas aqui; uma
#: ordenação por perda ordenaria por quem anota melhor.
CAVEAT_LOSS_IS_RESIDUAL = "loss_is_residual"
#: Fornada sem carimbo de versão (ficha nunca publicada pelo inventário, ou
#: planejada antes da publicação) fica no balde "sem versão" e NUNCA é atribuída
#: a versão nenhuma: não há como saber qual fórmula ela executou.
CAVEAT_UNVERSIONED_NOT_ATTRIBUTED = "unversioned_not_attributed"

VERSION_CAVEATS = (CAVEAT_LOSS_IS_RESIDUAL, CAVEAT_UNVERSIONED_NOT_ATTRIBUTED)


def work_order_version_ref(work_order) -> str:
    """O ``version_ref`` congelado no plano da fornada; ``""`` quando não há carimbo."""
    snapshot = (work_order.meta or {}).get("_recipe_snapshot")
    if not isinstance(snapshot, dict):
        return ""
    return str(snapshot.get("version_ref") or "").strip()


def aggregate_by_version(work_orders) -> list[dict]:
    """Fornadas agrupadas por ``(receita, versão)``, em ``Decimal``.

    Mesma conta do ``production_summary`` (planejado de todas as ordens;
    concluído e perda das concluídas), mais a contagem de fornadas e o previsto
    das executadas (base do aproveitamento). A soma das linhas de uma receita
    bate com a linha dela no resumo por receita — é a mesma fonte, outra chave.
    ``started_assumed`` conta as executadas sem abertura declarada: o previsto
    delas foi assumido igual ao planejado.

    ``work_orders`` é um queryset de ``WorkOrder``; os eventos ``started`` vêm
    num prefetch (``started_qty`` por ordem seria uma consulta por fornada).
    """
    from django.db.models import Prefetch
    from shopman.craftsman.models import WorkOrderEvent, WorkOrderItem

    started_events = WorkOrderEvent.objects.filter(kind=WorkOrderEvent.Kind.STARTED).order_by("-seq")
    qs = work_orders.select_related("recipe").prefetch_related(
        Prefetch("events", queryset=started_events, to_attr="_started_events")
    )

    zero = Decimal("0")
    rows: dict[tuple[str, str], dict] = {}
    key_by_pk: dict[int, tuple[str, str]] = {}
    for wo in qs:
        version_ref = work_order_version_ref(wo)
        key = (wo.recipe.ref, version_ref)
        key_by_pk[wo.pk] = key
        row = rows.setdefault(
            key,
            {
                "recipe_ref": wo.recipe.ref,
                "version_ref": version_ref,
                "versioned": bool(version_ref),
                "output_sku": wo.output_sku,
                "batches": 0,
                "executed": 0,
                "planned": zero,
                "executed_planned": zero,
                "executed_started": zero,
                "started_assumed": 0,
                "finished": zero,
                "loss": zero,
            },
        )
        row["batches"] += 1
        row["planned"] += wo.quantity or zero
        if wo.finished is None:
            continue
        events = getattr(wo, "_started_events", None) or []
        started = Decimal(str(events[0].payload.get("quantity", "0"))) if events else None
        base = (started or wo.quantity) or zero
        payload = (events[0].payload or {}) if events else {}
        if not events or payload.get("implicit") or payload.get("quantity") is None:
            row["started_assumed"] += 1
        row["executed"] += 1
        row["executed_planned"] += wo.quantity or zero
        row["executed_started"] += base
        row["finished"] += wo.finished or zero
        row["loss"] += max(zero, base - wo.finished)

    if key_by_pk:
        quality_lines = (
            WorkOrderItem.objects.filter(work_order_id__in=key_by_pk, kind=WorkOrderItem.Kind.OUTPUT)
            .exclude(quality_grade_ref="")
            .values_list("work_order_id", "quality_grade_ref", "quantity")
        )
        for wo_id, grade_ref, quantity in quality_lines:
            grades = rows[key_by_pk[wo_id]].setdefault("quality", {})
            grades[grade_ref] = grades.get(grade_ref, zero) + (quantity or zero)

    return [rows[key] for key in sorted(rows)]


def production_summary_by_version(closing_date: date) -> dict:
    """Resumo de produção do dia por VERSÃO da receita, com os avisos no dado.

    Persistido em ``DayClosing.data["production_by_version"]`` ao lado de
    ``production_summary`` (que não muda). Fornada sem carimbo de versão sai
    numa linha ``versioned: false`` da sua receita, nunca somada a uma versão.
    """
    from shopman.craftsman.models import WorkOrder

    rows = []
    for row in aggregate_by_version(WorkOrder.objects.filter(target_date=closing_date)):
        out = {
            key: row[key]
            for key in ("recipe_ref", "version_ref", "versioned", "output_sku", "batches", "executed")
        }
        for key in ("planned", "finished", "loss"):
            out[key] = _json_qty(row[key])
        if "quality" in row:
            out["quality"] = {ref: _json_qty(qty) for ref, qty in row["quality"].items()}
        rows.append(out)
    return {"caveats": list(VERSION_CAVEATS), "rows": rows}


def _taken_from_stock(orders) -> dict[tuple[str, str], Decimal]:
    """``{(pedido, sku): quantidade}`` do que o pedido já tirou do estoque, ou tem reservado fora da vitrine.

    A reserva na vitrine não entra: a peça ainda está no saldo que a contagem achou.
    """
    from django.db.models import Q, Sum
    from shopman.stockman import Hold

    refs = {f"order:{order.ref}": order.ref for order in orders}
    out_of_window = Q(quant__isnull=False) & ~Q(quant__position__is_saleable=True, quant__target_date__isnull=True)
    rows = (
        Hold.objects.filter(metadata__reference__in=list(refs))
        .filter(Q(status="fulfilled") | (Q(status__in=("pending", "confirmed")) & out_of_window))
        .values_list("metadata__reference", "sku")
        .annotate(total=Sum("quantity"))
    )
    return {(refs[reference], sku): total for reference, sku, total in rows}


def _reconciliation_errors(*, closing_date: date, items: list[dict]) -> list[dict]:
    """Os SKUs vendidos além do que havia: a venda que não achou peça para sair.

    ``qty_before`` é o saldo no fechamento, com a venda do dia JÁ baixada. Havia, então, o
    que saiu (ou está reservado) para estes pedidos, mais o que sobrou na vitrine. Comparar
    o vendido só com a sobra acusava falta em todo dia de boa venda (DEV-2026-1953).
    """
    from django.db.models import Q
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import get_commitment_date

    left_by_sku = {row["sku"]: Decimal(str(row["qty_before"])) for row in items}

    # Base do "vendido" é a DATA COMBINADA, não a data da venda (WP-D): a
    # encomenda feita hoje para sábado consome o estoque de sábado — contá-la
    # hoje fabricava deficit falso (baixa adiada), e ignorá-la no sábado
    # esconderia deficits reais. Financeiro/caixa seguem no dia do pagamento.
    orders = [
        order
        for order in Order.objects.filter(
            Q(created_at__date=closing_date) | Q(data__delivery_date=closing_date.isoformat()),
        )
        .exclude(status__in=["cancelled", "returned"])
        .prefetch_related("items")
        if (get_commitment_date(order) or timezone.localtime(order.created_at).date()) == closing_date
    ]
    # Pedido + ajustes: o que a casa VENDEU no dia é o pedido que vale, não o
    # que nasceu. Um pedido que o cliente alterou no iFood contaria a mais (ou a
    # menos) no confronto com o que havia para vender.

    lines = [(order.ref, item) for order in orders for item in order_composition.effective_items(order) if item.sku]
    # O combo sai do estoque pelos componentes, e é por eles que se confronta.
    catalog = get_adapter("catalog")
    parts = {sku: catalog.expand_bundle(sku, Decimal("1")) for sku in catalog.bulk_bundle_skus([i.sku for _ref, i in lines])}
    sold_by_order: dict[tuple[str, str], Decimal] = {}
    for ref, item in lines:
        for part in parts.get(item.sku) or [{"sku": item.sku, "qty": Decimal("1")}]:
            key = (ref, part["sku"])
            sold_by_order[key] = sold_by_order.get(key, Decimal("0")) + item.qty * part["qty"]
    taken = _taken_from_stock(orders)
    sold_by_sku: dict[str, Decimal] = {}
    taken_by_sku: dict[str, Decimal] = {}
    for (ref, sku), qty in sold_by_order.items():
        sold_by_sku[sku] = sold_by_sku.get(sku, Decimal("0")) + qty
        # Nunca mais que o vendido: a reserva herdada da sacola pode ser maior que o pedido.
        taken_by_sku[sku] = taken_by_sku.get(sku, Decimal("0")) + min(taken.get((ref, sku), Decimal("0")), qty)

    # O confronto é do que se faz em LOTE e se conta: a revenda fica fora da contagem, e o
    # feito na hora não tem saldo. Sem "disponível", os dois virariam déficit inventado.
    batch_produced = get_adapter("production").get_batch_produced_skus(list(sold_by_sku))
    errors: list[dict] = []
    for sku in sorted(batch_produced):
        sold = sold_by_sku[sku]
        available = left_by_sku.get(sku, Decimal("0")) + taken_by_sku[sku]
        if sold > available:
            errors.append(
                {
                    "sku": sku,
                    "sold": _json_qty(sold),
                    "available": _json_qty(available),
                    "deficit": _json_qty(sold - available),
                }
            )
    return errors


def _cash_shift_summary(closing_date: date) -> dict:
    """O caixa do dia, calculado do livro (``cashman``) no momento do fechamento.

    É snapshot: pode congelar números. O que não pode é ser uma segunda fonte
    viva — esperado, contado e diferença são somas do livro (``cashman.services``),
    e o mix de meios de pagamento é do ``payman``. Nada aqui reinterpreta o JSON
    do pedido para contar dinheiro.
    """
    from shopman.cashman import services as cash
    from shopman.cashman.models import Entry, Shift

    from shopman.shop.services import pos_offline_sale

    closed = (
        Shift.objects.filter(status=Shift.Status.CLOSED, closed_at__date=closing_date)
        .select_related("terminal", "opened_by")
        .order_by("closed_at")
    )
    open_shifts = Shift.objects.filter(status=Shift.Status.OPEN).select_related("terminal", "opened_by")

    shift_rows = []
    totals = {
        "opening_amount_q": 0,
        "blind_closing_amount_q": 0,
        "expected_amount_q": 0,
        "difference_q": 0,
    }
    for shift in closed:
        float_q = sum(e.amount_q for e in cash.timeline(shift) if e.kind == Entry.Kind.FLOAT_IN)
        row = {
            "id": shift.pk,
            "terminal_ref": shift.terminal.ref,
            "operator": shift.opened_by.get_username(),
            "opened_at": shift.opened_at.isoformat() if shift.opened_at else "",
            "closed_at": shift.closed_at.isoformat() if shift.closed_at else "",
            "opening_amount_q": float_q,
            "blind_closing_amount_q": cash.counted(shift) or 0,
            "expected_amount_q": cash.expected_before_count(shift),
            "difference_q": cash.difference(shift) or 0,
            # Venda sem conexão cobrada por um preço que o catálogo não explica:
            # SKU, preço do catálogo, cobrado, operador e o gerente que conferiu.
            "offline_review_sales": pos_offline_sale.review_sales(shift, include_acknowledged=True),
        }
        shift_rows.append(row)
        for key in totals:
            totals[key] += int(row[key])

    return {
        "closed_shifts": shift_rows,
        "open_shifts": [
            {
                "id": shift.pk,
                "terminal_ref": shift.terminal.ref,
                "operator": shift.opened_by.get_username(),
                "opened_at": shift.opened_at.isoformat() if shift.opened_at else "",
            }
            for shift in open_shifts
        ],
        "totals": totals,
        "payment_method_totals": _payment_method_totals(closing_date),
    }


def _payment_method_totals(closing_date: date) -> dict:
    """Recebido no dia por método, do ``payman`` — o único dono de "receita por método".

    Intents capturados no dia (``captured_at``), líquidos de estorno, agrupados
    por método. Dinheiro e ``external`` entram aqui desde que o PDV passou a
    liquidá-los no ``payman`` (ADR-022 §4); antes disso o mix saía de uma
    releitura do JSON do pedido, que era uma segunda fonte para a mesma pergunta.

    ``cod_pending_*`` continua sendo o que só o pedido sabe: cobrança na
    entrega ainda na rua não é pagamento, então não está no ``payman`` — é
    receita a receber, e sai daqui marcada para quem soma recebido a ignorar e
    quem quer saber o que está na rua a encontrar.
    """
    from django.db.models import Sum
    from shopman.orderman.models import Order
    from shopman.payman.models import PaymentIntent, PaymentTransaction

    from shopman.shop.services.payment_provenance import exclude_provider_simulated

    from .payments import iter_order_payments

    settled = (PaymentIntent.Status.CAPTURED, PaymentIntent.Status.REFUNDED)
    day_intents = exclude_provider_simulated(
        PaymentIntent.objects.filter(status__in=settled, captured_at__date=closing_date)
    )
    # O que entrou é o CAPTURADO (transações de captura), não o ``amount_q`` do
    # intent: captura parcial (cartão capturado a menos, encomenda editada antes
    # da captura) inflava o mix acima do que o banco liquidou.
    captured = (
        PaymentTransaction.objects.filter(intent__in=day_intents, type=PaymentTransaction.Type.CAPTURE)
        .values("intent__method")
        .annotate(total=Sum("amount_q"))
    )
    refunded = (
        PaymentTransaction.objects.filter(intent__in=day_intents, type=PaymentTransaction.Type.REFUND)
        .values("intent__method")
        .annotate(total=Sum("amount_q"))
    )
    totals: dict[str, int] = {}
    for row in captured:
        totals[str(row["intent__method"])] = int(row["total"] or 0)
    for row in refunded:
        method = str(row["intent__method"])
        totals[method] = totals.get(method, 0) - int(row["total"] or 0)

    cod_pending_q = 0
    cod_pending_count = 0
    orders = Order.objects.filter(created_at__date=closing_date).exclude(status__in=["cancelled", "returned"])
    for order in orders:
        for entry in iter_order_payments(order.data, order_composition.effective_total_q(order)):
            if entry.pending:
                cod_pending_q += entry.amount_q
                cod_pending_count += 1
    totals["cod_pending_q"] = cod_pending_q
    totals["cod_pending_count"] = cod_pending_count
    return totals
