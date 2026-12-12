"""O pedido em risco do alerta de falta da venda sem conexão.

Regressões da revisão do PR do trilho rápido: o mesmo pedido com duas reservas
do SKU precisa somar num aviso só, e reserva de demanda (sem quant) nunca teve
lastro, então não é ela que a venda guardada prejudicou.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from shopman.offerman.models import Product
from shopman.stockman import PositionKind
from shopman.stockman.models import Position, Quant

from shopman.shop.adapters import get_adapter
from shopman.shop.services.stock import _order_holds_at_risk

pytestmark = pytest.mark.django_db


def _product(sku: str) -> None:
    Product.objects.create(sku=sku, name="Item", base_price_q=100, is_sellable=True)


def _saved_sale() -> SimpleNamespace:
    return SimpleNamespace(ref="PDV-OFF-1", data={})


def test_pedido_com_duas_reservas_recebe_quantidade_agregada():
    sku = "RISCO-DUP"
    _product(sku)
    position = Position.objects.create(ref="risco-dup", name="Risco", kind=PositionKind.PHYSICAL, is_saleable=True)
    Quant.objects.create(sku=sku, position=position, _quantity=Decimal("4"))
    adapter = get_adapter("stock")
    assert adapter.create_hold(sku=sku, qty=Decimal("1"), reference="order:WEB-9")["success"]
    assert adapter.create_hold(sku=sku, qty=Decimal("1"), reference="order:WEB-9")["success"]

    assert _order_holds_at_risk(_saved_sale(), sku, Decimal("2")) == [("WEB-9", Decimal("2"))]


def test_demanda_sem_lastro_nao_e_nomeada_como_reserva_prejudicada():
    sku = "RISCO-DEMANDA"
    _product(sku)
    result = get_adapter("stock").create_hold(
        sku=sku,
        qty=Decimal("2"),
        reference="order:WEB-DEMANDA",
        allow_demand=True,
    )
    assert result["success"]

    assert _order_holds_at_risk(_saved_sale(), sku, Decimal("2")) == []
