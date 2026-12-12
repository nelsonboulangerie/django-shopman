"""Venda guardada sem conexão: a Cozinha e o alerta de falta com o pedido certo.

Fronteira F7 do plano de excelência do PDV (#2564). A venda que o balcão fez sem
conexão já entregou a mercadoria e o café saiu na hora da cobrança: ao subir
depois, ela não pode abrir ticket novo na Cozinha nem dizer que ela mesma vai
faltar na separação. O alerta de falta nomeia o pedido remoto cuja reserva o
estoque físico consumido deixou sem lastro.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from shopman.offerman.models import Product
from shopman.stockman import PositionKind
from shopman.stockman.models import Position, Quant

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import get_adapter
from shopman.shop.models import Channel
from shopman.shop.services import stock as stock_service

pytestmark = pytest.mark.django_db

SKU = "BAGUETE-OFFLINE"
OFFLINE = {
    "origin_channel": "pos",
    "payment": {"method": "cash", "timing": "external"},
    "stock": {"check_on_commit": False},
    "pos": {"offline": {"captured_at": "2026-12-12T14:30:00-03:00"}},
}


def _world(stock_qty: int) -> None:
    Channel.objects.create(
        ref="pdv",
        name="PDV",
        is_active=True,
        config={"payment": {"method": "cash", "timing": "external"}, "stock": {"check_on_commit": False}},
    )
    Channel.objects.create(ref="web", name="Loja online", is_active=True)
    Product.objects.create(sku=SKU, name="Baguete", base_price_q=1000, is_published=True, is_sellable=True)
    vitrine, _ = Position.objects.get_or_create(
        ref="vitrine", defaults={"name": "Vitrine", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    Quant.objects.create(sku=SKU, position=vitrine, _quantity=Decimal(str(stock_qty)))


def _remote_order_hold(qty: int, ref: str = "WEB-9") -> str:
    result = get_adapter("stock").create_hold(sku=SKU, qty=Decimal(str(qty)), reference=f"order:{ref}")
    assert result["success"], result
    return result["hold_id"]


def _saved_sale(qty: int, *, ref: str = "PDV-OFF-1") -> SimpleNamespace:
    return SimpleNamespace(
        ref=ref,
        channel_ref="pdv",
        session_key=None,
        snapshot={"items": [{"sku": SKU, "qty": qty, "name": "Baguete"}]},
        data={"pos": {"offline": {"captured_at": "2026-12-12T14:30:00-03:00"}}, **OFFLINE},
        save=lambda update_fields=None: None,
    )


def test_venda_guardada_nao_abre_ticket_novo_na_cozinha():
    """A mercadoria saiu na hora da cobrança; subir depois não é trabalho novo."""
    from shopman.craftsman.models import ProductionMode, Recipe
    from shopman.offerman.models import Collection, CollectionItem
    from shopman.orderman.models import Order, OrderItem

    from shopman.backstage.models import KDSInstance, KDSTicket
    from shopman.shop.services.kds import dispatch

    Channel.objects.create(ref="pdv", name="PDV", is_active=True)
    cafes = Collection.objects.create(ref="offline-cafes", name="Cafés")
    product = Product.objects.create(sku="CAPPUCCINO-OFF", name="Cappuccino", base_price_q=1200)
    CollectionItem.objects.create(collection=cafes, product=product, is_primary=True)
    Recipe.objects.create(
        ref="cappuccino-off", name="Cappuccino", output_sku="CAPPUCCINO-OFF", batch_size=Decimal("1"),
        production_mode=ProductionMode.MADE_TO_ORDER,
    )
    station = KDSInstance.objects.create(ref="offline-cozinha", name="Cozinha", type="prep", target_time_minutes=3)
    station.collections.add(cafes)

    order = Order.objects.create(
        ref="PDV-OFF-KDS-1",
        channel_ref="pdv",
        session_key="sess-offline-kds",
        status=Order.Status.PREPARING,
        total_q=1200,
        data={"pos": {"offline": {"captured_at": "2026-12-12T14:30:00-03:00"}}},
    )
    OrderItem.objects.create(
        order=order, line_id="1", sku="CAPPUCCINO-OFF", name="Cappuccino",
        qty="1", unit_price_q=1200, line_total_q=1200,
    )

    assert dispatch(order) == []
    assert not KDSTicket.objects.filter(session_key="sess-offline-kds").exists()


def test_alerta_de_falta_da_venda_guardada_nomeia_o_pedido_remoto_em_risco():
    """O estoque físico consumido deixa a reserva do pedido remoto sem lastro."""
    _world(stock_qty=3)
    _remote_order_hold(2)

    stock_service.hold(_saved_sale(3))

    alert = OperatorAlert.objects.filter(type="stock_hold_gap").first()
    assert alert is not None
    assert alert.order_ref == "WEB-9"
    assert "WEB-9" in alert.message
    assert "2×" in alert.message
    assert "PDV-OFF-1" in alert.message
    assert not OperatorAlert.objects.filter(type="stock_hold_gap", order_ref="PDV-OFF-1").exists()
