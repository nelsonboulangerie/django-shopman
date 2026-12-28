"""A Concierge respeita a antecedência do produto, como o checkout da Loja (#2332).

A régua é a mesma (``preorder_date_errors``), mas a Concierge manda as linhas da sacola como estão
gravadas, dicionários, e a régua as lia como objetos: nenhuma linha tinha SKU, e a antecedência
nunca era conferida.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone

from shopman.shop.models import Channel
from shopman.shop.policies.preorder_date import preorder_date_errors
from shopman.storefront.concierge import tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CHANNEL,
    SKU,
    conversation,
    ctx,
    customer,
    surface,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def cart(ctx, surface):  # noqa: F811
    """Dois pães que pedem 48 horas, sem fornada marcada para amanhã."""
    surface.shelf_life_days = 0  # o estoque de hoje não vale amanhã: é demanda, não venda do que há
    surface.metadata = {**(surface.metadata or {}), "lead_time_hours": 48}
    surface.save()
    assert tools.set_item(ctx, SKU, 2)["ok"]
    return tools._open_session(ctx)


def _day(ahead):
    return (timezone.localdate() + timedelta(days=ahead)).isoformat()


def test_the_pickup_is_not_booked_before_the_lead_time(ctx, cart):  # noqa: F811
    result = tools.execute("set_fulfillment", {"fulfillment_type": "pickup", "delivery_date": _day(1)}, ctx)
    assert not result.get("ok"), result
    assert "48h de antecedência" in str(result)
    cart.refresh_from_db()
    assert (cart.data or {}).get("delivery_date") != _day(1)


def test_the_summary_refuses_a_day_saved_before_the_lead_time(ctx, cart):  # noqa: F811
    cart.data = {**(cart.data or {}), "fulfillment_type": "pickup", "delivery_date": _day(1)}
    cart.save(update_fields=["data"])
    review = tools.execute("review_order", {"payment_method": "pix"}, ctx)
    assert "delivery_date" in review["missing"] and "48h de antecedência" in review["date_error"], review


SHAPES = pytest.mark.parametrize("shape", [dict, lambda **line: SimpleNamespace(**line)], ids=["dicionario", "objeto"])
FEE = {"sku": "__DELIVERY_FEE__", "name": "Taxa de entrega", "qty": 1, "meta": {"type": "delivery_fee"}}


def _errors(shape, *lines, ahead=1):
    return preorder_date_errors(_day(ahead), cart_lines=[shape(**line) for line in lines],
                                channel_ref=CHANNEL).get("delivery_date", "")


def _bread(qty):
    return {"sku": SKU, "name": "Pão Francês", "qty": qty}


@SHAPES
@pytest.mark.parametrize("qty", [2, "2", Decimal("0.5"), Decimal("1.25")])
def test_the_rule_reads_every_quantity_in_both_line_shapes(cart, shape, qty):
    assert "Pão Francês precisa de 48h" in _errors(shape, _bread(qty))
    assert _errors(shape, _bread(qty), ahead=5) == ""


def test_a_fraction_saved_as_text_is_read(cart):
    assert "Pão Francês precisa de 48h" in _errors(dict, _bread("0.5"))


@SHAPES
def test_the_delivery_fee_is_not_a_product_with_lead_time(cart, surface, shape):  # noqa: F811
    channel = Channel.objects.get(ref=CHANNEL)
    channel.config = {**channel.config, "stock": {**channel.config["stock"], "default_lead_time_hours": 24}}
    channel.save()
    assert "Pão Francês precisa de 48h" in _errors(shape, FEE, _bread(2))
    surface.metadata = {**surface.metadata, "lead_time_hours": 0}
    surface.save()
    assert _errors(shape, FEE, _bread(2)) == ""


@SHAPES
def test_two_lines_of_the_same_product_ask_for_the_sum(cart, surface, shape):  # noqa: F811
    from shopman.stockman.service import Stock

    Stock.plan(Decimal("3"), surface, timezone.localdate() + timedelta(days=1))
    assert _errors(shape, _bread(2)) == ""
    assert "Pão Francês precisa de 48h" in _errors(shape, _bread(2), _bread(2))
