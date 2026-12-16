"""Cobrança hospedada pendente sem link se retoma pelo adapter, não se adota (DEV-2026-1284, achados do #5290)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.shop.adapters import payment_stripe
from shopman.shop.adapters.payment_types import PaymentIntent
from shopman.shop.models import Channel
from shopman.shop.services import payment as payment_service

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_stripe_no_link")]


@pytest.fixture
def _stripe_no_link(settings):
    settings.SHOPMAN_PAYMENT_ADAPTERS = {"link": "shopman.shop.adapters.payment_stripe"}
    Channel.objects.create(ref="pdv", name="PDV", is_active=True)


def _pedido_com_linha_sem_link(ref: str, *, com_intent_ref: bool):
    key = f"order-payment:{ref}:link:2500:g0"
    vence = timezone.now() + timedelta(minutes=120)
    row = PaymentService.create_intent(ref, 2500, "link", gateway="stripe", expires_at=vence, idempotency_key=key)
    payment = {"method": "link", "amount_q": 2500, "idempotency_key": key}
    if com_intent_ref:
        payment["intent_ref"] = row.ref
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", status="new", total_q=2500,
        data={"origin_channel": "pos", "fulfillment_type": "pickup", "payment": payment},
    )
    return order, row


def _adapter(chamadas, *, queima=None):
    def create_intent(**kwargs):
        chamadas.append(kwargs)
        if queima is not None:
            PaymentService.cancel(queima.ref, reason="teste")
            raise RuntimeError("A cobrança anterior venceu antes de ficar pronta. Tente de novo para gerar outra.")
        ref = PaymentService.create_intent(kwargs["order_ref"], 2500, "link", gateway="stripe", idempotency_key=kwargs["idempotency_key"]).ref
        return PaymentIntent(
            intent_ref=ref, status="pending", amount_q=2500, currency="BRL", expires_at=None,
            gateway_id="cs_test_retomada", metadata={"checkout_url": "https://checkout.stripe.com/c/pay/cs_test"},
        )

    return create_intent


@pytest.mark.parametrize("com_intent_ref", [False, True])
def test_initiate_retoma_pelo_adapter_e_o_pedido_ganha_o_link(monkeypatch, com_intent_ref):
    order, row = _pedido_com_linha_sem_link(f"PDV-RETOMA-{int(com_intent_ref)}", com_intent_ref=com_intent_ref)
    chamadas = []
    monkeypatch.setattr(payment_stripe, "create_intent", _adapter(chamadas))

    payment_service.initiate(order)

    order.refresh_from_db()
    assert [c["idempotency_key"] for c in chamadas] == [row.idempotency_key]
    assert order.data["payment"].get("checkout_url") == "https://checkout.stripe.com/c/pay/cs_test"


def test_geracao_queimada_na_retomada_e_esquecida_e_a_proxima_sai_g1(monkeypatch):
    order, row = _pedido_com_linha_sem_link("PDV-QUEIMA-INIT", com_intent_ref=True)
    chamadas = []
    monkeypatch.setattr(payment_stripe, "create_intent", _adapter(chamadas, queima=row))
    payment_service.initiate(order)
    order.refresh_from_db()
    assert "intent_ref" not in order.data["payment"] and order.data["payment"].get("error")

    monkeypatch.setattr(payment_stripe, "create_intent", _adapter(chamadas))
    payment_service.initiate(order)

    order.refresh_from_db()
    assert chamadas[-1]["idempotency_key"].endswith(":g1")
    assert order.data["payment"].get("checkout_url")
