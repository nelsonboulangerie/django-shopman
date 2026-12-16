"""Cartão recusado e outro cartão na MESMA sessão do Stripe pagam o pedido (#2333, DEV-2026-1310).

A Checkout Session aceita outro cartão depois da recusa: o PaymentIntent do Stripe
volta a ``requires_payment_method``, não morre. O webhook ``payment_failed`` levava o
intent do Payman a FAILED (terminal), e o ``authorize`` do 2º cartão caía em
``invalid_transition``: cliente cobrado, pedido sem pagamento, alerta crítico.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import payment_stripe

pytestmark = pytest.mark.django_db


def _webhook(tipo: str, **obj) -> None:
    payment_stripe.handle_webhook_event(SimpleNamespace(type=tipo, data=SimpleNamespace(object=SimpleNamespace(**obj))))


def test_segundo_cartao_na_mesma_sessao_autoriza_o_pedido():
    order = Order.objects.create(ref="ORD-2CARTAO", channel_ref="web", status="new", total_q=2500, data={})
    intent = PaymentService.create_intent(order_ref=order.ref, amount_q=2500, method="card", gateway="stripe")
    order.data = {"payment": {"method": "card", "intent_ref": intent.ref}}
    order.save(update_fields=["data"])
    meta = {"shopman_ref": intent.ref}

    recusa = SimpleNamespace(code="card_declined", message="Your card was declined.")
    _webhook("payment_intent.payment_failed", id="pi_2c", status="requires_payment_method", metadata=meta,
             last_payment_error=recusa)
    order.refresh_from_db()
    assert order.data["payment"]["last_decline"]["code"] == "card_declined"

    _webhook("checkout.session.completed", id="cs_2c", metadata=meta, payment_intent="pi_2c")
    intent.refresh_from_db()
    assert intent.status == "authorized"
    assert not OperatorAlert.objects.filter(type="payment_reconciliation_failed").exists()
