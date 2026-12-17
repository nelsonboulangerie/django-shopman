"""Stripe webhook — receives payment events from Stripe.

Uses shopman.lifecycle.dispatch(order, "on_paid") for order lifecycle.
"""

from __future__ import annotations

import logging

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from shopman.orderman.models import Order

from shopman.shop.services import webhook_idempotency

logger = logging.getLogger(__name__)


def _get_stripe_setting(key: str, default=None):
    cfg = getattr(settings, "SHOPMAN_STRIPE", {})
    defaults = {
        "secret_key": None,
        "webhook_secret": None,
    }
    return (
        cfg.get(key)
        or cfg.get(key.lower())
        or cfg.get(key.upper())
        or defaults.get(key.lower(), default)
    )


def _card_failure_text(order_ref: str) -> str:
    """O aviso do pagamento com cartão que chegou e não foi registrado: o pedido e o gesto."""
    if order_ref:
        what = f"Um aviso da Stripe sobre o pagamento com cartão do pedido {order_ref} chegou, e o sistema não conseguiu registrá-lo."
        gesture = f"Antes de entregar o pedido {order_ref}, confira no painel da Stripe se o pagamento entrou."
    else:
        what = "Um aviso da Stripe sobre um pagamento com cartão chegou, e o sistema não conseguiu registrá-lo."
        gesture = "Antes de entregar um pedido pago com cartão online, confira no painel da Stripe se o pagamento entrou."
    return f"{what} {gesture} A Stripe manda de novo sozinha; este aviso fecha quando um aviso dela voltar a entrar."


def _event_metadata_value(event, key: str) -> str:
    data = getattr(event, "data", None)
    obj = getattr(data, "object", None)
    metadata = getattr(obj, "metadata", None) or {}
    if isinstance(metadata, dict):
        value = metadata.get(key)
    else:
        try:
            value = metadata[key]
        except (AttributeError, KeyError, TypeError):
            value = getattr(metadata, key, "")
    return str(value or "")


