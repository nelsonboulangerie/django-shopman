"""
Confirmation handler — resolve a NEW order after its confirmation timeout.

Fires once a ``confirmation.timeout`` directive reaches its ``expires_at``.
The terminal action is dictated by ``payload["action"]``:

- ``confirm`` → auto-confirm the order (auto_confirm mode).
- ``cancel``  → auto-cancel the order (auto_cancel mode).

If the operator has already moved the order out of ``NEW`` (by explicitly
confirming or cancelling within the window) the handler noops.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError, InvalidTransition
from shopman.orderman.models import Directive
from shopman.utils.formatting import format_clock

from shopman.shop.directives import CONFIRMATION_TIMEOUT, ORDER_STALE_NEW_ALERT

logger = logging.getLogger(__name__)


#: O prazo de aceite venceu e a decisão automática (aceitar ou cancelar) esgotou as
#: tentativas: o pedido segue em ``new`` e só gente resolve.
ACCEPTANCE_DEADLINE_FAILED = "acceptance_deadline_failed"

_FAILED_DECISION = {"confirm": "o aceite automático", "cancel": "o cancelamento automático"}
_FAILED_EFFECT = {
    "confirm": "O pedido segue esperando e não foi para o preparo.",
    "cancel": "O pedido segue esperando e o cliente não recebeu resposta.",
}


class ConfirmationTimeoutHandler:
    """Resolve pedido após timeout de confirmação. Topic: confirmation.timeout"""

    topic = CONFIRMATION_TIMEOUT

    def on_terminal_failure(self, *, message: Directive) -> None:
        """Esgotou as tentativas com o pedido ainda novo: o Gestor fica sabendo, sempre.

        Sem isto a Directive ficava ``failed`` em silêncio, o pedido parado em ``new``
        e o aviso de pedido parado (``auto_cancel``) prometendo um cancelamento que
        não vinha mais. Pedido já resolvido por alguém, ou que não existe, não avisa.
        """
        from shopman.orderman.models import Order

        from shopman.shop.services.observability import create_operator_alert

        payload = message.payload or {}
        order_ref = str(payload.get("order_ref") or "")
        status = Order.objects.filter(ref=order_ref).values_list("status", flat=True).first()
        if status != Order.Status.NEW:
            return
        action = str(payload.get("action") or "confirm")
        decision = _FAILED_DECISION.get(action, "a decisão automática")
        effect = _FAILED_EFFECT.get(action, "O pedido segue esperando.")
        create_operator_alert(
            type=ACCEPTANCE_DEADLINE_FAILED, severity="critical", order_ref=order_ref,
            message=(
                f"O prazo de aceite do pedido {order_ref} venceu e {decision} não aconteceu. "
                f"{effect} Aceite ou recuse o pedido no quadro."
            ),
            dedupe_key=f"{ACCEPTANCE_DEADLINE_FAILED}:{order_ref}",
            technical_detail=f"confirmation.timeout #{message.pk} ({message.attempts} tentativas): {message.last_error or ''}",
        )
        from shopman.shop.handlers import alert_resolution

        # O aviso de pedido parado prometia o cancelamento sozinho até o prazo: deixou de valer.
        resolved = ["stale_new_order"]
        if Order.objects.filter(ref=order_ref).values_list("status", flat=True).first() != Order.Status.NEW:
            # Alguém decidiu o pedido entre a leitura e o aviso: a resolução da mudança
            # de estado já passou, antes de o aviso existir. Fecha aqui, sem causa viva.
            resolved.append(ACCEPTANCE_DEADLINE_FAILED)
        alert_resolution.resolve(order_ref, tuple(resolved), actor="confirmation.timeout")

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.orderman.models import Order

        from shopman.shop.lifecycle import ensure_confirmable

        payload = message.payload
        order_ref = payload["order_ref"]
        action = payload.get("action", "confirm")
        expires_at = datetime.fromisoformat(payload["expires_at"])

        if not timezone.is_aware(expires_at):
            expires_at = timezone.make_aware(expires_at)

        if timezone.now() < expires_at:
            # Defer: not yet expired, reschedule
            message.status = "queued"
            message.available_at = expires_at
            message.save(update_fields=["status", "available_at", "updated_at"])
            return

        try:
            order = Order.objects.get(ref=order_ref)
        except Order.DoesNotExist:
            # O prazo da confirmação vence sem pedido: ninguém confirma nem cancela.
            logger.warning("confirmation.order_missing order=%s", order_ref)
            return

        if order.status != Order.Status.NEW:
            # Operator already resolved the order within the window — noop.
            return

        if action == "confirm":
            try:
                from shopman.shop.lifecycle import ensure_payment_captured

                ensure_payment_captured(order)
            except InvalidTransition as exc:
                if getattr(exc, "code", "") != "payment_not_captured":
                    raise
                deadline = _payment_deadline(order)
                if deadline and timezone.now() >= deadline:
                    from shopman.shop.services import payment as payment_service
                    from shopman.shop.services.cancellation import cancel

                    payment_service.cancel(order, reason="payment_timeout")
                    cancel(
                        order,
                        reason="payment_timeout",
                        actor="payment.timeout",
                        extra_data={"payment_timeout_at": timezone.now().isoformat()},
                        expected_unpaid_intent_ref=str(((order.data or {}).get("payment") or {}).get("intent_ref") or ""),
                    )
                    return
                message.status = "queued"
                next_try = timezone.now() + timedelta(minutes=1)
                message.available_at = min(next_try, deadline) if deadline else next_try
                message.save(update_fields=["status", "available_at", "updated_at"])
                return
            ensure_confirmable(order)
            _transition_if_still_new(order, Order.Status.ACCEPTED)
        elif action == "cancel":
            if _cancel_if_still_new(order):
                logger.info(
                    "confirmation.timeout: auto-cancelled order %s (auto_cancel mode)",
                    order_ref,
                )
        else:
            raise DirectiveTerminalError(f"unknown action: {action!r}")


@transaction.atomic
def _transition_if_still_new(order, target) -> bool:
    """Compare the timeout precondition in the same commit as its transition."""
    from shopman.orderman.models import Order

    from shopman.shop.lifecycle import ensure_confirmable, ensure_payment_captured
    from shopman.shop.services import payment

    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if order.status != Order.Status.NEW:
        return False
    if target == Order.Status.ACCEPTED:
        # Capture/refund must not change the guard between this read and commit.
        payment.lock_order_payment(order)
        ensure_payment_captured(order)
        ensure_confirmable(order)
    order.transition_status(target, actor="confirmation.timeout")
    return True


#: Código de máquina do cancelamento por prazo de aceite vencido. O cliente lê o
#: texto revisado da chave ``store_did_not_confirm`` (``services/cancel_reasons``).
CONFIRMATION_TIMEOUT_REASON = "confirmation_timeout"


@transaction.atomic
def _cancel_if_still_new(order) -> bool:
    """Ninguém aceitou a tempo: cancela pelo serviço único, que devolve o dinheiro.

    O ``cancel`` grava o motivo antes da transição; o ``_on_cancelled`` anula a
    autorização do cartão no Stripe (e grita se não conseguir, #1732), estorna o
    Pix capturado (o cliente recebe ``payment_refunded``) e avisa o cancelamento
    com o texto da chave do motivo. A checagem de ``new`` é na linha travada:
    ``accepted → cancelled`` também é transição válida, e um aceite no último
    segundo não pode ser desfeito pelo relógio.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.cancellation import cancel

    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    if order.status != Order.Status.NEW:
        return False
    return cancel(order, reason=CONFIRMATION_TIMEOUT_REASON, actor="confirmation.timeout")


class StaleNewOrderAlertHandler:
    """Alerta o operador quando um pedido manual fica parado em NEW por muito tempo.

    Topic: order.stale_new_alert

    Disparado por :func:`_handle_confirmation` em modo `manual` (iFood etc.).
    Cria um OperatorAlert("stale_new_order") e o aviso pessoal crítico (Web Push,
    ``order_acceptance_alerts``) apenas se o pedido ainda estiver em NEW. Caso já
    tenha sido resolvido, noop.
    """

    topic = ORDER_STALE_NEW_ALERT

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.orderman.models import Order

        payload = message.payload
        order_ref = payload["order_ref"]
        alert_at = datetime.fromisoformat(payload["alert_at"])
        if not timezone.is_aware(alert_at):
            alert_at = timezone.make_aware(alert_at)

        if timezone.now() < alert_at:
            # Defer: not yet time, reschedule
            message.status = "queued"
            message.available_at = alert_at
            message.save(update_fields=["status", "available_at", "updated_at"])
            return

        try:
            order = Order.objects.get(ref=order_ref)
        except Order.DoesNotExist:
            # O alerta do pedido parado não sai: não há pedido.
            logger.warning("stale_new_order_alert.order_missing order=%s", order_ref)
            return

        if order.status != Order.Status.NEW:
            # Operador já resolveu — nada a fazer.
            return

        deadline = _parse_deadline(payload.get("deadline_at"))
        if deadline:
            # Prazo de aceite (``auto_cancel``): vencido, o pedido é cancelado e o
            # que o cliente pagou volta para ele. O Gestor lê o relógio e a consequência.
            clock = format_clock(deadline)
            message = (
                f"O pedido {order.ref} espera aceite. Se ninguém aceitar até {clock}, ele é "
                "cancelado sozinho e o que o cliente pagou é devolvido."
            )
        else:
            message = (
                f"O pedido {order.ref} espera aceite há tempo demais. Aceite ou recuse no quadro; "
                "o cliente está esperando a resposta."
            )
        try:
            from shopman.shop.adapters import alert as alert_adapter

            # Com prazo de aceite, o título da janela ("Responda em…") conta até a
            # MESMA hora do corpo: o ``respond_by`` é o prazo do pedido, não a régua
            # da casa (``alert_specs``), que contava 5 min da criação do aviso.
            alert_adapter.create(
                "stale_new_order",
                "warning",
                message,
                order_ref=order.ref,
                respond_by=deadline,
            )
            # A tela sozinha não basta: o aviso vai ao bolso de quem atende (#2324).
            from shopman.shop.services import order_acceptance_alerts

            order_acceptance_alerts.notify_stale_order(order, deadline=deadline)
        except Exception as exc:
            raise DirectiveTransientError(str(exc)) from exc


def _payment_deadline(order) -> datetime | None:
    payment = (order.data or {}).get("payment") or {}
    expires_at = _parse_deadline(payment.get("expires_at"))
    if expires_at:
        return expires_at

    method = str(payment.get("method") or "").lower()
    if method not in {"pix", "card"}:
        return None

    from shopman.shop.config import ChannelConfig

    config = ChannelConfig.for_channel(order.channel_ref)
    timeout_minutes = getattr(config.payment, "timeout_minutes", 0)

    if timeout_minutes <= 0:
        return None
    return order.created_at + timedelta(minutes=timeout_minutes)


def _parse_deadline(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        dt = parse_datetime(str(value))
        if dt is None:
            try:
                dt = datetime.fromisoformat(str(value))
            except ValueError:
                # Prazo ilegível vale como vencido: a decisão sai agora, antes da hora.
                logger.warning("confirmation.deadline_unreadable raw=%r", value)
                return None
    if not timezone.is_aware(dt):
        return timezone.make_aware(dt)
    return dt


__all__ = ["ConfirmationTimeoutHandler", "StaleNewOrderAlertHandler"]
