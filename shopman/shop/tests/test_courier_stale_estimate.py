"""A cotação de uma corrida encerrada não vale na corrida em grupo seguinte (#4582).

A corrida que não andou (N ou C) vai para ``attempts``, mas o ``estimate`` dela
ficava no bloco vivo. Numa corrida em grupo nova, com as mesmas paradas, o painel
do pedido e as Entregas liam essa cotação velha como se fosse a da corrida nova.
O serviço é quem arquiva a corrida: a cotação vai junto para o histórico e sai do
bloco vivo, e volta se a corrida for retomada.
"""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.test import override_settings
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters import courier_mock
from shopman.shop.directives import COURIER_DISPATCH
from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
from shopman.shop.models import Shop
from shopman.shop.services import courier

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]

MOCK_ADAPTER = "shopman.shop.adapters.courier_mock"


@pytest.fixture(autouse=True)
def _clean_state():
    courier_mock.reset()
    cache.clear()
    yield
    courier_mock.reset()


@pytest.fixture
def shop():
    return Shop.objects.create(
        name="Nelson Boulangerie",
        route="Av. Madre Leônia Milito",
        street_number="446",
        neighborhood="Bela Suíça",
        city="Londrina",
        state_code="PR",
        formatted_address="Av. Madre Leônia Milito, 446 - Bela Suíça, Londrina - PR",
        latitude=-23.3405,
        longitude=-51.1580,
    )


def _delivery_order(ref: str) -> Order:
    return Order.objects.create(
        ref=ref,
        channel_ref="web",
        session_key=f"S-{ref}",
        status=Order.Status.READY,
        snapshot={"items": []},
        total_q=5000,
        data={
            "fulfillment_type": "delivery",
            "customer": {"name": "Ana Lima", "phone": "5543999990000"},
            "delivery_address_structured": {
                "route": "Rua das Flores",
                "street_number": "123",
                "neighborhood": "Centro",
                "city": "Londrina",
                "state_code": "PR",
                "formatted_address": "Rua das Flores 123 - Centro - Londrina",
                "latitude": -23.31,
                "longitude": -51.16,
            },
            "delivery_fee_q": 800,
        },
    )


def _call_group(orders) -> None:
    courier.request_group_dispatch(orders, actor="test")
    directive = Directive.objects.get(topic=COURIER_DISPATCH, status=Directive.Status.QUEUED)
    CourierDispatchHandler().handle(message=directive, ctx={})
    # O worker marca a tarefa como feita; aqui a chamada é síncrona.
    Directive.objects.filter(pk=directive.pk).update(status=Directive.Status.DONE)
    for order in orders:
        order.refresh_from_db()


def _failed_group(letter: str = "N"):
    """Uma corrida em grupo cotada e encerrada sem coleta, com o A na frente."""
    first = _delivery_order("NB-4582-A")
    second = _delivery_order("NB-4582-B")
    _call_group([first, second])
    old = dict(courier.get_block(first)["estimate"])
    assert old["stops"] == [first.ref, second.ref]
    for order in (first, second):
        courier.apply_status(order, letter, source="webhook")
    return first, second, old


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
@pytest.mark.parametrize("letter", ["N", "C"])
def test_a_cotacao_da_corrida_encerrada_sai_do_bloco_vivo(shop, letter):
    first, second, old = _failed_group(letter)
    for order in (first, second):
        assert "estimate" not in courier.get_block(order)
    # Fica no histórico da corrida que não andou: nada se perde.
    assert courier.get_block(first)["attempts"][-1].get("estimate") == old


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_a_corrida_em_grupo_seguinte_nao_herda_a_cotacao_da_anterior(shop):
    first, second, _old = _failed_group()
    # A corrida nova junta os mesmos pedidos, com outro principal.
    courier.request_group_dispatch([second, first], actor="test")
    for order in (second, first):
        assert "estimate" not in courier.get_block(order)


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER)
def test_a_corrida_retomada_leva_a_cotacao_de_volta(shop):
    first, _second, old = _failed_group()
    ride = courier.get_block(first)["attempts"][-1]["ride_ref"]
    assert courier.restore_archived_ride(first, ride, source="webhook") == "restored"
    assert courier.get_block(first)["estimate"] == old
