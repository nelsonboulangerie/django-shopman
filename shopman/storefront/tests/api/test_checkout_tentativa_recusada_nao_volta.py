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
from shopman.storefront.tests._pickup_today import today_pickup_slot
from shopman.storefront.tests.api.test_checkout_keeps_customer_identity import (
    _add_item,
    _checkout_payload,
    _seed_delivery_zone,
)
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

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


@pytest.mark.parametrize("extra", [{}, {"delivery_complement": "Ap 3"}])
def test_a_entrega_nova_sem_cep_nao_herda_a_rua_nem_a_taxa_da_recusada(client, refused_gift, extra):
    """Achado do revisor no #6214: o endereço estruturado, as coordenadas e a taxa ficavam os da recusada."""
    text_only = {
        **refused_gift, **extra,
        "delivery_address": "Rua Nova, 200 - Centro, Londrina - PR", "delivery_address_structured": {},
    }
    resp = _post(client, with_baseline(client, text_only))
    order = Order.objects.first()
    assert order is None, f"o pedido nasceu com o endereço da recusada: {order.data['delivery_address_structured']}"

    session = Session.objects.get(session_key=client.session["cart_session_key"])
    assert not (session.data["delivery_address_structured"] or {}).get("route")
    assert session.data.get("delivery_fee_q") is None
    assert "__DELIVERY_FEE__" not in [item["sku"] for item in session.items]

    # Confirmado o total sem a taxa antiga, vale a regra de qualquer entrega: sem CEP não há taxa.
    resp = _post(client, with_baseline(client, text_only))
    assert resp.status_code == 400 and resp.json()["field"] == "delivery_address", resp.content
    assert "CEP" in resp.json()["detail"] and not Order.objects.exists()

    cache.clear()
    complete = {**refused_gift, "delivery_address": "Rua Nova, 200", "delivery_address_structured": {
        **refused_gift["delivery_address_structured"], "route": "Rua Nova", "street_number": "200",
    }}
    resp = _post(client, with_baseline(client, complete))
    assert resp.status_code == 201, resp.content
    data = Order.objects.get().data
    assert data["delivery_address_structured"]["route"] == "Rua Nova" and data["delivery_fee_q"] == 600


def test_a_retirada_depois_da_entrega_recusada_nao_leva_endereco_nem_taxa(client, refused_gift):
    # O total errado de propósito: a sacola grava o envio e recusa, sem passar pela prévia, que já limpa.
    pickup = with_baseline(client, {
        **refused_gift, "fulfillment_type": "pickup", "delivery_time_slot": today_pickup_slot(),
        "delivery_address": "", "delivery_address_structured": {}, "expected_total_q": 1,
    })
    resp = _post(client, pickup)
    data = Session.objects.get(session_key=client.session["cart_session_key"]).data
    assert data["fulfillment_type"] == "pickup", resp.content
    left = {k: data[k] for k in ("delivery_address", "delivery_address_structured", "delivery_fee_q") if data.get(k)}
    assert left == {}, f"a retirada ficou com a entrega recusada: {left}"


def test_a_previa_da_retirada_solta_o_endereco_salvo_da_sacola(client, refused_gift):
    """A prévia limpava a rua e deixava o cadastro dela na sacola: metade do endereço seguia numa retirada."""
    resp = client.patch("/api/v1/checkout/draft/", {"fulfillment_type": "pickup"}, content_type="application/json")
    assert resp.status_code == 200, resp.content
    data = Session.objects.get(session_key=client.session["cart_session_key"]).data
    left = {k: data[k] for k in ("delivery_address", "delivery_address_structured", "saved_address_id") if data.get(k)}
    assert left == {}, f"a retirada ficou com a entrega: {left}"


@pytest.mark.parametrize(("days", "slot", "stays"), [
    (1, "do dia", ("delivery_date", "delivery_time_slot")),  # a grade é a mesma nos dois: segue valendo
    (1, "de hoje", ("delivery_date",)),  # o dia das reservas fica, a hora que ele não tem sai
    (-1, "do dia", ()),
])
def test_o_horario_velho_da_entrega_nao_vai_para_a_retirada(client, refused_gift, days, slot, stays):
    """Trocar para retirada deixava na sacola o dia que passou e a hora que o dia não tem."""
    from datetime import timedelta

    from shopman.shop.services import business_calendar, fulfillment_window

    day = business_calendar.today() + timedelta(days=days)
    session = Session.objects.get(session_key=client.session["cart_session_key"])
    session.data = {
        **session.data, "delivery_date": day.isoformat(),
        "delivery_time_slot": today_pickup_slot() if slot == "de hoje" else fulfillment_window.canonical_slots()[0]["ref"],
    }
    session.save(update_fields=["data"])

    resp = client.patch("/api/v1/checkout/draft/", data=json.dumps({"fulfillment_type": "pickup"}), content_type="application/json")

    data = Session.objects.get(pk=session.pk).data
    assert resp.status_code == 200 and data["fulfillment_type"] == "pickup"
    assert tuple(key for key in ("delivery_date", "delivery_time_slot") if data.get(key)) == stays


def test_o_horario_que_o_dia_novo_nao_tem_sai_com_a_troca(client, refused_gift):
    from datetime import timedelta

    from shopman.shop.services import business_calendar
    from shopman.shop.services import cart as cart_service

    key = client.session["cart_session_key"]
    session = Session.objects.get(session_key=key)
    session.data = {**session.data, "fulfillment_type": "pickup", "delivery_time_slot": today_pickup_slot()}
    session.save(update_fields=["data"])

    moved = cart_service.change_cart_day(session_key=key, channel_ref="web", chosen=business_calendar.today() + timedelta(days=1))

    assert moved.data["delivery_date"] and not moved.data["delivery_time_slot"]
