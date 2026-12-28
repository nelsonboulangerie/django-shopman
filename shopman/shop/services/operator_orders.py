"""Operator order mutation facade.

Backstage views use this module for order mutations. Projections may still read
orders directly, but mutation paths should not decide lifecycle transitions in
the HTTP layer.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from django.db import transaction
from shopman.orderman.models import Order

from shopman.shop.services import counter_takeover, ifood_cancellation, order_composition, payment_gate
from shopman.shop.services import fiscal as fiscal_service
from shopman.shop.services import payment as payment_service
from shopman.shop.services.cancellation import cancel
from shopman.shop.services.order_helpers import get_fulfillment_type
from shopman.shop.services.refusals import OperatorRefusal

logger = logging.getLogger(__name__)


class OrderStateConflict(ValueError):
    """O pedido mudou de status antes de a ação do operador ser aplicada.

    Levantada pelo guard reavaliado na linha travada (``select_for_update``):
    o aceite automático (directive ``confirmation.timeout``) corre em paralelo
    com o operador, então decidir sobre o status em memória permitiria, por
    exemplo, recusar um pedido que acabou de ser aceito (ACCEPTED →
    CANCELLED é transição válida). A camada HTTP mapeia para 409.
    """


class ChangeOutRequired(OperatorRefusal):
    """O pedido pede troco e ninguém disse quanto o entregador leva.

    A loja coleta "troco para quanto?" no checkout; o despacho é a hora em que
    esse dado vira dinheiro saindo da gaveta. Avançar para "saiu para entrega"
    sem dizer o valor (zero vale: "levou sem troco") deixaria a gaveta
    desfalcada sem linha no livro. A camada HTTP devolve 409 com a sugestão.
    """

    def __init__(self, suggested_q: int):
        from shopman.utils.monetary import format_money

        self.suggested_q = int(suggested_q)
        super().__init__(
            "Informe o troco que o entregador leva da gaveta (pode ser zero). "
            f"Sugestão: R$ {format_money(self.suggested_q)}."
        )


class AdvanceBlock(StrEnum):
    """Por que o avanço está barrado — o código, não a frase.

    Duas naturezas diferentes moram aqui, e a superfície precisa distingui-las:
    ``NO_NEXT_STEP`` é definitivo (pedido morto ou ainda sem aceite, não há o
    que avançar) e ``PAYMENT_NOT_CAPTURED`` é temporário (há próxima etapa, só
    falta o dinheiro entrar). Antes isso era deduzido casando pedaço de frase em
    português no rótulo, e um pedido cancelado ganhava botão "Ainda não dá para
    avançar".
    """

    NONE = ""
    NO_NEXT_STEP = "no_next_step"
    IFOOD_CANCELLATION_PENDING = "ifood_cancellation_pending"
    IFOOD_SCHEDULE_BLOCKED = "ifood_schedule_blocked"
    # Agendado do iFood com a janela de entrega ainda por abrir: preparar pode,
    # sair para entrega não (o iFood reprova o despacho antes da janela).
    IFOOD_WINDOW_NOT_OPEN = "ifood_window_not_open"
    IFOOD_WAITING_PICKUP = "ifood_waiting_pickup"
    IFOOD_DELIVERY_UNKNOWN = "ifood_delivery_unknown"
    PAYMENT_NOT_CAPTURED = "payment_not_captured"
    DEVICE_UNAVAILABLE = "device_unavailable"
    # Encomenda para data futura: não dá pra iniciar o preparo antes do dia
    # (o pedido de sábado não vai pra cozinha na terça). Some sozinho na data.
    PREORDER_NOT_DUE = "preorder_not_due"
    # Fila de espera, ainda em fermata: o pão que este pedido espera NÃO EXISTE —
    # está na fornada que ainda não saiu. O card já trazia o selo "Na fila da
    # fornada", mas o botão de avançar continuava vivo ao lado dele, e avisar
    # sem barrar não é barreira: um toque mandava para o KDS uma separação
    # impossível de fazer. Some sozinho quando ``open_window`` chama o cliente.
    WAITLIST_FERMATA = "waitlist_fermata"
    # Entregue, com o entregador ainda devendo voltar (:func:`waits_for_courier`):
    # quem fecha é "Entregador voltou", e o pedido conclui sozinho em seguida.
    COURIER_NOT_BACK = "courier_not_back"


_ADVANCE_BLOCK_MESSAGES: dict[AdvanceBlock, str] = {
    AdvanceBlock.IFOOD_SCHEDULE_BLOCKED: "O horário de preparo do iFood ainda não permite avançar. Confira o agendamento deste pedido.",
    AdvanceBlock.IFOOD_WINDOW_NOT_OPEN: (
        "Pedido agendado no iFood: a saída para entrega só abre no início da janela que o cliente escolheu."
    ),
    AdvanceBlock.IFOOD_WAITING_PICKUP: "Aguardando o iFood confirmar a retirada pelo entregador.",
    AdvanceBlock.IFOOD_DELIVERY_UNKNOWN: "O iFood ainda não disse quem leva este pedido. Confira no app do iFood ou chame o gerente.",
    AdvanceBlock.DEVICE_UNAVAILABLE: "Nenhuma maquininha está disponível. Aguarde a devolução para despachar esta entrega.",
    AdvanceBlock.IFOOD_CANCELLATION_PENDING: "Cancelamento solicitado ao iFood. Aguardando confirmação.",
    AdvanceBlock.NO_NEXT_STEP: "Pedido não possui próxima etapa",
    # A frase serve os três degraus que o gate cobre (preparo, despacho e
    # entrega no balcão), então não fala de "preparo": o mesmo bloqueio aparece
    # quando a sacola ia sair pela porta.
    AdvanceBlock.PAYMENT_NOT_CAPTURED: (
        "Pagamento ainda não foi confirmado. O pedido só avança depois que o dinheiro entra."
    ),
    AdvanceBlock.PREORDER_NOT_DUE: (
        "Encomenda para uma data futura. O preparo abre no dia combinado."
    ),
    AdvanceBlock.WAITLIST_FERMATA: (
        "Reserva na fila de espera. O preparo abre quando o lote ficar pronto."
    ),
    AdvanceBlock.COURIER_NOT_BACK: (
        "Falta conferir o que o entregador traz de volta. Toque em Entregador voltou: o pedido conclui sozinho."
    ),
}

def find_order(ref: str) -> Order | None:
    """Return an order by public reference, if it exists."""
    return Order.objects.filter(ref=ref).first()


def recent_history(*, limit: int = 20) -> list[Order]:
    """Return recent closed orders for the operator history view."""
    return list(
        Order.objects.filter(
            status__in=(
                Order.Status.COMPLETED,
                Order.Status.DELIVERED,
                Order.Status.CANCELLED,
            )
        )
        .prefetch_related("items")
        .order_by("-updated_at")[:limit]
    )


def confirm_order(order: Order, *, actor: str, expected_revision: str | None = None) -> None:
    """Confirm a manually accepted order.

    Guard + transição rodam na MESMA transação com lock: o guard reavalia o
    status na linha travada, nunca na instância em memória, para não decidir
    sobre estado velho enquanto a auto-confirmação corre em paralelo.
    """
    from shopman.shop.lifecycle import ensure_confirmable, ensure_payment_captured

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if expected_revision is not None and operational_revision(locked) != expected_revision:
            raise OrderStateConflict("O pedido mudou. Confira os dados antes de aceitar.")
        if locked.status != Order.Status.NEW:
            raise OrderStateConflict(
                "Pedido não está mais aguardando confirmação "
                f"(status atual: {locked.get_status_display()})."
            )
        if ifood_cancellation.is_pending(locked):
            raise OrderStateConflict("Cancelamento solicitado ao iFood. Aguardando confirmação.")
        payment_service.lock_order_payment(locked)
        ensure_payment_captured(locked)
        ensure_confirmable(locked)
        # transition_status re-lê a mesma linha já travada nesta transação,
        # então o lock cobre do guard até o save.
        order.transition_status(Order.Status.ACCEPTED, actor=actor)


class CancellationReasonsUnavailable(Exception):
    """Provider reasons could not be verified; no local cancellation was applied."""


def cancellation_reasons(order: Order) -> list[dict]:
    if order.channel_ref != "ifood":
        return []
    from shopman.shop.services import ifood_callbacks

    external_ref = (order.external_ref or "").strip() or (order.data or {}).get("external_order_code", "")
    if not external_ref:
        raise CancellationReasonsUnavailable("Referência iFood ausente. Confira a integração deste pedido.")
    try:
        reasons = ifood_callbacks.fetch_cancellation_reasons(external_ref)
    except ifood_callbacks.IFoodCallbackError as exc:
        raise CancellationReasonsUnavailable("Não foi possível consultar os motivos do iFood. Tente consultar novamente.") from exc
    return [{"code": str(r["cancelCodeId"]), "description": r.get("description", "")} for r in reasons]


def _cancellation_identity(order: Order) -> tuple[str, str]:
    return order.channel_ref, (order.external_ref or "").strip() or (order.data or {}).get("external_order_code", "")


def _validate_operator_cancellation_code(order: Order, code: str) -> tuple[str, str]:
    # Read provider before opening a database transaction. The local command
    # remains distinct from marketplace acceptance; no external mutation here.
    if order.channel_ref == "ifood" and code not in {r["code"] for r in cancellation_reasons(order)}:
        raise OperatorRefusal("Escolha um motivo atualmente permitido pelo iFood para este pedido.")
    return _cancellation_identity(order)


def reject_order(
    order: Order,
    *,
    reason: str,
    actor: str,
    rejected_by: str,
    reason_key: str = "",
    internal_note: str = "",
    expected_revision: str | None = None,
    prepared_identity: tuple[str, str] | None = None,
) -> None:
    """Reject an order and queue the customer notification directive.

    ``reason_key`` é a chave da lista única de motivos (``services/cancel_reasons``),
    a MESMA do cancelar, em qualquer canal: o cliente lê o texto revisado dela no
    aviso ``order_rejected``. Obrigatória (``ValueError`` se ausente ou fora da
    lista do canal). No iFood, o ``cancellationCode`` sai dela
    (``ifood_callbacks.DEFAULT_REASON_CODES``) e vai em ``order.data`` para o
    handler do status. ``internal_note`` é a observação livre do operador e
    nunca vai ao cliente.

    Guard + cancelamento na MESMA transação com lock (ver ``OrderStateConflict``):
    ACCEPTED → CANCELLED é transição válida, então sem o guard na linha travada
    uma recusa atrasada cancelaria um pedido que o aceite automático acabou de
    aceitar.
    """
    from shopman.shop.services import cancel_reasons, ifood_callbacks

    problem = cancel_reasons.validation_message(reason_key, channel_ref=order.channel_ref)
    if problem:
        raise OperatorRefusal(problem)
    cancellation_code = ifood_callbacks.resolve_cancellation_code(reason_key) if order.channel_ref == "ifood" else ""
    reason_identity = prepared_identity if prepared_identity is not None else _validate_operator_cancellation_code(order, cancellation_code)
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if expected_revision is not None and operational_revision(locked) != expected_revision:
            raise OrderStateConflict("O pedido mudou. Confira os dados antes de recusar.")
        if _cancellation_identity(locked) != reason_identity:
            raise OrderStateConflict("A referência do pedido mudou. Consulte os motivos novamente.")
        if locked.status != Order.Status.NEW:
            raise OrderStateConflict(
                "Pedido não está mais aguardando confirmação "
                f"(status atual: {locked.get_status_display()})."
            )

        extra_data = {"rejected_by": rejected_by, "cancellation_reason_key": reason_key.strip()}
        if internal_note.strip():
            extra_data["cancellation_internal_note"] = internal_note.strip()
        if cancellation_code:
            extra_data["ifood_cancellation_code"] = cancellation_code
        cancel(
            locked,
            reason=reason,
            actor=actor,
            extra_data=extra_data,
        )
        from shopman.shop.services import notification

        if locked.status == Order.Status.CANCELLED:
            notification.send(locked, "order_rejected", reason=reason, rejected_by=rejected_by)
    logger.info("operator_reject order=%s reason=%s", order.ref, reason)


def next_status_for(order: Order) -> str:
    """O próximo status do "avançar" do operador, ou ``""``.

    O passo vem do ciclo do canal no Orderman (Constituição C6); daqui só sai o
    fato que é do orquestrador, se o pedido sai por entrega. O pedido novo não
    "avança": confirmá-lo é gesto próprio (``operator_accept``).
    """
    if order.status == Order.Status.NEW:
        return ""
    return order.next_status(dispatch=get_fulfillment_type(order) == "delivery")


def advance_block(order: Order, *, waitlist_state: str | None = None, payment_reads=None) -> AdvanceBlock:
    """Why advancing is blocked right now, as a code.

    Single source for the operator-advance gate: ``advance_order`` raises with
    the matching message, and a fila do operador lê o código para decidir se
    oferece a ação — a previsão e a regra nunca divergem.

    O gate de pagamento vale em TODA transição que entrega trabalho ou
    mercadoria, não só em ``ACCEPTED``: quem decide é ``payment_gate``, a mesma
    régua que a Saída do KDS consulta. Antes o pix/link não capturado era
    barrado no primeiro degrau e depois avançava à mão até ``DISPATCHED``.
    """
    if ifood_cancellation.is_pending(order):
        return AdvanceBlock.IFOOD_CANCELLATION_PENDING
    next_status = next_status_for(order)
    if not next_status:
        return AdvanceBlock.NO_NEXT_STEP
    if waits_for_courier(order):
        return AdvanceBlock.COURIER_NOT_BACK
    if payment_gate.payment_blocks_transition(
        order, current_status=order.status, target_status=next_status, payment_reads=payment_reads
    ):
        return AdvanceBlock.PAYMENT_NOT_CAPTURED
    if order.channel_ref == "ifood":
        from shopman.shop.services import ifood_schedule

        if ifood_schedule.block_reason(order):
            return AdvanceBlock.IFOOD_SCHEDULE_BLOCKED
        if next_status == Order.Status.DISPATCHED and ifood_schedule.dispatch_before_window(order):
            return AdvanceBlock.IFOOD_WINDOW_NOT_OPEN
        if next_status == Order.Status.DISPATCHED and not str(order.external_ref or "").upper().startswith("IFOOD-SIM-"):
            facts = (order.data or {}).get("ifood") or {}
            # O CON também prova a coleta: o iFood só conclui o que já saiu.
            if not (facts.get("remote_dispatched") or facts.get("remote_concluded")):
                delivered_by = str(facts.get("delivered_by") or "").upper()
                if delivered_by == "IFOOD":
                    return AdvanceBlock.IFOOD_WAITING_PICKUP
                if delivered_by != "MERCHANT":
                    return AdvanceBlock.IFOOD_DELIVERY_UNKNOWN
    if next_status == Order.Status.DISPATCHED:
        from shopman.shop.adapters import delivery_devices

        if partner_custody_asks(order, dispatching=True)["needs_machine"] and not delivery_devices.has_available(order):
            return AdvanceBlock.DEVICE_UNAVAILABLE
    if order.status == Order.Status.ACCEPTED and _preorder_not_due(order):
        return AdvanceBlock.PREORDER_NOT_DUE
    if order.status == Order.Status.ACCEPTED and _waiting_for_the_batch(order, state=waitlist_state):
        return AdvanceBlock.WAITLIST_FERMATA
    return AdvanceBlock.NONE


def gestor_advance_block(order: Order, *, waitlist_state: str | None = None, payment_reads=None) -> AdvanceBlock:
    """O bloqueio visto do Gestor: maquininha ocupada NÃO trava o botão de saída.

    No Gestor, o diálogo de saída resolve a falta de maquininha ali mesmo (diz
    onde elas estão e oferece "Entregador voltou"). A reserva continua exigida
    sob lock por ``delivery_devices.allocate``; o KDS segue com o bloqueio.
    """
    bloqueio = advance_block(order, waitlist_state=waitlist_state, payment_reads=payment_reads)
    return AdvanceBlock.NONE if bloqueio == AdvanceBlock.DEVICE_UNAVAILABLE else bloqueio


def advance_block_message(bloqueio: AdvanceBlock, order: Order | None = None) -> str:
    """A frase que o operador lê para um código de bloqueio.

    Com o pedido, a encomenda de data futura diz QUAL dia (#3164): "O preparo
    abre no dia combinado." sem o dia mandava o operador procurar a data.
    """
    if bloqueio == AdvanceBlock.PREORDER_NOT_DUE and order is not None:
        day = _preorder_day(order)
        if day:
            return f"Encomenda para {day}. O preparo abre nesse dia."
    return _ADVANCE_BLOCK_MESSAGES.get(bloqueio, "")


def _preorder_day(order: Order) -> str:
    """"22/11", o dia em que o preparo da encomenda abre; "" se não há data."""
    from django.utils import timezone

    from shopman.shop.services import ifood_schedule
    from shopman.shop.services.order_helpers import get_commitment_date

    day = None
    if ifood_schedule.is_scheduled(order):
        starts = ifood_schedule.preparation_start(order)
        day = timezone.localtime(starts).date() if starts is not None else None
    if day is None:
        day = get_commitment_date(order)
    return day.strftime("%d/%m") if day is not None else ""


def advance_block_reason(order: Order, *, waitlist_state: str | None = None, payment_reads=None) -> str:
    """A frase que o operador lê, ou '' se ``advance_order`` rodaria agora."""
    return advance_block_message(advance_block(order, waitlist_state=waitlist_state, payment_reads=payment_reads), order)


#: Depois destes estados a cozinha não responde mais pelo pedido.
_KITCHEN_FINISHED_STATUSES = frozenset({
    Order.Status.READY,
    Order.Status.DISPATCHED,
    Order.Status.DELIVERED,
    Order.Status.COMPLETED,
})


#: A permissão de quem EXPEDE (SUITE-UX §15: uma Saída só, no Gestor). Era a
#: permissão da Saída da Cozinha; quem a tem opera a coluna Saída do Gestor e
#: nada além (``expedite_refusal``). Espelho de ``backstage.permissions``.
EXPEDITE_PERMISSION = "backstage.operate_kds"

#: Para onde quem só expede leva o pedido pronto: Despachar (entrega) e
#: Entregar/Retirado (retirada).
EXPEDITE_TARGETS = frozenset({Order.Status.DISPATCHED, Order.Status.COMPLETED})

EXPEDITE_SCOPE_REASON = "Quem expede entrega e despacha o pedido pronto. Esta etapa é de quem gerencia pedidos."
EXPEDITE_CUSTODY_REASON = "Despachar com troco ou maquininha é de quem gerencia pedidos: chame quem gerencia."


def expedites_only(user) -> bool:
    """Expede, mas não gerencia pedidos (``shop.manage_orders``)."""
    return bool(
        user
        and user.is_active
        and user.is_staff
        and not user.has_perm("shop.manage_orders")
        and user.has_perm(EXPEDITE_PERMISSION)
    )


def dispatch_custody_question(order: Order) -> str:
    """O que o despacho deste pedido pergunta além do toque: ``machine``, ``change`` ou "".

    Maquininha (qual sai, custódia no pedido) e troco (quanto sai da gaveta,
    ``courier_out``) são perguntas que só quem gerencia pedidos responde. A
    Saída da Cozinha recusava as duas com "abra no Gestor"; no Gestor, quem só
    expede chama quem gerencia.
    """
    if get_fulfillment_type(order) != "delivery":
        return ""
    asks = partner_custody_asks(order, dispatching=True)
    if asks["needs_machine"]:
        return "machine"
    if asks["change_out_suggested_q"] > 0:
        return "change"
    return ""


def expedite_refusal(
    order: Order,
    *,
    target_status: str | None,
    change_out_q: int | None = None,
    equipment=None,
    trip_ref: str | None = None,
) -> str:
    """Por que quem só expede NÃO pode dar este passo; "" quando pode.

    Só o pedido pronto saindo (Despachar, Entregar/Retirado), sem troco, sem
    maquininha e sem juntar a outra saída. As outras réguas (pagamento, iFood,
    janela de desfazer) são as do Gestor e valem para todos.
    """
    if order.status != Order.Status.READY or target_status not in EXPEDITE_TARGETS:
        return EXPEDITE_SCOPE_REASON
    if change_out_q or equipment or trip_ref or (
        target_status == Order.Status.DISPATCHED and dispatch_custody_question(order)
    ):
        return EXPEDITE_CUSTODY_REASON
    return ""


@transaction.atomic
def advance_order(
    order: Order,
    *,
    actor: str,
    change_out_q: int | None = None,
    cash_shift=None,
    equipment: list[str] | None = None,
    expected_revision: str | None = None,
    target_status: str | None = None,
    expected_courier_id: str | None = None,
    trip_ref: str | None = None,
    undo_window: bool = False,
    handoff_token: str | None = None,
    expedite_only: bool = False,
    partner_collects: bool = False,
) -> str:
    """Advance an order through the operator lifecycle.

    ``partner_collects``: a coleta veio da corrida da TaOn (status ``E``). A
    casa não tem entregador próprio (decisão do dono, 13/10/2026) e a coleta
    despacha também com cobrança na porta: o que cobrar, em que forma e o troco
    para quanto já estão no pedido e foram na observação da corrida
    (``courier.door_charge_note``), e a coleta os registra em
    ``courier.door_charge``. Fato externo não inventa custódia: a coleta não
    lança troco da gaveta nem reserva maquininha, e grava
    ``dispatch.collector = "courier_partner"``. Troco da gaveta ou maquininha
    da casa que vão com o entregador da TaOn se registram despachando no
    Gestor antes da coleta (aí o pedido já saiu e a coleta é no-op).

    ``expedite_only``: quem toca só expede (``expedites_only``). A régua de
    ``expedite_refusal`` é aplicada aqui, sob o lock, na linha travada.

    ``undo_window``: o toque veio do Gestor ou da Saída da Cozinha. Entregar e
    Despachar (``order_undo.HANDOFF_TARGETS``) então NÃO gravam a transição:
    tudo é validado como se fosse gravar, o pedido de saída fica registrado
    em ``order.data["pending_handoff"]`` e a gravação acontece quando a janela
    de desfazer vence (``order_undo.commit_handoff``, que volta aqui com
    ``handoff_token``). Os outros chamadores (iFood, entregador, PDV, piloto
    de staging) gravam na hora, como sempre.

    ``trip_ref``: o pedido sai na MESMA saída de outro pedido já despachado
    (o entregador leva os dois). A saída é identificada pelo pedido que a abriu,
    e a maquininha que já está nela é compartilhada: pedido de cartão que entra
    numa saída com maquininha não reserva outra.

    No despacho de uma entrega paga em dinheiro, o troco que o entregador leva
    sai da gaveta AQUI (``courier_out`` no turno de quem despacha, mesma
    transação da transição). Quando o pedido pede troco (``change_for_q`` acima
    do total) o valor é obrigatório, zero incluído: é o servidor que exige, não
    a tela, porque uma gaveta desfalcada sem linha é exatamente o buraco.
    """
    # Custódia antes do agregado, compatível com o livro do caixa.
    if cash_shift is not None:
        type(cash_shift).objects.select_for_update().get(pk=cash_shift.pk)
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if expected_courier_id is not None and (order.data or {}).get("courier", {}).get("ride_ref") != expected_courier_id:
        raise OrderStateConflict("A corrida mudou. Confira a entrega atual.")
    from shopman.shop.services import order_undo

    pending = order_undo.pending_handoff(order)
    if pending and pending.get("token") != handoff_token:
        if undo_window and order_undo.handoff_window_open(order):
            # A saída já foi pedida e ainda pode ser desfeita: o mesmo toque
            # repetido (duas telas, replay) é a mesma saída; outro destino é
            # conflito, e quem quer outra coisa desfaz primeiro.
            if (target_status or pending.get("to_status")) == pending.get("to_status"):
                return str(pending.get("to_status"))
            raise OrderStateConflict("Este pedido está saindo. Desfaça a saída antes de outra ação.")
        # Janela vencida (o worker ainda não passou) ou fato de fora (iFood,
        # entregador): a saída tocada é gravada agora, e só então este avanço
        # segue. O fato externo não espera o desfazer de uma tela.
        forced = not undo_window and order_undo.handoff_window_open(order)
        settled = order_undo.settle_pending_handoff(order, force=not undo_window)
        order.refresh_from_db()
        if forced and settled and (target_status is None or target_status == settled):
            # O fato de fora pedia exatamente o passo que a tela já tinha
            # tocado: ele está gravado, e avançar de novo pularia um degrau.
            return settled
    if expected_revision is not None and expected_revision != operational_revision(order):
        raise OrderStateConflict("O pedido mudou. Confira o estado atualizado antes de continuar.")
    if target_status is not None and target_status != next_status_for(order):
        raise OrderStateConflict("A etapa solicitada não é mais a próxima ação deste pedido.")
    if expedite_only:
        refusal = expedite_refusal(
            order,
            target_status=target_status or next_status_for(order),
            change_out_q=change_out_q,
            equipment=equipment,
            trip_ref=trip_ref,
        )
        if refusal:
            raise OperatorRefusal(refusal)
    payment_service.lock_order_payment(order)
    # A maquininha é decidida abaixo, sob lock (reserva ou saída compartilhada).
    bloqueio = gestor_advance_block(order)
    if bloqueio == AdvanceBlock.IFOOD_WINDOW_NOT_OPEN and partner_collects:
        # A coleta da TaOn é fato físico: a sacola já saiu. A trava da janela é
        # do gesto do operador; recusar o fato só deixaria o pedido "pronto"
        # com o entregador na rua.
        bloqueio = AdvanceBlock.NONE
    blocked = advance_block_message(bloqueio, order)
    if blocked:
        raise OperatorRefusal(blocked)
    next_status = next_status_for(order)

    dispatching = next_status == Order.Status.DISPATCHED and get_fulfillment_type(order) == "delivery"
    change_out = 0
    partner_dispatch = dispatching and partner_collects
    if partner_dispatch:
        taken, trip, device_fields = [], "", {}
    elif dispatching:
        asks = partner_custody_asks(order, dispatching=True)
        if asks["recorded"]:
            # O troco já saiu da gaveta na chamada do entregador: lançar de novo
            # tiraria o mesmo dinheiro duas vezes.
            change_out_q = None
            if not asks["needs_machine"]:
                equipment = None
        suggested_q = asks["change_out_suggested_q"]
        if change_out_q is None and suggested_q > 0:
            raise ChangeOutRequired(suggested_q)
        change_out = int(change_out_q or 0)
        if change_out < 0:
            raise OperatorRefusal("O troco levado não pode ser negativo.")
        if change_out > 0 and (cash_shift is None or not getattr(cash_shift, "is_open", False)):
            raise OperatorRefusal("Abra um turno de caixa para o entregador levar troco da gaveta.")
        from shopman.shop.adapters import delivery_devices

        # A maquininha separada na chamada já está com este pedido: nada a reservar.
        machine_out = asks["recorded"] and not asks["needs_machine"]
        if machine_out and equipment_custody(order).pending:
            # Ela saiu na corrida deste pedido: entrar na saída de outro poria duas
            # maquininhas numa volta só, e a tela mostraria uma.
            trip_ref = None

        if hold_seconds := _handoff_hold_seconds(order, next_status, undo_window=undo_window, handoff_token=handoff_token):
            # Valida o que a gravação vai exigir (saída aberta, maquininha
            # prevista), sem reservar nada: a reserva é da gravação.
            open_trip = _open_trip(trip_ref, order) if trip_ref else ""
            joins_machine = bool(open_trip and trip_machine(open_trip)) and (
                asks["needs_machine"]
                or any(str(ref).startswith(delivery_devices.reference_prefix()) for ref in (equipment or []))
            )
            if not joins_machine and not machine_out:
                _clean_equipment(order, equipment)
            order_undo.request_handoff(
                order, to_status=next_status, actor=actor, seconds=hold_seconds,
                change_out_q=change_out_q, cash_shift=cash_shift, equipment=equipment, trip_ref=trip_ref,
            )
            return next_status

        trip = _open_trip(trip_ref, order) if trip_ref else ""
        shared = trip_machine(trip) if trip else None
        wants_machine = asks["needs_machine"] or any(
            str(ref).startswith(delivery_devices.reference_prefix()) for ref in (equipment or []))
        if machine_out:
            taken, device_fields = [], {}
        elif shared and wants_machine:
            # A maquininha já está nesta saída: o pedido entra nela, sem reserva nova.
            taken, device_fields = ["card_machine"], shared
        else:
            taken = _clean_equipment(order, equipment)
            device = delivery_devices.allocate(order, taken, allowed=equipment_options(order.channel_ref or ""))
            device_fields = {"device_ref": str(device.ref), "device_label": device.label} if device else {}
            if device:
                taken = [ref for ref in taken if not ref.startswith(delivery_devices.reference_prefix())] + ["card_machine"]
    else:
        taken, trip, device_fields = [], "", {}
        if hold_seconds := _handoff_hold_seconds(order, next_status, undo_window=undo_window, handoff_token=handoff_token):
            order_undo.request_handoff(order, to_status=next_status, actor=actor, seconds=hold_seconds)
            return next_status

    current_status = order.status
    with transaction.atomic():
        if handoff_token:
            order_undo._drop_pending(order)
        if order.status == Order.Status.READY:
            # Saindo do pronto com a janela do pronto automático aberta: o
            # aviso de pronto sai agora, antes do aviso da saída.
            order_undo.release_ready_hold(order)
        if partner_dispatch:
            # Coleta da TaOn sem custódia registrada no Gestor: nada de gaveta
            # nem de maquininha lançado por fato externo. Gravado ANTES da
            # transição, que é o que a trava de maquininha (``guard_dispatch``)
            # consulta.
            data = dict(order.data or {})
            data["dispatch"] = {
                **dict(data.get("dispatch") or {}),
                "collector": "courier_partner",
                "collector_at": timezone_now_iso(),
            }
            order.data = data
            order.save(update_fields=["data", "updated_at"])
        if taken or trip:
            # Custódia da maquininha: o despacho registra o que saiu;
            # "onde está agora" é derivado (saiu e ainda não voltou). Não é
            # dinheiro, então não vai ao livro do caixa.
            data = dict(order.data or {})
            data["dispatch"] = {
                **{
                    k: v for k, v in dict(data.get("dispatch") or {}).items()
                    if not (taken and k in ("equipment_back_at", "equipment_back_by"))
                },
                **({"trip_ref": trip} if trip else {}),
                **({
                    "equipment": taken,
                    **device_fields,
                    "equipment_out_at": timezone_now_iso(),
                    "equipment_out_by": actor,
                } if taken else {}),
            }
            order.data = data
            order.save(update_fields=["data", "updated_at"])
        _sync_delivery_fulfillment(order, next_status)
        # A mercadoria está saindo AGORA: se a NFC-e não está autorizada, grita
        # (alerta por pedido) — sem barrar. Dentro da transação de propósito: se
        # a transição não acontecer, o aviso dela também não fica.
        fiscal_service.alert_handoff_without_nfce(order, target_status=next_status)
        # Conferência de sacolas pela metade: o mesmo grito sem portão.
        from shopman.shop.services import volume_check

        volume_check.alert_if_unchecked(order, target_status=next_status)
        if next_status == Order.Status.PREPARING:
            # "Iniciar preparo" no Gestor é atalho do MESMO ato da Cozinha
            # (decisão do dono, 06/11/2026): inicia os tickets que esperam no
            # posto, e é o início deles que põe o pedido em preparo. Pedido sem
            # item de cozinha não tem ticket e segue pela transição abaixo.
            from shopman.shop import lifecycle
            from shopman.shop.services import kds as kds_service

            # Encomenda do dia que ainda não chegou à Cozinha (a hora dela é
            # hora combinada − preparo − antecedência): o "Iniciar" antecipa a
            # chegada, para o preparo nascer com ticket e baixa.
            if lifecycle.release_preorder_now(order):
                order.refresh_from_db()
            if kds_service.start_order_tickets(order, actor=actor):
                order.refresh_from_db()
        # O início dos tickets já deu o passo, e o que ele disparou pode ter
        # levado o pedido adiante: a transição avisa o ``order_changed``, e a
        # reconciliação do iFood aplica ali o que o iFood já disse (o entregador
        # coletou, o cliente recebeu). Regravar o passo voltaria o pedido:
        # "dispatched → preparing" derrubava o gesto inteiro (IFOOD-261205-2013,
        # 17/12/2026). Só grava quem ainda está onde o gesto o encontrou.
        if order.status == current_status:
            order.transition_status(next_status, actor=actor)
        if next_status in _KITCHEN_FINISHED_STATUSES:
            # "Marcar pronto" por fora do KDS: quem avançou afirmou que a cozinha
            # terminou. Ticket que ficasse aberto penduraria o pedido na grade
            # das estações e na Saída depois de a sacola ter saído. Na mesma
            # transação: se a transição não acontece, os tickets também não.
            from shopman.shop.services import kds as kds_service

            kds_service.close_open_tickets(order, actor=actor)
        if change_out > 0:
            from shopman.cashman import services as cash_ledger

            cash_ledger.record(
                "courier_out",
                shift=cash_shift,
                operator=_user_for_actor(actor) or cash_shift.opened_by,
                amount_q=-change_out,
                order_ref=order.ref,
                payload={
                    "change_for_q": change_for_q(order),
                    "suggested_q": change_out_suggested_q(order),
                    "dispatched_by": actor,
                },
            )
    if dispatching:
        schedule_delivery_auto_complete(order)
    return next_status


def _handoff_hold_seconds(order: Order, next_status: str, *, undo_window: bool, handoff_token: str | None) -> int:
    """Segundos da janela de desfazer deste toque, ou 0 quando grava na hora."""
    from shopman.shop.services import order_undo

    if not undo_window or handoff_token or next_status not in order_undo.HANDOFF_TARGETS:
        return 0
    return order_undo.handoff_undo_seconds(order)


# ── Troco da entrega: o que a loja coletou e o que o livro diz ─────────────


@dataclass(frozen=True)
class CourierChange:
    """O troco de uma entrega, visto do livro: saiu quanto, voltou quanto.

    ``suggested_q`` é o que a loja coletou (``change_for_q − total``), enquanto
    o dinheiro da entrega não foi acertado; ``out_q`` é o que de fato saiu com o
    entregador (``courier_out``); ``back_q`` é o que voltou (``courier_in``),
    ``None`` enquanto o acerto não fechou o ciclo.

    O ciclo fecha em ``out_q``: o entregador troca as notas com o cliente e
    devolve o que levou. ``back_q`` menor do que ``out_q`` é falta, não uso.
    """

    suggested_q: int = 0
    out_q: int = 0
    back_q: int | None = None

    @property
    def pending(self) -> bool:
        """Saiu e ainda não voltou (nem "voltou zero")."""
        return self.out_q > 0 and self.back_q is None


# ── Maquininha que sai com o entregador ───────────────────────────────────


def equipment_options(channel_ref: str, *, channel_config=None) -> list[str]:
    """As maquininhas que o canal permite levar no despacho (``fulfillment.equipment``)."""
    from shopman.shop.config import ChannelConfig

    config = channel_config if channel_config is not None else ChannelConfig.for_channel(channel_ref)
    return [str(ref) for ref in (config.fulfillment.equipment or [])]


def _clean_equipment(order: Order, equipment) -> list[str]:
    wanted = [str(ref).strip() for ref in (equipment or []) if str(ref).strip()]
    from shopman.shop.adapters.delivery_devices import needs_card_machine, reference_prefix

    PREFIX = reference_prefix()

    if needs_card_machine(order) and not any(ref.startswith(PREFIX) for ref in wanted):
        raise OperatorRefusal("Selecione a maquininha disponível no despacho do Gestor; se não houver, aguarde a devolução.")
    if not wanted:
        return []
    allowed = equipment_options(order.channel_ref or "")
    unknown = [ref for ref in wanted if ref not in allowed and not (ref.startswith(PREFIX) and "card_machine" in allowed)]
    if unknown:
        raise OperatorRefusal(f"Maquininha não prevista para este canal: {', '.join(unknown)}.")
    return list(dict.fromkeys(wanted))


@dataclass(frozen=True)
class EquipmentCustody:
    """O que saiu com o entregador e se já voltou."""

    equipment: tuple[str, ...] = ()
    out_at: str = ""
    out_by: str = ""
    back_at: str = ""
    back_by: str = ""

    @property
    def pending(self) -> bool:
        return bool(self.equipment) and not self.back_at


def equipment_custody(order: Order) -> EquipmentCustody:
    dispatch = (order.data or {}).get("dispatch") or {}
    return EquipmentCustody(
        equipment=tuple(str(ref) for ref in (dispatch.get("equipment") or [])),
        out_at=str(dispatch.get("equipment_out_at") or ""),
        out_by=str(dispatch.get("equipment_out_by") or ""),
        back_at=str(dispatch.get("equipment_back_at") or ""),
        back_by=str(dispatch.get("equipment_back_by") or ""),
    )


@transaction.atomic
def mark_equipment_returned(order: Order, *, actor: str, expected_revision: str | None = None) -> EquipmentCustody:
    """O entregador devolveu a maquininha: fecha a custódia no pedido que o levou.

    A maquininha é UMA por saída: quando ela voltou, voltou para todos os
    pedidos da mesma saída (``dispatch.trip_ref``), e a custódia fecha em todos.
    """
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if expected_revision is not None and operational_revision(order, field="equipment") != expected_revision:
        raise OrderStateConflict("A maquininha deste pedido mudou em outra tela. Atualize e confira antes de registrar a volta.")
    custody = equipment_custody(order)
    if not custody.equipment:
        raise OperatorRefusal("Este pedido não levou maquininha.")
    if custody.back_at:
        raise OperatorRefusal("A maquininha deste pedido já voltou.")
    from shopman.shop.adapters.delivery_devices import release

    device_ref = ((order.data or {}).get("dispatch") or {}).get("device_ref")
    same_machine = [order] + [
        member for member in _locked_trip_members(order) if member.pk != order.pk and equipment_custody(member).pending
        and ((member.data or {}).get("dispatch") or {}).get("device_ref") == device_ref
    ] if device_ref else [order]
    # Quem segura a maquininha libera por último: os que a compartilham não têm vínculo próprio.
    for member in sorted(same_machine, key=lambda m: _holds_device(m)):
        release(member)
        _stamp_equipment_back(member, actor=actor)
    for member in same_machine:
        _conclude_if_closed(member, actor=actor)
    return equipment_custody(order)


def _machine_heir(order: Order) -> Order | None:
    """Outro pedido da mesma saída que leva a MESMA maquininha e ainda não a devolveu."""
    device_ref = ((order.data or {}).get("dispatch") or {}).get("device_ref")
    if not device_ref:
        return None
    for member in _locked_trip_members(order):
        if member.pk == order.pk or member.status == Order.Status.CANCELLED:
            continue
        if ((member.data or {}).get("dispatch") or {}).get("device_ref") == device_ref and equipment_custody(member).pending:
            return member
    return None


def _hand_machine_over(order: Order, heir: Order) -> None:
    """O vínculo da maquininha passa de ``order`` para ``heir`` (a corrida segue com ela)."""
    from shopman.shop.adapters import delivery_devices

    delivery_devices.hand_over(order, heir)


def _holds_device(order: Order) -> bool:
    from shopman.shop.adapters.delivery_devices import holds_device

    return holds_device(order)


def _stamp_equipment_back(order: Order, *, actor: str) -> None:
    custody = equipment_custody(order)
    data = dict(order.data or {})
    data["dispatch"] = {
        **dict(data.get("dispatch") or {}),
        "equipment_back_at": timezone_now_iso(),
        "equipment_back_by": actor,
    }
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    order.emit_event(event_type="equipment_returned", actor=actor, payload={"equipment": list(custody.equipment)})
    # A maquininha voltou: "maquininha fora há 2 h" deixa de ser verdade.
    from shopman.shop.handlers.alert_resolution import resolve_on_commit

    resolve_on_commit(order.ref, ("card_machine_overdue",), actor=f"equipment-back:{actor}")


# ── A saída: um entregador, uma maquininha, um ou mais pedidos ───────────


def machine_phrase(label: str) -> str:
    """"maquininha Azul" (ou "maquininha", sem identificação), em minúscula para meio de frase."""
    label = str(label or "").strip()
    if not label:
        return "maquininha"
    if label.lower().startswith("maquininha"):
        return label[0].lower() + label[1:]
    return f"maquininha {label}"


def short_ref(ref: str) -> str:
    """O final do ref, que é o nome do pedido no dia (``NB-260925-A47`` → ``A47``).

    É o que o card mostra em destaque, o que o balcão fala e o que a mensagem ao
    cliente usa: uma régua só, para operador e cliente verem o mesmo código. É único
    no dia entre os canais (``orderman.ids.generate_order_ref``). O ref completo
    continua sendo o identificador (link, impresso).
    """
    return str(ref).rsplit("-", 1)[-1]


def trip_id(order: Order) -> str:
    """A saída deste pedido: o ref do pedido que a abriu (ele mesmo, se saiu sozinho)."""
    return str(((order.data or {}).get("dispatch") or {}).get("trip_ref") or order.ref)


def trip_members(order: Order, *, among: list[Order] | None = None) -> list[Order]:
    """Os pedidos que saíram juntos com este (inclui ele), na ordem de criação.

    ``among``: os pedidos já lidos em lote (:func:`trip_members_for`); com ele a
    leitura não vai ao banco, para a tela não pagar uma consulta por pedido.
    """
    from django.db.models import Q

    tid = trip_id(order)
    if among is None:
        members = list(Order.objects.filter(Q(ref=tid) | Q(data__dispatch__trip_ref=tid)).order_by("pk"))
    else:
        members = sorted(
            (m for m in among if m.ref == tid or ((m.data or {}).get("dispatch") or {}).get("trip_ref") == tid),
            key=lambda m: m.pk,
        )
    return members if any(m.pk == order.pk for m in members) else [order, *members]


def trip_members_for(orders) -> list[Order]:
    """Todos os pedidos das saídas destes, numa consulta só (o ``among`` de :func:`trip_members`)."""
    from django.db.models import Q

    tids = sorted({trip_id(order) for order in orders})
    if not tids:
        return []
    return list(Order.objects.filter(Q(ref__in=tids) | Q(data__dispatch__trip_ref__in=tids)).order_by("pk"))


def _locked_trip_members(order: Order) -> list[Order]:
    members = trip_members(order)
    locked = list(Order.objects.select_for_update().filter(pk__in=[m.pk for m in members]).order_by("pk"))
    return locked


def _open_trip(trip_ref: str, order: Order) -> str:
    """Valida que a saída de ``trip_ref`` ainda está na rua e devolve o id dela."""
    anchor = Order.objects.filter(ref=str(trip_ref)).first()
    if (
        anchor is None or anchor.pk == order.pk or trip_id(anchor) != anchor.ref
        or get_fulfillment_type(anchor) != "delivery"
        or anchor.status not in (Order.Status.DISPATCHED, Order.Status.DELIVERED)
        or ((anchor.data or {}).get("dispatch") or {}).get("courier_back_at")
    ):
        raise OperatorRefusal(f"A saída do pedido {trip_ref} não está mais na rua. Despache este pedido numa saída nova.")
    return anchor.ref


def trip_machine(tid: str) -> dict | None:
    """A maquininha identificada que está na rua com esta saída, se houver."""
    from django.db.models import Q

    for member in Order.objects.filter(Q(ref=tid) | Q(data__dispatch__trip_ref=tid)).order_by("pk"):
        dispatch = (member.data or {}).get("dispatch") or {}
        if dispatch.get("device_ref") and equipment_custody(member).pending:
            return {"device_ref": str(dispatch["device_ref"]), "device_label": str(dispatch.get("device_label") or "")}
    return None


def owes_at_door(order: Order) -> bool:
    """O cliente combinou pagar na porta e ainda falta receber (``payment.owed_q``)."""
    collection = ((order.data or {}).get("payment") or {}).get("collection")
    return collection == "on_delivery" and payment_service.owed_q(order) != 0


def must_come_back(order: Order) -> bool:
    """O entregador tem algo a devolver por este pedido: maquininha, dinheiro ou troco."""
    return equipment_custody(order).pending or owes_at_door(order) or courier_change(order).pending


def _trip_open(order: Order) -> bool:
    return (
        get_fulfillment_type(order) == "delivery"
        and order.status in (Order.Status.DISPATCHED, Order.Status.DELIVERED)
        and not ((order.data or {}).get("dispatch") or {}).get("courier_back_at")
    )


def waits_for_courier(order: Order) -> bool:
    """Entregue, mas a saída não fechou: o pedido ainda não conclui (DEV-2026-1720).

    A régua única da conclusão, à mão (``advance_block``) e automática
    (``lifecycle._complete_after_handoff``, fatos do iFood). Vale exatamente
    enquanto "Entregador voltou" existe para este pedido, então nada espera sem
    o gesto que resolve. O pedido pago que saiu junto não espera o do lado.
    Vale também para a corrida que acabou com o pagamento da porta por conferir:
    o pedido segue na rua até a conferência (:func:`delivered_waits_for_check`).
    """
    if not _trip_open(order):
        return False
    if order.status == Order.Status.DELIVERED:
        return must_come_back(order)
    return _ride_finished(order) and delivered_waits_for_check(order)


def _ride_finished(order: Order) -> bool:
    return ((order.data or {}).get("courier") or {}).get("status") == "F"


def delivered_waits_for_check(order: Order) -> bool:
    """Com pagamento na porta, "entregue" espera a loja conferir ou o cliente dizer "Recebi".

    O fim da corrida não diz se o cliente recebeu: o entregador pode estar voltando
    com a sacola (dono, 28/12/2026). O iFood avisa o cliente dele.
    """
    return order.channel_ref != "ifood" and owes_at_door(order)


def _conclude_if_closed(order: Order, *, actor: str) -> None:
    """O último gesto da volta (dinheiro, troco ou maquininha) conclui o pedido entregue."""
    order.refresh_from_db()
    if _ride_finished(order):
        # A corrida já tinha acabado e só faltava conferir o pagamento.
        confirm_received(order, actor=actor)
        order.refresh_from_db()
    if order.status == Order.Status.DELIVERED and advance_block(order) == AdvanceBlock.NONE:
        advance_order(order, actor=actor)


def courier_return_members(order: Order, *, among: list[Order] | None = None) -> list[Order]:
    """Os pedidos que "Entregador voltou" fecha a partir deste; vazio se não há o que voltar.

    ``among``: os pedidos das saídas já lidos em lote (:func:`trip_members_for`).
    """
    def return_open(member: Order) -> bool:
        # O cancelamento posterior à coleta não transforma a venda em
        # recebimento. O troco e a maquininha que já saíram, porém, continuam
        # sendo custódia física da loja e precisam fechar o ciclo.
        return _trip_open(member) or (
            member.status == Order.Status.CANCELLED
            and (courier_change(member).pending or equipment_custody(member).pending)
            and not ((member.data or {}).get("dispatch") or {}).get("courier_back_at")
        )

    if not return_open(order):
        return []
    members = [m for m in trip_members(order, among=among) if return_open(m)]
    return members if any(
        must_come_back(m) if m.status != Order.Status.CANCELLED else return_open(m)
        for m in members
    ) else []


def trip_revision(order: Order) -> str:
    from shopman.shop.services.remote_mutations import mutation_fingerprint

    return mutation_fingerprint({"version": 1, "trip": trip_id(order), "members": [
        [m.ref, m.status, (m.data or {}).get("payment"), (m.data or {}).get("dispatch")] for m in trip_members(order)]})


@dataclass(frozen=True)
class CourierReturn:
    """O que a mão do operador deve receber quando o entregador volta."""

    orders: tuple[str, ...] = ()
    machine: str = ""
    cash_q: int = 0
    cash_parts: tuple[tuple[str, int], ...] = ()  # (pedido, venda em espécie)
    #: (pedido, forma, valor) do cartão que "Entregador voltou" vai registrar como recebido.
    card_parts: tuple[tuple[str, str, int], ...] = ()
    #: (pedido, forma, valor) de tudo o que se registra na porta, como combinado.
    door: tuple[tuple[str, str, int], ...] = ()
    change_q: int = 0


def courier_return(order: Order) -> CourierReturn:
    members = courier_return_members(order)
    if not members:
        return CourierReturn()
    machine = ""
    for member in members:
        custody = equipment_custody(member)
        if custody.pending:
            label = str(((member.data or {}).get("dispatch") or {}).get("device_label") or "")
            machine = machine or label or "maquininha"
    door = [
        (m.ref, method, amount)
        for m in members if m.status != Order.Status.CANCELLED
        for method, amount in payment_service.registers_at_door(m).lines
    ]
    parts = tuple((ref, amount) for ref, method, amount in door if method in {"cash", "mixed"})
    change_q = sum(courier_change(m).out_q for m in members if courier_change(m).pending)
    return CourierReturn(
        orders=tuple(m.ref for m in members), machine=machine,
        cash_q=sum(q for _, q in parts) + change_q, cash_parts=parts, change_q=change_q,
        card_parts=tuple(part for part in door if part[1] in {"credit", "debit"}), door=tuple(door),
    )


def not_received_block(order: Order) -> str:
    """Por que "o cliente não recebeu" não fecha este pedido na volta ("" quando fecha).

    Vale enquanto falta receber (``payment.owed_q``). Sem nada a receber, o caminho é a
    devolução, que diz antes quanto volta ao cliente.
    """
    if order.channel_ref == "ifood":
        return "Pedido do iFood: a devolução é feita no portal do iFood."
    if order.status not in (Order.Status.DISPATCHED, Order.Status.DELIVERED):
        return f"O pedido {short_ref(order.ref)} não está mais na rua."
    owed = payment_service.owed_q(order)
    if owed is None:
        return f"Não deu para ler o que já foi pago no pedido {short_ref(order.ref)}. Tente de novo."
    if payment_service.account_debt_settled(order):
        return f"A conta do pedido {short_ref(order.ref)} já foi acertada: a devolução dele é com o Dono."
    if not owed:
        first = (
            'Toque em "Entregador voltou" e depois registre' if must_come_back(order)
            else "Marque como entregue e depois registre" if order.status == Order.Status.DISPATCHED
            else "Registre"
        )
        return f"O pedido {short_ref(order.ref)} não tem nada a receber. {first} a devolução dele."
    return ""


@transaction.atomic
def courier_returned(
    order: Order, *, actor: str, cash_shift=None, expected_revision: str | None = None,
    not_received: Mapping[str, str] | None = None, paid_with: Mapping[str, str] | None = None, approved_by: str = "",
) -> list[str]:
    """"Entregador voltou": fecha a saída inteira num gesto só.

    Para cada pedido da saída: entregue (se ainda estava na rua), pagamento da
    porta acertado com o troco integral de volta (``settle_delivery_cash``),
    maquininha devolvida (``mark_equipment_returned``) e pedido concluído
    quando nada mais o segura. Diferença de valor não passa por aqui: é o
    acerto à mão, no pedido.

    ``paid_with`` (``{ref: forma}``): quem pagou na porta em outra forma, inteiro
    nela; os outros entram como combinado.

    ``not_received`` (``{ref: motivo}``): os que voltaram com a sacola (cliente
    ausente ou que recusou). O troco e a maquininha voltam como nos outros, a
    venda não é registrada e o pedido vai a devolvido pela devolução total de
    sempre, com o motivo e quem assinou.
    """
    if cash_shift is not None:
        type(cash_shift).objects.select_for_update().get(pk=cash_shift.pk)
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if expected_revision is not None and trip_revision(order) != expected_revision:
        raise OrderStateConflict("A saída mudou. Confira o que voltou antes de fechar.")
    reasons = {ref: str(why).strip() for ref, why in (not_received or {}).items()}
    paid_with = dict(paid_with or {})
    came_back = set(reasons)
    trip = {}
    if came_back or paid_with:
        # Antes de olhar o que falta voltar: o pedido já pago não segura a saída, e
        # quem o marcou precisa ler o caminho dele, não "já foi fechada".
        trip = {m.ref: m for m in _locked_trip_members(order)}
        if (came_back | paid_with.keys()) - trip.keys():
            raise OrderStateConflict("A saída mudou. Confira o que voltou antes de fechar.")
        if not all(reasons.values()):
            raise OperatorRefusal("Diga por que o cliente não recebeu.")
        for ref in sorted(paid_with):
            if ref in came_back or not owes_at_door(trip[ref]):
                raise OperatorRefusal(f"O pedido {short_ref(ref)} não tem pagamento a registrar na porta.")
        for ref in sorted(came_back):
            if blocked := not_received_block(trip[ref]):
                raise OperatorRefusal(blocked)
    members = courier_return_members(order) or [m for m in trip.values() if _trip_open(m)]
    if not members or came_back - {m.ref for m in members}:
        raise OperatorRefusal("Esta saída já foi fechada.")
    _locked_trip_members(order)
    closed = []
    for member in members:
        member.refresh_from_db()
        if member.ref not in came_back and member.status == Order.Status.DISPATCHED and not waits_for_courier(member):
            advance_order(member, actor=actor)
            member.refresh_from_db()
        change = courier_change(member)
        if member.ref not in came_back and member.status != Order.Status.CANCELLED and payment_service.owed_q(member) != 0:
            other = paid_with.get(member.ref)
            settle_delivery_cash(member, cash_shift=cash_shift, actor=actor,
                                 change_back_q=change.out_q if change.pending else None,
                                 tenders=[{"method": other, "amount_q": payment_service.balance_due_q(member)}] if other else None)
        else:
            # Venda cancelada ou não recebida não entra no caixa e a já paga (na casa
            # ou no iFood) não tem o que receber. O troco que saiu volta em todas,
            # como ``courier_in`` ligado à saída original.
            if change.pending:
                if cash_shift is None or not getattr(cash_shift, "is_open", False):
                    raise OperatorRefusal("Abra um turno de caixa para receber o troco que voltou.")
                from shopman.cashman import services as cash_ledger
                from shopman.cashman.models import Entry

                courier_out = Entry.objects.filter(
                    kind=Entry.Kind.COURIER_OUT, order_ref=member.ref,
                ).order_by("-id").first()
                receiver = _user_for_actor(actor) or cash_shift.opened_by
                cash_ledger.record(
                    Entry.Kind.COURIER_IN,
                    shift=cash_shift,
                    operator=receiver,
                    amount_q=change.out_q,
                    order_ref=member.ref,
                    parent=(
                        courier_out
                        if courier_out is not None and courier_out.shift_id == cash_shift.pk
                        else None
                    ),
                    payload={
                        "courier_out_id": courier_out.pk if courier_out else None,
                        "settled_by": actor,
                        "cancelled_after_collection": member.status == Order.Status.CANCELLED,
                    },
                )
        member.refresh_from_db()
        if equipment_custody(member).pending:
            mark_equipment_returned(member, actor=actor)
            member.refresh_from_db()
        data = dict(member.data or {})
        data["dispatch"] = {**dict(data.get("dispatch") or {}), "courier_back_at": timezone_now_iso(), "courier_back_by": actor}
        member.data = data
        member.save(update_fields=["data", "updated_at"])
        if member.ref in came_back:
            from shopman.shop.handlers.returns import ReturnService

            result = ReturnService.return_everything(member, reason=reasons[member.ref], actor=actor, approved_by=approved_by)
            if not result.success:
                raise OperatorRefusal(result.error or "Não foi possível registrar a devolução.")
        else:
            _conclude_if_closed(member, actor=actor)
        closed.append(member.ref)
    return closed


def equipment_out(*, channel_ref: str | None = None) -> list[tuple[str, Order]]:
    """Onde está cada maquininha agora: ``(ref, pedido)`` dos pedidos que o levaram e ainda não devolveram."""
    qs = Order.objects.filter(data__dispatch__has_key="equipment").exclude(data__dispatch__has_key="equipment_back_at")
    if channel_ref:
        qs = qs.filter(channel_ref=channel_ref)
    out: list[tuple[str, Order]] = []
    for order in qs.order_by("-created_at"):
        for ref in equipment_custody(order).equipment:
            out.append((ref, order))
    return out


def change_for_q(order: Order) -> int:
    payment = (order.data or {}).get("payment") or {}
    try:
        return max(0, int(payment.get("change_for_q") or 0))
    except (TypeError, ValueError):
        # O troco pedido não se lê: o entregador sai sem troco.
        logger.warning("operator_orders.change_for_unreadable order=%s", order.ref)
        return 0


def cash_due_on_delivery_q(order: Order) -> int:
    """Quanto desta entrega o entregador recebe em ESPÉCIE, em centavos.

    Antes do acerto, a parte em dinheiro de ``payment.leaves_with_courier``.
    Depois dele, o que as linhas em
    dinheiro registraram: quem conta a volta do entregador ainda pergunta.
    """
    payment = (order.data or {}).get("payment") or {}
    if payment.get("cod_settled_at") and payment.get("collection") == "on_delivery":
        return sum(int(t.get("amount_q") or 0) for t in payment.get("tenders") or [] if t.get("method") == "cash")
    return sum(amount for method, amount in payment_service.leaves_with_courier(order) if method in {"cash", "mixed"})


def card_due_on_delivery_q(order: Order) -> int:
    """Quanto desta entrega o entregador cobra no CARTÃO (maquininha), em centavos."""
    return sum(amount for method, amount in payment_service.leaves_with_courier(order) if method in {"credit", "debit"})


def change_out_suggested_q(order: Order) -> int:
    """Quanto de troco a loja sugere que o entregador leve: ``change_for_q − parcela em dinheiro``.

    Só enquanto é entrega em dinheiro na porta ainda não acertada; zero quando o
    cliente não pediu troco, pediu abaixo do total (erro de digitação) ou o
    dinheiro já entrou.
    """
    payment = (order.data or {}).get("payment") or {}
    if payment.get("cod_settled_at"):
        return 0
    cash_due = cash_due_on_delivery_q(order)
    if cash_due <= 0:
        return 0
    return max(0, change_for_q(order) - cash_due)


def partner_custody_asks(order: Order, *, dispatching: bool = False) -> dict:
    """O que a chamada do entregador da TaOn pergunta antes de abrir a corrida.

    ``change_out_suggested_q``: o troco que sai da gaveta (zero: não pergunta).
    ``needs_machine``: a cobrança na porta é no cartão e a maquininha da casa vai
    junto. ``recorded``: a custódia já foi registrada numa chamada anterior
    (a corrida não foi aceita e o operador chama de novo): nada se pergunta.
    Pedido pago: tudo zero, a confirmação não pergunta nada.

    ``dispatching``: a mesma régua para o despacho à mão. Só a maquininha que já
    voltou antes da saída ("Maquininha voltou") é pedida outra vez.
    """
    from shopman.shop.adapters.delivery_devices import needs_card_machine

    dispatch = (order.data or {}).get("dispatch") or {}
    recorded = bool(dispatch.get("custody_at"))
    return {
        "change_out_suggested_q": 0 if recorded else change_out_suggested_q(order),
        "needs_machine": needs_card_machine(order) and not (
            recorded and not (dispatching and not equipment_custody(order).pending)
        ),
        "recorded": recorded,
    }


#: Chaves da custódia da chamada que saem do ``dispatch`` quando ela volta: a
#: chamada seguinte registra a dela do zero, sem herdar a volta desta.
_PARTNER_CUSTODY_KEYS = (
    "trip_ref", "collector", "custody_at", "custody_by", "equipment", "device_ref", "device_label",
    "equipment_out_at", "equipment_out_by", "equipment_back_at", "equipment_back_by",
)

#: Os pedidos que já saíram com o entregador: a custódia foi junto, e quem fecha
#: é o "Entregador voltou", nunca a volta automática.
_COLLECTED_STATUSES = frozenset({
    Order.Status.DISPATCHED, Order.Status.DELIVERED, Order.Status.COMPLETED, Order.Status.RETURNED,
})


@transaction.atomic
def return_partner_custody(order: Order, *, actor: str, reason: str, ride_continues: bool = False) -> bool:
    """A corrida terminou sem coleta: o troco volta à gaveta e a maquininha é liberada.

    O inverso de :func:`record_partner_custody`, pelas peças do "Entregador
    voltou": o troco vira ``courier_in`` apontando para o ``courier_out`` (no
    mesmo turno, enquanto ele está aberto) e a maquininha volta por
    :func:`mark_equipment_returned`. Os dois lançamentos levam
    ``payload.custody_return`` e se anulam em :func:`courier_change_by_order`:
    a chamada seguinte registra a custódia dela do zero, sem duplicar.

    Idempotente: sem ``dispatch.custody_at`` não há o que devolver. Pedido que
    já saiu (``_COLLECTED_STATUSES``) não devolve nada: a custódia foi com o
    entregador. Turno do troco já fechado: o dinheiro não entra sozinho num
    turno que não é o dele; aviso crítico ao operador, e a maquininha volta.

    ``ride_continues``: o pedido saiu de uma corrida que segue com os outros
    (cancelado antes da coleta). O troco dele volta; a maquininha que ele
    divide com outro pedido da corrida NÃO volta: segue com o entregador, e
    se este pedido era quem a segurava, o vínculo passa para o outro.
    """
    from shopman.cashman.models import Entry

    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    dispatch = dict((order.data or {}).get("dispatch") or {})
    if not dispatch.get("custody_at") or order.status in _COLLECTED_STATUSES:
        return False
    change = courier_change(order)
    returned_q = 0
    if change.pending:
        courier_out = Entry.objects.filter(kind=Entry.Kind.COURIER_OUT, order_ref=order.ref).order_by("-id").first()
        shift = courier_out.shift if courier_out is not None else None
        if shift is not None and getattr(shift, "is_open", False):
            from shopman.cashman import services as cash_ledger

            cash_ledger.record(
                "courier_in", shift=shift, operator=_user_for_actor(actor) or shift.opened_by,
                amount_q=change.out_q, order_ref=order.ref, parent=courier_out,
                payload={"courier_out_id": courier_out.pk, "settled_by": actor,
                         "custody_return": True, "reason": reason},
            )
            returned_q = change.out_q
        else:
            from shopman.shop.adapters import alert as alert_adapter

            alert_adapter.create(
                "integration_failed", "critical",
                f"O troco de R$ {_money(change.out_q)} do pedido {short_ref(order.ref)} saiu da gaveta e o entregador "
                "não veio buscar, mas o turno dele já fechou: devolva o dinheiro pelo caixa.",
                order_ref=order.ref,
            )
    equipment = list(equipment_custody(order).equipment)
    if equipment_custody(order).pending:
        heir = _machine_heir(order) if ride_continues else None
        if heir is not None:
            _hand_machine_over(order, heir)
            _stamp_equipment_back(order, actor=actor)
        else:
            mark_equipment_returned(order, actor=actor)
        order.refresh_from_db()
    data = dict(order.data or {})
    kept = {k: v for k, v in dict(data.get("dispatch") or {}).items() if k not in _PARTNER_CUSTODY_KEYS}
    kept["custody_returns"] = [*kept.get("custody_returns", []), {
        "at": timezone_now_iso(), "by": actor, "reason": reason,
        "change_q": returned_q, "equipment": equipment, "device_label": dispatch.get("device_label", ""),
    }]
    data["dispatch"] = kept
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    order.emit_event(event_type="partner_custody_returned", actor=actor,
        payload={"reason": reason, "change_q": returned_q, "equipment": equipment})
    return True


def _money(amount_q: int) -> str:
    from shopman.utils.monetary import format_money

    return format_money(int(amount_q))


@transaction.atomic
def record_partner_custody(
    order: Order,
    *,
    actor: str,
    change_out_q: int | None = None,
    cash_shift=None,
    equipment: list[str] | None = None,
    trip_ref: str = "",
    shared_device: dict | None = None,
) -> dict:
    """A custódia que sai com o entregador da TaOn, registrada na chamada.

    É a mesma custódia do despacho do Gestor (``advance_order``), com as mesmas
    peças: o troco sai da gaveta como ``courier_out`` no turno de quem chama, a
    maquininha é reservada por ``delivery_devices.allocate`` e o pedido grava
    ``dispatch.equipment``/``device_ref``. A diferença é que o pedido não muda
    de status: quem despacha é a coleta (``E``), que com ``partner_collects``
    não lança nada de novo. ``dispatch.collector = "courier_partner"`` já fica
    gravado, para a trava de maquininha e para o acerto.

    Corrida com várias paradas: ``trip_ref`` é a saída (o pedido da primeira
    escolha), a mesma de :func:`trip_id`, e ``shared_device`` é a maquininha
    que outro pedido da corrida já reservou (``{device_ref, device_label}``):
    o pedido de cartão entra nela sem reservar outra. Um entregador, uma
    maquininha, e o "Voltou" fecha todos os pedidos dela.

    Idempotente: com ``dispatch.custody_at`` gravado, não lança nada (a chamada
    repetida depois de uma corrida não aceita reaproveita a custódia).
    Pedido sem nada a levar (pago, sem troco, sem cartão) não grava nada.
    """
    if cash_shift is not None:
        cash_shift = type(cash_shift).objects.select_for_update().get(pk=cash_shift.pk)
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    asks = partner_custody_asks(order)
    if asks["recorded"]:
        dispatch = dict((order.data or {}).get("dispatch") or {})
        if trip_ref and trip_ref != order.ref and dispatch.get("trip_ref") != trip_ref:
            # A custódia de uma chamada anterior entra na saída da corrida nova:
            # o "Voltou" e o "Entregador voltou" fecham este pedido com os outros.
            data = dict(order.data or {})
            data["dispatch"] = {**dispatch, "trip_ref": trip_ref}
            order.data = data
            order.save(update_fields=["data", "updated_at"])
        return {"recorded": False, "change_out_q": 0, "device_ref": "", "device_label": ""}
    suggested_q = asks["change_out_suggested_q"]
    if change_out_q is None and suggested_q > 0:
        raise ChangeOutRequired(suggested_q)
    change_out = int(change_out_q or 0)
    if change_out < 0:
        raise OperatorRefusal("O troco levado não pode ser negativo.")
    if change_out > 0 and (cash_shift is None or not getattr(cash_shift, "is_open", False)):
        raise OperatorRefusal("Abra um turno de caixa para o entregador levar troco da gaveta.")
    from shopman.shop.adapters import delivery_devices

    taken, device_fields = [], {}
    if shared_device and asks["needs_machine"]:
        taken, device_fields = ["card_machine"], dict(shared_device)
    elif asks["needs_machine"] or equipment:
        taken = _clean_equipment(order, equipment)
        device = delivery_devices.allocate(order, taken, allowed=equipment_options(order.channel_ref or ""))
        if device:
            device_fields = {"device_ref": str(device.ref), "device_label": device.label}
            taken = [ref for ref in taken if not ref.startswith(delivery_devices.reference_prefix())] + ["card_machine"]
    if not taken and change_out <= 0:
        return {"recorded": False, "change_out_q": 0, "device_ref": "", "device_label": ""}

    now = timezone_now_iso()
    data = dict(order.data or {})
    data["dispatch"] = {
        **dict(data.get("dispatch") or {}),
        "collector": "courier_partner",
        "custody_at": now,
        "custody_by": actor,
        **({"trip_ref": trip_ref} if trip_ref and trip_ref != order.ref else {}),
        **({"equipment": taken, **device_fields, "equipment_out_at": now, "equipment_out_by": actor} if taken else {}),
    }
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    if change_out > 0:
        from shopman.cashman import services as cash_ledger

        cash_ledger.record(
            "courier_out",
            shift=cash_shift,
            operator=_user_for_actor(actor) or cash_shift.opened_by,
            amount_q=-change_out,
            order_ref=order.ref,
            payload={
                "change_for_q": change_for_q(order),
                "suggested_q": suggested_q,
                "dispatched_by": actor,
                "collector": "courier_partner",
            },
        )
    order.emit_event(event_type="partner_custody_recorded", actor=actor,
        payload={"change_out_q": change_out, "equipment": taken, **device_fields})
    return {"recorded": True, "change_out_q": change_out, "device_ref": device_fields.get("device_ref", ""),
            "device_label": device_fields.get("device_label", "")}


def courier_change_by_order(order_refs) -> dict[str, tuple[int, int | None]]:
    """``{order_ref: (out_q, back_q | None)}`` numa consulta, para projections com muitos cards."""
    from shopman.cashman.models import Entry

    refs = [str(ref) for ref in order_refs if ref]
    if not refs:
        return {}
    out: dict[str, int] = {}
    back: dict[str, int] = {}
    rows = Entry.objects.filter(
        kind__in=[Entry.Kind.COURIER_OUT, Entry.Kind.COURIER_IN], order_ref__in=refs
    ).values_list("order_ref", "kind", "amount_q", "payload__custody_return")
    for ref, kind, amount_q, custody_return in rows:
        if kind == Entry.Kind.COURIER_OUT:
            out[ref] = out.get(ref, 0) - int(amount_q)
        elif custody_return:
            # A corrida não coletou e o troco voltou (``return_partner_custody``):
            # anula a saída, não é acerto. A chamada seguinte abre outro ciclo.
            out[ref] = out.get(ref, 0) - int(amount_q)
        else:
            back[ref] = back.get(ref, 0) + int(amount_q)
    return {ref: (out.get(ref, 0), back.get(ref)) for ref in set(out) | set(back)}


def courier_change(order: Order) -> CourierChange:
    out_q, back_q = courier_change_by_order([order.ref]).get(order.ref, (0, None))
    return CourierChange(suggested_q=change_out_suggested_q(order), out_q=out_q, back_q=back_q)


def _user_for_actor(actor: str):
    """O usuário por trás do ``actor`` ("pos:ana", "gestor:pablo", "ana"), ou ``None``."""
    from django.contrib.auth import get_user_model

    username = str(actor or "")
    if ":" in username:
        username = username.split(":", 1)[1]
    return get_user_model().objects.filter(username=username).first() if username else None


def schedule_delivery_auto_complete(order: Order) -> None:
    """Agenda a auto-conclusão de um pedido em entrega: ETA + folga após a saída.

    Rede de segurança para o trecho sem rastreio — se nem o cliente ("Recebi")
    nem o operador ("Marcar entregue") fecharem, o pedido não fica preso em
    "saiu para entrega". Idempotente (reusa o directive enfileirado); respeita o
    desligamento (folga <= 0). O handler revalida o status, então um pedido já
    fechado quando o directive vence é um no-op.
    """
    from datetime import timedelta

    from django.utils import timezone
    from shopman.orderman.models import Directive

    from shopman.shop.directives import DELIVERY_AUTO_COMPLETE
    from shopman.shop.models import Shop
    from shopman.shop.services.order_helpers import (
        delivery_auto_complete_grace_minutes,
        delivery_eta_minutes,
    )

    shop = Shop.load()
    grace = delivery_auto_complete_grace_minutes(shop)
    if grace <= 0:
        return  # auto-conclusão desligada via config
    minutes = delivery_eta_minutes(shop, order.data or {}) + grace
    available_at = timezone.now() + timedelta(minutes=minutes)

    existing = (
        Directive.objects.filter(
            topic=DELIVERY_AUTO_COMPLETE,
            payload__order_ref=order.ref,
            status=Directive.Status.QUEUED,
        )
        .order_by("available_at", "id")
        .first()
    )
    if existing:
        existing.available_at = available_at
        existing.save(update_fields=["available_at", "updated_at"])
        return
    Directive.objects.create(
        topic=DELIVERY_AUTO_COMPLETE,
        payload={"order_ref": order.ref},
        available_at=available_at,
    )


@transaction.atomic
def confirm_received(order: Order, *, actor: str = "customer", expected_courier_id: str | None = None) -> bool:
    """Customer confirms a dispatched delivery arrived → mark delivered.

    Same machinery as the operator "Marcar como entregue" (fulfillment sync +
    transition), so handlers/notifications fire exactly once. Only valid while
    the order is out for delivery; idempotent (returns False) otherwise — couriers
    são terceirizados, então o cliente fechando o loop é uma das vias legítimas
    para o pedido virar "entregue" (junto do operador e da auto-conclusão).

    Com pagamento na porta por conferir, só o cliente fecha por aqui
    (:func:`delivered_waits_for_check`): a central e o prazo esperam a loja.
    """
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if expected_courier_id is not None and (order.data or {}).get("courier", {}).get("ride_ref") != expected_courier_id:
        return False
    if order.status != Order.Status.DISPATCHED or get_fulfillment_type(order) != "delivery":
        return False
    if not actor.startswith("customer") and delivered_waits_for_check(order):
        return False
    _sync_delivery_fulfillment(order, Order.Status.DELIVERED)
    order.transition_status(Order.Status.DELIVERED, actor=actor)
    return True


def cancel_order(
    order: Order,
    *,
    reason: str,
    actor: str,
    reason_key: str = "",
    internal_note: str = "",
    expected_authority_revision: str | None = None,
    expected_revision: str | None = None,
    prepared_identity: tuple[str, str] | None = None,
) -> bool:
    """Cancel an order through the canonical cancellation service.

    ``reason_key`` é a chave da lista única de motivos (``services/cancel_reasons``),
    gravada em ``order.data["cancellation_reason_key"]``: o cliente lê o texto
    revisado dela na notificação ``order_cancelled``. Obrigatória em qualquer
    canal; fora da lista do canal levanta ``ValueError``. No iFood, o
    ``cancellationCode`` sai dela (``ifood_callbacks.DEFAULT_REASON_CODES``).
    ``internal_note`` é a observação livre do operador: vai para
    ``order.data["cancellation_internal_note"]`` e nunca ao cliente.

    Returns:
        True se cancelou ou persistiu solicitação iFood; False se a transição foi recusada.
    """
    from shopman.shop.services import cancel_reasons, ifood_callbacks

    problem = cancel_reasons.validation_message(reason_key, channel_ref=order.channel_ref)
    if problem:
        raise OperatorRefusal(problem)
    cancellation_code = ifood_callbacks.resolve_cancellation_code(reason_key) if order.channel_ref == "ifood" else ""
    reason_identity = prepared_identity if prepared_identity is not None else _validate_operator_cancellation_code(order, cancellation_code)
    extra_data: dict[str, str] = {"cancellation_reason_key": reason_key.strip()}
    if cancellation_code:
        extra_data["ifood_cancellation_code"] = cancellation_code
    if internal_note.strip():
        extra_data["cancellation_internal_note"] = internal_note.strip()
    # O retorno do serviço canônico é a resposta à pergunta "cancelou?", e
    # descartá-lo fazia a view responder 200 para um pedido que continuou como
    # estava. ``reject_order``, a ação irmã, sempre conferiu; esta não.
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if expected_revision is not None and operational_revision(locked) != expected_revision:
            raise OrderStateConflict("O pedido mudou. Confira os dados antes de cancelar.")
        if expected_authority_revision is not None:
            from shopman.payman.models import PaymentIntent

            from shopman.shop.services.cancellation import authority_revision

            # Same Order -> Payman lock order as custody/timeout. Provider reason
            # lookup has already finished before entering this local transaction.
            list(PaymentIntent.objects.select_for_update().filter(order_ref=locked.ref).order_by("pk"))
            if authority_revision(locked) != expected_authority_revision:
                raise OrderStateConflict("O pagamento ou estado mudou. Confira o pedido e a aprovação novamente.")
        if _cancellation_identity(locked) != reason_identity:
            raise OrderStateConflict("A referência do pedido mudou. Consulte os motivos novamente.")
        return cancel(locked, reason=reason, actor=actor, extra_data=extra_data)


_COUNTER_METHODS = frozenset({"cash", "credit", "debit"})


def collects_at_handoff(order: Order) -> bool:
    """O dinheiro deste pedido é recebido na mão, no hand-off (porta ou balcão)?

    - A marca canônica ``collection == "on_delivery"`` (PDV, loja online com
      entrega em dinheiro, iFood com entrega da loja). Na entrega, quem responde
      é ``payment.owed_q``.
    - A RETIRADA sem marca, em dinheiro/cartão ou sem forma dita e sem intent no
      Payman: é a encomenda da loja online "pago na retirada" (o checkout só
      carimba ``on_delivery`` na entrega) e o pedido que nunca disse a forma. Não
      há cobrança online viva para concorrer com o balcão.
    - A RETIRADA do iFood com saldo pendente: o iFood não cobra a retirada pela
      casa, então o que falta é recebido no balcão. A entrega do iFood segue fora
      (quem coleta é o iFood, ou a loja já veio marcada em
      ``_collection_on_delivery``).
    - O pedido cuja cobrança digital o balcão assumiu (``payment.counter_takeover``,
      :mod:`shopman.shop.services.counter_takeover`): a cobrança já morreu.
    """
    payment = (order.data or {}).get("payment") or {}
    if payment.get("counter_takeover"):
        # A cobrança digital foi cancelada pelo balcão (``counter_takeover``): o
        # que falta se recebe na mão, na forma escolhida ali.
        return True
    method = str(payment.get("method") or "").strip().lower()
    collection = str(payment.get("collection") or "").strip().lower()
    if collection == "on_delivery":
        if get_fulfillment_type(order) == "delivery":
            return owes_at_door(order)
        return method in {"cash", "credit", "debit", "mixed"}
    if order.channel_ref == "ifood":
        # Na retirada o saldo pendente do payload é recebido no balcão. Na
        # entrega, quem coleta é o iFood (ou a loja já veio marcada em
        # ``_collection_on_delivery``).
        due = payment_service.balance_due_q(order)
        return get_fulfillment_type(order) == "pickup" and due is not None and due > 0
    if collection or get_fulfillment_type(order) == "delivery":
        return False
    return (method in _COUNTER_METHODS or not method) and not payment_service.order_intent_refs(order)


#: A frase do Pix misto que chegou sem o gesto "Recebi o Pix" (#2916).
PIX_MIXED_UNCONFIRMED_MESSAGE = "Confira se o Pix entrou e toque em Recebi o Pix antes de entregar."
#: Pix sozinho no saldo é a cobrança Pix do balcão (``counter_pix``), com QR e provedor.
PIX_ALONE_MESSAGE = "Pix sozinho no saldo é pela cobrança Pix do balcão, com o QR."


def _counter_tender(raw) -> dict:
    """Uma forma escolhida no balcão, validada: dinheiro, débito, crédito ou Pix atestado.

    O Pix só entra aqui no saldo MISTO (com dinheiro ou cartão) e atestado pelo
    operador (``pix_confirmed``, o gesto "Recebi o Pix" da venda mista, #2916):
    sem provedor, quem afirma que o dinheiro entrou é o balcão. Pix sozinho é a
    cobrança Pix do balcão (:mod:`counter_pix`), que tem QR e confirmação.
    """
    if not isinstance(raw, dict):
        raise OperatorRefusal("Forma de pagamento inválida.")
    method = str(raw.get("method") or "").strip().lower()
    if method not in _COUNTER_METHODS and method != "pix":
        raise OperatorRefusal("No balcão, receba em dinheiro, no cartão (débito ou crédito) ou em Pix.")
    try:
        amount = int(raw.get("amount_q") or 0)
    except (TypeError, ValueError):
        amount = 0
    tender = {"method": method, "amount_q": amount, "collection": "on_delivery", "status": "pending"}
    if method == "pix":
        if raw.get("pix_confirmed") is not True:
            raise OperatorRefusal(PIX_MIXED_UNCONFIRMED_MESSAGE)
        tender["pix_confirmed"] = True
    return tender



def counter_hand_over_block(order: Order, *, payment_reads=None, balance_q: int | None = None) -> str:
    """Por que esta encomenda não pode ser entregue no balcão agora — ou ``""``.

    A régua única de "Receber e entregar" / "Entregar" no PDV: a projeção lê esta
    frase para decidir o botão, e :func:`hand_over_at_counter` levanta com ela.
    ``balance_q`` evita reler o Payman quando quem chama já tem o saldo.
    """
    # Entrega é só o que diz "delivery", a mesma leitura do cartão da encomenda
    # (`order_queue._is_delivery`). Com `!= "pickup"`, o pedido sem tipo saía no
    # cartão como "Retirada" e aqui como "entregar no endereço" (beta 07/11).
    if get_fulfillment_type(order) == "delivery":
        return "Esta encomenda é para entregar no endereço: a saída é pelo Gestor de pedidos."
    if order.status in {Order.Status.COMPLETED, Order.Status.DELIVERED}:
        return "Esta encomenda já foi entregue."
    if order.status not in COUNTER_HAND_OVER_STATUSES:
        return f"Esta encomenda não pode ser entregue agora ({order.get_status_display()})."
    if order.status == Order.Status.ACCEPTED and _preorder_not_due(order):
        # Antes do dia, a baixa de estoque e os tickets ainda não aconteceram
        # (``lifecycle.activate_preorder``): concluir agora pularia os dois.
        return "Esta encomenda é para outro dia. Para entregar hoje, reagende para hoje."
    due = balance_q if balance_q is not None else payment_service.balance_due_q(order, payment_reads=payment_reads)
    if due is None:
        return "Não deu para ler o que já foi pago. Confira o pagamento antes de entregar."
    if due > 0:
        if counter_takeover.pending_digital_method(order):
            # Pix ou link pendente: o balcão recebe, e a cobrança do cliente é
            # cancelada antes (:func:`take_over_before_hand_over`).
            return ""
        if not collects_at_handoff(order):
            return (
                "Esta encomenda espera o pagamento online (Pix ou link). "
                "Receber no balcão ainda não é possível por aqui."
            )
        return ""
    bloqueio = advance_block(order, payment_reads=payment_reads)
    if bloqueio not in {AdvanceBlock.NONE, AdvanceBlock.DEVICE_UNAVAILABLE}:
        return advance_block_message(bloqueio, order)
    return ""


@transaction.atomic
def hand_over_at_counter(
    order: Order,
    *,
    cash_shift,
    actor: str,
    tenders: list[dict] | None = None,
    cash_tendered_q: int | None = None,
    expected_revision: str | None = None,
) -> int:
    """Receber o saldo (se houver) e entregar a encomenda no balcão — num gesto.

    Uma transação: o recebimento pelo acerto canônico (:func:`settle_delivery_cash`,
    no turno do terminal, livro ``cod_settled`` para o dinheiro) e a entrega pelo
    avanço canônico (:func:`advance_order` → ``COMPLETED``), com o
    ``payment_gate`` valendo. Se a entrega falhar, o recebimento volta junto.
    Encomenda já paga só é entregue, e dispensa caixa aberto. Devolve o que foi
    recebido (``0`` quando já estava pago).
    """
    if cash_shift is not None:
        cash_shift = type(cash_shift).objects.select_for_update().get(pk=cash_shift.pk)
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if expected_revision is not None and operational_revision(order) != expected_revision:
        raise OrderStateConflict("A encomenda mudou. Confira o estado atualizado antes de entregar.")
    due = payment_service.balance_due_q(order)
    blocked = counter_hand_over_block(order, balance_q=due)
    if blocked:
        raise OperatorRefusal(blocked)
    if due and counter_takeover.pending_digital_method(order):
        # Receber com a cobrança do cliente ainda viva abriria a cobrança dupla:
        # quem cancela antes é :func:`take_over_before_hand_over`.
        raise OperatorRefusal("O Pix ou o link do cliente ainda está ativo. Atualize a encomenda e tente de novo.")
    # O cliente chegou antes de a encomenda ir para a Cozinha: ela entra no
    # fluxo do dia agora (ticket e baixa) e é entregue em seguida.
    from shopman.shop import lifecycle

    if lifecycle.release_preorder_now(order):
        order.refresh_from_db()
    _mark_ready_at_counter(order, actor=actor)
    order.refresh_from_db()
    received = 0
    if due:
        received = settle_delivery_cash(
            order, cash_shift=cash_shift, actor=actor, amount_q=due,
            tenders=tenders, cash_tendered_q=cash_tendered_q,
        )
    elif tenders:
        raise OperatorRefusal("Esta encomenda já está paga: não há o que receber.")
    _fulfill_on_hand_over(order)
    advance_order(order, actor=actor, cash_shift=cash_shift, target_status=Order.Status.COMPLETED)
    logger.info("operator_hand_over_at_counter order=%s received=%s", order.ref, received)
    return received


#: De onde o "Entregar" do balcão conclui. Aceita e em preparo incluídos (P1-8):
#: o cliente está no balcão com a sacola na mão, e quem entrega afirma que a
#: cozinha terminou, como o "Marcar pronto" do Gestor. Os tickets abertos fecham
#: com ``via = order_advanced`` (``kds.close_open_tickets``), a mesma trilha.
COUNTER_HAND_OVER_STATUSES = frozenset({
    Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY,
})


def _fulfill_on_hand_over(order: Order) -> None:
    """A mercadoria sai pelo balcão agora: o ledger baixa aqui, se ainda não baixou.

    A baixa da encomenda é do despertador (``lifecycle.activate_preorder``), e
    ele só ativa o que está pago: a encomenda de Pix pendente (ou de sinal) não
    arma despertador no aceite, e reagendá-la para hoje não tem o que ativar. O
    dinheiro que falta entra no acerto do balcão (:func:`settle_delivery_cash`),
    que não passa por ``on_paid`` — e o pedido concluía com os holds pendentes
    (beta 09/11). ``stock.fulfill`` é idempotente (hold baixado é sucesso), então
    a encomenda que o despertador já baixou não baixa duas vezes. Sem
    ``pending_materialization_ok``: com o pão na mão do cliente, hold de demanda
    sem estoque é drift, e ``stock.fulfill`` alerta o operador.
    """
    from shopman.shop.services import stock

    order.refresh_from_db()
    stock.fulfill(order)


def _mark_ready_at_counter(order: Order, *, actor: str) -> None:
    """O Pronto que o balcão afirma ao entregar: o mesmo efeito do "Marcar pronto".

    ``advance_order`` (o caminho do Gestor) só dá o próximo degrau, e do aceito
    o próximo é "em preparo", que abriria tickets e avisaria o cliente de um
    preparo que já acabou. Aqui o pedido vai direto ao pronto (transição
    permitida pelo mapa); os tickets abertos fecham no avanço seguinte, o da
    conclusão (``advance_order`` → ``kds.close_open_tickets``), na mesma
    transação.
    """
    if order.status == Order.Status.READY:
        return
    order.transition_status(Order.Status.READY, actor=actor)


CHOOSE_COUNTER_TENDER_MESSAGE = "Escolha como o cliente pagou no balcão: dinheiro, débito ou crédito."


def take_over_before_hand_over(
    order: Order,
    *,
    cash_shift,
    actor: str,
    tenders: list[dict] | None,
    expected_revision: str | None = None,
    takeover_attempt_id: str = "",
) -> str | None:
    """Antes de receber no balcão, matar a cobrança digital pendente (Pix/link).

    Roda FORA da transação do acerto, porque o cancelamento no provedor não volta
    com ``rollback``. Por isso confere ANTES tudo o que o acerto vai exigir
    (encomenda pronta, caixa aberto, formas cobrindo o que falta): uma cobrança
    do cliente só é cancelada quando o balcão tem como receber.

    Devolve a revisão operacional nova quando assumiu a cobrança (o acerto segue
    com ela) e ``None`` quando não havia cobrança digital a assumir. Levanta
    ``counter_takeover.PaidOnline`` (o cliente acabou de pagar: só entregar),
    ``counter_takeover.TakeoverFailed`` (nada mudou), ``OrderStateConflict`` e
    ``ValueError`` (a régua do balcão).
    """
    order.refresh_from_db()
    if not counter_takeover.pending_digital_method(order):
        return None
    if expected_revision is not None and operational_revision(order) != expected_revision:
        raise OrderStateConflict("A encomenda mudou. Confira o estado atualizado antes de entregar.")
    due = payment_service.balance_due_q(order)
    blocked = counter_hand_over_block(order, balance_q=due)
    if blocked:
        raise OperatorRefusal(blocked)
    if not due:
        return None
    if cash_shift is None or not getattr(cash_shift, "is_open", False):
        raise OperatorRefusal("Abra um turno de caixa para registrar o acerto.")
    if not tenders:
        raise OperatorRefusal(CHOOSE_COUNTER_TENDER_MESSAGE)
    chosen = [_counter_tender(t) for t in tenders]
    if any(t["amount_q"] <= 0 for t in chosen) or sum(t["amount_q"] for t in chosen) != due:
        from shopman.utils.monetary import format_money

        raise OperatorRefusal(f"As formas devem cobrir exatamente o que falta receber: R$ {format_money(due)}.")
    counter_takeover.take_over_pending_digital_charge(
        order, actor=actor, attempt_id=takeover_attempt_id,
    )
    order.refresh_from_db()
    return operational_revision(order)


def cash_settlement_revision(order: Order, cash_shift) -> str:
    """The observed custody and order, without unrelated notes/assignment."""
    from shopman.shop.services.remote_mutations import mutation_fingerprint

    data = order.data or {}
    return mutation_fingerprint({"version": 1, "order": order.ref, "status": order.status,
        "total_q": order_composition.effective_total_q(order), "payment": data.get("payment"), "dispatch": data.get("dispatch"),
        "fulfillment_type": data.get("fulfillment_type"),
        "shift": [cash_shift.pk, cash_shift.terminal_id, cash_shift.is_open] if cash_shift else None})


#: Nota do livro: o que um acerto na porta ou na retirada recebeu fora do dinheiro.
HANDOFF_NONCASH_EVENT = "handoff_noncash"


@transaction.atomic
def settle_delivery_cash(
    order: Order,
    *,
    cash_shift,
    actor: str,
    amount_q: int | None = None,
    change_back_q: int | None = None,
    equipment_back: bool = False,
    expected_revision: str | None = None,
    tenders: list[dict] | None = None,
    cash_tendered_q: int | None = None,
) -> int:
    """O pagamento no hand-off chega ao balcão: acerto no turno de quem RECEBEU.

    O valor é o que FALTA RECEBER (:func:`payment.balance_due_q`): total efetivo
    menos o que já entrou por qualquer forma e o que foi para a conta da casa.
    As formas já recebidas ficam como estão; só as pendentes são liquidadas.

    ``tenders`` (opcional) é a forma escolhida NO BALCÃO — o cliente combinou
    dinheiro e paga no cartão, ou a encomenda nem dizia a forma. Substitui as
    formas pendentes: dinheiro, débito ou crédito, somando o que falta, e o Pix
    atestado no balcão ("Recebi o Pix") só ao lado de uma delas (#2916).
    ``cash_tendered_q`` é a nota que veio na mão: acima da parte em dinheiro, a
    diferença é o troco (``tendered_q``/``change_q``, como na venda do PDV).

    Três registros, na mesma transação, cada um na sua casa:
    - o pedido diz que foi acertado (``cod_settled_at/by``, tender recebido);
    - o Payman recebe o intent de dinheiro capturado (``settle``): é o livro de
      pagamentos de todos os métodos, e a entrega paga na porta só liquida aqui;
    - o livro-caixa do turno recebe ``cod_settled`` (efeito = valor) pelo dinheiro
      e uma ``note`` de efeito zero pelo cartão e pelo Pix atestado: é o turno
      que COLETOU, independente de quem criou a venda, o que antes era regra
      escondida num algoritmo de fechamento e hoje é a linha em si.

    Quando o entregador levou troco da gaveta (``courier_out`` no despacho), o
    acerto fecha o ciclo: ``change_back_q`` é obrigatório e vira ``courier_in``
    na mesma transação, apontando para a saída quando é o mesmo turno. Nada de
    etiqueta de turno no pedido: a atribuição É o lançamento.

    ⚠️ **O entregador nunca fica com troco: ele só leva e traz.** Numa entrega
    de R$ 26 paga com nota de R$ 50, saem R$ 24, o cliente recebe esses R$ 24 e
    o entregador volta com a nota de R$ 50 — R$ 26 de venda (``cod_settled``) e
    R$ 24 de troco de volta (``courier_in``). O normal é ``change_back_q`` ser
    o valor INTEGRAL que saiu, e é isso que a tela pré-preenche. Zero continua
    aceito, mas passou a ser exceção com dono: significa que o dinheiro não
    voltou, e a contagem cega vai cobrar por ele.
    """
    from django.db import transaction
    from shopman.cashman import services as cash_ledger

    from shopman.shop.services.observability import operational_event_on_commit

    # Same lock order as dispatch/cash ledger: custody before the order.
    # Two receiving drawers share the order lock; stale JSON cannot settle twice.
    if cash_shift is not None:
        cash_shift = type(cash_shift).objects.select_for_update().get(pk=cash_shift.pk)
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()

    if expected_revision is not None and cash_settlement_revision(order, cash_shift) != expected_revision:
        raise OrderStateConflict("O pedido ou turno de recebimento mudou. Confira o acerto antes de registrar.")

    fulfillment_type = get_fulfillment_type(order)
    if fulfillment_type not in {"delivery", "pickup"}:
        raise OperatorRefusal("Acerto só se aplica a pedidos para entrega ou retirada.")
    allowed_statuses = (
        {Order.Status.DISPATCHED, Order.Status.DELIVERED, Order.Status.COMPLETED}
        if fulfillment_type == "delivery"
        else {Order.Status.READY}
    )
    if order.status not in allowed_statuses:
        raise OperatorRefusal(
            "Pagamento na retirada só pode ser registrado quando o pedido estiver pronto."
            if fulfillment_type == "pickup"
            else "Acerto de entrega só é permitido depois da saída para entrega."
        )
    if cash_shift is None or not getattr(cash_shift, "is_open", False):
        raise OperatorRefusal("Abra um turno de caixa para registrar o acerto.")

    data = dict(order.data or {})
    payment = dict(data.get("payment") or {})
    if payment.get("counter_takeover") and tenders is None:
        # A forma do pedido é o Pix/link cancelado: quem diz como entrou é o balcão.
        raise OperatorRefusal(CHOOSE_COUNTER_TENDER_MESSAGE)
    if payment.get("cod_settled_at"):
        raise OperatorRefusal(
            "Pagamento da retirada já foi registrado."
            if fulfillment_type == "pickup"
            else "Pagamento da entrega já foi acertado."
        )

    due = payment_service.balance_due_q(order)
    if due is None:
        raise OperatorRefusal("Não deu para ler o que já foi pago. Confira o pagamento antes de registrar o recebimento.")
    if due <= 0:
        raise OperatorRefusal("Nada a receber: o pedido já está pago.")
    if not collects_at_handoff(order):
        raise OperatorRefusal(
            "Pedido não está marcado para pagamento na retirada."
            if fulfillment_type == "pickup"
            else payment_service.registers_at_door(order).reason or "Pedido não está marcado para recebimento na entrega."
        )
    if tenders is None and fulfillment_type == "delivery" and (reason := payment_service.registers_at_door(order).reason):
        raise OperatorRefusal(reason)  # a forma combinada não fecha a conta: quem recebeu diz qual foi
    amount = int(amount_q if amount_q is not None else due)
    if amount <= 0:
        raise OperatorRefusal("Valor de acerto inválido.")
    if amount != due:
        from shopman.utils.monetary import format_money

        raise OperatorRefusal(f"O valor recebido deve ser o que falta receber: R$ {format_money(due)}.")

    change = courier_change(order)
    change_back: int | None = None
    if change.pending:
        if change_back_q is None:
            raise OperatorRefusal("Informe quanto de troco voltou com o entregador (pode ser zero).")
        change_back = int(change_back_q)
        if change_back < 0 or change_back > change.out_q:
            raise OperatorRefusal("O troco que voltou não pode ser negativo nem maior do que saiu.")
    elif change_back_q:
        raise OperatorRefusal("Este pedido não levou troco da gaveta.")

    from shopman.payman import PaymentService

    receiver = _user_for_actor(actor) or cash_shift.opened_by

    chosen_at_counter = tenders is not None
    # O que já entrou (ou foi para a conta da casa) fica como está; só o
    # pendente é liquidado aqui.
    existing = [dict(t) for t in payment.get("tenders") or [] if isinstance(t, dict)]
    kept = [t for t in existing if t.get("status") == "received" or t.get("method") == "account"]
    if chosen_at_counter:
        if order.channel_ref == "ifood" and any(
            isinstance(t, dict) and str(t.get("method") or "").strip().lower() == "pix"
            for t in tenders
        ):
            # O Pix do iFood é do portal, inclusive o misto com dinheiro ou cartão e
            # inclusive o que chegou sem o "Recebi o Pix": uma cobrança local não
            # fecha o payload do marketplace. A frase do portal vem antes da régua
            # genérica do tender, que mandaria o operador atestar o Pix.
            from shopman.shop.services.counter_pix import IFOOD_PIX_REFUSAL

            raise OperatorRefusal(IFOOD_PIX_REFUSAL)
        tenders = [_counter_tender(t) for t in tenders]
        # Pix atestado só ao lado de dinheiro ou cartão: a mesma régua da venda mista.
        chosen_methods = {t["method"] for t in tenders if int(t.get("amount_q") or 0) > 0}
        if "pix" in chosen_methods and not chosen_methods - {"pix"}:
            raise OperatorRefusal(PIX_ALONE_MESSAGE)
    else:
        tenders = [t for t in existing if t not in kept]
        if not tenders:
            tenders = [{"method": payment.get("method"), "amount_q": amount, "collection": "on_delivery", "status": "pending"}]
    if not tenders or any(
        (t.get("method") not in {"cash", "credit", "debit"} and not (t.get("method") == "pix" and t.get("pix_confirmed")))
        or t.get("collection") != "on_delivery"
        or t.get("status") == "received"
        or int(t.get("amount_q") or 0) <= 0
        for t in tenders
    ) or sum(int(t.get("amount_q") or 0) for t in tenders) != amount:
        raise OperatorRefusal("Revise as formas pendentes: elas devem cobrir exatamente o que falta receber.")
    cash_part = sum(int(t["amount_q"]) for t in tenders if t["method"] == "cash")
    if cash_tendered_q is not None and cash_part and int(cash_tendered_q) < cash_part:
        raise OperatorRefusal("O dinheiro recebido não cobre a parte em dinheiro.")

    with transaction.atomic():
        settled_entry = None
        cash_amount = 0
        cash_intent_ref = ""
        confirmed_at = timezone_now_iso()
        for index, tender in enumerate(tenders):
            method = tender["method"]
            part = int(tender["amount_q"])
            # Preserve the legacy cash key for existing single-method orders.
            key = f"order-payment:{order.ref}:{method}:{part}:on_delivery"
            if len(tenders) > 1:
                key += f":{index}"
            gateway_data = {"collection": "on_delivery", "terminal_ref": cash_shift.terminal.ref}
            attested_pix = method == "pix" and tender.pop("pix_confirmed", False) is True
            if attested_pix:
                # O gesto "Recebi o Pix" ganha autor e hora no servidor, como na
                # venda mista (``pos.build_session_ops``): o Pix que o provedor
                # não viu é a palavra de quem recebeu (a nota lê ``pix_confirmed_by``).
                tender["pix_confirmed_by"] = actor
                tender["pix_confirmed_at"] = confirmed_at
                gateway_data.update({"pix_confirmed_by": actor, "pix_confirmed_at": confirmed_at})
            intent = PaymentService.settle(
                order.ref, part, method, currency="BRL", idempotency_key=key,
                gateway_data=gateway_data, asserted_at_terminal=attested_pix,
            )
            tender.update({
                "collection": "terminal", "status": "received",
                "terminal_ref": cash_shift.terminal.ref,
                "received_at": timezone_now_iso(), "intent_ref": intent.ref,
            })
            if method == "cash":
                cash_amount += part
                cash_intent_ref = intent.ref
        final_tenders = [*kept, *tenders]
        payment["tenders"] = final_tenders
        payment["cash_received_q"] = cash_amount
        if cash_tendered_q is not None and cash_amount and int(cash_tendered_q) > cash_amount:
            payment["tendered_q"] = int(cash_tendered_q)
            payment["change_q"] = int(cash_tendered_q) - cash_amount
        if len(final_tenders) == 1:
            payment["intent_ref"] = intent.ref
        elif not kept:
            payment.pop("intent_ref", None)
        if chosen_at_counter:
            # A forma que valeu é a do balcão (a nota fiscal lê daqui).
            methods = {t["method"] for t in final_tenders if int(t.get("amount_q") or 0) > 0}
            payment["method"] = methods.pop() if len(methods) == 1 else "mixed"
        payment["cod_settled_at"] = timezone_now_iso()
        payment["cod_settled_by"] = actor
        data["payment"] = payment
        order.data = data
        order.save(update_fields=["data", "updated_at"])
        if cash_amount:
            settled_entry = cash_ledger.record(
                "cod_settled", shift=cash_shift, operator=receiver,
                amount_q=cash_amount, order_ref=order.ref,
                payment_ref=cash_intent_ref, payload={"settled_by": actor},
            )
        # O cartão e o Pix atestado não mexem na gaveta, mas foram deste turno: a linha
        # aponta os intents, e a conferência do fechamento os espera (``cash_noncash``).
        noncash_refs = {
            f"{t['method']}:{index}": t["intent_ref"] for index, t in enumerate(tenders) if t["method"] != "cash"
        }
        if noncash_refs:
            cash_ledger.record(
                "note", shift=cash_shift, operator=receiver, order_ref=order.ref,
                payload={"event": HANDOFF_NONCASH_EVENT, "settled_by": actor, "intents": noncash_refs},
            )
        if change_back is not None:
            from shopman.cashman.models import Entry

            courier_out = (
                Entry.objects.filter(kind=Entry.Kind.COURIER_OUT, order_ref=order.ref).order_by("-id").first()
            )
            cash_ledger.record(
                "courier_in",
                shift=cash_shift,
                operator=receiver,
                amount_q=change_back,
                order_ref=order.ref,
                parent=courier_out if courier_out is not None and courier_out.shift_id == cash_shift.pk else None,
                payload={"courier_out_id": courier_out.pk if courier_out else None, "settled_by": actor},
            )
        order.emit_event(
            event_type="payment_collected",
            actor=actor,
            payload={"method": payment.get("method"), "amount_q": amount, "terminal_ref": cash_shift.terminal.ref},
        )
        if equipment_back and equipment_custody(order).pending:
            mark_equipment_returned(order, actor=actor)
        _conclude_if_closed(order, actor=actor)
    operational_event_on_commit("operator.cash.settled", resource_ref=order.ref, shift_id=cash_shift.pk,
        cash_entry_id=settled_entry.pk if settled_entry else None, actor_id=receiver.pk if receiver else None, payment_ref=intent.ref)
    logger.info("operator_settle_delivery_cash order=%s shift=%s amount=%s", order.ref, cash_shift.pk, amount)
    return amount


#: Pedido encerrado: nada do que vai à cozinha ou à embalagem muda mais. O
#: comentário continua (é o histórico); nota da cozinha, volumes e atendimento
#: prometeriam um efeito que não existe (o ticket já foi cancelado ou entregue).
CLOSED_ORDER_STATUSES = frozenset({Order.Status.CANCELLED, Order.Status.COMPLETED, Order.Status.RETURNED})
CLOSED_ORDER_MESSAGE = "Pedido encerrado."


def _refuse_closed(order: Order) -> None:
    if order.status in CLOSED_ORDER_STATUSES:
        raise OrderStateConflict(CLOSED_ORDER_MESSAGE)


@transaction.atomic
def save_kitchen_note(order: Order, *, notes: str, expected_revision: str | None = None, actor: str = "system") -> None:
    """Persist the operator's kitchen note on the order data payload.

    The note (preset tags + free text) is written by the operator in the gestor
    and surfaced on the KDS ticket for the kitchen. Distinct from the customer's
    ``order_notes`` (from checkout) and from timeline ``operator_comment`` entries.
    """
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    _refuse_closed(order)
    if expected_revision is not None and expected_revision != operational_revision(order, field="kitchen_note"):
        raise OrderStateConflict("Este campo mudou. Seu rascunho foi preservado; compare com o valor atual.")
    data = dict(order.data or {})
    data["kitchen_note"] = notes
    order.data = data
    order.save(update_fields=["data", "updated_at"])

    order.emit_event(event_type="kitchen_note_changed", actor=actor)


#: Teto dos volumes declarados de um pedido. Acima disso é engano de toque.
MAX_VOLUMES = 99

#: De onde a declaração de volumes veio (decisão do dono, 04/10/2026: quem embalou
#: declara, onde estiver): o ⋯ do cartão do Gestor, o posto Saída do Gestor, ou a
#: estação da Cozinha.
VOLUME_SURFACES = ("orders", "exit", "kds")


@transaction.atomic
def save_volumes(
    order: Order,
    *,
    volumes: int,
    expected_revision: str | None = None,
    actor: str = "system",
    surface: str = "orders",
) -> None:
    """Grava quantos volumes (sacolas, caixas) o pedido leva, como quem embalou contou.

    Não existe volume deduzido: o número é declarado por quem embala, onde estiver
    (Gestor, posto Saída ou estação da Cozinha), e fica em ``Order.data["volumes"]``
    (inteiro). Zero apaga a declaração, e o cartão volta a mostrar a contagem de
    itens. O evento ``volumes_declared`` registra quem (``actor``) e de qual
    superfície (``surface``). Ver ``docs/reference/data-schemas.md``.
    """
    if isinstance(volumes, bool) or not isinstance(volumes, int) or not 0 <= volumes <= MAX_VOLUMES:
        raise OperatorRefusal(f"Volumes é um número inteiro de 0 a {MAX_VOLUMES}.")
    if surface not in VOLUME_SURFACES:
        raise OperatorRefusal(f"Superfície desconhecida para volumes: {surface!r}.")
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    _refuse_closed(order)
    if expected_revision is not None and expected_revision != operational_revision(order, field="volumes"):
        raise OrderStateConflict("Os volumes deste pedido mudaram. Confira o valor atual antes de gravar.")
    data = dict(order.data or {})
    if volumes:
        data["volumes"] = volumes
    else:
        data.pop("volumes", None)
    order.data = data
    order.save(update_fields=["data", "updated_at"])

    order.emit_event(
        event_type="volumes_declared",
        actor=actor,
        payload={"volumes": volumes, "actor": actor, "surface": surface},
    )


@transaction.atomic
def assign_order(order: Order, *, operator_id: int, operator_name: str, actor: str, expected_revision: str | None = None) -> None:
    """Claim an order for an operator ("estou atendendo"), stored in Order.data.

    Contextual, not structural → lives in the JSONField (no migration), per the
    Core extensibility contract. Idempotent: re-claiming refreshes the holder.
    """
    from django.utils import timezone

    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    _refuse_closed(order)
    if expected_revision is not None and expected_revision != operational_revision(order, field="assignment"):
        raise OrderStateConflict("Este campo mudou. Seu rascunho foi preservado; compare com o valor atual.")
    data = dict(order.data or {})
    data["assignment"] = {
        "operator_id": operator_id,
        "operator_name": operator_name,
        "at": timezone.now().isoformat(),
    }
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    order.emit_event(
        event_type="order_assigned",
        actor=actor,
        payload={"operator_id": operator_id, "operator_name": operator_name},
    )


@transaction.atomic
def unassign_order(order: Order, *, actor: str, expected_revision: str | None = None) -> None:
    """Release an order's operator claim. No-op if it was not claimed."""
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if expected_revision is not None and expected_revision != operational_revision(order, field="assignment"):
        raise OrderStateConflict("Este campo mudou. Seu rascunho foi preservado; compare com o valor atual.")
    data = dict(order.data or {})
    if data.pop("assignment", None) is None:
        return
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    order.emit_event(event_type="order_unassigned", actor=actor)


@transaction.atomic
def add_comment(order: Order, *, note: str, actor: str, expected_revision: str | None = None) -> None:
    """Append a timestamped operator comment to the order timeline (OrderEvent).

    Distinct from ``kitchen_note`` (a single editable blob): a comment is an
    immutable, attributed entry that shows up in the timeline like any other
    event — useful for a running operator log/handover.
    """
    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if expected_revision is not None and operational_revision(order, field="comment") != expected_revision:
        raise OrderStateConflict("A referência mudou. Confira o pedido antes de comentar.")
    text = (note or "").strip()
    if not text:
        raise ValueError("Comentário vazio")
    order.emit_event(event_type="operator_comment", actor=actor, payload={"note": text})


def _waiting_for_the_batch(order: Order, *, state: str | None = None) -> bool:
    """True enquanto a reserva de fila espera a fornada sair (``fermata``).

    Não é encomenda (não há data combinada com o cliente, então
    ``_preorder_not_due`` não a alcança) e não é falta de pagamento: é pão que
    ainda não foi assado. Degrada para False — pergunta que falha não pode
    travar o board.
    """
    try:
        from shopman.shop.services import waitlist

        return (waitlist.state_for(order) if state is None else state) == waitlist.FERMATA
    except Exception:
        # O quadro não mostra que o pedido espera a fornada.
        logger.warning("operator_orders.waiting_for_the_batch_failed ref=%s", order.ref, exc_info=True)
        return False


def _preorder_not_due(order: Order) -> bool:
    """True quando a encomenda é para uma data FUTURA — preparo abre só no dia."""
    from django.utils import timezone

    from shopman.shop.services import ifood_schedule
    from shopman.shop.services.order_helpers import get_commitment_date

    if ifood_schedule.is_scheduled(order):
        return not ifood_schedule.is_due(order)
    target = get_commitment_date(order)
    return target is not None and target > timezone.localdate()


def timezone_now_iso() -> str:
    from django.utils import timezone

    return timezone.now().isoformat()


def _sync_delivery_fulfillment(order: Order, next_status: str) -> None:
    """Keep the delivery fulfillment lifecycle aligned with operator actions."""
    if get_fulfillment_type(order) != "delivery":
        return
    if next_status not in {Order.Status.DISPATCHED, Order.Status.DELIVERED}:
        return

    from shopman.orderman.models import Fulfillment

    from shopman.shop.services import fulfillment as fulfillment_service

    fulfillment = order.fulfillments.order_by("pk").first()
    if fulfillment is None:
        fulfillment = fulfillment_service.create(order) or order.fulfillments.order_by("pk").first()
    if fulfillment is None:
        return

    if next_status == Order.Status.DISPATCHED:
        _advance_fulfillment_to(
            fulfillment,
            Fulfillment.Status.DISPATCHED,
            fulfillment_service,
        )
    elif next_status == Order.Status.DELIVERED:
        _advance_fulfillment_to(
            fulfillment,
            Fulfillment.Status.DELIVERED,
            fulfillment_service,
        )


def _advance_fulfillment_to(fulfillment, target_status: str, fulfillment_service) -> None:
    from shopman.orderman.models import Fulfillment

    if fulfillment.status == target_status:
        return
    if fulfillment.status == Fulfillment.Status.DELIVERED:
        return

    if target_status == Fulfillment.Status.DISPATCHED:
        if fulfillment.status == Fulfillment.Status.PENDING:
            fulfillment_service.update(fulfillment, Fulfillment.Status.IN_PROGRESS)
            fulfillment.refresh_from_db()
        if fulfillment.status == Fulfillment.Status.IN_PROGRESS:
            fulfillment_service.update(fulfillment, Fulfillment.Status.DISPATCHED)
        return

    if target_status == Fulfillment.Status.DELIVERED:
        if fulfillment.status in {Fulfillment.Status.PENDING, Fulfillment.Status.IN_PROGRESS}:
            _advance_fulfillment_to(
                fulfillment,
                Fulfillment.Status.DISPATCHED,
                fulfillment_service,
            )
            fulfillment.refresh_from_db()
        if fulfillment.status == Fulfillment.Status.DISPATCHED:
            fulfillment_service.update(fulfillment, Fulfillment.Status.DELIVERED)


def confirmation_block_reason(order: Order, *, payment_reads=None, channel_config=None, waitlist_state: str | None = None) -> str:
    """Consulta os mesmos guards do aceite, sem captura, reserva ou escrita.

    Na fila de espera, o dinheiro que falta não é atraso de pagamento: nada se
    cobra de propósito até o cliente confirmar a vaga (``charge_at="confirmation"``).
    Ali a frase diz o que o pedido espera (#3177); falar em "dinheiro que não
    entrou" faz alguém ligar para cobrar quem não tem o que pagar.
    """
    from shopman.orderman.exceptions import InvalidTransition

    from shopman.shop.lifecycle import ensure_confirmable, ensure_payment_captured

    if order.status != Order.Status.NEW:
        return "Pedido não está aguardando confirmação."
    if ifood_cancellation.is_pending(order):
        return "Cancelamento solicitado ao iFood. Aguardando confirmação."
    try:
        ensure_payment_captured(order, payment_reads=payment_reads, channel_config=channel_config)
        ensure_confirmable(order, channel_config=channel_config)
    except InvalidTransition as exc:
        if exc.code == "payment_not_captured":
            return _waitlist_wait_reason(order, state=waitlist_state) or exc.message
        return exc.message
    return ""


def _waitlist_wait_reason(order: Order, *, state: str | None = None) -> str:
    """O que a reserva da fila espera, quando ela ainda não deve dinheiro nenhum.

    Só os dois estados em que nada foi cobrado: esperando o lote (``fermata``) e
    esperando o cliente confirmar a vaga (``confirming``). Depois de confirmar, o
    pagamento foi pedido e a frase de pagamento volta a ser a verdade.
    """
    try:
        from shopman.shop.services import waitlist

        current = waitlist.state_for(order) if state is None else state
        if current == waitlist.FERMATA:
            return "Na fila de espera: o pedido espera o lote ficar pronto. Nada foi cobrado do cliente."
        if current == waitlist.CONFIRMING:
            from django.utils.dateparse import parse_datetime
            from shopman.utils.formatting import format_clock

            block = (order.data or {}).get(waitlist.WAITLIST_KEY) or {}
            deadline = parse_datetime(str(block.get("deadline") or ""))
            until = format_clock(deadline) if deadline else ""
            turn = f"ele tem até {until} para confirmar a vaga" if until else "falta ele confirmar a vaga"
            return f"O lote ficou pronto e a vez é do cliente: {turn}. Nada foi cobrado ainda."
    except Exception:  # silêncio-deliberado: a frase da fila só refina o motivo; sem ela vale a de pagamento, e a regra do aceite não muda
        logger.debug("operator_orders._waitlist_wait_reason degraded ref=%s", order.ref, exc_info=True)
    return ""


def operational_revision(order: Order, *, field: str = "advance") -> str:
    """Base opaca: nota/atribuição independentes; avanço cobre seus fatos canônicos."""
    from shopman.shop.services.remote_mutations import mutation_fingerprint

    data = order.data or {}
    if field in {"kitchen_note", "assignment", "volumes"}:
        state = data.get(field)
    elif field == "equipment":
        dispatch = data.get("dispatch") or {}
        state = {key: dispatch.get(key) for key in ("equipment", "equipment_out_at", "equipment_out_by", "equipment_back_at", "equipment_back_by")}
    elif field == "schedule":
        # Reagendar: o que a tela leu da data combinada e do estado do pedido.
        state = {"status": order.status, **{key: data.get(key) for key in ("delivery_date", "delivery_time_slot")}}
    elif field == "edit":
        # Editar a encomenda: o que a tela leu dos itens, do total, do
        # recebimento, da data, da observação e do dinheiro. Qualquer um mudou
        # por outra porta (outra tela, pagamento que entrou), a edição recusa.
        state = {
            "status": order.status,
            "total_q": order.total_q,
            **{key: data.get(key) for key in (
                "adjustment", "order_notes", "fulfillment_type", "delivery_address",
                "delivery_address_structured", "delivery_date", "delivery_time_slot",
                "payment",
            )},
            "access_key": getattr(fiscal_service.note(order), "access_key", ""),
        }
    elif field == "comment":
        # Append-only comments commute; unrelated comments/notes need no overwrite.
        state = {"channel_ref": order.channel_ref}
    elif field == "advance":
        state = {
            "status": order.status, "total_q": order_composition.effective_total_q(order),
            "transitions": order.get_transitions(),
            "data": {key: data.get(key) for key in (
                "payment", "availability_decision", "waitlist", "fulfillment_type",
                "delivery_method", "delivery_date", "commitment_date", "dispatch",
                "ifood_cancellation_request", "ifood", "pending_handoff", "auto_ready",
            )},
        }
    else:
        raise ValueError("Unknown revision field")
    return mutation_fingerprint({"version": 1, "order": order.ref, "field": field, "state": state})


def _undo_handoff_action(order: Order, *, authorized: bool, actor_id, permission_reason: str):
    """O "Desfazer" da saída pedida, enquanto a janela está aberta (ou ``None``)."""
    from shopman.shop.projections.types import Action
    from shopman.shop.services import order_undo

    record = order_undo.pending_handoff(order)
    if not record:
        return None
    window_open = order_undo.handoff_window_open(order)
    return Action(
        ref="undo-handoff", kind="mutation", label="Desfazer", priority="primary",
        enabled=authorized and window_open,
        reason=(permission_reason if not authorized else "" if window_open else "O prazo para desfazer acabou."),
        method="POST", idempotency="required",
        payload_schema={"expected_actor_id": actor_id, "token": record["token"], "base_revision": operational_revision(order)},
    )


def _kitchen_will_conclude(order: Order) -> bool:
    """A Cozinha tem ticket aberto deste pedido e o pronto automático está ligado."""
    from shopman.shop.adapters import kds as kds_adapter
    from shopman.shop.services import order_undo

    if not order_undo.auto_ready_enabled(order):
        return False
    return kds_adapter.get_tickets(order).filter(status__in=["pending", "in_progress"]).exists()


def operational_actions(order: Order, *, user=None, waitlist_state: str | None = None, payment_reads=None, channel_config=None):
    """Elegibilidade canônica; cliente só renderiza. API ainda revalida sob lock."""
    from shopman.shop.projections.types import Action

    authorized = bool(user and user.is_active and user.is_staff and user.has_perm("shop.manage_orders"))
    # Quem só expede (SUITE-UX §15): avança a saída do pedido pronto e desfaz
    # (a saída, o pronto automático). O resto continua de quem gerencia.
    expedite = not authorized and expedites_only(user)
    permission_reason = "Identifique uma pessoa com permissão para gerenciar pedidos."
    actions = []
    actor_id = getattr(user, "pk", None)
    if order.status == Order.Status.NEW:
        reason = confirmation_block_reason(order, payment_reads=payment_reads, channel_config=channel_config, waitlist_state=waitlist_state) if authorized else permission_reason
        actions.append(Action(
            ref="confirm", kind="mutation", label="Aceitar", priority="primary",
            enabled=not reason, reason=reason, method="POST", idempotency="required",
            payload_schema={"expected_actor_id": actor_id, "base_revision": operational_revision(order)},
        ))
        from shopman.shop.policies.ifood_concluded import concluded_refusal

        reject_reason = (concluded_refusal(order, verb="recusar") or "") if authorized else permission_reason
        actions.append(Action(
            ref="reject", kind="mutation", label="Recusar", priority="danger",
            enabled=not reject_reason, reason=reject_reason,
            method="POST", idempotency="required", payload_schema={"expected_actor_id": actor_id, "base_revision": operational_revision(order)},
            confirmation={"required": True},
        ))
    elif pending_handoff_action := _undo_handoff_action(order, authorized=authorized or expedite, actor_id=actor_id, permission_reason=permission_reason):
        # A saída foi pedida e ainda pode ser desfeita: o único gesto do card é
        # desfazer. Avançar de novo seria repetir a mesma saída.
        actions.append(pending_handoff_action)
    elif next_status_for(order) and not waits_for_courier(order):
        labels = {
            "preparing": "Iniciar preparo", "ready": "Marcar pronto",
            "dispatched": "Marcar saída para entrega", "delivered": "Marcar como entregue",
            "completed": "Marcar como retirado" if order.status == "ready" else "Concluir",
        }
        target = next_status_for(order)
        if target == Order.Status.DISPATCHED:
            from shopman.shop.adapters.delivery_devices import needs_card_machine

            if needs_card_machine(order):
                labels["dispatched"] = "Saiu com a maquininha"
        if authorized:
            reason = advance_block_message(
                gestor_advance_block(order, waitlist_state=waitlist_state, payment_reads=payment_reads), order,
            )
        elif expedite:
            reason = expedite_refusal(order, target_status=target) or advance_block_message(
                gestor_advance_block(order, waitlist_state=waitlist_state, payment_reads=payment_reads), order,
            )
        else:
            reason = permission_reason
        # "Pronto" é fato que o sistema sabe quando a Cozinha conclui (L1): com o
        # pronto automático ligado e ticket aberto na cozinha, o "Marcar pronto"
        # sai do card e fica no menu do pedido (``priority="menu"``), para a
        # estação sem tela e para o caso que o sistema não viu.
        # Na ENTREGA, quem decide o pronto é o operador (decisão do dono,
        # 13/10/2026): ele sabe se a sacola está pronta e chama o entregador na
        # hora. O "Marcar pronto" fica à vista mesmo com ticket na Cozinha.
        # Com ENTREGADOR DO iFOOD é o iFood quem chama, coleta e conclui (dono,
        # 12/11/2026, pedido 3417): o pronto sai do KDS, a coleta (DSP) fecha o
        # pedido sozinha, a conclusão do iFood (CON) encerra, e o Gestor mostra o
        # andamento do entregador. "Pronto", "Saiu" e "Entregue" ficam no menu,
        # como reserva para o caso que o sistema não viu.
        ifood_courier = (
            order.channel_ref == "ifood"
            and get_fulfillment_type(order) == "delivery"
            and str(((order.data or {}).get("ifood") or {}).get("delivered_by") or "").upper() == "IFOOD"
        )
        priority = (
            "menu"
            if (target == Order.Status.READY and get_fulfillment_type(order) != "delivery" and _kitchen_will_conclude(order))
            or (ifood_courier and target in (Order.Status.READY, Order.Status.DISPATCHED, Order.Status.DELIVERED))
            else "primary"
        )
        actions.append(Action(
            ref="advance", kind="mutation", label=labels[target], priority=priority,
            enabled=not reason, reason=reason, method="POST", idempotency="required",
            payload_schema={"expected_actor_id": actor_id, "target_status": target, "base_revision": operational_revision(order)},
        ))
    from shopman.shop.services import order_undo

    auto_ready = order_undo.ready_hold(order)
    if auto_ready and not order_undo.pending_handoff(order):
        actions.append(Action(
            ref="undo-ready", kind="mutation", label="Desfazer", priority="secondary",
            enabled=authorized or expedite, reason="" if authorized or expedite else permission_reason,
            method="POST", idempotency="required",
            payload_schema={"expected_actor_id": actor_id, "token": auto_ready["token"], "base_revision": operational_revision(order)},
        ))
    # Volumes: quem embalou declara, onde estiver. Quem só expede (posto Saída,
    # Cozinha) também embala, então o gesto é dele também.
    closed = order.status in CLOSED_ORDER_STATUSES
    can_pack = (authorized or expedite) and not closed
    actions.append(Action(
        ref="volumes", kind="mutation", label="Declarar volumes",
        enabled=can_pack,
        reason="" if can_pack else CLOSED_ORDER_MESSAGE if closed else permission_reason,
        method="POST", idempotency="required",
        payload_schema={"expected_actor_id": actor_id, "base_revision": operational_revision(order, field="volumes")},
    ))
    for ref, label, field in (
        ("notes", "Salvar nota", "kitchen_note"),
        ("comment", "Adicionar comentário", "comment"),
        ("unassign", "Liberar atendimento", "assignment") if (order.data or {}).get("assignment") else ("assign", "Atender", "assignment"),
    ):
        # Encerrado, só o comentário segue: é o histórico. O resto prometeria um
        # efeito (ticket da cozinha, embalagem, atendimento) que já não existe.
        # "Liberar" continua, para não deixar um atendimento preso num pedido fechado.
        blocked = closed and ref in {"notes", "assign"}
        enabled = authorized and not blocked
        actions.append(Action(
            ref=ref, kind="mutation", label=label, enabled=enabled,
            reason="" if enabled else CLOSED_ORDER_MESSAGE if blocked else permission_reason,
            method="POST", idempotency="required",
            payload_schema={"expected_actor_id": actor_id, "base_revision": operational_revision(order, field=field)},
        ))
    # "Entregador voltou": um gesto fecha a saída inteira (entrega, dinheiro,
    # troco e maquininha). Só existe quando o entregador tem algo a devolver.
    if courier_return_members(order):
        actions.append(Action(
            ref="courier-back", kind="mutation", label="Entregador voltou", priority="primary",
            enabled=authorized, reason="" if authorized else permission_reason,
            method="POST", idempotency="required", confirmation={"required": True},
            payload_schema={"expected_actor_id": actor_id, "base_revision": trip_revision(order)},
        ))
    custody = equipment_custody(order)
    if custody.equipment:
        actions.append(Action(
            ref="equipment-back", kind="mutation", label="Maquininha voltou",
            enabled=authorized and custody.pending,
            reason=(permission_reason if not authorized else "A maquininha deste pedido já voltou." if not custody.pending else ""),
            method="POST", idempotency="required",
            payload_schema={"expected_actor_id": actor_id, "base_revision": operational_revision(order, field="equipment")},
        ))
    return tuple(actions)
