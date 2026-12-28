"""A corrida do entregador não se cancela depois da coleta, e o "Dispensar" sempre dispensa.

N1, N6 e P2-14 da verificação das Entregas de 01/12/2026, com os dublês da central.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.backstage.services import courier_reminder
from shopman.shop.adapters import courier_mock
from shopman.shop.directives import COURIER_CANCEL, COURIER_SYNC
from shopman.shop.handlers.courier_cancel import CourierCancelHandler
from shopman.shop.models import Courier, DeliveryService, Shop
from shopman.shop.services import courier, own_fleet
from shopman.shop.tests.test_courier_service import _delivery_order, _dispatched_order

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]

com_central = override_settings(SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_mock")


@pytest.fixture(autouse=True)
def _limpo():
    courier_mock.reset()
    cache.clear()
    yield
    courier_mock.reset()


@pytest.fixture
def shop():
    return Shop.objects.create(name="Loja", route="Rua da Loja", street_number="10", city="Londrina",
                               state_code="PR", latitude=-23.3405, longitude=-51.1580)


@com_central
@pytest.mark.parametrize("letter", ["E", "F", "N"])
def test_corrida_que_andou_entre_as_duas_perguntas_nao_recebe_outro_cancelamento(shop, monkeypatch, letter):
    """A central recusa o motivo porque a corrida mudou de fase; coletada, nada mais é enviado."""
    order = _dispatched_order(shop)
    ride = courier.get_block(order)["ride_ref"]
    task = courier.cancel_ride(order, actor="operator:maria")
    asked = []

    def refuses_and_moves_on(ride_ref, *, reason_id):
        asked.append(reason_id)
        courier_mock.set_status(ride_ref, letter)
        if len(asked) == 1:
            raise courier_mock.CourierError("motivo inválido para a fase", transient=False, codes=(102,))
        return True

    monkeypatch.setattr(courier_mock, "cancel", refuses_and_moves_on)
    Directive.objects.filter(topic=COURIER_SYNC).delete()
    CourierCancelHandler().handle(message=task, ctx={})

    assert asked == [10]
    assert Directive.objects.get(topic=COURIER_CANCEL).payload["cancel_attempt"]["state"] == "not_applied"
    assert Directive.objects.filter(topic=COURIER_SYNC).exists()
    order.refresh_from_db()
    assert courier.get_block(order)["ride_ref"] == ride


@com_central
def test_dispensar_o_lembrete_que_voltou_depois_da_corrida_que_falhou(shop):
    now = timezone.now()
    order = _delivery_order(
        ref="LEMBRETE-2", status=Order.Status.PREPARING,
        courier_reminder={"dismissed_at": (now - timedelta(minutes=9)).isoformat(), "dismissed_by": "operator:ana"},
        courier={"attempts": [{"ride_ref": "M1", "status": "N", "ended_at": (now - timedelta(minutes=3)).isoformat()}]},
    )
    assert courier_reminder.courier_reminder(order) is not None

    courier_reminder.dismiss(order, actor="operator:maria")

    order.refresh_from_db()
    assert courier_reminder.courier_reminder(order) is None
    assert order.data["courier_reminder"]["dismissed_by"] == "operator:maria"


def test_o_entregador_da_casa_nao_leva_hoje_a_encomenda_de_amanha(shop):
    diego = Courier.objects.create(service=DeliveryService.objects.get_or_create(
        ref="casa", defaults={"name": "Entregadores da casa", "kind": DeliveryService.KIND_OWN_FLEET})[0],
        ref="diego", name="Diego", phone="+5543999990000")
    tomorrow = timezone.localdate() + timedelta(days=1)
    order = _delivery_order(ref="AMANHA-1", status=Order.Status.READY, delivery_date=tomorrow.isoformat())

    refusal = ""
    try:
        own_fleet.assign([order], diego, actor="operator:maria")
    except own_fleet.OwnFleetRefused as exc:
        refusal = str(exc)

    assert "O entregador se chama no dia." in refusal
