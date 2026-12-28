"""Despachar à mão o que o entregador da TaOn já levou não pergunta nem lança de novo (DEV-2026-1771).

O troco e a maquininha saem na chamada do entregador. Ele chega, leva a sacola, e quem está
no balcão toca em despachar antes de a TaOn avisar a coleta. O Gestor pedia a maquininha
outra vez (e quebrava quando a pessoa escolhia a segunda) e tirava o mesmo troco da gaveta
duas vezes.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.backstage.services.delivery_devices import PREFIX
from shopman.backstage.tests._order_intent import advance_payload, context_payload
from shopman.backstage.tests.test_entregador_custodia import (  # noqa: F401
    _call,
    _detail,
    _mock_courier,
    _order,
    machines,
    operator,
)
from shopman.shop.services import operator_orders, order_undo

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_mock_courier")]


@pytest.fixture(autouse=True)
def _no_undo_window(monkeypatch):
    monkeypatch.setattr(order_undo, "handoff_undo_seconds", lambda order: 0)


def _card(client, ref):
    queue = client.get(reverse("api-backstage-orders")).json()["queue"]
    return next(card for card in queue["expedition_delivery"] if card["ref"] == ref)


def _dispatch(client, ref, **inputs):
    client.raise_request_exception = False
    return client.post(reverse("api-backstage-order-advance", args=[ref]),
        advance_payload(client, ref, **inputs), content_type="application/json")


def test_maquininha_que_foi_na_chamada_nao_e_pedida_de_novo(client, operator, machines):  # noqa: F811
    blue, black = machines
    _order("DLV-0600")
    assert _card(client, "DLV-0600")["dispatch_needs_machine"] is True
    assert _call(client, "DLV-0600", equipment=[PREFIX + str(blue.ref)]).status_code == 200
    assert _card(client, "DLV-0600")["dispatch_needs_machine"] is False
    assert _detail(client, "DLV-0600")["equipment_options"] == []

    response = _dispatch(client, "DLV-0600")

    assert response.status_code == 200, response.json()
    order = Order.objects.get(ref="DLV-0600")
    assert order.status == "dispatched"
    assert order.data["dispatch"]["device_ref"] == str(blue.ref)
    blue.refresh_from_db()
    black.refresh_from_db()
    assert blue.current_order_id == order.pk and black.current_order_id is None


def test_tela_antiga_que_manda_outra_maquininha_segue_com_a_que_ja_foi(client, operator, machines):  # noqa: F811
    blue, black = machines
    _order("DLV-0610")
    assert _call(client, "DLV-0610", equipment=[PREFIX + str(blue.ref)]).status_code == 200

    response = _dispatch(client, "DLV-0610", equipment=[PREFIX + str(black.ref)])

    assert response.status_code == 200, response.json()
    black.refresh_from_db()
    assert black.current_order_id is None


def test_troco_que_foi_na_chamada_sai_da_gaveta_uma_vez_so(client, operator):  # noqa: F811
    _order("DLV-0620", method="cash", total_q=7400, change_for_q=10000)
    assert _card(client, "DLV-0620")["change_out_suggested_q"] == 2600
    assert _call(client, "DLV-0620", change_out="26,00").status_code == 200
    assert _card(client, "DLV-0620")["change_out_suggested_q"] == 0

    response = _dispatch(client, "DLV-0620", change_out="26,00")

    assert response.status_code == 200, response.json()
    outs = Entry.objects.filter(kind=Entry.Kind.COURIER_OUT, order_ref="DLV-0620")
    assert [entry.amount_q for entry in outs] == [-2600]
    back = client.post(reverse("api-backstage-order-courier-back", args=["DLV-0620"]),
        context_payload(client, "DLV-0620", "courier-back"), content_type="application/json")
    assert back.status_code == 200, back.json()
    assert cash.balance(operator.test_shift) == 10000 + 7400


def test_maquininha_que_voltou_antes_da_saida_e_pedida_de_novo(client, operator, machines):  # noqa: F811
    blue, black = machines
    _order("DLV-0630")
    assert _call(client, "DLV-0630", equipment=[PREFIX + str(blue.ref)]).status_code == 200
    operator_orders.mark_equipment_returned(Order.objects.get(ref="DLV-0630"), actor="marina")
    assert _card(client, "DLV-0630")["dispatch_needs_machine"] is True

    assert _dispatch(client, "DLV-0630", equipment=[PREFIX + str(black.ref)]).status_code == 200

    order = Order.objects.get(ref="DLV-0630")
    assert operator_orders.equipment_custody(order).pending
    black.refresh_from_db()
    assert black.current_order_id == order.pk
