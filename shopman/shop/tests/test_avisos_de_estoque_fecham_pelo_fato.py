"""Aviso de item do iFood sem vínculo e de baixa que falhou fecham pelo fato que os resolve (#5407, DEV-2026-1357).

O vínculo fecha o ``stock_unknown_sku``; a contagem de cada item depois do aviso, o ``stock_fulfill_failed``.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.stockman import Move, PositionKind, stock
from shopman.stockman.models import Position, Quant

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.models import CatalogBinding, CatalogSnapshot, Channel
from shopman.shop.services import ifood_ingest
from shopman.shop.services import stock as stock_service

pytestmark = pytest.mark.django_db

MERCHANT = "merchant-nelson"
ITEM_ID = "c570b678-9a2b-4cab-a52d-26ae21d3f8d6"


def _closed_by(alert):
    alert.refresh_from_db()
    return alert.resolved_by if alert.resolved_at else None


def _bind(channel, product, *, account_ref):
    actor, _ = get_user_model().objects.get_or_create(username="revisor")
    snapshot = CatalogSnapshot.objects.create(
        channel=channel, provider="ifood", account_ref=account_ref, catalog_ref="cat", context="DEFAULT",
        captured_at=timezone.now(), imported_by=actor, sha256="0" * 64, raw_json="{}", source="test", item_count=1,
    )
    CatalogBinding.objects.create(
        channel=channel, product=product, provider="ifood", account_ref=account_ref, catalog_ref=f"cat-{account_ref}",
        context="DEFAULT", resource_id=ITEM_ID, external_product_ref="remote-product", category_ref="remote-category",
        snapshot=snapshot, confirmed_by=actor,
    )


def test_ifood_item_alert_closes_when_the_item_is_bound():
    channel = Channel.objects.create(ref="ifood", name="iFood", config={
        "payment": {"method": "external", "timing": "external"},
        "stock": {"check_on_commit": False, "allow_untracked": False},
    })
    order = ifood_ingest.ingest({"order_code": "ord-1", "merchant_id": MERCHANT, "display_id": "3853", "items": [{
        "line_id": "linha-1", "remote_item_id": ITEM_ID, "sku": ITEM_ID, "name": "Geleia de Damasco", "qty": "1",
        "unit_price_q": 4800, "line_total_q": 4800,
    }]})
    stock_service._alert_unknown_sku(order, ITEM_ID, order.snapshot["items"][0])
    alert = OperatorAlert.objects.get(type="stock_unknown_sku", order_ref=order.ref)
    product = Product.objects.create(sku="GELEIA-DAMASCO", name="Geleia", unit="un", base_price_q=4800)

    _bind(channel, product, account_ref="outra-conta")
    assert resolve_alerts_ended_by_fact() == 0, "vínculo de outra conta do iFood não serve a este pedido"

    _bind(channel, product, account_ref=MERCHANT)
    assert resolve_alerts_ended_by_fact() == 1
    assert _closed_by(alert) == "sistema: item do iFood já ligado a um produto da casa"


def test_fulfill_failed_alert_closes_when_the_item_is_counted_not_on_an_entry():
    Product.objects.create(sku="CQMO", name="Croque", unit="un", base_price_q=1800)
    vitrine = Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    quant = Quant.objects.create(sku="CQMO", position=vitrine, _quantity=Decimal("5"))
    queijo = Quant.objects.create(sku="QUEIJO, MEIA-CURA", position=vitrine, _quantity=Decimal("3"))
    order = Order.objects.create(
        ref="PDV-BAIXA-1", channel_ref="pdv", status="completed", total_q=1800,
        data={"hold_ids": [{"hold_id": "stockman.Hold:999998", "sku": "CQMO", "qty": 1},
                           {"hold_id": "stockman.Hold:999999", "sku": "QUEIJO, MEIA-CURA", "qty": 1}]},
    )
    stock_service.fulfill(order)
    alert = OperatorAlert.objects.get(type="stock_fulfill_failed", order_ref=order.ref)
    assert "Conte esses itens" in alert.message
    counter, _ = get_user_model().objects.get_or_create(username="gerente")

    stock.receive(quantity=Decimal("2"), sku="CQMO", position=vitrine, user=counter, reason="Compra", kind=Move.Kind.BUY)
    assert resolve_alerts_ended_by_fact() == 0, "entrada não acerta o saldo que ficou acima da prateleira"

    quant.refresh_from_db()
    stock.adjust(quant, Decimal("4"), "contagem da vitrine", user=counter)
    assert resolve_alerts_ended_by_fact() == 0, "o queijo ainda não foi contado (o SKU tem vírgula)"
    stock.adjust(queijo, Decimal("2"), "contagem da vitrine", user=counter)
    assert resolve_alerts_ended_by_fact() == 1
    assert _closed_by(alert) == "sistema: itens contados depois do aviso"
