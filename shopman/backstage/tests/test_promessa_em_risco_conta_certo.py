"""A promessa em risco conta a falta certa e abre a encomenda mais próxima primeiro.

N2 e N3 da verificação do Gestor de 01/12/2026: com 2 de 5 croissants em falta, o
aviso ao cliente dizia "5 unidades"; e a encomenda das 17h vinha antes da das 10h
quando tinha sido criada primeiro.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.projections import order_promise
from shopman.backstage.projections.order_queue import build_two_zone_queue
from shopman.backstage.services import orders as orders_service
from shopman.shop.models import Channel, Shop
from shopman.shop.services import order_composition

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def casa():
    Shop.objects.create(name="Loja")
    Channel.objects.update_or_create(ref="web", defaults={"name": "Loja online"})
    Product.objects.create(sku="CROIS", name="Croissant", unit="un", base_price_q=600)
    Product.objects.create(sku="QUEIJO", name="Queijo", unit="kg", base_price_q=8990)


def _order(ref="RISCO-1", *, lines=(("CROIS", "5"), ("QUEIJO", "0.5")), **data):
    order = Order.objects.create(
        ref=ref, channel_ref="web", status="accepted", total_q=3000,
        data={"customer": {"name": "Ana", "phone": "+5543999990000"}, "fulfillment_type": "pickup",
              "payment": {"method": "cash"}, "is_preorder": True,
              "delivery_date": (timezone.localdate() + timedelta(days=1)).isoformat(), **data},
    )
    for index, (sku, qty) in enumerate(lines, start=1):
        OrderItem.objects.create(
            order=order, line_id=f"L{index}", sku=sku, name=Product.objects.get(sku=sku).name, qty=Decimal(qty),
            unit_price_q=600, line_total_q=600,
        )
    return order


def _risk(**missing):
    """A promessa do pedido como o Gestor a lê, com o que falta de cada produto."""
    items = tuple(SimpleNamespace(sku=sku, at_risk=True, missing_qty=qty) for sku, qty in missing.items())
    return patch.object(order_promise, "read_for", lambda orders, **_: {o.ref: SimpleNamespace(items=items) for o in orders})


def _message(order, **missing):
    """O aviso "Faltou um item" com todas as linhas marcadas, do jeito que a tela o pede."""
    with _risk(**missing):
        options = orders_service.customer_notice_options(order)
    [notice] = [option for option in options["notices"] if option["kind"] == "item_missing"]
    lines = [
        {"line_id": line["line_id"], **({"qty": line["missing_qty"]} if line.get("missing_qty") else {})}
        for line in notice["lines"]
    ]
    return orders_service.preview_customer_notice(order, kind="item_missing", lines=lines)["status_note"]


@pytest.mark.parametrize("lines, missing, expected", [
    ([("CROIS", "5")], {"CROIS": "2"}, "Croissant (2 unidades)"),
    ([("CROIS", "5")], {"CROIS": "1"}, "Croissant (1 unidade)"),
    ([("CROIS", "5")], {"CROIS": "5"}, "Croissant (5 unidades)"),
    ([("QUEIJO", "0.5")], {"QUEIJO": "0,35"}, "Queijo (0,35 kg)"),
    ([("CROIS", "2"), ("CROIS", "3")], {"CROIS": "3"}, "Croissant (2 unidades) e Croissant (1 unidade)"),
    ([("CROIS", "5")], {}, "Croissant (5 unidades)"),
], ids=["parte", "uma só", "tudo", "peso", "duas linhas do produto", "sem risco lido"])
def test_o_aviso_diz_a_quantidade_que_falta(lines, missing, expected):
    assert _message(_order(lines=lines), **missing) == expected


@pytest.mark.parametrize("missing, expected", [("3", ["", "1"]), ("1", ["1", ""]), ("12", ["", "10"])])
def test_a_quantidade_que_falta_vai_sem_zeros_a_mais(missing, expected):
    """ "1.000" virava "Falta 1,000 de 3 unidades" na tela, lido como mil."""
    order = _order(lines=[("CROIS", "2"), ("CROIS", "30")])

    with _risk(CROIS=missing):
        options = orders_service.customer_notice_options(order)

    [notice] = [option for option in options["notices"] if option["kind"] == "item_missing"]
    assert [line.get("missing_qty") for line in notice["lines"]] == expected


def test_o_aviso_le_o_pedido_como_ele_esta_depois_da_edicao():
    """O pedido que trocou o croissant pelo queijo avisa do queijo, não do croissant."""
    order = _order(lines=(("CROIS", "5"),))
    order.data[order_composition.KEY] = {
        "items": [{"line_id": "L9", "sku": "QUEIJO", "name": "Queijo", "qty": "0.5", "unit_price_q": 8990,
                   "line_total_q": 4495, "meta": {}}],
        "total_q": 4495,
    }
    order.save(update_fields=["data"])

    options = orders_service.customer_notice_options(order)

    [notice] = [option for option in options["notices"] if option["kind"] == "item_missing"]
    assert [line["name"] for line in notice["lines"]] == ["Queijo"]


def test_as_encomendas_vem_pela_hora_combinada():
    tomorrow, after = (timezone.localdate() + timedelta(days=n) for n in (1, 2))
    _order("SEM-HORA")
    _order("AS-17", delivery_time_slot="17:00-17:30")
    _order("DEPOIS", delivery_date=after.isoformat(), delivery_time_slot="09:00-09:30")
    _order("AS-10", delivery_date=tomorrow.isoformat(), delivery_time_slot="10:00-10:30")

    refs = [card.ref for card in build_two_zone_queue().preorders]

    assert refs == ["AS-10", "AS-17", "SEM-HORA", "DEPOIS"]
