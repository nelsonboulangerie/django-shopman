"""A API de conversa diz o mesmo título e a mesma frase da página /pedido (#2889).

A Concierge já lê a frase da apresentação da loja; a API que o ManyChat consome
saiu com ``title``/``message`` vazios porque o ``build_order_conversation`` lia
texto de uma projeção que só carrega dado (``TrackingPromiseData``).
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.shop.services.customer_orders import ORDER_ACCESS_SESSION_KEY
from shopman.storefront.presentation.order_tracking import build_order_tracking

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def order():
    return Order.objects.create(
        ref="ORD-CONV-2889",
        channel_ref="web",
        status="preparing",
        total_q=2500,
        handle_type="phone",
        handle_ref="5543999990001",
        data={"fulfillment_type": "pickup"},
    )


@pytest.fixture
def client_with_access(client, order):
    session = client.session
    session[ORDER_ACCESS_SESSION_KEY] = [order.ref]
    session.save()
    return client


def test_api_de_conversa_devolve_o_titulo_e_a_frase_da_pagina(client_with_access, order):
    page = build_order_tracking(order).promise
    # A página tem o que dizer neste estado; o defeito é a API sair vazia.
    assert page.title
    assert page.message

    response = client_with_access.get(f"/api/v1/orders/{order.ref}/conversation/")

    assert response.status_code == 200
    payload = response.json()
    assert payload["title"] == page.title
    assert payload["message"] == page.message
