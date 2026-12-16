"""Cobrança do Stripe sem id nenhum se cancela só localmente, sem virar zumbi (F5, DEV-2026-1277)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from shopman.payman import PaymentService

from shopman.shop.adapters import payment_stripe
from shopman.shop.tests.test_stripe_checkout_session import PAYMENT_ADAPTERS_STRIPE_CARD, STRIPE_SETTINGS


def _recusa_id_vazio(gateway_id, *args, **kwargs):
    if not gateway_id:
        raise RuntimeError("No such payment_intent: ''")  # como o Stripe
    return MagicMock(id=gateway_id)


@override_settings(SHOPMAN_STRIPE=STRIPE_SETTINGS, SHOPMAN_PAYMENT_ADAPTERS=PAYMENT_ADAPTERS_STRIPE_CARD)
class StripeCancelarSemIdTests(TestCase):
    def test_sem_id_no_gateway_faz_so_a_baixa_local(self) -> None:
        intent = PaymentService.create_intent(order_ref="ORD-SEM-ID", amount_q=1500, method="link", gateway="stripe")
        stripe = MagicMock()
        stripe.PaymentIntent.cancel.side_effect = _recusa_id_vazio

        with patch.object(payment_stripe, "_get_stripe", return_value=stripe):
            result = payment_stripe.cancel(intent.ref, reason="teste")

        assert result.success is True
        intent.refresh_from_db()
        assert intent.status == "cancelled"
        stripe.PaymentIntent.cancel.assert_not_called()
