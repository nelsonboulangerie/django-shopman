"""A cobrança substituída morre no Stripe antes de morrer aqui (#5289, F11).

O pedido editado muda de total e o ``payment.initiate`` troca a cobrança de link.
A baixa local da antiga sem expirar a Checkout Session deixava o link velho
pagável: o cliente pagava duas vezes. Aqui o adapter de produção fala com o
Stripe falso do harness (``e2e/fake_stripe.py``) por um servidor de verdade.
"""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer

import pytest
import stripe
from shopman.orderman.models import Order
from shopman.payman.models import PaymentIntent

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.e2e.fake_stripe import FakeStripe, _handler
from shopman.shop.tests.test_pix_cobra_o_total_efetivo import _editado_para

pytestmark = pytest.mark.django_db


@pytest.fixture
def fake(settings):
    fake = FakeStripe(public_base="http://127.0.0.1", webhook_url="http://127.0.0.1:9/none", webhook_secret="whsec_x")
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    previous = stripe.api_base
    stripe.api_base = f"http://127.0.0.1:{server.server_address[1]}"
    settings.SHOPMAN_STRIPE = {"secret_key": "sk_test_fake_local_only", "webhook_secret": "whsec_x",
                               "domain": "https://loja.example.com"}
    stripe_adapter = "shopman.shop.adapters.payment_stripe"
    settings.SHOPMAN_PAYMENT_ADAPTERS = {"link": stripe_adapter, "card": stripe_adapter, "cash": None}
    try:
        yield fake
    finally:
        stripe.api_base = previous
        server.shutdown()
        server.server_close()


def _link_aberto(ref: str, method: str = "link") -> tuple[Order, PaymentIntent]:
    Channel.objects.get_or_create(ref="web", defaults={"name": "Web"})
    order = Order.objects.create(ref=ref, channel_ref="web", status=Order.Status.NEW, total_q=4200,
                                 data={"fulfillment_type": "pickup", "payment": {"method": method}})
    payment_service.initiate(order)
    order.refresh_from_db()
    return order, PaymentIntent.objects.get(ref=order.data["payment"]["intent_ref"])


def _sessao(intent: PaymentIntent) -> str:
    return intent.gateway_data["checkout_session_id"]


@pytest.mark.parametrize("method", ["link", "card"])
def test_link_trocado_pela_edicao_expira_a_sessao_antiga_no_stripe(fake, method):
    order, old = _link_aberto(f"ORD-F11-{method}", method)
    assert fake.sessions[_sessao(old)]["status"] == "open"

    payment_service.initiate(_editado_para(order, 5400))

    order.refresh_from_db()
    new = PaymentIntent.objects.get(ref=order.data["payment"]["intent_ref"])
    assert new.ref != old.ref and new.amount_q == 5400
    assert fake.sessions[_sessao(old)]["status"] == "expired", "o link velho seguiu pagável no Stripe"
    old.refresh_from_db()
    assert old.status == "cancelled"
    assert fake.sessions[_sessao(new)]["status"] == "open"


def test_link_velho_pago_no_meio_da_troca_nao_some_nem_vira_outro_link(fake):
    order, old = _link_aberto("ORD-F11-2")
    fake.sessions[_sessao(old)]["_capture_method"] = "automatic"
    fake.pay(_sessao(old))  # o cliente pagou; o aviso do Stripe ainda não chegou

    payment_service.initiate(_editado_para(order, 5400))

    old.refresh_from_db()
    order.refresh_from_db()
    assert old.status == "pending", "a baixa local apagou um link que o cliente pagou"
    assert order.data["payment"]["intent_ref"] == old.ref, "nasceu um segundo link com o primeiro pago"
    assert len(fake.sessions) == 1
    assert "não pôde ser cancelada" in order.data["payment"].get("error", ""), "a troca recusada não ficou no pedido"
    assert OperatorAlert.objects.filter(
        type="payment_reconciliation_failed", order_ref=order.ref, severity="critical",
    ).exists(), "o Gestor não foi avisado do link velho pago"