@extend_schema(exclude=True)
class StripeWebhookView(APIView):
    """Endpoint para receber eventos do Stripe.

    Verifica assinatura via stripe.Webhook.construct_event, delega ao
    StripeBackend.handle_webhook() para transições de pagamento.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request: Request) -> Response:
        payload = request.body
        sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")

        if not sig_header:
            return Response(
                {"error": "Missing Stripe-Signature header"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        webhook_secret = _get_stripe_setting("webhook_secret")
        if not webhook_secret:
            logger.error("StripeWebhook: SHOPMAN_STRIPE.webhook_secret not configured")
            return Response(
                {"error": "Webhook not configured"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        from shopman.shop.adapters import payment_stripe

        try:
            event = payment_stripe.construct_webhook_event(payload, sig_header)
        except Exception as exc:
            logger.warning("StripeWebhook: signature verification failed: %s", exc)
            return Response(
                {"error": "Invalid signature"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        claim = webhook_idempotency.claim(
            "webhook:stripe",
            payment_stripe.webhook_event_key(event, payload),
        )
        if claim.replayed or claim.in_progress:
            return Response(claim.response_body, status=claim.response_code)

        event_type = str(getattr(event, "type", "") or "")
        intent_ref = _event_metadata_value(event, "shopman_ref")
        order_ref = _event_metadata_value(event, "order_ref")
        try:
            result = payment_stripe.handle_webhook_event(event)

            intent_ref = result.get("intent_ref") or intent_ref
            event_type = result.get("event_type", "") or event_type

            if event_type in ("payment_intent.succeeded", "checkout.session.completed") and intent_ref:
                self._trigger_order_hooks(intent_ref)
        except Exception as exc:
            logger.debug("stripe.post degraded; using fallback", exc_info=True)
            webhook_idempotency.mark_failed(claim)
            from shopman.shop.services import observability

            observability.record_webhook_failure(
                provider="stripe",
                reason="processing_failed",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                external_ref=event_type,
                order_ref=order_ref,
                exc=exc,
                context={"intent_ref": intent_ref},
                text=_card_failure_text(order_ref),
            )
            logger.exception("StripeWebhook: processing failed")
            return Response(
                {"error": "Webhook processing failed"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        logger.info(
            "StripeWebhook: processed event=%s intent_ref=%s",
            event_type,
            intent_ref,
        )

        response_body = {"status": "ok"}
        webhook_idempotency.mark_done(claim, response_body=response_body)
        from shopman.shop.services import observability

        observability.record_webhook_success("stripe")
        return Response(response_body, status=status.HTTP_200_OK)

    @staticmethod
    def _void_authorization_after_cancel(order, intent_ref: str) -> None:
        """Anula a autorização que chegou para pedido cancelado e alerta o gestor."""
        from shopman.payman import PaymentService

        from shopman.shop.services import observability
        from shopman.shop.services import payment as payment_service

        payment_service.cancel(order, reason="authorized_after_order_cancelled")
        try:
            voided = PaymentService.get(intent_ref).status == "cancelled"
        except Exception:
            logger.warning("stripe.void_after_cancel_reread_failed intent=%s", intent_ref, exc_info=True)
            voided = False

        if voided:
            message = (
                f"Pedido {order.ref}: o cliente autorizou o cartão depois do cancelamento. "
                "A autorização foi anulada no Stripe; nada foi cobrado."
            )
            severity = "warning"
        else:
            message = (
                f"Pedido {order.ref}: o cliente autorizou o cartão depois do cancelamento e a "
                f"anulação FALHOU (intent {intent_ref}). O valor está retido no cartão dele: "
                "cancelar o pagamento no painel do Stripe."
            )
            severity = "critical"
        observability.create_operator_alert(
            type="payment_after_cancel",
            severity=severity,
            message=message,
            order_ref=order.ref,
            intent_ref=intent_ref,
        )

    def _trigger_order_hooks(self, intent_ref: str) -> None:
        """Find associated order and trigger flow dispatch."""
        from shopman.payman import PaymentService

        from shopman.shop.lifecycle import dispatch
        from shopman.shop.services import payment as payment_service

        try:
            intent = PaymentService.get(intent_ref)
        except Exception:
            # Sem a ref da cobrança no log: ela vem do evento assinado (CodeQL, dado sensível).
            logger.error("stripe.order_hooks_intent_lookup_failed", exc_info=True)
            return

        order = (
            Order.objects
            .filter(data__payment__intent_ref=intent_ref)
            .first()
        )

        if order is None and intent.order_ref:
            try:
                order = Order.objects.get(ref=intent.order_ref)
            except Order.DoesNotExist:
                logger.error("stripe.order_hooks_order_missing")
                return

        if order and intent.status == "authorized" and order.status == Order.Status.CANCELLED:
            # O cliente concluiu o cartão DEPOIS de o pedido ser cancelado (a
            # página do Stripe ficou aberta, ou o expire não chegou a tempo).
            # Captura manual: sem ninguém anular, o valor fica retido no cartão
            # dele até a autorização vencer (até 7 dias). Anula agora e avisa.
            self._void_authorization_after_cancel(order, intent_ref)
            return

        if order and intent.status == "authorized" and order.status == Order.Status.ACCEPTED:
            method = str(((order.data or {}).get("payment") or {}).get("method") or "").lower()
            # Toda sessão hospedada, não só `card`: o link nasce com captura
            # automática, mas se chegar aqui `authorized` por qualquer razão
            # (captura manual configurada no painel, sessão antiga), a rede é a
            # mesma — capturar agora, senão a autorização vence e o dinheiro
            # nunca entra.
            if method in payment_service.HOSTED_CHECKOUT_METHODS:
                payment_service.capture(order)
                try:
                    intent = PaymentService.get(intent_ref)
                except Exception:
                    logger.error(
                        "stripe.order_hooks_intent_reread_failed", exc_info=True,
                    )
                    return

        if order and intent.status == "authorized" and order.status == Order.Status.NEW:
            # Cartão autorizado esperando aceite: a reserva vence no Stripe em
            # 7 dias. O vigia avisa o Gestor antes e, vencida, fecha o pedido.
            from shopman.shop.services import card_authorization

            card_authorization.watch(order)

        if order and payment_service.has_sufficient_captured_payment(order) is True:
            # Dispatch to flow for downstream effects.
            dispatch(order, "on_paid")
