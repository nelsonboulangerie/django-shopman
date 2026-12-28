"""Despachar à mão o que o entregador da TaOn já levou não pergunta nem lança de novo (DEV-2026-1771).

O troco e a maquininha saem na chamada do entregador. Ele chega, leva a sacola, e quem está
no balcão toca em despachar antes de a TaOn avisar a coleta. O Gestor pedia a maquininha
outra vez (e quebrava quando a pessoa escolhia a segunda) e tirava o mesmo troco da gaveta
duas vezes.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connection, connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.backstage.services.delivery_devices import PREFIX
from shopman.backstage.tests._order_intent import advance_payload, context_payload
from shopman.backstage.tests.test_entregador_custodia import (  # noqa: F401
    _call,
    _detail,
    _mock_courier,
    _open_ride,
    _order,
    _ride_ends,
    machines,
    operator,
)
from shopman.shop.models.delivery_service import Courier, DeliveryService
from shopman.shop.services import courier, operator_orders, order_undo, own_fleet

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


def _lines(ref):
    """O livro do caixa daquele pedido, na ordem: o que saiu e o que voltou de troco."""
    kinds = (Entry.Kind.COURIER_OUT, Entry.Kind.COURIER_IN)
    return list(Entry.objects.filter(order_ref=ref, kind__in=kinds).order_by("pk").values_list("amount_q", flat=True))


def _courier_back(client, ref):
    response = client.post(reverse("api-backstage-order-courier-back", args=[ref]),
        context_payload(client, ref, "courier-back"), content_type="application/json")
    assert response.status_code == 200, response.json()


def test_aviso_da_coleta_primeiro_e_toque_depois(client, operator):  # noqa: F811
    """A tela aberta ainda oferecia despachar: o toque atrasado não tira o troco de novo."""
    _order("DLV-0640", method="cash", total_q=7400, change_for_q=10000)
    assert _call(client, "DLV-0640", change_out="26,00").status_code == 200
    order = _open_ride("DLV-0640")
    stale = advance_payload(client, "DLV-0640", change_out="26,00")
    assert courier.apply_status(order, "E", source="webhook") == "applied"

    response = client.post(reverse("api-backstage-order-advance", args=["DLV-0640"]), stale,
        content_type="application/json")

    assert response.status_code == 409, response.json()
    assert Order.objects.get(ref="DLV-0640").status == "dispatched"
    assert _lines("DLV-0640") == [-2600]
    _courier_back(client, "DLV-0640")
    assert _lines("DLV-0640") == [-2600, 2600]
    assert cash.balance(operator.test_shift) == 10000 + 7400


def test_toque_primeiro_e_aviso_da_coleta_depois(client, operator):  # noqa: F811
    _order("DLV-0650", method="cash", total_q=7400, change_for_q=10000)
    assert _call(client, "DLV-0650", change_out="26,00").status_code == 200
    order = _open_ride("DLV-0650")
    assert _dispatch(client, "DLV-0650", change_out="26,00").status_code == 200

    assert courier.apply_status(order, "E", source="webhook") == "applied"
    courier.apply_status(order, "E", source="poll")

    assert Order.objects.get(ref="DLV-0650").status == "dispatched"
    assert _lines("DLV-0650") == [-2600]
    _courier_back(client, "DLV-0650")
    assert cash.balance(operator.test_shift) == 10000 + 7400


@pytest.mark.parametrize("who", ["taon", "casa"])
def test_corrida_cancelada_e_refeita_conta_cada_troco_uma_vez(client, operator, who):  # noqa: F811
    order = _order("DLV-0660", method="cash", total_q=7400, change_for_q=10000)
    assert _call(client, "DLV-0660", change_out="26,00").status_code == 200
    order = _ride_ends("DLV-0660", "C", source="webhook")
    assert _lines("DLV-0660") == [-2600, 2600]
    assert _card(client, "DLV-0660")["change_out_suggested_q"] == 2600

    if who == "taon":
        assert _call(client, "DLV-0660", change_out="26,00").status_code == 200
    else:
        house, _ = DeliveryService.objects.get_or_create(
            ref="casa", defaults={"name": "Entregadores da casa", "kind": DeliveryService.KIND_OWN_FLEET})
        diego = Courier.objects.create(service=house, ref="diego", name="Diego", phone="+5543999990000",
            on_shift_on=timezone.localdate())
        own_fleet.assign([order], diego, actor="operator:marina", change_out={order.ref: 2600},
            cash_shift=operator.test_shift)
    assert _lines("DLV-0660") == [-2600, 2600, -2600]

    assert _dispatch(client, "DLV-0660", change_out="26,00").status_code == 200

    assert Order.objects.get(ref="DLV-0660").status == "dispatched"
    assert _lines("DLV-0660") == [-2600, 2600, -2600]
    _courier_back(client, "DLV-0660")
    assert _lines("DLV-0660") == [-2600, 2600, -2600, 2600]
    assert cash.balance(operator.test_shift) == 10000 + 7400


@pytest.mark.skipif(connection.vendor != "postgresql",
    reason="a trava de linha entre duas conexões só existe no PostgreSQL")
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("window", [0, 8], ids=["grava na hora", "com janela de desfazer"])
def test_toque_e_aviso_da_coleta_ao_mesmo_tempo(client, operator, monkeypatch, window):  # noqa: F811
    monkeypatch.setattr(order_undo, "handoff_undo_seconds", lambda order: window)
    _order("DLV-0670", method="cash", total_q=7400, change_for_q=10000)
    assert _call(client, "DLV-0670", change_out="26,00").status_code == 200
    _open_ride("DLV-0670")
    payload = advance_payload(client, "DLV-0670", change_out="26,00")
    together = Barrier(2)

    def tap():
        browser = Client()
        browser.force_login(operator)
        together.wait(timeout=10)
        return browser.post(reverse("api-backstage-order-advance", args=["DLV-0670"]), payload,
            content_type="application/json").status_code

    def notice():
        observed = Order.objects.get(ref="DLV-0670")
        together.wait(timeout=10)
        return courier.apply_status(observed, "E", source="webhook")

    def run(step):
        try:
            return step()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        tapped, noticed = (future.result(timeout=30) for future in [pool.submit(run, tap), pool.submit(run, notice)])

    # Quem perde a corrida do toque lê que o pedido mudou (409); nunca um erro.
    assert tapped in (200, 409) and noticed == "applied"
    order = Order.objects.get(ref="DLV-0670")
    assert order.status == "dispatched"
    assert not order_undo.pending_handoff(order)
    assert _lines("DLV-0670") == [-2600]
    _courier_back(client, "DLV-0670")
    assert cash.balance(operator.test_shift) == 10000 + 7400


def test_aviso_que_perde_por_um_instante_nao_vira_falha(client, operator, monkeypatch):  # noqa: F811
    """O balcão grava a saída entre a leitura e a gravação do aviso: nada a refazer, nenhum erro."""
    _order("DLV-0680", method="cash", total_q=7400, change_for_q=10000)
    assert _call(client, "DLV-0680", change_out="26,00").status_code == 200
    order = _open_ride("DLV-0680")
    advance = operator_orders.advance_order

    def counter_wins(target, **kwargs):
        Order.objects.filter(pk=target.pk).update(status=Order.Status.DISPATCHED)
        return advance(target, **kwargs)

    monkeypatch.setattr(operator_orders, "advance_order", counter_wins)

    assert courier.apply_status(order, "E", source="webhook") == "applied"
    assert Order.objects.get(ref="DLV-0680").status == "dispatched"
