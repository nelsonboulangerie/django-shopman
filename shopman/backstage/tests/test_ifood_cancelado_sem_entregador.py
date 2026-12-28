"""O iFood cancelou o pedido pronto da entrega da loja: ninguém mais é chamado, e a corrida já chamada acaba (#6132)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections import deliveries
from shopman.backstage.projections.order_queue import _courier_actions, _courier_block
from shopman.shop.adapters import courier_mock
from shopman.shop.adapters.courier_machine import CourierError
from shopman.shop.directives import COURIER_CANCEL, COURIER_DISPATCH
from shopman.shop.handlers.courier_cancel import CourierCancelHandler
from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
from shopman.shop.models import Channel, DeliveryService, Shop
from shopman.shop.policies.ifood_concluded import CANCELLED_THERE
from shopman.shop.services import courier, ifood_events, own_fleet, ride_plan
from shopman.shop.tests.test_courier_service import _delivery_order

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def loja(db):
    courier_mock.reset()
    cache.clear()
    Shop.objects.create(name="Loja", latitude=-23.3405, longitude=-51.1580, city="Londrina", state_code="PR",
                        route="Rua A", street_number="1", formatted_address="Rua A, 1 - Londrina - PR")
    Channel.objects.create(ref="ifood", name="iFood", is_active=True, config={"payment": {"method": "external", "timing": "external"}})
    with (
        override_settings(SHOPMAN_IFOOD={"merchant_id": "loja"}, SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_mock"),
        patch.object(ifood_events, "acknowledge", return_value=True),
        patch("shopman.backstage.services.courier_reminder.prep_started_at",
              return_value=(timezone.now() - timedelta(hours=1), "accepted")),
    ):
        yield
    courier_mock.reset()


def _order(ref: str = "IFOOD-A") -> Order:
    order = _delivery_order(ref=ref, status="ready", channel_ref="ifood", ifood={"delivered_by": "MERCHANT"},
                            payment={"method": "external", "gateway": "ifood", "status": "paid"})
    Order.objects.filter(pk=order.pk).update(external_ref=ref)
    return _fresh(order)


def _fresh(order) -> Order:
    return Order.objects.get(pk=order.pk)


def _ifood_cancels(order, times: int = 1) -> Order:
    for _ in range(times):  # sem ACK, o iFood reenvia o mesmo evento
        ifood_events.process_events([{"id": f"can-{order.ref}", "code": "CAN", "orderId": order.ref, "merchantId": "loja"}])
    order = _fresh(order)
    assert order.status == "ready", "travado aqui até a decisão da #6070"
    return order


def _ask(*orders) -> Directive:
    if len(orders) > 1:
        return courier.request_group_dispatch(list(orders), actor="operator:ana")
    return courier.request_dispatch(orders[0], actor="operator:ana")


def _run(handler, task) -> str:
    """Uma volta do worker; devolve o erro terminal, se houve."""
    try:
        handler.handle(message=task, ctx={})
    except DirectiveTerminalError as exc:
        return str(exc)
    finally:
        Directive.objects.filter(pk=task.pk).update(status="done")
    return ""


def _open_ride(*orders) -> str:
    _run(CourierDispatchHandler(), _ask(*orders))
    return courier.get_block(_fresh(orders[0]))["ride_ref"]


def _cancel_tasks():
    return Directive.objects.filter(topic=COURIER_CANCEL)


def _alerts(text: str = "") -> list[str]:
    return [message for message in OperatorAlert.objects.filter(resolved_at=None)
            .exclude(type="ifood_cancelled_not_applied").values_list("message", flat=True) if text in message]


def _refusal(gesture) -> str:
    try:
        gesture()
    except Exception as exc:
        return str(exc)
    return ""


@pytest.mark.parametrize("cancelled", [False, True])
def test_so_o_pedido_de_pe_oferece_e_lembra_a_chamada(cancelled):
    order = _ifood_cancels(_order()) if cancelled else _order()
    block, summary = _courier_block(order), deliveries.deliveries_waiting_summary()
    offers = {
        "chamar": block["can_dispatch"],
        "cotar": block["can_quote"],
        "lembrete": block["reminder"] is not None,
        "selo de Entregas": summary["waiting"] == 1,
        "chamar no cartão": summary["call_refs"] == [order.ref],
        "sugestão de corrida": [found.ref for found in ride_plan.waiting_pool()] == [order.ref],
    }
    assert offers == dict.fromkeys(offers, not cancelled)
    call = next(a for a in _courier_actions(order, None, block, authorized=True) if a.ref == "courier-dispatch")
    assert call.reason == (CANCELLED_THERE if cancelled else "")


def test_toda_porta_recusa_com_a_frase():
    order, other = _order(), _order("IFOOD-B")
    order = _ifood_cancels(order)
    house = SimpleNamespace(name="João", is_active=True, service=SimpleNamespace(is_active=True, kind=DeliveryService.KIND_OWN_FLEET))
    refusals = {
        "chamar": _refusal(lambda: courier.redispatch(order, actor="operator:ana")),
        "em grupo": _refusal(lambda: courier.request_group_dispatch([other, order], actor="operator:ana")),
        "entregador da casa": _refusal(lambda: own_fleet.assign([order], house, actor="operator:ana")),
    }
    assert {gate: CANCELLED_THERE in said for gate, said in refusals.items()} == dict.fromkeys(refusals, True)
    assert courier.request_auto_dispatch(order) is None
    assert not Directive.objects.filter(topic=COURIER_DISPATCH).exists()


@pytest.mark.parametrize("letter", ["D", "A"])
def test_a_corrida_chamada_e_cancelada_uma_vez_e_ninguem_manda_chamar_de_novo(letter):
    order = _order()
    ride = _open_ride(order)
    courier_mock.rides()[ride]["status"] = letter
    courier.apply_status(_fresh(order), letter, source="poll")
    _ifood_cancels(order, times=3)
    assert _cancel_tasks().count() == 1
    assert _run(CourierCancelHandler(), _cancel_tasks().get()) == ""
    order = _ifood_cancels(order)
    assert (courier_mock.rides()[ride]["status"], _cancel_tasks().count()) == ("C", 1)
    assert not courier.has_active_ride(order)
    assert _alerts() == []


def test_a_central_que_recusa_o_cancelamento_vira_um_aviso_e_nao_e_chamada_a_cada_reenvio():
    order = _order()
    _open_ride(order)
    _ifood_cancels(order)
    assert _cancel_tasks().count() == 1
    with patch.object(courier_mock, "cancel", side_effect=CourierError("não pode", transient=False)):
        _run(CourierCancelHandler(), _cancel_tasks().get())
    _ifood_cancels(order, times=3)
    assert _cancel_tasks().count() == 1
    assert len(_alerts("não cancelou")) == 1


def test_a_sacola_que_ja_foi_vira_aviso_para_falar_com_a_central():
    order = _order()
    ride = _open_ride(order)
    data = _fresh(order).data
    data["courier"].update(status="E", dispatched_at=timezone.now().isoformat())
    Order.objects.filter(pk=order.pk).update(data=data)
    _ifood_cancels(order, times=2)
    assert len(_alerts("fale com a central")) == 1
    assert (courier_mock.rides()[ride]["status"], _cancel_tasks().exists()) == ("D", False)


def test_a_corrida_dos_outros_segue_e_a_ultima_parada_viva_a_leva_junto():
    first, second = _order(), _order("IFOOD-B")
    _open_ride(first, second)
    _ifood_cancels(first)
    assert not _cancel_tasks().exists()
    assert len(_alerts("tirar a parada dele")) == 1
    _ifood_cancels(second)
    assert _cancel_tasks().count() == 1


def test_a_chamada_na_fila_nao_abre_corrida_paga():
    order = _order()
    task = _ask(order)
    _ifood_cancels(order)
    _run(CourierDispatchHandler(), task)
    assert courier_mock.rides() == {}
    assert _alerts() == []


def test_a_corrida_que_abriu_durante_o_cancelamento_e_cancelada():
    order = _order()
    task = _ask(order)
    opened = courier_mock.dispatch

    def cancelled_meanwhile(body):
        _ifood_cancels(order)
        return opened(body)

    with patch.object(courier_mock, "dispatch", side_effect=cancelled_meanwhile):
        _run(CourierDispatchHandler(), task)
    assert courier.get_block(_fresh(order)).get("ride_ref")
    assert _cancel_tasks().count() == 1
