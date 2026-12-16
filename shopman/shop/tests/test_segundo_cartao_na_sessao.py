"""Recusado, outro cartão na MESMA sessão do Stripe paga o pedido (#2333, DEV-2026-1310).

O Stripe volta a ``requires_payment_method`` e aceita outro cartão; o Payman não pode ficar em FAILED (terminal).
"""

from types import SimpleNamespace

import pytest
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import payment_stripe

pytestmark = pytest.mark.django_db


def _webhook(tipo: str, **obj) -> None:
    payment_stripe.handle_webhook_event(SimpleNamespace(type=tipo, data=SimpleNamespace(object=SimpleNamespace(**obj))))


def _pedido():
    order = Order.objects.create(ref="ORD-2CARTAO", channel_ref="web", status="new", total_q=2500, data={})
    intent = PaymentService.create_intent(order_ref=order.ref, amount_q=2500, method="card", gateway="stripe")
    order.data = {"payment": {"method": "card", "intent_ref": intent.ref}}
    order.save(update_fields=["data"])
    return order, intent


def _recusa(intent) -> None:
    erro = SimpleNamespace(code="card_declined", message="Your card was declined.")
    _webhook("payment_intent.payment_failed", id="pi_2c", status="requires_payment_method",
             metadata={"shopman_ref": intent.ref}, last_payment_error=erro)


def _aprovado(intent) -> None:
    _webhook("checkout.session.completed", id="cs_2c", metadata={"shopman_ref": intent.ref}, payment_intent="pi_2c")


@pytest.mark.parametrize("ordem", ["recusa_antes", "recusa_atrasada"])
def test_segundo_cartao_na_mesma_sessao_autoriza_o_pedido(ordem):
    order, intent = _pedido()
    if ordem == "recusa_antes":
        _recusa(intent)
        order.refresh_from_db()
        assert order.data["payment"]["last_decline"]["code"] == "card_declined"
        _aprovado(intent)
    else:  # o Stripe não garante a ordem dos webhooks
        _aprovado(intent)
        _recusa(intent)
    intent.refresh_from_db()
    assert intent.status == "authorized"
    assert not OperatorAlert.objects.filter(type="payment_reconciliation_failed").exists()
