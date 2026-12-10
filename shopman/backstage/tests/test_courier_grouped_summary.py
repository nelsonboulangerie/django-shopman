"""Backstage: o resumo da corrida que a TaOn juntou (#4580) e as travas da #4584.

O painel do pedido lê ``estimate_display`` e ``final_value_display`` do bloco
``courier``. Na corrida que a casa chamou com várias paradas, o resumo é o da
corrida inteira desde a DEV-2026-275. Na corrida que a PRÓPRIA TaOn juntou
(``grouped_into``/``grouped_orders``) não existe cotação da rota: a cotação
sozinha de cada pedido não pode ser mostrada como custo, e o valor final da
agrupadora vale para as duas paradas com o sufixo da corrida inteira.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from shopman.orderman.models import Order

from shopman.shop.adapters import courier_mock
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
def shop(db):
    return Shop.objects.create(
        name="Loja",
        route="Rua da Loja",
        street_number="10",
        city="Londrina",
        state_code="PR",
        latitude=-23.34,
        longitude=-51.15,
    )


@pytest.fixture
def operator(db, shop):
    perm = Permission.objects.get(
        content_type=ContentType.objects.get(app_label="shop", model="shop"),
        codename="manage_orders",
    )
    user = User.objects.create_user("courier-grouped", password="pw", is_staff=True)
    user.user_permissions.add(perm)
    return user


def _delivery_order(ref: str, status: str = Order.Status.READY) -> Order:
    return Order.objects.create(
        ref=ref,
        channel_ref="web",
        session_key=f"S-{ref}",
        status=status,
        snapshot={"items": []},
        total_q=1500,
        data={
            "fulfillment_type": "delivery",
            "customer": {"name": "Ana", "phone": "5543999990000"},
            "payment": {"method": "cash"},
            "delivery_address_structured": {
                "route": "Rua das Flores",
                "street_number": "123",
                "city": "Londrina",
                "state_code": "PR",
                "formatted_address": "Rua das Flores 123",
                "latitude": -23.31,
                "longitude": -51.16,
            },
        },
    )


def _set_block(order: Order, **changes) -> None:
    order.refresh_from_db()
    order.data = {**order.data, "courier": {**courier.get_block(order), **changes}}
    order.save(update_fields=["data"])


def _detail(client, ref: str):
    return client.get(reverse("api-backstage-order-detail", args=[ref])).json()["order"]


def _lines(client, ref: str):
    return [(event["event_type"], event["label"], event["actor"], event["detail"])
            for event in _detail(client, ref)["timeline"]]


def _emit(order: Order, *events) -> None:
    for event_type, actor, payload in events:
        order.emit_event(event_type=event_type, actor=actor, payload=payload)


def _taon_group() -> tuple[Order, Order]:
    """O Z83 e o N02 de 08/12: cada um cotado sozinho, e a TaOn juntou o N02 na corrida do Z83."""
    grouper = _delivery_order("NB-261208-Z83")
    joined = _delivery_order("NB-261208-N02")
    for order in (grouper, joined):
        _set_block(order, status="F", estimate={"value_q": 700, "minutes": 9, "km": 2.6},
                   final_value_q=970)
    _set_block(grouper, ride_ref="R-Z83", grouped_orders=[joined.ref])
    _set_block(joined, ride_ref="R-N02", grouped_into="R-Z83")
    return grouper, joined


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_resumo_da_corrida_que_a_taon_juntou_e_o_da_corrida_inteira(client, operator, shop):
    grouper, joined = _taon_group()
    client.force_login(operator)
    for order in (grouper, joined):
        block = _detail(client, order.ref)["courier"]
        assert block["estimate_display"] == ""
        assert block["final_value_display"] == "R$ 9,70 · corrida inteira"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_parada_juntada_ve_o_valor_final_da_agrupadora(client, operator, shop):
    grouper, joined = _taon_group()
    _set_block(joined, final_value_q=None)
    client.force_login(operator)
    assert _detail(client, joined.ref)["courier"]["final_value_display"] == "R$ 9,70 · corrida inteira"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_o_valor_final_pode_estar_em_qualquer_parada_da_agrupadora(client, operator, shop):
    """A agrupadora com várias paradas: o final pode estar na segunda, não na primeira."""
    host_first = _delivery_order("NB-261208-H01")
    host_with_final = _delivery_order("NB-261208-H02")
    joined = _delivery_order("NB-261208-J01")
    for host in (host_first, host_with_final):
        _set_block(host, ride_ref="R-HOST", status="F", final_value_q=None,
                   ride_orders=[host_first.ref, host_with_final.ref],
                   grouped_orders=[joined.ref])
    _set_block(host_with_final, final_value_q=1234)
    _set_block(joined, ride_ref="R-JOINED", grouped_into="R-HOST", status="F",
               final_value_q=970)
    client.force_login(operator)
    assert _detail(client, joined.ref)["courier"]["final_value_display"] == "R$ 12,34 · corrida inteira"


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_antes_do_fim_a_corrida_juntada_nao_mostra_a_cotacao_sozinha(client, operator, shop):
    grouper, joined = _taon_group()
    for order in (grouper, joined):
        _set_block(order, status="E", final_value_q=None)
    client.force_login(operator)
    for order in (grouper, joined):
        block = _detail(client, order.ref)["courier"]
        assert (block["estimate_display"], block["final_value_display"]) == ("", "")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_letra_da_corrida_antiga_fica_quando_outra_corrida_manda_a_letra(client, operator, shop):
    """#4584, lacuna 1: a letra E de uma corrida não some na letra de outra."""
    order = _delivery_order("NB-261208-C01")
    _emit(order, ("courier_status", "webhook", {"status": "E", "ride_ref": "R-ANTIGA"}),
          ("courier_status", "webhook", {"status": "G", "ride_ref": "R-NOVA"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    assert [label for _, label, *_ in _lines(client, order.ref)] == [
        "TaOn: Saiu para entrega", "TaOn: Procurando entregador", "Saiu para entrega",
    ]


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_cotacao_de_outra_rota_nao_vira_o_resumo_da_corrida(client, operator, shop):
    """#4584, lacuna 2: cotação com stops que não são os da corrida não vale."""
    first, second = _delivery_order("NB-261208-R01"), _delivery_order("NB-261208-R02")
    for order in (first, second):
        _set_block(order, ride_ref="R-9", status="D", ride_orders=[first.ref, second.ref])
    _set_block(first, estimate={"value_q": 1250, "minutes": 18, "km": 4.2,
                                "stops": [first.ref, "NB-OUTRO"]})
    _set_block(second, estimate=None)
    client.force_login(operator)
    for order in (first, second):
        assert _detail(client, order.ref)["courier"]["estimate_display"] == ""


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_parada_de_outra_corrida_nao_empresta_o_valor_final(client, operator, shop):
    """#4584, lacuna 3: a parada que já está noutra corrida não é desta."""
    first, second = _delivery_order("NB-261208-R03"), _delivery_order("NB-261208-R04")
    for order in (first, second):
        _set_block(order, ride_ref="R-X", status="D", ride_orders=[first.ref, second.ref])
    _set_block(first, estimate={"value_q": 900, "minutes": 9, "km": 2.6,
                                "stops": [first.ref, second.ref]}, final_value_q=None)
    _set_block(second, ride_ref="R-Y", final_value_q=1234)
    client.force_login(operator)
    block = _detail(client, first.ref)["courier"]
    assert block["final_value_display"] == ""
    assert block["estimate_display"].endswith(" · corrida inteira")


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_a_fonte_tecnica_nao_vira_autor_de_outro_evento(client, operator, shop):
    """#4584, lacuna 4: decisão da frente: webhook e poll são fonte, nunca autor, em evento nenhum."""
    order = _delivery_order("NB-261208-C02")
    order.emit_event(event_type="status_changed", actor="webhook",
                     payload={"old_status": "accepted", "new_status": "preparing"})
    client.force_login(operator)
    line = next(line for line in _lines(client, order.ref) if line[0] == "status_changed")
    assert line[2] == ""


@override_settings(SHOPMAN_COURIER_ADAPTER=MOCK_ADAPTER, SHOPMAN_MACHINE={"company_name": "TaOn"})
def test_duas_letras_iguais_e_um_status_escondem_so_a_ultima(client, operator, shop):
    """#4584, lacuna 5: cada status esconde uma letra, não todas as pendentes."""
    order = _delivery_order("NB-261208-C03")
    _emit(order, ("courier_status", "webhook", {"status": "E", "ride_ref": "R-1"}),
          ("courier_status", "poll", {"status": "E", "ride_ref": "R-1"}),
          ("status_changed", "courier:machine", {"old_status": "ready", "new_status": "dispatched"}))
    client.force_login(operator)
    assert [label for _, label, *_ in _lines(client, order.ref)] == [
        "TaOn: Saiu para entrega", "Saiu para entrega",
    ]
