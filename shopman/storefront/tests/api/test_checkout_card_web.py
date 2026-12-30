"""Checkout com cartão no canal `web` (payment.timing=post_commit).

Regressão: para `card` no `post_commit`, o dispatch de on_commit inicia o
pagamento (``_should_initiate_payment_on_commit`` → True) DENTRO da instância
selada do pedido recém-criado. O snapshot selado aliasava o mesmo objeto que
``order.data`` (ambos vinham de ``session.data``), então gravar
``idempotency_key`` em ``order.data["payment"]`` vazava para o snapshot em
memória e o sealed check derrubava o save com ``sealed_field_modified``,
retornando HTTP 400 e deixando um pedido órfão em ``new``.

PIX escapava porque inicia depois, a partir de um pedido recarregado do banco
(``data`` e ``snapshot`` decodificados em objetos distintos).

Precisa de ``transaction=True``: o dispatch de on_commit roda via
``transaction.on_commit`` e só dispara quando a transação realmente commita.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from shopman.orderman.models import Order

from shopman.shop.models import DeliveryZone
from shopman.storefront.tests._checkout_auth import authenticate_checkout
from shopman.storefront.tests._checkout_baseline import with_baseline
from shopman.storefront.tests._pickup_today import today_pickup_slot
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

ADDRESS = {
    "formatted_address": "Rua das Flores, 1 - Centro",
    "postal_code": "86050-270",
    "neighborhood": "Centro",
}


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("service_hours_clock")
def test_card_checkout_on_web_commits_and_initiates_payment(client):
    from django.utils import timezone
    from shopman.payman import PaymentService

    from shopman.shop.adapters import payment_stripe
    from shopman.shop.models import Shop

    _seed_surface(stock_qty=Decimal("10"))
    authenticate_checkout(client)
    from shopman.shop.models import Channel
    Channel.objects.filter(ref="web").update(config={"payment": {"method": ["pix", "card"]}})
    DeliveryZone.objects.create(
        shop=Shop.objects.first(),
        name="Centro",
        zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX,
        match_value="860",
        fee_q=600,
    )

    add = client.put(
        "/api/v1/cart/skus/PAO-FRANCES/",
        data={"qty": 2},
        content_type="application/json",
    )
    assert add.status_code == 200, add.content

    # Cartão fala com o Stripe de verdade — não existe cartão simulado. Só o SDK
    # é dublê, para a suíte não sair para a rede; o adapter, a Checkout Session
    # e a persistência do `checkout_url` são os de produção.
    session = MagicMock()
    session.id = "cs_test_web_card"
    session.url = "https://checkout.stripe.com/c/pay/cs_test_web_card"
    session.payment_intent = None

    with patch.object(payment_stripe, "_get_stripe") as mock_get_stripe:
        mock_get_stripe.return_value = MagicMock(
            **{"checkout.Session.create.return_value": session},
        )
        resp = client.post(
            "/api/v1/checkout/",
            data=with_baseline(client, {
                "name": "Ana",
                "phone": "+5543999990001",
                "fulfillment_type": "delivery",
                "delivery_address": "Rua das Flores, 1",
                "delivery_address_structured": ADDRESS,
                "delivery_date": timezone.localdate().isoformat(),
                "delivery_time_slot": today_pickup_slot(),
                "payment_method": "card",
            }),
            content_type="application/json",
        )
    assert resp.status_code == 201, resp.content

    order = Order.objects.get(ref=resp.json()["order_ref"])
    assert order.data["payment"]["method"] == "card"
    # O intent de cartão foi iniciado no on_commit (post_commit + card).
    assert order.data["payment"].get("intent_ref")
    assert list(PaymentService.get_by_order(order.ref)), "esperava um intent de cartão"
    # O cliente PRECISA de para onde ir: sem `checkout_url` não há como pagar, e
    # foi exatamente esse buraco que virou "Pagamento autorizado" sem cobrança.
    assert order.data["payment"]["checkout_url"] == session.url
    # E a cobrança nasce pendente: só o webhook do Stripe autoriza.
    intent = PaymentService.get(order.data["payment"]["intent_ref"])
    assert intent.status == "pending"

    # O snapshot selado NÃO pode carregar o idempotency_key gravado em order.data:
    # se carregar, o alias voltou e o sealed check quebra de novo.
    snapshot_payment = (order.snapshot.get("data") or {}).get("payment") or {}
    assert "idempotency_key" not in snapshot_payment
