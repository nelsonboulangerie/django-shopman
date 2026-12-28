"""Só espera entregador quem espera, e o cliente não lê "logo sai" quando ninguém aceitou.

P1-13 e N5 da verificação das Entregas de 01/12/2026, com o dublê da central.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.orderman.models import Directive, Order

from shopman.backstage.projections.deliveries import build_deliveries, deliveries_waiting_count
from shopman.backstage.tests.test_deliveries_projection import _at
from shopman.backstage.tests.test_deliveries_projection import _call as _call_and_open
from shopman.shop.adapters import courier_mock
from shopman.shop.models import Shop
from shopman.shop.services import courier

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]


@pytest.fixture(autouse=True)
def central():
    Shop.objects.create(name="Loja", route="Rua da Loja", street_number="10", city="Londrina", state_code="PR",
                        latitude=-23.3405, longitude=-51.1580)
    courier_mock.reset()
    with override_settings(SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_mock"):
        yield
    courier_mock.reset()


def _call(order):
    _call_and_open(order)
    Directive.objects.filter(status="queued").update(status="done")  # o worker encerra a tarefa que cumpriu


def _waiting():
    refs = [stop.ref for stop in build_deliveries().waiting]
    assert deliveries_waiting_count() == len(refs)
    return refs


def test_o_que_a_equipe_despachou_a_mao_nao_aguarda_entregador():
    _at("EN-PRONTO", -23.30, -51.16)
    _at("EN-NA-RUA", -23.31, -51.16)
    Order.objects.filter(ref="EN-NA-RUA").update(status=Order.Status.DISPATCHED)

    assert _waiting() == ["EN-PRONTO"]


def test_o_que_saiu_e_a_corrida_falhou_volta_a_aguardar():
    order = _at("EN-VOLTOU", -23.30, -51.16)
    _call(order)
    courier.apply_status(order, "E", source="webhook")
    assert _waiting() == []

    courier.apply_status(order, "C", source="webhook")

    order.refresh_from_db()
    assert order.status == Order.Status.DISPATCHED
    assert _waiting() == ["EN-VOLTOU"]


@pytest.mark.parametrize("letter, stage", [("N", "late"), ("C", "")], ids=["ninguém aceitou", "a casa cancelou"])
def test_o_cliente_sabe_que_ninguem_aceitou_ate_a_proxima_chamada(letter, stage):
    order = _at("EN-SEM-NINGUEM", -23.30, -51.16)
    _call(order)
    courier.apply_status(order, letter, source="webhook")
    order.refresh_from_db()
    assert not courier.has_active_ride(order)

    assert courier.customer_wait(courier.get_block(order))["stage"] == stage

    _call(order)
    assert courier.customer_wait(courier.get_block(order))["stage"] == "called"
