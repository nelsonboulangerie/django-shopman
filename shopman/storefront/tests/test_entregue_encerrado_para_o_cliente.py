"""A página do pedido entregue o trata como encerrado, mesmo à espera do entregador (DEV-2026-1724, #6028).

Desde o DEV-2026-1720 a entrega com cobrança na porta fica em "Entregue" até o entregador
voltar. Essa espera é da loja: o cliente já recebeu e pode pedir de novo.
"""

from __future__ import annotations

import pytest
from shopman.guestman.models import Customer
from shopman.orderman.models import Order, OrderItem

from shopman.shop.models import Channel
from shopman.shop.projections import order_tracking
from shopman.shop.projections.customer import history_summaries_for_customer
from shopman.shop.services import customer_orders, operator_orders
from shopman.storefront.presentation.account import order_history_for_customer

pytestmark = pytest.mark.django_db


@pytest.fixture
def customer():
    Channel.objects.create(ref="web", name="Loja online")
    return Customer.objects.create(ref="CLI-1724", first_name="Ana", phone="+5543999990001")


def _order(customer, ref, status):
    order = Order.objects.create(ref=ref, channel_ref="web", status=status, total_q=2900, data={
        "customer_ref": customer.ref, "customer": {"name": "Ana", "ref": customer.ref},
        "fulfillment_type": "delivery", "payment": {"method": "cash", "collection": "on_delivery"},
    })
    OrderItem.objects.create(
        order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=2900, line_total_q=2900)
    return order


def _page(order):
    """O que a página diz do pedido: oferece pedir de novo, segue ativo, a consulta curta o dá por encerrado."""
    data = order_tracking.build_tracking(order)
    return (
        "reorder" in {action.ref for action in data.actions},
        data.is_active,
        order_tracking.build_tracking_status(order).is_terminal,
    )


def test_the_delivered_order_offers_to_order_again(customer):
    delivered = _order(customer, "WEB-261226-A11", "delivered")
    assert operator_orders.waits_for_courier(delivered), "o entregador ainda deve o dinheiro da porta"
    assert _page(delivered) == (True, False, True)


def test_the_order_on_its_way_does_not(customer):
    assert _page(_order(customer, "WEB-261226-A12", "dispatched")) == (False, True, False)


def test_the_store_still_waits_for_the_courier(customer):
    from shopman.backstage.projections.order_queue import ACTIVE_STATUSES as BOARD_STATUSES

    delivered = _order(customer, "WEB-261226-A11", "delivered")
    assert delivered.status in BOARD_STATUSES
    assert operator_orders.advance_block(delivered) != operator_orders.AdvanceBlock.NONE


@pytest.mark.parametrize("status", Order.Status.values)
def test_every_customer_reading_outside_the_concierge_agrees(customer, status):
    again, active, over = _page(_order(customer, "WEB-261227-D44", status))
    readings = {
        "página do pedido": active,
        "consulta curta da página": not over,
        "pedir de novo na página": not again,
        "Conta": order_history_for_customer(customer_ref=customer.ref)[0]["is_active"],
        "filtro de pedidos ativos": bool(
            history_summaries_for_customer(customer_ref=customer.ref, filter_param="ativos")),
        "home": customer_orders.active_order_count_for_customer(customer_ref=customer.ref) == 1,
    }
    assert readings == dict.fromkeys(readings, status in customer_orders.ACTIVE_STATUSES)
