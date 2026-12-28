"""O que a pessoa tirou depois de um envio recusado não entra no pedido (DEV-2026-1882).

A recusa por total acontece depois de a sacola gravar o formulário. O presente, a
observação e o endereço dessa tentativa ficavam na sessão e iam para o pedido
seguinte, que a tela mostrava sem nada disso.
"""

from __future__ import annotations

import json

import pytest
from django.core.cache import cache
from shopman.guestman.services import address as address_service
from shopman.orderman.models import Order, Session

from shopman.storefront.tests._checkout_auth import authenticate_checkout
from shopman.storefront.tests._checkout_baseline import with_baseline
from shopman.storefront.tests.api.test_checkout_keeps_customer_identity import (
    _add_item,
    _checkout_payload,
    _seed_delivery_zone,
)
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

pytestmark = pytest.mark.django_db

PHONE = "+5543991111111"


@pytest.fixture(autouse=True)
def _sem_limite_de_envio():
    cache.clear()  # o limite de 3 envios por minuto é por IP e vaza entre testes
    yield
    cache.clear()


def _post(client, payload: dict):
    return client.post("/api/v1/checkout/", data=json.dumps(payload), content_type="application/json")


@pytest.fixture
def refused_gift(client):
    """Entrega de presente, com observação e endereço salvo, recusada porque o total mudou."""
    customer = authenticate_checkout(client, phone=PHONE, ref="CLI-RECUSA")
    _seed_surface()
    _seed_delivery_zone()
    _add_item(client)
    plain = {k: v for k, v in _checkout_payload(client).items() if not k.startswith("expected_")}
    saved = address_service.add_address(
        customer.ref, "home", "Rua do Presente, 9 - Centro, Londrina - PR",
        components={
            "route": "Rua do Presente", "street_number": "9", "neighborhood": "Centro",
            "city": "Londrina", "state_code": "PR", "postal_code": "86050-270",
        },
    )
    attempt = with_baseline(client, {
        **plain,
        "saved_address_id": saved.pk,
        "notes": "Deixar na portaria",
        "is_gift": True,
        "recipient_name": "Joana",
        "recipient_phone": "43999990000",
        "gift_message": "Parabéns!",
        "gift_hide_values": True,
    })
    attempt["expected_total_q"] += 1
    resp = _post(client, attempt)
    assert resp.status_code >= 400 and not Order.objects.exists(), resp.content
    stored = Session.objects.get(session_key=client.session["cart_session_key"]).data
    # A premissa do defeito: a recusa veio depois de a sacola gravar o formulário.
    assert stored["is_gift"] is True and stored["order_notes"] == "Deixar na portaria"
    assert stored["saved_address_id"] == saved.pk
    return plain


def test_o_presente_e_a_observacao_tirados_nao_entram_no_pedido(client, refused_gift):
    resp = _post(client, with_baseline(client, refused_gift))
    assert resp.status_code == 201, resp.content

    data = Order.objects.get().data
    leftovers = {
        key: data[key]
        for key in ("order_notes", "is_gift", "recipient", "gift_message", "gift_hide_values", "saved_address_id")
        if data.get(key)
    }
    assert leftovers == {}, f"a tentativa recusada voltou no pedido: {leftovers}"
    assert data["delivery_address"].startswith("Rua das Flores")


def test_o_que_continua_no_formulario_continua_no_pedido(client, refused_gift):
    resp = _post(client, with_baseline(client, {**refused_gift, "notes": "Tocar a campainha"}))
    assert resp.status_code == 201, resp.content
    data = Order.objects.get().data
    assert data["order_notes"] == "Tocar a campainha"
    assert not data.get("is_gift")
