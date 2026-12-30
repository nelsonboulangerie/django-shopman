# ruff: noqa: F401, F811
"""O "sim" que registra o pedido traz o que pagar: o copia e cola do Pix ou o link do cartão (DEV-2026-1755).

A cobrança nasce depois do commit do pedido (``payment.initiate`` no lifecycle). O ``place_order`` roda DENTRO dessa
transação, então ainda não havia código para preparar: o cliente recebia "Pedido registrado" sem o Pix, com o prazo
de pagar correndo. O teste antigo não via, porque simulava o ``place_order`` já com o código.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.orderman.models import Order, Session

from shopman.shop.adapters import payment_mock, payment_stripe
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    SKU,
    _binding,
    _receive,
    _seed_stock,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import _ScriptedAI, _wednesday, order_on_air

pytestmark = pytest.mark.django_db(transaction=True)  # o executor é a transação de fora (commerce_execute)

CHECKOUT = "https://checkout.stripe.com/c/pay/cs_test_123"


@pytest.fixture
def close(order_on_air, outbox, monkeypatch):
    """Do "pode fechar" ao "sim", com o fechamento e a cobrança de verdade. Devolve o que saiu depois do "sim"."""
    from shopman.storefront.concierge import model_reader

    real = type(model_reader.NiceReader())

    def run(method):
        Session.objects.create(session_key="sess-pix", channel_ref="whatsapp",
                               items=[{"sku": SKU, "qty": 1, "unit_price_q": 90, "line_total_q": 90}],
                               data={"fulfillment_type": "pickup", "delivery_date": _wednesday().isoformat(),
                                     "delivery_time_slot": "slot-15"})
        order_on_air.session_key = "sess-pix"
        order_on_air.save(update_fields=["session_key"])
        script = {"pode fechar": [{"act": "place_order"}], method: [{"act": "choose_payment", "payment": method}],
                  "sim": [{"act": "affirm"}]}
        monkeypatch.setattr(model_reader, "NiceReader",
                            lambda: real(client=_ScriptedAI(script), model="m", gate=lambda t: ""))
        before = 0
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            for index, said in enumerate(script):
                before = len(outbox.sent)
                _receive(order_on_air, said, f"fechar-{index}")
                service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
        order = Order.objects.get()
        assert outbox.sent[before].startswith(f"Pedido {order.ref} registrado."), outbox.sent
        return order, outbox.sent[before + 1:]

    return run


def test_the_pix_code_follows_the_order_alone_and_once(close):
    order, after = close("pix")
    code = order.data["payment"]["copy_paste"]
    assert code and after == [code]


def test_the_card_link_follows_the_order(close, monkeypatch):
    def hosted(*, order_ref, amount_q, metadata, **config):
        from shopman.payman import PaymentService

        intent = PaymentService.create_intent(order_ref=order_ref, amount_q=amount_q, method="card", gateway="stripe",
                                              gateway_data={"checkout_url": CHECKOUT})
        return payment_mock.PaymentIntent(intent_ref=intent.ref, status="pending", amount_q=amount_q,
                                          metadata={"checkout_url": CHECKOUT})

    monkeypatch.setattr(payment_stripe, "create_intent", hosted)
    order, after = close("card")
    assert order.data["payment"].get("checkout_url") == CHECKOUT, order.data["payment"]
    assert after == [f"Pagar com cartão: {CHECKOUT}"]


def test_a_charge_that_was_not_born_sends_nothing_after_the_order(close, monkeypatch):
    def down(**config):
        raise RuntimeError("gateway fora")

    monkeypatch.setattr(payment_mock, "create_intent", down)
    order, after = close("pix")
    assert order.data["payment"].get("error") and after == []
