"""Venda por peso devolvida inteira devolve o que o cliente pagou, até o último centavo.

A venda arredonda (0,345 kg a R$ 89,90 = R$ 31,02) e a devolução cortava os centavos
(R$ 31,01). No Pix pelo QR sobrava 1 centavo capturado num pedido devolvido, e a
conciliação do dia abria um aviso crítico.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.projections.order_return import build_order_return
from shopman.shop.handlers.returns import ReturnService

pytestmark = pytest.mark.django_db

UNIT_Q = 8990
LINE_Q = 3102  # 0,345 kg x R$ 89,90 = R$ 31,0155


@pytest.fixture
def order():
    order = Order.objects.create(ref="PESO-1", channel_ref="pdv", status="completed", total_q=LINE_Q, data={})
    OrderItem.objects.create(
        order=order, line_id="L1", sku="QUEIJO", name="Queijo", qty=Decimal("0.345"),
        unit_price_q=UNIT_Q, line_total_q=LINE_Q,
    )
    return order


def _return(order, qty: str) -> int:
    result = ReturnService.initiate_return(order, [{"line_id": "L1", "qty": qty}], reason="defeito", actor="gestor")
    assert result.success, result.error
    return result.refund_total_q


def test_devolucao_inteira_devolve_o_valor_da_venda(order):
    assert _return(order, "0.345") == LINE_Q


def test_a_previa_do_gestor_diz_o_mesmo_valor_que_o_servidor_devolve(order):
    (line,) = build_order_return(order)["lines"]
    assert line.get("returnable_q") == LINE_Q


def test_devolucao_em_pedacos_soma_o_valor_da_venda(order):
    assert sum(_return(order, qty) for qty in ("0.115", "0.115", "0.115")) == LINE_Q
