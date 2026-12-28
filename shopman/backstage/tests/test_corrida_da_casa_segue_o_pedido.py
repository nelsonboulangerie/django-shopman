"""A corrida do entregador da casa acompanha o pedido despachado ou entregue pela Fila (DEV-2026-1777).

A rota só andava pelo link do entregador. Quando o balcão despachava ou entregava pela Fila,
a parada ficava aberta para sempre: ele constava ocupado, o link com os endereços seguia vivo,
a corrida não entrava no acerto do dia, e "Saí da loja" mandava esperar um pedido que já saiu.
"""

from __future__ import annotations

import pytest
from shopman.cashman import services as cash
from shopman.orderman.models import Directive, Order

from shopman.backstage.services import house_couriers
from shopman.backstage.tests.test_house_couriers import _courier, _manager, _order, casa, shop  # noqa: F401
from shopman.shop.directives import ORDER_LIFECYCLE_PHASE
from shopman.shop.handlers.lifecycle_phase import LifecyclePhaseHandler
from shopman.shop.services import courier, operator_orders, own_fleet

pytestmark = [pytest.mark.django_db]


def _run_phases():
    for _ in range(4):
        for task in Directive.objects.filter(topic=ORDER_LIFECYCLE_PHASE, status="queued").order_by("pk"):
            LifecyclePhaseHandler().handle(message=task, ctx={})
            Directive.objects.filter(pk=task.pk).update(status="done")


def _advance(order, **inputs):
    order.refresh_from_db()
    operator_orders.advance_order(order, actor="marina", **inputs)
    _run_phases()


def _letter(order):
    return courier.get_block(Order.objects.get(pk=order.pk)).get("status")


@pytest.fixture
def diego(casa, shop):  # noqa: F811
    return _courier(casa, "diego", "Diego")


def test_entrega_feita_pela_fila_fecha_a_rota_e_entra_no_acerto(diego):
    order = _order("WEB-A47")
    ride = own_fleet.assign([order], diego, actor="operator:marina")

    _advance(order)
    assert _letter(order) == "E"
    _advance(order)

    assert _letter(order) == "F"
    assert own_fleet.close_if_settled(ride.link) is True
    assert house_couriers._live_ride(diego) is None
    total_q, rides = own_fleet.today_settlement(diego)
    assert rides == 1 and total_q > 0


def test_parada_que_ja_saiu_pela_fila_nao_prende_o_resto_da_rota(diego):
    first, second = _order("WEB-A47"), _order("WEB-C03", lat=-23.305, lng=-51.165)
    ride = own_fleet.assign([first, second], diego, actor="operator:marina")
    _advance(first)
    _advance(first)

    try:
        left = own_fleet.depart(ride.link)
    except own_fleet.OwnFleetRefused as refusal:
        left = str(refusal)
    assert left == ["WEB-C03"]
    assert own_fleet.deliver(ride.link, "WEB-C03") is True
    assert own_fleet.close_if_settled(ride.link) is True


def test_dinheiro_acertado_no_pedido_tambem_fecha_a_rota(diego):
    """Troco e dinheiro voltaram pelo acerto do pedido, e não por "Entregador voltou"."""
    user = _manager("caixa")
    shift = cash.open_shift(operator=user, float_q=10000)
    order = _order("WEB-D10", method="cash", status="pending", collection="on_delivery", change_for_q=10000)
    ride = own_fleet.assign([order], diego, actor="operator:marina", change_out={order.ref: 4200}, cash_shift=shift)
    own_fleet.depart(ride.link)
    own_fleet.deliver(ride.link, order.ref)
    assert own_fleet.close_if_settled(ride.link) is False
    assert house_couriers._live_ride(diego) is not None

    order.refresh_from_db()
    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="caixa", change_back_q=4200)

    assert own_fleet.close_if_settled(ride.link) is True
    assert house_couriers._live_ride(diego) is None
