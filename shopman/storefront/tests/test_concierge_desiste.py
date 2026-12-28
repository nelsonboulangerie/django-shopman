# ruff: noqa: F401, F811
"""Quem desiste antes de fechar esvazia a sacola (DEV-2026-1788).

"Cancela tudo", sem pedido feito, ouvia "Isso eu não consigo fazer por aqui", e os itens ficavam na sacola.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product
from shopman.orderman.models import Order, Session

from shopman.shop.models import Conversation
from shopman.storefront.tests.test_concierge_engine import _seed_stock
from shopman.storefront.tests.test_concierge_volta_e_vende import (
    BUY,
    _act,
    conversation,
    customer,
    order_on_air,
    outbox,
    surface,
    talk,
)

pytestmark = pytest.mark.django_db(transaction=True)

CANCEL = _act("cancel_order")
CLOSING = (("pode fechar", _act("place_order")), ("quarta", _act("choose_fulfillment", day="wednesday")),
           ("vou buscar", _act("choose_fulfillment", mode="pickup")),
           ("às 15h", _act("choose_fulfillment", time="15:00")), ("pix", _act("choose_payment", payment="pix")))


@pytest.fixture
def brioche(order_on_air):
    product = Product.objects.create(sku="BRI", name="Brioche", base_price_q=1500, is_published=True,
                                     is_sellable=True, availability_policy="stock_only")
    CollectionItem.objects.create(collection=Collection.objects.get(ref="paes"), product=product, sort_order=2)
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=product, price_q=1500, is_published=True,
                                   is_sellable=True)
    _seed_stock("BRI", Decimal("5"))
    return product


def _cart():
    return [line["sku"] for line in Session.objects.latest("pk").items]


@pytest.mark.parametrize("steps", [0, 1, len(CLOSING)], ids=["montando", "escolhendo o dia", "na hora do sim"])
def test_giving_up_before_the_order_empties_the_cart(talk, steps):
    talk("quero 2 pão francês", BUY)
    for step in CLOSING[:steps]:
        talk(*step)
    said = talk("cancela tudo", CANCEL)
    assert "não consigo" not in said and _cart() == []
    talk("sim", _act("affirm"))
    assert not Order.objects.exists()


def test_with_an_order_placed_cancel_is_about_the_order(talk, order_on_air):
    talk("quero 2 pão francês", BUY)
    for step in (*CLOSING, ("sim", _act("affirm"))):
        talk(*step)
    assert Order.objects.count() == 1
    talk("quero 1 pão francês", {**BUY, "qty": 1})
    talk("cancela", CANCEL)
    assert len(_cart()) == 1


def test_with_an_empty_cart_nothing_changes(talk, order_on_air):
    talk("cancela tudo", CANCEL)
    assert order_on_air.state == Conversation.State.ACTIVE and not Order.objects.exists()


@pytest.mark.parametrize(("said", "read"), [
    ("cancela tudo", CANCEL), ("tira tudo", _act("change_quantity", change="remove_all")),
], ids=["cancela", "tira"])
def test_every_item_leaves_the_cart(talk, brioche, said, read):
    talk("quero 2 pão francês", BUY)
    talk("e 1 brioche", _act("change_quantity", product="brioche", qty=1, change="add"))
    assert len(_cart()) == 2
    talk(said, read)
    assert _cart() == []
