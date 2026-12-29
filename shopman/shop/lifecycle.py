"""
Declarative dispatch — lifecycle coordination for orders.

Signal `order_changed` → dispatch(order, phase) → services.

dispatch() reads ChannelConfig and calls the appropriate services based on
payment.timing, fulfillment.timing, confirmation.mode, and stock.check_on_commit.

No lifecycle classes — behavior is purely configuration-driven.

Timing × Phase table:
    payment.timing:
        "external"    → no payment.initiate pelo lifecycle (balcão/marketplace;
                        o PDV chama payment.initiate por conta própria ao fechar a venda)
        "at_commit"   → payment.initiate on commit
        "post_commit" → payment.initiate on confirmed (default)

    fulfillment.timing:
        "at_commit"   → fulfillment.create on commit
        "post_commit" → fulfillment.create on ready (default)
        "external"    → no fulfillment.create

    stock.check_on_commit:
        True  → per-item availability check before stock.hold (POS, marketplace)
        False → skip check (web storefront validates during checkout)

    confirmation.mode:
        "immediate"    → auto-confirm on commit
        "auto_confirm" → auto-confirm after timeout if operator doesn't cancel
        "auto_cancel"  → auto-CANCEL after timeout if operator doesn't confirm
        "manual"       → wait for operator, no timeout
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from shopman.orderman.models import Directive, Order
from shopman.utils.monetary import format_money

from shopman.shop.config import ChannelConfig
from shopman.shop.services import (
    availability,
    cancellation,
    customer,
    fiscal,
    fulfillment,
    ifood_cancellation,
    ifood_schedule,
    loyalty,
    notification,
    payment,
    payment_gate,
    stock,
)
from shopman.shop.services.business_calendar import (
    current_business_state,
    next_operational_deadline,
)
from shopman.shop.services.order_helpers import (
    customer_holds_the_goods,
    get_commitment_date,
    is_counter_takeaway,
    is_test_order,
)

logger = logging.getLogger(__name__)


def has_availability_approval(order) -> bool:
    """Return True when the order carries an explicit positive availability decision."""
    decision = (order.data or {}).get("availability_decision", {})
    if decision.get("approved") is not True:
        return False
    if "decisions" in decision:
        return True
    return bool(decision.get("items"))


def ensure_confirmable(order, *, channel_config=None) -> None:
    """Enforce the operational precondition for moving an order into CONFIRMED.

    This checks cancellation requests and availability. Payment capture is guarded separately by
    :func:`ensure_payment_captured` on every path that can move an order into
    ``CONFIRMED``.
    """
    from shopman.orderman.exceptions import InvalidTransition


    if order.channel_ref == "ifood" and _ifood_cancellation_pending(order):
        raise InvalidTransition(
            code="ifood_cancellation_pending",
            message="Aguarde a confirmação do cancelamento pelo iFood antes de confirmar o pedido.",
            context={"order_ref": order.ref, "status": order.status},
        )

    if has_availability_approval(order):
        return

    config = channel_config if channel_config is not None else ChannelConfig.for_channel(order.channel_ref)
    if config.payment.timing == "external":
        return

    raise InvalidTransition(
        code="availability_not_approved",
        message=(
            "O pedido ainda não pode ser aceito: a disponibilidade dos itens ainda não foi confirmada. "
            "Tente de novo em instantes; se continuar, recuse com o motivo."
        ),
        context={
            "order_ref": order.ref,
            "status": order.status,
            "availability_decision": (order.data or {}).get("availability_decision"),
        },
    )


# Payment methods que NÃO passam por captura de intent (Payman).
# Canonical refs: cash, credit, debit, external.
# "pix" e "card" NÃO estão aqui — esses precisam de intent captured.
_OFFLINE_PAYMENT_METHODS = {
    "external",
    "cash", "credit", "debit",
    "",
}
# `link` é o pedido remoto anotado no PDV: passa por gateway e o dinheiro chega
# quando o cliente paga — antecipado e digital como o Pix e o cartão da loja.
# A lista mora no `payment_gate`, a régua única que o Gestor e a Saída do KDS
# também consultam: dois conjuntos de métodos digitais seriam duas regras.
_UPFRONT_DIGITAL_PAYMENT_METHODS = payment_gate.UPFRONT_DIGITAL_PAYMENT_METHODS


def ensure_payment_captured(order, *, payment_reads=None, channel_config=None) -> None:
    """Raise InvalidTransition when an upfront Shopman payment intent is not captured.

    Guard is skipped for channels whose ``payment.timing`` is ``external``
    (marketplace, POS) — those payments are handled outside Shopman and the
    order payload's ``payment.method`` string is not a Payman intent.
    """
    from shopman.orderman.exceptions import InvalidTransition

    payment = (order.data or {}).get("payment") or {}

    # External timing channels (iFood, POS) manage payment outside Shopman;
    # the guard doesn't apply.
    config = channel_config if channel_config is not None else ChannelConfig.for_channel(order.channel_ref)
    if config.payment.timing == "external":
        return

    requires_upfront_payment = _requires_captured_payment_before_confirmation(order, config)
    if not requires_upfront_payment:
        return

    method = _payment_method(order, config)
    if method in _OFFLINE_PAYMENT_METHODS:
        return

    intent_ref = payment.get("intent_ref")
    if (_payment_is_captured(order) if payment_reads is None else
            payment_gate.payment_is_captured(order, payment_reads=payment_reads)):
        return
    if method == "card" and _card_authorization_is_held(order, payment_reads=payment_reads):
        # Cartão autorizado no pedido (captura manual): o dinheiro está reservado
        # e o aceite é que cobra (``_on_accepted`` → ``payment.capture``). Exigir
        # captura ANTES do aceite travava o pedido: ninguém conseguia aceitar.
        return

    raise InvalidTransition(
        code="payment_not_captured",
        message="Pagamento ainda não confirmado. Aceite o pedido quando o dinheiro entrar.",
        context={
            "order_ref": order.ref,
            "status": order.status,
            "payment_method": method,
            "payment_status": (payment.get("status") or None),
            "intent_ref": intent_ref,
        },
    )


def _card_authorization_is_held(order, *, payment_reads=None) -> bool:
    """O cartão do pedido está autorizado (reservado, ainda não cobrado)?"""
    try:
        status = payment.get_payment_status(order) if payment_reads is None else (
            payment.get_payment_status(order, payment_reads=payment_reads)
        )
    except Exception:
        logger.warning("lifecycle.card_authorization_lookup_failed order=%s", order.ref, exc_info=True)
        return False
    return str(status or "").lower() == "authorized"


def secure_stock(order) -> None:
    """Gate duro de estoque do commit — roda DENTRO da transação do CommitService.

    Conectado ao signal ``order_changed`` (event ``created``), que o
    ``CommitService._do_commit`` emite dentro do bloco atômico: uma falha de
    reserva desfaz a transação inteira e o pedido nunca nasce. Isso é o que
    impede oversell sob concorrência — o ``select_for_update`` de Quant no
    Stockman serializa os commits do mesmo SKU, e o checkout que chega sem
    estoque falha com a recusa externa de falta de estoque em vez de criar
    um pedido impossível de separar (e de cobrar o cliente por ele).

    Escopo segue o mesmo critério de ``ensure_confirmable``:

    - ``payment.timing == "external"`` (PDV, marketplace): o pedido já está
      consumado no mundo físico/externo — rejeitar aqui cancelaria uma venda
      real. Mantêm o caminho otimista do ``_on_commit`` (reserva best-effort +
      ``stock_hold_gap`` alert).
    - ``stock.check_on_commit``: o canal usa o gate próprio do dispatch
      (check → hold → verify, com cancelamento auditável).
    - Demais canais (loja online, WhatsApp, defaults): estoque garantido ou o
      commit falha.

    Os holds ficam em ``order.data["hold_ids"]`` — o ``stock.hold`` do
    ``_on_commit`` é idempotente e vira no-op. Como os holds commitam na MESMA
    transação do pedido, um crash entre o COMMIT e o dispatch nunca deixa
    pedido sem reserva (o sweeper re-despacha o resto).
    """
    config = ChannelConfig.for_channel(order.channel_ref)

    if config.payment.timing == "external":
        return
    if config.stock.check_on_commit:
        return

    stock.hold(order, require_all=True)


# Fases com marcador durável de conclusão em order.data["lifecycle"] (ver
# docs/reference/data-schemas.md). O dispatch roda pós-commit, fora de qualquer
# durabilidade: um crash/deploy entre o COMMIT da transição e o fim do handler
# perde a fase inteira (hold, fulfill, ticket KDS, notificação). dispatch()
# grava o marcador após o handler retornar; sweep_stuck_orders re-despacha,
# idempotente, as fases sem marcador.
#: A etapa do ciclo, como o Gestor a chama. Os nomes internos (``on_paid``)
#: apareciam crus no alerta de etapa travada.
PHASE_LABELS = {
    "on_commit": "entrada do pedido",
    "on_accepted": "aceite",
    "on_paid": "pagamento",
    "on_preparing": "início do preparo",
    "on_ready": "pedido pronto",
    "on_dispatched": "saída para entrega",
    "on_delivered": "entrega",
    "on_completed": "conclusão",
    "on_cancelled": "cancelamento",
    "on_returned": "devolução",
}


def phase_stuck_message(ref: str, phase: str, detail: str = "") -> str:
    """O alerta de etapa travada: o que houve, o que pode ter faltado, quem cuida."""
    label = PHASE_LABELS.get(phase, phase)
    message = (
        f"O pedido {ref} travou na etapa automática de {label}. O que o sistema faz sozinho "
        "nessa hora (estoque, nota, aviso ao cliente) pode não ter acontecido. O suporte "
        "recebeu este aviso por e-mail; até ele conferir, não refaça a etapa à mão."
    )
    if detail:
        message += f" Detalhe técnico: {detail}"
    return message


QUEUED_PHASES = frozenset({"on_preparing", "on_ready", "on_dispatched", "on_delivered", "on_completed", "on_returned"})
#: As fases tardias e o aceite da venda de balcão (:func:`hand_counter_accept_to_worker`).
WORKER_PHASES = QUEUED_PHASES | {"on_accepted"}
DURABLE_PHASES = frozenset({"on_commit", "on_accepted", "on_paid", "on_cancelled"}) | QUEUED_PHASES
LIFECYCLE_DATA_KEY = "lifecycle"
PHASE_DONE = "done"


#: O pedido já fechou: o trabalho do preparo (cozinha e aviso) não é mais devido.
_CLOSED_STATUSES = frozenset({"completed", "cancelled", "returned"})
#: O pedido já passou do preparo: pronto, saiu ou entregue, ou fechado.
_PAST_PREPARING_STATUSES = _CLOSED_STATUSES | {"ready", "dispatched", "delivered"}
#: Quem fecha o pedido por REPARO: os fatos do iFood aplicados quando chegam ou
#: depois (``ifood_events``, ``reconcile_ifood_orders``), com ``system:ifood:<fato>``.
_REPAIR_ACTOR_PREFIX = "system:ifood"


def phase_superseded(order, phase: str) -> bool:
    """A fase chegou tarde e não deve mais nada: fecha sem alerta crítico (#3029).

    Dois casos, medidos nos alertas de 19/11/2026:

    - o pedido de TESTE (``is_test_order``): é inerte, não deve cozinha, nota nem
      aviso a ninguém;
    - o preparo que encontra o pedido levado ADIANTE PELO REPARO. O reparo do
      iFood (#2817) leva o pedido de ``accepted`` a ``completed`` num instante, e a
      fase do preparo, enfileirada, chega depois. O mesmo com a coleta do
      entregador do iFood (DSP) aplicada logo depois do "Iniciar preparo": o
      pedido já saiu (IFOOD-261205-2013, 17/12/2026). Quem levou o pedido adiante
      foi o fato do iFood, não a casa.

    O preparo obsoleto de um pedido real fechado pela casa (cancelado no Gestor,
    concluído no balcão) continua visível: a tarefa falha e o alerta sai, porque
    alguém precisa saber que a cozinha nunca recebeu aquele pedido. Fase que não
    pode mais rodar num pedido real é travamento, com o alerta crítico.
    """
    if is_test_order(order):
        return True
    if phase == "on_accepted":
        # A venda de balcão desfeita antes de o worker fazer o aceite.
        return order.status in ("cancelled", "returned")
    if phase != "on_preparing" or order.status not in _PAST_PREPARING_STATUSES:
        return False
    return _closed_by_repair(order)


def _closed_by_repair(order) -> bool:
    """O último ``status_changed`` que levou o pedido ao estado atual veio do reparo?"""
    actor = (
        order.events.filter(type="status_changed", payload__new_status=order.status)
        .order_by("-seq")
        .values_list("actor", flat=True)
        .first()
    )
    return bool(actor) and str(actor).startswith(_REPAIR_ACTOR_PREFIX)


def phase_complete(order, phase: str) -> bool:
    """True quando a fase tem marcador durável de conclusão em order.data."""
    return ((order.data or {}).get(LIFECYCLE_DATA_KEY) or {}).get(phase) == PHASE_DONE


def enqueue_phase(order, phase: str, *, worker_at=None):
    """Record missing phase work in the same transaction as its status transition."""
    from shopman.shop.directives import (
        LIFECYCLE_PHASE_RECEIPT_SCOPE,
        ORDER_LIFECYCLE_PHASE,
        create_persistently_deduped,
    )

    if phase not in WORKER_PHASES:
        raise ValueError(f"Unsupported queued lifecycle phase: {phase}")
    if phase_complete(order, phase):
        return None
    from shopman.shop.services import order_undo

    payload = {"order_ref": order.ref, "channel_ref": order.channel_ref, "phase": phase}
    dedupe_key = f"lifecycle.phase:{order.ref}:{phase}"
    # Pronto automático: o que sai da casa espera a janela do desfazer. O token
    # entra na identidade (o pronto desfeito e refeito é outra fase devida) e no
    # payload (a directive do pronto desfeito vira no-op no handler).
    held_until, hold_token = order_undo.held_until(order, phase)
    if hold_token:
        payload["hold_token"] = hold_token
        dedupe_key = f"{dedupe_key}:{hold_token}"
    return create_persistently_deduped(
        ORDER_LIFECYCLE_PHASE,
        payload=payload,
        dedupe_key=dedupe_key,
        receipt_scope=LIFECYCLE_PHASE_RECEIPT_SCOPE,
        available_at=held_until or worker_at,
        worker_only=worker_at is not None,
    )


def _recorded_phase(order_ref: str, phase: str = "on_accepted"):
    return Directive.objects.filter(topic="order.lifecycle_phase", dedupe_key=f"lifecycle.phase:{order_ref}:{phase}")


def release_counter_accept(order_ref: str, at) -> None:
    """O fechamento acabou: o worker já pode fazer o aceite, a partir de ``at``. Nunca adia."""
    _recorded_phase(order_ref).filter(status="queued", attempts=0, available_at__gt=at).update(available_at=at)


def settle_counter_accept(order) -> bool:
    """Faz já o aceite que espera o worker: quem vai cancelar, devolver ou avançar o pedido chama antes.

    Roda inteiro, com as fases que ele abriu, em vez de se dar por nunca feito: a mercadoria já saiu com o
    cliente, e a baixa é o fato que o cancelamento e a devolução desfazem. Com o pedido travado, o worker
    espera e acha tudo cumprido. ``False``: não é venda que o fechamento entregou ao worker.
    """
    if not _recorded_phase(order.ref).exists():
        return False
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        for phase in ("on_accepted", "on_preparing", "on_ready", "on_completed"):
            undone = locked.status in (Order.Status.CANCELLED, Order.Status.RETURNED)
            if not undone and not phase_complete(locked, phase) and _recorded_phase(order.ref, phase).exists():
                dispatch(locked, phase)
    order.refresh_from_db()
    return True


def hand_counter_accept_to_worker(order) -> bool:
    """O aceite da venda de balcão corre no worker; só a via da Cozinha sai na hora.

    O troco e a gaveta esperam a resposta, e o aceite era metade desse tempo (#6328). A
    directive nasce na transação que aceitou o pedido: a queda do servidor não a perde.
    ``False``: não é venda de balcão com o dinheiro assentado, e o aceite roda como sempre.
    """
    if not _counter_handoff(order):
        return False
    # Quem solta é o fechamento (``release_counter_accept``). A hora só vale se ele cair antes:
    # passa dos 25 s em que a tela do PDV desiste de esperar.
    enqueue_phase(order, "on_accepted", worker_at=timezone.now() + timedelta(seconds=30))
    order_pk = order.pk

    def send_to_kitchen() -> None:
        try:
            with transaction.atomic():
                locked = Order.objects.select_for_update().get(pk=order_pk)
                if locked.status == Order.Status.ACCEPTED:  # cancelado antes da via: a Cozinha não a recebe
                    _dispatch_physical_work(locked)
        except Exception:
            # O aceite, no worker, manda de novo o que faltar: a via é por linha.
            logger.exception("lifecycle.counter_kitchen_dispatch_failed order_pk=%s", order_pk)

    transaction.on_commit(send_to_kitchen)
    return True


def dispatch(order, phase: str) -> None:
    """Resolve ChannelConfig and call services for the given phase.

    Exceptions propagate — an order stuck in an inconsistent state is worse
    than a visible error. Callers (signal handlers) are responsible for
    surfacing failures appropriately. Fases em ``DURABLE_PHASES`` ganham o
    marcador de conclusão APÓS o handler retornar; se o handler levantar, o
    marcador não é gravado e o sweeper re-despacha.
    """
    config = ChannelConfig.for_channel(order.channel_ref)

    handler = _PHASE_HANDLERS.get(phase)
    if handler is None:
        logger.warning("dispatch: unknown phase %s for order %s", phase, order.ref)
        return
    handler(order, config)
    if phase in DURABLE_PHASES:
        _mark_phase_complete(order, phase)
    if phase != "on_commit":
        _resolve_acceptance_alerts(order)


def _resolve_acceptance_alerts(order) -> None:
    """O pedido saiu de ``new``: os avisos de aceite no bolso somem (#2324)."""
    if order.status == Order.Status.NEW:
        return
    try:
        from shopman.shop.services import order_acceptance_alerts

        order_acceptance_alerts.resolve(order)
    except Exception:
        # O sino reconcilia na leitura; aviso preso não pode derrubar a transição.
        logger.exception("order_acceptance_alerts.resolve_failed order=%s", order.ref)


# ── Phase handlers ──


def _on_commit(order, config: ChannelConfig) -> None:
    """Order created: ensure customer, check availability, hold stock,
    redeem loyalty, handle confirmation."""
    customer.ensure(order)

    defer_hold = ifood_schedule.defer_stock_hold(order)
    if config.stock.check_on_commit and not defer_hold:
        if not _check_availability(order, config):
            return  # order cancelled

    if not defer_hold:
        stock.hold(order)

    if config.stock.check_on_commit and not defer_hold and (order.data or {}).get("hold_ids"):
        if not _verify_holds(order):
            return  # order cancelled

    decisions = (order.data or {}).get("availability_decision", {}).get("decisions")
    if not decisions:
        # O disponível é o que a reserva achou, não o pedido (#2559): sem portão
        # no commit, ``available_qty`` saía igual ao pedido e a demanda sem
        # fornada sumia da decisão.
        decisions = stock.availability_decisions_from_holds(order)
    if not defer_hold:
        try:
            stock.alert_demand_over_plan(order)
        except Exception:
            # O aviso é rastro para a Produção; não pode derrubar o commit.
            logger.exception("stock.alert_demand_over_plan_failed order=%s", order.ref)
    _record_availability_decision(
        order,
        approved=True,
        source="stock.check_on_commit" if config.stock.check_on_commit else "stock.hold",
        decisions=decisions,
    )

    loyalty.redeem(order)
    _record_coupon_use(order)

    if _should_initiate_payment_on_commit(order, config):
        payment.initiate(order)
    if config.fulfillment.timing == "at_commit":
        fulfillment.create(order)

    # Fire "order_received" for non-immediate modes: o cliente fica esperando
    # (auto_confirm 5min, manual indefinido) — sem esse aviso, silêncio total.
    # Em `immediate`, o _on_accepted dispara `order_accepted` logo em seguida,
    # então duplicar aqui seria ruído.
    if config.confirmation.mode != "immediate":
        notification.send(order, "order_received")

    _handle_confirmation(order, config)

    # O marcador durável de on_commit é gravado pelo dispatch() ao retornar.
    # Os early-returns acima são cancelamentos (saem de NEW e ganham o marcador
    # de on_cancelled pelo próprio dispatch da fase de cancelamento).


def _mark_phase_complete(order, phase: str) -> None:
    """Grava order.data['lifecycle'][phase]='done' (ver docs/reference/data-schemas.md).

    Lê o ``data`` fresco do banco antes de gravar: um dispatch aninhado
    (transição de status dentro do handler) pode ter marcado outra fase nesse
    meio-tempo, e um save cego do instance em memória perderia esse marcador.
    """
    from shopman.shop.services.order_helpers import merge_order_data

    merge_order_data(order, {phase: PHASE_DONE}, block=LIFECYCLE_DATA_KEY)
    if phase == "on_ready":
        # A TV do salão espera esta fase para dizer "Pronto para retirar" (a janela
        # de desfazer do pronto, #3167). Sem o aviso, o número só subia na leitura
        # de reserva, até 30 s depois do aviso ao cliente.
        try:
            from shopman.shop.handlers._sse_emitters import emit_pickup_board_changed

            emit_pickup_board_changed()
        except Exception:
            logger.warning("lifecycle.pickup_board_emit_failed order=%s", order.ref, exc_info=True)


def _record_coupon_use(order) -> None:
    """Conta o uso do cupom no commit — senão ``max_uses`` é decorativo.

    Marca ``order.data['coupon_use_recorded']`` quando conta, para o cancel
    devolver o uso EXATO (e nunca decrementar o de outro pedido).
    """
    coupon = ((order.snapshot or {}).get("pricing") or {}).get("coupon") or {}
    code = str(coupon.get("code") or "").strip()
    if not code or int(coupon.get("discount_q") or 0) <= 0:
        return
    try:
        from shopman.shop.services import promotions as promotion_service

        if promotion_service.record_coupon_use(code):
            data = dict(order.data or {})
            data["coupon_use_recorded"] = code
            order.data = data
            order.save(update_fields=["data", "updated_at"])
            if promotion_service.is_concierge_coupon(code):
                # Transparência (dono, 03/10/2026): o desconto que a Concierge
                # concedeu aparece no histórico do pedido, com valor e cupom.
                order.emit_event(
                    event_type="concierge_discount",
                    actor="concierge",
                    payload={
                        "note": (
                            f"Desconto concedido pela Concierge a pedido do cliente: "
                            f"R$ {format_money(int(coupon.get('discount_q') or 0))} (cupom {code})"
                        ),
                        "coupon_code": code,
                        "discount_q": int(coupon.get("discount_q") or 0),
                    },
                )
        else:
            # Cupom esgotou entre o carrinho e o commit (corrida): a venda
            # já saiu com o desconto. Contador fica no teto (não estoura),
            # mas o operador precisa saber do resgate acima do limite.
            _alert_coupon_over_redeemed(order, code)
    except Exception:
        logger.warning("lifecycle.coupon_use_count_failed order=%s code=%s", order.ref, code, exc_info=True)


def _release_coupon_use(order) -> None:
    """Devolve o uso do cupom quando o pedido é cancelado/expira."""
    code = str((order.data or {}).get("coupon_use_recorded") or "").strip()
    if not code:
        return
    try:
        from shopman.shop.services import promotions as promotion_service

        promotion_service.release_coupon_use(code)
        data = dict(order.data or {})
        data.pop("coupon_use_recorded", None)
        order.data = data
        order.save(update_fields=["data", "updated_at"])
    except Exception:
        logger.warning("lifecycle.coupon_use_release_failed order=%s code=%s", order.ref, code, exc_info=True)


def _alert_coupon_over_redeemed(order, code: str) -> None:
    from shopman.shop.services.observability import create_operator_alert

    create_operator_alert(
        type="coupon_over_redeemed",
        severity="warning",
        message=(
            f"Cupom {code} foi aplicado no pedido {order.ref} mas já tinha "
            "atingido o limite de usos (corrida entre carrinhos). Conferir."
        ),
        order_ref=order.ref,
        dedupe_key=f"coupon_over_redeemed:{order.ref}",
    )


def _on_accepted(order, config: ChannelConfig) -> None:
    """Order confirmed: dispatch KDS tickets, initiate payment (if post_commit),
    fulfill stock (if no digital payment), notify."""

    if _requires_payment_before_physical_work(order, config) and not _payment_is_captured(order):
        if _payment_method(order, config) == "card" and _payment_is_authorized(order):
            payment.capture(order)
        elif config.payment.timing == "post_commit":
            payment.initiate(order)

        if not _payment_is_captured(order):
            # No PDV o comprovante (QR/copia-e-cola/checkout_url) só existe ao
            # final de close_sale. O próprio writer enfileira a mensagem depois
            # de persistir esse payload; antecipá-la aqui cria uma corrida e pode
            # enviar uma cobrança sem meio de pagamento. Canais remotos seguem
            # usando o lifecycle como dono do pedido de pagamento.
            if (order.data or {}).get("origin_channel") != "pos":
                notification.send(order, "payment_requested")
            return

    # Encomenda: pedido para data FUTURA confirma hoje, mas o trabalho físico
    # (KDS) e a baixa de estoque só disparam NA data — a directive é o
    # despertador. O pedido de sábado não pode ir pra cozinha na terça.
    if awaits_kitchen_release(order):
        _schedule_preorder_activation(order)
        notification.send(order, "order_accepted")
        return

    if ifood_schedule.is_scheduled(order) and "hold_ids" not in (order.data or {}):
        stock.hold(order)

    # Aceito vai para a Cozinha AGORA, em todo canal (decisão do dono,
    # 06/11/2026: "a verdade é da cozinha, o gestor é um atalho"). Com
    # prep_start="operator" os tickets esperam "Iniciar preparo" no posto e o
    # pedido segue Aceito; é o início do ticket (ou o atalho do Gestor, que
    # chama o mesmo ato) que o põe em preparo. Honesto com o cliente remoto.
    physical_work_dispatched = _dispatch_physical_work(order)

    if _stock_fulfill_allowed(order, config):
        stock.fulfill(order)

    # Quem já levou a mercadoria não recebe aviso de pedido. A copy de
    # ``order_accepted`` é da esteira remota ("Seu pedido {ref} foi
    # confirmado…") e no balcão é falsa por construção: o cliente pagou, pegou o
    # pão e saiu — avisá-lo de que "a loja confirmou seu pedido" o faz procurar
    # uma compra online que ele nunca fez.
    counter_handoff = _counter_handoff(order)
    if not counter_handoff:
        notification.send(order, "order_accepted")

    if physical_work_dispatched:
        if _prep_starts_automatically(config):
            _mark_preparing_after_physical_work_dispatch(order)
        return

    # Venda de balcão sem trabalho físico: o pão já saiu pela porta. Não há
    # esteira a percorrer — os cinco estados são um evento só, já ocorrido.
    # O gate é config-driven: só fecha se o CANAL declarou a transição
    # ACCEPTED→COMPLETED no seu ``lifecycle.transitions`` (assado no snapshot).
    # Canais sem essa config nunca entram aqui.
    if counter_handoff and order.can_transition_to(Order.Status.COMPLETED):
        order.transition_status(Order.Status.COMPLETED, actor="system:counter_handoff")


def _counter_handoff(order) -> bool:
    """A mercadoria já está na mão do cliente quando a venda fecha?

    Balcão presencial (PDV, retirada, sem data futura, pagamento recebido):
    a venda documenta a entrega. Encomenda agendada, entrega e o
    pedido de LINK ficam de fora — esses têm trabalho e trajeto pela frente, e
    a esteira existe para eles. A pergunta é a mesma que o KDS faz para não
    criar ticket de separação (``order_helpers.customer_holds_the_goods``).
    """
    return customer_holds_the_goods(order)


def _on_paid(order, config: ChannelConfig) -> None:
    """Payment confirmed (via webhook).

    Handles race condition: if order was already cancelled,
    refund and alert instead.
    """
    if order.status == Order.Status.CANCELLED:
        payment.refund(order)
        _create_alert(order, "payment_after_cancel")
        return
    if (order.data or {}).get("origin_channel") == "pos" and _payment_is_captured(order):
        # A cobrança digital do PDV acabou de se liquidar. Venda de balcão
        # emite agora; encomenda (retirada/entrega pela frente) recebe só a Via
        # Recibo e a nota espera a saída da mercadoria (decisão de 26/09/2026,
        # ``fiscal.emission_waits_for_handoff``).
        fiscal.emit_on_payment(order)
    if order.status == Order.Status.NEW:
        _create_alert(order, "payment_awaiting_confirmation")
        if config.confirmation.mode in ("auto_confirm", "auto_cancel"):
            _schedule_confirmation_timeout(
                order,
                config,
                action="confirm" if config.confirmation.mode == "auto_confirm" else "cancel",
                source="payment_confirmed",
            )
        notification.send(order, "payment_confirmed")
        return
    if awaits_kitchen_release(order):
        # Encomenda paga antes da data: a baixa e o KDS esperam o dia certo.
        _schedule_preorder_activation(order)
        notification.send(order, "payment_confirmed")
        return
    if ifood_schedule.is_scheduled(order) and "hold_ids" not in (order.data or {}):
        stock.hold(order)
    physical_work_dispatched = False
    if order.status == Order.Status.ACCEPTED:
        physical_work_dispatched = _dispatch_physical_work(order)
    stock.fulfill(order)
    notification.send(order, "payment_confirmed")
    if physical_work_dispatched:
        if _prep_starts_automatically(config):
            _mark_preparing_after_physical_work_dispatch(order)
    elif (
        order.status == Order.Status.ACCEPTED
        and _counter_handoff(order)
        and order.can_transition_to(Order.Status.COMPLETED)
    ):
        order.transition_status(Order.Status.COMPLETED, actor="system:counter_handoff")


def _on_preparing(order, config: ChannelConfig) -> None:
    """Order entered preparation: garante o trabalho físico (KDS) + notify.

    Os tickets nascem no aceite (``on_accepted``/``on_paid``), em todo canal.
    Com ``prep_start="operator"`` o pedido chega aqui pelo "Iniciar preparo" da
    Cozinha (``kds.start_ticket``) ou pelo atalho do Gestor, que chama o mesmo
    ato (``kds.start_order_tickets``). A chamada aqui é idempotente
    (``kds.dispatch`` só fira linhas ainda não firadas), então não duplica; ela
    cobre o pedido que entrou em preparo sem ter passado pelo aceite de hoje.
    """
    if _ifood_cancellation_pending(order):
        return
    if not ifood_schedule.is_due(order):
        _schedule_preorder_activation(order)
        return
    _dispatch_physical_work(order)
    notification.send(order, "order_preparing")


def _on_ready(order, config: ChannelConfig) -> None:
    """Order ready: NFC-e of the delivery bag, fulfillment (if post_commit), notify, courier.

    Na entrega da casa a nota nasce com a sacola pronta: a SEFAZ autoriza
    enquanto o entregador não sai, e a DANFE imprime no despacho
    (``backstage.services.order_danfe``). Ver ``fiscal.emit_for_delivery_handoff``.
    """
    fiscal.emit_for_delivery_handoff(order)
    if config.fulfillment.timing == "post_commit":
        fulfillment.create(order)
    notification.send(order, "order_ready")
    if config.fulfillment.courier == "auto":
        from shopman.shop.services import courier

        courier.request_auto_dispatch(order)


def _on_dispatched(order, config: ChannelConfig) -> None:
    """Order dispatched: the NFC-e leaves WITH the goods, then notify.

    A NFC-e acompanha a mercadoria na saída. A entrega da casa já emitiu com a
    sacola pronta (``_on_ready``); o despacho é a rede para o pedido que pulou
    esse degrau. Cobrar na entrega não segura a nota — e é a única regra de
    despacho que vale também para o iFood (COD com entrega da loja), cujo
    momento de nota não muda aqui. ``fiscal.emit`` é idempotente (dedupe
    ``nfce:{ref}``), então o pedido que já tem nota não emite duas vezes.
    """
    from shopman.shop.services.payment_gate import collects_on_delivery

    if collects_on_delivery(order):
        fiscal.emit(order)
    fiscal.emit_for_delivery_handoff(order)
    notification.send(order, "order_dispatched")


def _on_delivered(order, config: ChannelConfig) -> None:
    """Order delivered: notify, then close the internal post-handoff work."""
    notification.send(order, "order_delivered")
    _complete_after_handoff(order)


def _on_completed(order, config: ChannelConfig) -> None:
    """Order completed: loyalty points + fiscal emission.

    Na retirada, é AQUI que a nota da encomenda paga antes nasce — a saída da
    mercadoria é a entrega ao cliente. Para todo o resto é a rede idempotente.
    """
    loyalty.earn(order)
    fiscal.emit(order)


def _on_cancelled(order, config: ChannelConfig) -> None:
    """Order cancelled: cancel KDS tickets, release stock, settle payment, cancel fiscal + notify."""
    from shopman.shop.services import kds

    kds.cancel_tickets(order)
    stock.release(order)
    # Canais com fulfill no ato (PDV) já baixaram o estoque quando o cancel
    # chega — release é no-op em hold FULFILLED. Devolver ao ledger, senão o
    # sistema fica abaixo do físico a cada erro de digitação cancelado.
    stock.revert_fulfilled(order)
    # O insumo do feito na hora: o que a cozinha não começou volta ao estoque, o
    # que ela preparou é perda (dono, 20/10/2026; ADR-040). Directive: o acerto
    # lê os tickets do KDS e nunca segura o cancelamento.
    stock.settle_made_to_order_cancellation(order)
    _release_coupon_use(order)
    _settle_cancelled_payment(order)
    fiscal.cancel(order)
    # A corrida da central não segue aberta para um pedido que não existe mais:
    # antes da coleta ela é cancelada; depois, o operador é avisado.
    from shopman.shop.services import courier

    courier.on_order_cancelled(order)
    # Venda de balcão nasce completed (counter_handoff) e pode ser cancelada na
    # janela do PIN — os pontos creditados em _on_completed voltam.
    loyalty.revoke(order, reason="cancelled")
    # E os pontos que o cliente RESGATOU como desconto também: o débito só é
    # justo se a venda existiu.
    loyalty.restore(order, reason="cancelled")
    # O pedido cancelado deixa de ser compra no histórico do cliente: o insight
    # (contagem, ticket médio, favorito, RFM) é recalculado sem ele.
    customer.refresh_insights(order)

    # Venda de balcão cancelada não vira aviso: o cliente está na frente do
    # caixa e vê o cancelamento acontecer. "Seu pedido foi cancelado" chega a
    # quem nunca fez pedido nenhum (o mesmo motivo de ``order_accepted`` não sair
    # no balcão, em ``_on_accepted``). Encomenda e entrega do PDV têm saída pela
    # frente e seguem avisando.
    if is_counter_takeaway(order):
        return

    # O mesmo vale para a encomenda que o próprio balcão cancelou para trocar o
    # meio de pagamento ("Receber de outra forma", em qualquer método): o cliente
    # está ali e o operador refecha a venda na hora, com outro número. O sinal é
    # o motivo, não o método nem a origem: o prazo que vence sem gesto do balcão
    # também é de pedido do PDV, cancela com ``payment_timeout`` e segue avisando.
    from shopman.shop.services.pos_sale_recovery import COUNTER_SWITCH_REASON

    data = order.data or {}
    if data.get("cancellation_reason") == COUNTER_SWITCH_REASON:
        return

    # O prazo de um link do balcão cuja URL nunca nasceu: o cliente nunca teve onde
    # pagar, e "o prazo para pagar acabou" seria falso. O operador viu a recusa na
    # hora e teve as saídas; o pedido cancela calado.
    from shopman.shop.services import cancel_reasons
    from shopman.shop.services.pos_sale_recovery import link_never_born

    if cancel_reasons.reason_key_of(data) == "payment_deadline_passed" and link_never_born(order):
        return

    # Local rejections already queued order_rejected. An iFood rejection stays
    # pending without notifying until CAN, so its now-confirmed cancellation
    # must still send the final notification even though rejected_by is retained.
    if data.get("rejected_by") and not data.get("ifood_cancelled"):
        return

    # O cliente lê o texto revisado da chave do motivo (lista única em
    # `services/cancel_reasons.py`). Nem o código de máquina de
    # `cancellation_reason` (pix_timeout…) nem a observação interna do operador
    # chegam a ele.
    from shopman.shop.services import cancel_reasons

    notification.send(
        order,
        "order_cancelled",
        status_note=cancel_reasons.customer_text(data),
        reason_key=cancel_reasons.reason_key_of(data),
    )


def _settle_cancelled_payment(order) -> None:
    """Cancel unpaid intents and refund any captured balance for cancelled orders."""
    reason = str((order.data or {}).get("cancellation_reason") or "order_cancelled")
    payment.cancel(order, reason=reason)
    _alert_if_card_authorization_held(order)
    payment.refund(order)


def _alert_if_card_authorization_held(order) -> None:
    """Recusou e o Stripe não anulou: o valor segue reservado no cartão do cliente.

    ``payment.cancel`` engole a falha do gateway (o cancelamento do pedido não
    pode desfazer-se por isso), e a reserva ficava presa até o Stripe vencer a
    autorização, sete dias depois, sem ninguém saber.
    """
    payment_data = (order.data or {}).get("payment") or {}
    if str(payment_data.get("method") or "").lower() != "card":
        return
    if (payment.get_payment_status(order) or "").lower() != "authorized":
        return
    from shopman.shop.services import card_authorization
    from shopman.shop.services.order_helpers import merge_order_data

    # O aviso ao cliente sai logo depois e não pode dizer que a reserva foi
    # desfeita: o carimbo troca a frase por "a loja vai liberar" (nunca afirmar
    # falso). ``cancel_reasons.reason_key_of`` lê.
    merge_order_data(order, {"hold_release_failed_at": timezone.now().isoformat()}, block="payment")
    card_authorization.alert_release_failed(
        order, intent_ref=str(payment_data.get("intent_ref") or ""),
    )


def _on_returned(order, config: ChannelConfig) -> None:
    """Order returned: notify + revert stock + refund + revoke loyalty + cancel fiscal."""
    # O aviso da devolução vai PRIMEIRO: o estorno pelo gateway tem aviso próprio
    # (``payment_refunded``, enfileirado dentro do ``payment.refund``), e o cliente
    # tem de ler "registramos a devolução" antes de "devolvemos R$ X", nunca depois.
    notification.send(order, "order_returned")
    # A recorded return has its own exact items, amount and retry identity.
    # ReturnHandler owns stock/payment; replaying the whole order doubles goods.
    if not (order.data or {}).get("returns"):
        stock.revert(order)
        payment.refund(order)
    fiscal.cancel(order)
    customer.refresh_insights(order)
    loyalty.revoke(order, reason="returned")
    loyalty.restore(order, reason="returned")


_PHASE_HANDLERS = {
    "on_commit": _on_commit,
    "on_accepted": _on_accepted,
    "on_paid": _on_paid,
    "on_preparing": _on_preparing,
    "on_ready": _on_ready,
    "on_dispatched": _on_dispatched,
    "on_delivered": _on_delivered,
    "on_completed": _on_completed,
    "on_cancelled": _on_cancelled,
    "on_returned": _on_returned,
}


def _complete_after_handoff(order) -> None:
    """Move delivered orders to completed so fiscal/loyalty closure is automatic.

    Com dinheiro, troco ou maquininha por voltar, o pedido fica entregue no quadro
    e conclui no gesto que fecha a saída (``operator_orders._conclude_if_closed``).
    A nota não espera: a mercadoria já está com o cliente (``emit`` é idempotente).
    """
    from shopman.shop.services import operator_orders

    if getattr(order, "status", "") != Order.Status.DELIVERED:
        return
    if operator_orders.waits_for_courier(order):
        fiscal.emit(order)
        return
    if not order.can_transition_to(Order.Status.COMPLETED):
        logger.warning("order_auto_complete_blocked order=%s status=%s", order.ref, order.status)
        return
    order.transition_status(Order.Status.COMPLETED, actor="system:post_handoff")


# ── Helpers ──


def _handle_confirmation(order, config: ChannelConfig) -> None:
    """Route confirmation by mode.

    - ``immediate``    → transition NEW → CONFIRMED synchronously.
    - ``auto_confirm`` → schedule a ``confirmation.timeout`` directive that
      auto-confirms if the operator does not explicitly cancel within the
      timeout. The operator can still cancel in the window.
    - ``auto_cancel``  → schedule a ``confirmation.timeout`` directive that
      auto-CANCELS if the operator does not explicitly confirm within the
      timeout. The operator can confirm in the window; if they do, the
      directive fires and noops (status != NEW).
    - ``manual``       → no directive; status stays NEW until the operator
      explicitly confirms or cancels. No timeout.
    """
    mode = config.confirmation.mode
    # A encomenda do PDV segue o canal (``immediate``), como o Balcão: quem a
    # registrou É o operador, e não há a quem pedir aceite (dono, 27/10/2026).
    if mode == "immediate":
        ensure_confirmable(order)
        from shopman.orderman.exceptions import InvalidTransition

        try:
            ensure_payment_captured(order)
        except InvalidTransition as exc:
            if getattr(exc, "code", "") == "payment_not_captured":
                # Ainda sem dinheiro: não há o que aceitar. O alerta "já está
                # pago e espera você aceitar" nasce quando o pagamento cai
                # (``_on_paid``); aqui ele mentia (DEV-2026-091).
                notification.send(order, "order_received")
                return
            raise
        order.transition_status(Order.Status.ACCEPTED, actor="auto_confirm")
        return

    if mode in ("auto_confirm", "auto_cancel"):
        # O prazo da loja só começa quando o dinheiro chega: o Pix capturado
        # (``_on_paid``) ou o cartão autorizado (``start_acceptance_deadline``).
        action = "confirm" if mode == "auto_confirm" else "cancel"
        if _requires_captured_payment_before_confirmation(order, config) and not _payment_is_captured(order):
            return
        _schedule_confirmation_timeout(order, config, action=action, source="order_commit")
        return

    # manual: aguarda operador. Com prazo de fora (iFood), o pedido novo vai ao
    # bolso de quem atende como Web Push crítico (#2324).
    _notify_new_order_awaiting_acceptance(order, config)
    # E agenda alerta de "stale" se configurado.
    stale_minutes = getattr(config.confirmation, "stale_new_alert_minutes", 0)
    if stale_minutes and stale_minutes > 0:
        alert_at = timezone.now() + timedelta(minutes=stale_minutes)
        Directive.objects.create(
            topic="order.stale_new_alert",
            payload={
                "order_ref": order.ref,
                "alert_at": alert_at.isoformat(),
            },
            available_at=alert_at,
        )


def _notify_new_order_awaiting_acceptance(order, config: ChannelConfig) -> None:
    try:
        from shopman.shop.services import order_acceptance_alerts

        order_acceptance_alerts.notify_new_order(order, config)
    except Exception:
        # O pedido segue no quadro e o aviso de 5 min tenta de novo; o commit não cai.
        logger.exception("order_acceptance_alerts.notify_new_failed order=%s", order.ref)


def start_acceptance_deadline(order) -> None:
    """O cartão foi autorizado: começa o prazo de aceite da loja (``auto_cancel``).

    O Pix começa o prazo no ``_on_paid``; o cartão de captura manual nunca passa
    por lá antes do aceite (a cobrança É o aceite), então quem registra a
    autorização chama aqui (``card_authorization.watch``). Loja online paga ao
    pedir (ADR-036): sem isto, o cartão autorizado esperava sem prazo.
    """
    if order.status != Order.Status.NEW:
        return
    config = ChannelConfig.for_channel(order.channel_ref)
    if config.confirmation.mode != "auto_cancel":
        return
    _schedule_confirmation_timeout(order, config, action="cancel", source="card_authorized")


def _payment_is_captured(order) -> bool:
    """Return True when Payman shows enough captured balance for the order."""
    try:
        return payment.has_sufficient_captured_payment(order) is True
    except Exception:
        logger.warning("lifecycle.payment_status_lookup_failed order=%s", order.ref, exc_info=True)
        return False


def _payment_method(order, config: ChannelConfig) -> str:
    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method:
        return method

    configured = config.payment.available_methods
    if len(configured) == 1:
        return str(configured[0] or "").lower()
    return ""


def _should_initiate_payment_on_commit(order, config: ChannelConfig) -> bool:
    if config.payment.timing == "external":
        return False
    if config.payment.timing == "at_commit":
        wanted = True
    elif config.payment.timing == "post_commit":
        wanted = _payment_method(order, config) == "card"
    else:
        wanted = False
    if not wanted:
        return False
    # Fornada de hoje não cobra para garantir vaga (política da casa,
    # 28/08/2026): o pedido que entrou na fila da fornada de HOJE não nasce
    # cobrado; a cobrança nasce quando o cliente confirma a vaga
    # (``waitlist.confirm``). Roda depois de ``stock.hold``: é a reserva que
    # diz se o pedido está na fila. A encomenda não está na fila e segue
    # cobrando aqui.
    from shopman.shop.policies.waitlist_charge import charge_waits_for_the_queue

    return not charge_waits_for_the_queue(order)


def _requires_captured_payment_before_confirmation(order, config: ChannelConfig) -> bool:
    """Return True when confirmation must wait for an upfront digital capture."""
    if config.payment.timing in {"external", "post_commit"}:
        return False

    payment = (order.data or {}).get("payment") or {}
    selected_method = str(payment.get("method") or "").lower()
    has_live_intent = bool(payment.get("intent_ref") or payment.get("status"))
    method = _payment_method(order, config)
    if method in _OFFLINE_PAYMENT_METHODS:
        return False

    if selected_method in _UPFRONT_DIGITAL_PAYMENT_METHODS:
        return True

    if has_live_intent and method in _UPFRONT_DIGITAL_PAYMENT_METHODS:
        return True

    configured_methods = {str(method or "").lower() for method in config.payment.available_methods}
    return (
        config.payment.timing == "at_commit"
        and bool(configured_methods & _UPFRONT_DIGITAL_PAYMENT_METHODS)
    )


def _requires_payment_before_physical_work(order, config: ChannelConfig) -> bool:
    # O método determina se há gateway. O timing externo do balcão não
    # transforma Pix/card/link em dinheiro recebido pela maquininha.
    return _payment_method(order, config) in _UPFRONT_DIGITAL_PAYMENT_METHODS


def _payment_is_authorized(order) -> bool:
    try:
        status = (payment.get_payment_status(order) or "").lower()
    except Exception:
        logger.warning("lifecycle.payment_status_lookup_failed order=%s", order.ref, exc_info=True)
        return False
    return status == "authorized"


def _ifood_cancellation_pending(order) -> bool:
    return (
        order.channel_ref == "ifood"
        and bool((order.data or {}).get(ifood_cancellation.KEY))
        and ifood_cancellation.is_pending(order)
    )


def _dispatch_physical_work(order) -> bool:
    if _ifood_cancellation_pending(order) or not ifood_schedule.is_due(order):
        return False
    from shopman.shop.services import kds

    tickets = kds.dispatch(order)

    if tickets:
        return True
    try:
        from shopman.shop.adapters import kds as kds_adapter
        return kds_adapter.ticket_exists_for_order(order)
    except Exception:
        logger.warning("lifecycle.kds_ticket_lookup_failed order=%s", order.ref, exc_info=True)
        return False


def _prep_starts_automatically(config: ChannelConfig) -> bool:
    """True quando o pedido entra em preparo sozinho ao aceitar/pagar (iFood/PDV/balcão).

    ``prep_start="operator"`` (web/loja): os tickets nascem no aceite do mesmo
    jeito, mas o pedido fica em "Aceito" até o "Iniciar preparo" da Cozinha (ou
    do atalho do Gestor, que é o mesmo ato).
    """
    return config.fulfillment.prep_start != "operator"


def _stock_fulfill_allowed(order, config: ChannelConfig) -> bool:
    """Baixa de estoque liberada: pagamento no balcão ou já capturado."""
    if _ifood_cancellation_pending(order) or not ifood_schedule.is_due(order):
        return False
    payment_data = (order.data or {}).get("payment") or {}
    if (
        config.payment.timing == "external"
        and order.channel_ref == "ifood"
        and payment_data.get("method") == "external"
        and payment_data.get("gateway") == "ifood"
    ):
        # iFood authorizes the operational order, including payment on delivery.
        # Acceptance must consume stock without pretending those funds were
        # captured or initiating a second charge through Payman.
        return True
    if (
        config.payment.timing == "external"
        and config.payment.method != "external"
        and not _requires_payment_before_physical_work(order, config)
    ):
        # Counter payment — no digital payment step, fulfill immediately.
        # Gateway (Pix/card/link) só baixa depois de captura suficiente.
        return True
    # Payment may have arrived while the order was still NEW. In that case
    # the paid hook deliberately waited for operational confirmation.
    return _payment_is_captured(order)


def awaits_kitchen_release(order) -> bool:
    """True enquanto a encomenda não chegou à hora de ir para a Cozinha.

    Data FUTURA espera o dia. NO dia, a encomenda (``is_preorder`` gravado no
    commit, ou despertador vivo) espera ``preorder_activation_at``: hora
    combinada − preparo − antecedência (decisão do dono, 09/11/2026). O pedido
    feito hoje PARA hoje com hora combinada espera pela mesma régua
    (:func:`_promised_for_today`, #2548): o pão feito na hora não sai horas
    antes do combinado. Pedido do dia sem hora combinada, e a venda de balcão,
    vão para a Cozinha no aceite. Depois que a Cozinha recebeu
    (``kitchen_released_at``), nada mais espera.
    """
    from shopman.shop.services.order_helpers import get_commitment_date

    if ifood_schedule.is_scheduled(order):
        return not ifood_schedule.is_due(order)
    target = get_commitment_date(order)
    if target is None:
        return False
    today = timezone.localdate()
    if target != today:
        return target > today
    data = order.data or {}
    if data.get(KITCHEN_RELEASED_AT_KEY):
        return False
    from shopman.shop.services.order_helpers import is_preorder

    if not (is_preorder(order) or _has_live_preorder_alarm(order) or _promised_for_today(order, target)):
        return False
    available_at, _ = preorder_activation_at(order)
    return available_at is not None and available_at > timezone.now()


def _promised_for_today(order, today) -> bool:
    """O pedido de hoje combinou uma hora de hoje (#2548, coordenação 21/11/2026).

    ``is_preorder`` é falso no mesmo dia (o commit só o grava para data futura),
    e sem esta pergunta o pedido feito às 9h para as 17h ia à Cozinha no aceite.
    A hora é a mesma que :func:`kitchen_release_at` usa (``promised_at``). A
    venda de balcão fica de fora: o cliente leva agora, não há hora a esperar.
    """
    from shopman.shop.services.fulfillment_window import promised_at
    from shopman.shop.services.order_helpers import is_counter_takeaway

    if is_counter_takeaway(order):
        return False
    promised = promised_at(order)
    return promised is not None and timezone.localtime(promised).date() == today


#: ``Order.data`` — ISO datetime em que a encomenda saiu da espera e entrou no
#: fluxo do dia: tickets na Cozinha (se houver item de cozinha) e baixa. O
#: despertador tocou, ou alguém a liberou antes (``release_preorder_now``).
#: Base da espera na Cozinha no B.I. (``backstage/projections/bi_preorder_kitchen``).
KITCHEN_RELEASED_AT_KEY = "kitchen_released_at"


def _has_live_preorder_alarm(order) -> bool:
    from shopman.shop.directives import PREORDER_ACTIVATE

    ref = getattr(order, "ref", None)
    if not ref:
        return False
    return Directive.objects.filter(
        topic=PREORDER_ACTIVATE,
        dedupe_key=f"preorder.activate:{ref}",
        status__in=("queued", "running"),
    ).exists()


def kitchen_release_at(order, target):
    """A hora em que a encomenda do dia ``target`` chega à Cozinha.

    Com hora combinada: ``hora − preparo − antecedência``
    (``preorder_kitchen_policy``), nunca antes de 00:05 do dia. Sem hora
    combinada: a abertura da loja no dia; sem expediente declarado, 00:05.
    """
    from datetime import datetime
    from datetime import time as time_type

    from shopman.shop.policies.preorder_kitchen_policy import resolve_preorder_kitchen_policy
    from shopman.shop.services import business_calendar
    from shopman.shop.services.fulfillment_window import promised_at

    floor = timezone.make_aware(datetime.combine(target, time_type(0, 5)))
    promised = promised_at(order)
    if promised is not None and timezone.localtime(promised).date() == target:
        policy = resolve_preorder_kitchen_policy()
        skus = list(order.items.values_list("sku", flat=True)) if order.pk else []
        minutes = policy.prep_minutes_for(skus) + policy.lead_minutes
        return max(floor, promised - timedelta(minutes=minutes))
    try:
        hours = business_calendar.selling_hours_for(target)
    except Exception:
        logger.warning("lifecycle.kitchen_release_at: calendar unreadable for %s", target, exc_info=True)
        hours = None
    if hours is not None:
        return max(floor, timezone.make_aware(datetime.combine(target, hours[0])))
    return floor


def preorder_activation_at(order):
    """Quando o despertador da encomenda deve tocar: ``(available_at, data)``.

    No dia combinado, a hora em que o card chega à Cozinha
    (:func:`kitchen_release_at`); iFood agendado toca no início do preparo que
    o próprio iFood informa. ``(None, None)`` quando não há data (ou o
    agendamento do iFood é ilegível — quem agenda decide o que fazer com isso).
    Uma régua só para quem cria (``_schedule_preorder_activation``), quem move
    (``services.reschedule``) e quem re-enfileira o toque cedo demais
    (``PreorderActivateHandler``).
    """
    from shopman.shop.services.order_helpers import get_commitment_date

    if ifood_schedule.is_scheduled(order):
        available_at = ifood_schedule.preparation_start(order)
        if available_at is None:
            return None, None
        return available_at, timezone.localtime(available_at).date()
    target = get_commitment_date(order)
    if target is None:
        return None, None
    return kitchen_release_at(order, target), target


def _schedule_preorder_activation(order) -> None:
    """Agenda o despertador da encomenda: directive na hora de ir para a Cozinha.

    Dedupe por pedido — confirmado e pago agendam o mesmo despertador uma vez.
    O worker de directives (``process_directives``) entrega na hora de
    ``preorder_activation_at``; o handler dispara KDS + baixa pelo caminho normal.
    """
    from shopman.shop.directives import PREORDER_ACTIVATE, create_deduped

    available_at, target = preorder_activation_at(order)
    if available_at is None:
        if ifood_schedule.is_scheduled(order):
            from shopman.shop.services.observability import create_operator_alert

            create_operator_alert(
                type="ifood_schedule_invalid", severity="critical",
                message=ifood_schedule.block_reason(order), order_ref=order.ref,
                dedupe_key=f"ifood_schedule_invalid:{order.ref}",
            )
        return
    create_deduped(
        PREORDER_ACTIVATE,
        payload={
            "order_ref": order.ref,
            "channel_ref": order.channel_ref,
            "delivery_date": target.isoformat(),
        },
        dedupe_key=f"preorder.activate:{order.ref}",
        available_at=available_at,
    )


def activate_preorder(order, *, early: bool = False) -> None:
    """Dispara o trabalho físico adiado de uma encomenda NA hora dela.

    Chamado pelo handler da directive ``preorder.activate``: cria os tickets
    de KDS e baixa o estoque (se o pagamento permite). NÃO marca PREPARING, em
    canal nenhum (decisão do dono, 09/11/2026): chegar à Cozinha não é "Em
    preparo", o pedido fica Aceito até o "Iniciar" do posto (ou o atalho do
    Gestor, que é o mesmo ato). A baixa tolera holds ainda não materializados
    (fornada da manhã): o receiver de ``holds_materialized`` completa quando o
    pão existir.
    """
    if order.status not in (Order.Status.ACCEPTED, Order.Status.PREPARING):
        logger.info(
            "lifecycle.activate_preorder: skip order=%s status=%s", order.ref, order.status
        )
        return
    from shopman.shop.services.order_helpers import get_commitment_date

    if awaits_kitchen_release(order) and not (early and get_commitment_date(order) == timezone.localdate()):
        # Antes da hora nada dispara (``early`` antecipa só a HORA, no dia; outra
        # data segue esperando). Quem garante que o despertador toque de novo na
        # hora certa é o ``PreorderActivateHandler``: ele confere antes de chamar
        # esta função e re-enfileira a PRÓPRIA directive (uma só, o dedupe do
        # Core recusaria uma segunda enquanto esta está viva). Chegar aqui cedo
        # por outro caminho (``holds_materialized``, a fornada da manhã) não perde
        # nada: o despertador daquele pedido continua na fila.
        logger.info("lifecycle.activate_preorder: too early order=%s", order.ref)
        return

    if _ifood_cancellation_pending(order):
        return

    config = ChannelConfig.for_channel(order.channel_ref)
    if ifood_schedule.is_scheduled(order) and "hold_ids" not in (order.data or {}):
        stock.hold(order)
    # Encomenda NÃO PAGA não vai para a cozinha. O mesmo gate de _on_accepted:
    # sem ele, a via `holds_materialized` -> on_holds_materialized ->
    # activate_preorder levava o pedido a PREPARING (e, ao completar, a fiscal
    # e loyalty) sem um centavo capturado.
    if _requires_payment_before_physical_work(order, config) and not _payment_is_captured(order):
        logger.warning(
            "lifecycle.activate_preorder: unpaid order=%s — trabalho físico bloqueado", order.ref
        )
        _create_alert(order, "preorder_activation_blocked_unpaid")
        notification.send(order, "payment_requested")
        return
    # A encomenda chega à Cozinha e fica Aceita, esperando o "Iniciar" do posto,
    # em TODO canal: o ``prep_start`` não vale aqui (decisão do dono, 09/11).
    _dispatch_physical_work(order)
    _stamp_kitchen_released(order)
    if _stock_fulfill_allowed(order, config):
        stock.fulfill(order, pending_materialization_ok=True)


def _stamp_kitchen_released(order) -> None:
    if getattr(order, "pk", None) is None:
        return
    data = dict(order.data or {})
    if data.get(KITCHEN_RELEASED_AT_KEY):
        return
    data[KITCHEN_RELEASED_AT_KEY] = timezone.now().isoformat()
    order.data = data
    order.save(update_fields=["data", "updated_at"])


def release_preorder_now(order) -> bool:
    """Leva a encomenda do dia à Cozinha AGORA, antes da hora do despertador.

    Para quem age antes da hora: o "Iniciar" do Gestor e a entrega no balcão do
    cliente que chegou cedo. Sem isso, o pedido iria a preparo (ou seria
    entregue) sem ticket e sem baixa. Só vale NO dia: encomenda de outra data
    segue esperando (o caminho é reagendar). Encerra o despertador vivo e
    chama ``activate_preorder``. True quando a encomenda foi liberada agora.
    """
    from shopman.shop.directives import PREORDER_ACTIVATE
    from shopman.shop.services.order_helpers import get_commitment_date

    if ifood_schedule.is_scheduled(order):
        return False
    if get_commitment_date(order) != timezone.localdate():
        return False
    if not awaits_kitchen_release(order):
        return False
    activate_preorder(order, early=True)
    order.refresh_from_db()
    if not (order.data or {}).get(KITCHEN_RELEASED_AT_KEY):
        # Não foi (pagamento pendente, cancelamento do iFood): o despertador
        # continua valendo.
        return False
    Directive.objects.filter(
        topic=PREORDER_ACTIVATE,
        dedupe_key=f"preorder.activate:{order.ref}",
        status="queued",
    ).update(status="done", last_error="", updated_at=timezone.now())
    return True


def _mark_preparing_after_physical_work_dispatch(order) -> bool:
    if order.status != Order.Status.ACCEPTED:
        return False
    if not order.can_transition_to(Order.Status.PREPARING):
        return False
    order.transition_status(Order.Status.PREPARING, actor="system:kds_dispatch")
    if _counter_handoff(order):
        # O preparo se cumpre antes de o pedido passar dele: depois de concluído, o worker recusaria a fase, com
        # alerta crítico. A directive dela encontra o marcador e não repete nada.
        order.refresh_from_db()
        dispatch(order, "on_preparing")
    # A comanda fira a cozinha antes de a venda fechar. Com tudo já no Pronto, nenhum
    # toque de estação chama a regra do último toque, e o pedido ficava em preparo para
    # sempre (#3080). A regra é a mesma: pronto e, no balcão pago, concluído.
    from shopman.shop.services import kds

    kds.on_all_tickets_done(order, actor="system:kds_dispatch")
    return True


def _schedule_confirmation_timeout(
    order,
    config: ChannelConfig,
    *,
    action: str,
    source: str,
) -> Directive | None:
    """Schedule or rebase the store-decision timer for a NEW order.

    O prazo é do PEDIDO: a encomenda para outro dia tem o dela
    (``confirmation.preorder_timeout_minutes``), e o pedido que chega com a casa
    fechada também; o pedido do dia feito com a casa aberta, o do canal.
    """
    scheduled_at = timezone.now()
    timeout_minutes = acceptance_timeout_minutes(order, config, now=scheduled_at)
    timeout = timedelta(minutes=timeout_minutes)
    expires_at, calendar_state = next_operational_deadline(timeout=timeout, now=scheduled_at)
    if expires_at is None:
        logger.warning(
            "confirmation_timeout_not_scheduled_no_next_opening order=%s action=%s source=%s",
            order.ref,
            action,
            source,
        )
        return None
    payload = {
        "order_ref": order.ref,
        "action": action,
        "expires_at": expires_at.isoformat(),
        # O prazo que este timer conta, gravado na hora de agendar: a meta do
        # pedido no Gestor sai daqui, não de uma segunda leitura da data.
        "timeout_minutes": timeout_minutes,
        "source": source,
    }
    if calendar_state.is_closed:
        payload.update(
            {
                "outside_business_hours": True,
                "deferred_until": (
                    calendar_state.next_open_at.isoformat()
                    if calendar_state.next_open_at
                    else None
                ),
                "closed_reason": calendar_state.closed_reason,
                "closure_source": calendar_state.closure_source,
            }
        )
    existing = (
        Directive.objects.filter(
            topic="confirmation.timeout",
            payload__order_ref=order.ref,
            status="queued",
        )
        .order_by("available_at", "id")
        .first()
    )
    if existing:
        if (
            existing.payload.get("action") == action
            and existing.payload.get("source") == source
        ):
            return existing
        existing.payload = payload
        existing.available_at = expires_at
        existing.save(update_fields=["payload", "available_at", "updated_at"])
        timer = existing
    else:
        timer = Directive.objects.create(
            topic="confirmation.timeout",
            payload=payload,
            available_at=expires_at,
        )
    if action == "cancel" and timeout_minutes > 0:
        # A mesma régua do prazo (tempo de loja aberta), a partir do mesmo instante.
        alert_at, _ = next_operational_deadline(
            timeout=timeout / STALE_ALERT_FRACTION_OF_DEADLINE, now=scheduled_at,
        )
        if alert_at is not None:
            _schedule_stale_alert_before_deadline(order, alert_at=alert_at, deadline=expires_at)
    return timer


def acceptance_timeout_minutes(order, config: ChannelConfig, *, now=None) -> int:
    """Minutos de loja aberta que a casa tem para aceitar ESTE pedido.

    O prazo curto (``timeout_minutes``) é só do pedido para o MESMO dia que chega
    com a casa ABERTA: é quando o cliente está esperando a resposta e a equipe
    está na tela. Fora disso vale o prazo longo do canal
    (``preorder_timeout_minutes``): encomenda para outro dia, e pedido que chega
    com a casa fechada, mesmo sendo para hoje (dono, 09/11/2026). ``now`` é o
    instante em que o prazo começa a contar. Uma régua só para quem agenda o
    prazo e para quem mostra a meta do pedido novo no Gestor.
    """
    moment = now or timezone.now()
    target = get_commitment_date(order)
    preorder = target is not None and target > timezone.localdate(moment)
    long_deadline = preorder or current_business_state(now=moment).is_closed
    return config.confirmation.acceptance_timeout_minutes(long_deadline=long_deadline)


#: O aviso de pedido parado sai a 1/3 do prazo de aceite do próprio pedido (a ADR-036
#: fazia 10 de 30): no pedido do dia de 5 min, 1min40s; na encomenda de 60, aos 20.
STALE_ALERT_FRACTION_OF_DEADLINE = 3


def _schedule_stale_alert_before_deadline(order, *, alert_at, deadline) -> None:
    """O aviso de pedido parado DENTRO do prazo de aceite, dizendo até quando.

    No ``auto_cancel`` o pedido some sozinho no fim do prazo (e o dinheiro volta
    ao cliente): o Gestor precisa saber antes. O aviso sai a 1/3 do prazo deste
    pedido (``STALE_ALERT_FRACTION_OF_DEADLINE``), na mesma régua dele (tempo de
    loja aberta: quem calcula ``alert_at`` é ``next_operational_deadline``), e
    anda junto quando o prazo é reagendado (o pagamento chegou).
    """
    payload = {
        "order_ref": order.ref,
        "alert_at": alert_at.isoformat(),
        "deadline_at": deadline.isoformat(),
    }
    existing = (
        Directive.objects.filter(
            topic="order.stale_new_alert",
            payload__order_ref=order.ref,
            status="queued",
        )
        .order_by("available_at", "id")
        .first()
    )
    if existing:
        existing.payload = payload
        existing.available_at = alert_at
        existing.save(update_fields=["payload", "available_at", "updated_at"])
        return
    Directive.objects.create(topic="order.stale_new_alert", payload=payload, available_at=alert_at)


def _check_availability(order, config: ChannelConfig) -> bool:
    """Per-item availability check. Returns False if order was cancelled."""
    channel_ref = order.channel_ref or None
    target_date = get_commitment_date(order)
    rejected: list[tuple[str, str]] = []
    item_decisions: list[dict] = []

    for item in order.snapshot.get("items", []):
        sku = item["sku"]
        qty = item["qty"]
        status = availability.decide(
            sku,
            qty,
            channel_ref=channel_ref,
            target_date=target_date,
        )
        item_decisions.append(status)
        if not status["approved"]:
            rejected.append((sku, status.get("reason_code") or "unavailable"))

    if rejected:
        reasons = ", ".join(f"{sku}:{code}" for sku, code in rejected)
        logger.info("dispatch.on_commit: rejecting order %s — %s", order.ref, reasons)
        _record_availability_decision(
            order,
            approved=False,
            source="stock.promise_decision",
            rejected=rejected,
            decisions=item_decisions,
        )
        _create_alert(order, "rejected_unavailable")
        _cancel_out_of_stock(order, "auto_reject_unavailable")
        return False

    return True


def _cancel_out_of_stock(order, actor: str) -> None:
    """Recusa automática por item que falta, pela porta única de cancelamento.

    Com o motivo "Acabou um item" da lista única, como o operador o escolhe: o
    cliente lê "não está disponível agora", nunca o texto de "Outro motivo", e o
    pedido real do iFood pede o cancelamento lá com o código desse motivo.
    """
    cancellation.cancel(order, actor, actor=actor, extra_data={"cancellation_reason_key": "out_of_stock"})


def _verify_holds(order) -> bool:
    """Defense-in-depth: verify held SKUs match ordered SKUs after stock.hold().
    Returns False if order was cancelled."""
    held_skus = {
        h.get("sku")
        for h in (order.data or {}).get("hold_ids", [])
        if h.get("hold_id") or stock.is_untracked_hold_entry(h)
    }
    ordered_skus = {item["sku"] for item in order.snapshot.get("items", [])}
    missing = ordered_skus - held_skus

    if missing:
        _record_availability_decision(
            order,
            approved=False,
            source="stock.verify_holds",
            rejected=[(sku, "missing_hold") for sku in sorted(missing)],
        )
        _create_alert(order, "rejected_oos")
        # As reservas voltam no ``on_cancelled``, quando o pedido se cancela de
        # fato: no iFood real ele espera a confirmação de lá, com as reservas.
        _cancel_out_of_stock(order, "auto_reject_oos")
        return False

    return True


def _record_availability_decision(
    order,
    *,
    approved: bool,
    source: str,
    rejected: list[tuple[str, str]] | None = None,
    decisions: list[dict] | None = None,
) -> None:
    """Persist a lightweight audit of the operational availability decision."""
    target_date = get_commitment_date(order)
    payload = {
        "approved": approved,
        "source": source,
        "checked_at": timezone.now().isoformat(),
        "target_date": target_date.isoformat() if target_date else None,
        "channel_ref": order.channel_ref,
        "hold_ids": [entry.get("hold_id") for entry in (order.data or {}).get("hold_ids", []) if entry.get("hold_id")],
        "items": [
            {
                "sku": item.get("sku"),
                "qty": item.get("qty"),
            }
            for item in order.snapshot.get("items", [])
        ],
    }
    if decisions is not None:
        payload["decisions"] = decisions
    if rejected:
        payload["rejected"] = [
            {"sku": sku, "reason": reason}
            for sku, reason in rejected
        ]

    order.data["availability_decision"] = payload
    order.save(update_fields=["data", "updated_at"])


#: O que o alerta diz ao Gestor: o que houve e o que fazer. Antes a mensagem
#: era o nome do tipo com espaço no lugar do sublinhado ("Pedido X: payment
#: awaiting confirmation"), em inglês e sem gesto nenhum.
_ALERT_MESSAGES = {
    "payment_after_cancel": (
        "O pagamento do pedido {ref} chegou depois do cancelamento. O estorno ao cliente "
        "foi pedido automaticamente; se ele falhar, chega outro alerta."
    ),
    "payment_awaiting_confirmation": "O pedido {ref} já está pago e espera você aceitar.",
    "preorder_activation_blocked_unpaid": (
        "A encomenda {ref} chegou ao dia do preparo sem pagamento e não foi para a cozinha. "
        "Cobre o cliente ou cancele a encomenda."
    ),
    "rejected_unavailable": (
        "O pedido {ref} foi recusado automaticamente: um item ficou indisponível antes da reserva."
    ),
    "rejected_oos": (
        "O pedido {ref} foi recusado automaticamente: a reserva de estoque de um item não se confirmou."
    ),
}


def _create_alert(order, alert_type: str) -> None:
    """Create an OperatorAlert for exceptional situations.

    Alerting is a best-effort side effect: a failure to persist the alert
    must not abort the phase handler that called it. The broad ``except``
    is intentional, but imports and message preparation are deliberately
    kept *outside* the try block so that structural bugs (missing model,
    bad field, typo) surface loudly instead of being silently swallowed.
    """
    from shopman.shop.adapters import alert as alert_adapter

    message = _ALERT_MESSAGES[alert_type].format(ref=order.ref)
    try:
        # Uma causa aberta por pedido: o sweeper re-despacha a fase (crash
        # pós-commit) e o alerta nascia de novo ao lado do que ninguém resolveu
        # ainda (beta 06/11, W7). Resolvido, o próximo fato volta a alertar.
        if alert_adapter.recent_exists(alert_type, None, order_ref=order.ref):
            return
        alert_adapter.create(alert_type, "warning", message, order_ref=order.ref)
    except Exception:
        logger.exception("lifecycle._create_alert: failed for order %s", order.ref)
