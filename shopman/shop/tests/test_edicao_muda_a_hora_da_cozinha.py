"""A encomenda editada chega à Cozinha na hora do que ela leva agora.

A hora é ``combinado − preparo − antecedência``, e o preparo é o do item mais demorado.
Trocar o pão pelo bolo de 90 minutos deixava o despertador na hora do pão: o bolo
chegava à Cozinha com menos tempo do que ele leva para ficar pronto.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Directive, Order, OrderItem
from shopman.stockman.models import Position, PositionKind
from shopman.stockman.services.planning import StockPlanning

from shopman.shop import lifecycle
from shopman.shop.directives import PREORDER_ACTIVATE
from shopman.shop.models import Channel, Shop
from shopman.shop.services import order_edit, stock

pytestmark = pytest.mark.django_db

WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@pytest.fixture(autouse=True)
def casa(settings):
    from shopman.stockman.adapters.sku_validation import reset_sku_validator

    settings.STOCKMAN = {
        **getattr(settings, "STOCKMAN", {}),
        "SKU_VALIDATOR": "shopman.stockman.adapters.noop.NoopSkuValidator",
    }
    reset_sku_validator()
    cache.clear()
    Shop.objects.create(
        name="Loja", brand_name="Loja", opening_hours={day: {"open": "07:00", "close": "19:00"} for day in WEEK},
        defaults={"preorder_kitchen": {
            "lead_minutes": 10, "default_prep_minutes": 20, "prep_minutes_by_sku": {"BOLO": 90, "PAO": 20},
        }},
    )
    Channel.objects.create(ref="web", name="Loja", config={"payment": {"timing": "external", "method": "cash"}})
    shelf = Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    for sku in ("PAO", "BOLO"):
        Product.objects.create(sku=sku, name=sku.title(), base_price_q=1000, is_published=True, is_sellable=True)
        StockPlanning.plan(
            Decimal(10), SimpleNamespace(sku=sku, name=sku, shelf_life_days=None), _day(), position=shelf,
        )
    yield
    cache.clear()
    reset_sku_validator()


def _day():
    return timezone.localdate() + timedelta(days=3)


def _at(hour, minute):
    return timezone.make_aware(datetime.combine(_day(), time(hour, minute)))


def _preorder(sku, *, slot="17:00-17:30"):
    order = Order.objects.create(
        ref="ENC-1", channel_ref="web", session_key="S-1", status=Order.Status.ACCEPTED, total_q=1000,
        data={"customer": {"name": "Ana"}, "fulfillment_type": "pickup", "payment": {"method": "cash"},
              "delivery_date": _day().isoformat(), "delivery_time_slot": slot, "is_preorder": True},
    )
    OrderItem.objects.create(order=order, line_id="L1", sku=sku, name=sku.title(), qty=1, unit_price_q=1000, line_total_q=1000)
    stock.hold(order)
    lifecycle._schedule_preorder_activation(order)
    order.refresh_from_db()
    return order


def _alarms():
    return list(Directive.objects.filter(topic=PREORDER_ACTIVATE, status="queued").values_list("available_at", flat=True))


@pytest.mark.parametrize("before, lines, expected", [
    ("PAO", [{"sku": "BOLO", "qty": 1}], (15, 20)),
    ("PAO", [{"line_id": "L1", "sku": "PAO", "qty": 1}, {"sku": "BOLO", "qty": 1}], (15, 20)),
    ("BOLO", [{"sku": "PAO", "qty": 1}], (16, 30)),
    ("PAO", [{"line_id": "L1", "sku": "PAO", "qty": 2}], (16, 30)),
], ids=["troca pelo demorado", "acrescenta o demorado", "tira o demorado", "só a quantidade"])
def test_a_encomenda_editada_chega_na_hora_do_que_leva_agora(before, lines, expected):
    order = _preorder(before)

    order_edit.edit(order, lines=lines, actor="gestor:marina")

    order.refresh_from_db()
    assert lifecycle.preorder_activation_at(order)[0] == _at(*expected)
    assert _alarms() == [_at(*expected)]


def test_mudar_o_item_e_a_hora_juntos_vale_o_item_novo():
    order = _preorder("PAO")

    order_edit.edit(
        order, lines=[{"sku": "BOLO", "qty": 1}], schedule={"date": _day().isoformat(), "slot": "15:00-15:30"},
        actor="gestor:marina",
    )

    assert _alarms() == [_at(13, 20)]


def test_a_encomenda_que_ainda_nao_foi_aceita_nao_ganha_despertador():
    order = _preorder("PAO")
    Directive.objects.all().delete()
    Order.objects.filter(pk=order.pk).update(status=Order.Status.NEW)
    order.refresh_from_db()

    order_edit.edit(order, lines=[{"sku": "BOLO", "qty": 1}], actor="gestor:marina")

    assert _alarms() == []


def test_o_atalho_da_nota_vale_para_o_item_novo():
    from shopman.offerman.models import Collection, CollectionItem

    from shopman.backstage.projections.order_queue import build_operator_order
    from shopman.shop.models import KitchenNoteTag

    cakes = Collection.objects.create(ref="bolos", name="Bolos")
    CollectionItem.objects.create(collection=cakes, product=Product.objects.get(sku="BOLO"))
    KitchenNoteTag.objects.create(label="Sem cobertura", position=1).collections.add(cakes)
    order = _preorder("PAO")
    assert build_operator_order(order, context="orders").kitchen_note_tags == ()

    order_edit.edit(order, lines=[{"sku": "BOLO", "qty": 1}], actor="gestor:marina")

    order.refresh_from_db()
    assert build_operator_order(order, context="orders").kitchen_note_tags == ("Sem cobertura",)
