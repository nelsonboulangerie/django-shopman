"""Cancelar cobrança que o Stripe nunca devolveu não deixa intent zumbi (F5, DEV-2026-1277).

Quando o ``Session.create`` cai depois de o Payman gravar a linha, a cobrança fica sem
``gateway_id`` e sem ``checkout_session_id``. Cancelar essa linha chamava
``PaymentIntent.cancel("")``, o Stripe recusava, e o ``cancel`` voltava antes da baixa
local: o intent seguia ``pending`` para um pedido que ninguém mais pode pagar.
Sem id nenhum, não há o que anular no Stripe: a baixa é só local.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from shopman.payman import PaymentService

from shopman.shop.adapters import payment_stripe
from shopman.shop.tests.test_stripe_checkout_session import PAYMENT_ADAPTERS_STRIPE_CARD, STRIPE_SETTINGS


def _stripe_que_recusa_id_vazio():
    """Como o Stripe: id vazio no caminho é recusado."""
    stripe = MagicMock()

    def _cancel(gateway_id, *args, **kwargs):
        if not gateway_id:
            raise RuntimeError("No such payment_intent: ''")
        return MagicMock(id=gateway_id, status="canceled")

    stripe.PaymentIntent.cancel.side_effect = _cancel
    return stripe


@override_settings(SHOPMAN_STRIPE=STRIPE_SETTINGS, SHOPMAN_PAYMENT_ADAPTERS=PAYMENT_ADAPTERS_STRIPE_CARD)
class StripeCancelarSemIdTests(TestCase):
    def test_sem_id_no_gateway_faz_so_a_baixa_local(self) -> None:
        intent = PaymentService.create_intent(
            order_ref="ORD-SEM-ID", amount_q=1500, method="link", gateway="stripe", gateway_data={},
        )
        stripe = _stripe_que_recusa_id_vazio()

        with patch.object(payment_stripe, "_get_stripe", return_value=stripe):
            result = payment_stripe.cancel(intent.ref, reason="teste")

        assert result.success is True
        intent.refresh_from_db()
        assert intent.status == "cancelled"
        stripe.PaymentIntent.cancel.assert_not_called()
        stripe.checkout.Session.retrieve.assert_not_called()

    def test_com_sessao_gravada_segue_anulando_no_stripe(self) -> None:
        intent = PaymentService.create_intent(
            order_ref="ORD-COM-ID", amount_q=1500, method="link", gateway="stripe", gateway_data={},
        )
        intent.gateway_data = {"checkout_session_id": "cs_test_viva"}
        intent.save(update_fields=["gateway_data"])
        stripe = _stripe_que_recusa_id_vazio()
        stripe.checkout.Session.retrieve.return_value = MagicMock(status="open")

        with patch.object(payment_stripe, "_get_stripe", return_value=stripe):
            result = payment_stripe.cancel(intent.ref)

        assert result.success is True
        stripe.checkout.Session.expire.assert_called_once_with("cs_test_viva")
        intent.refresh_from_db()
        assert intent.status == "cancelled"
