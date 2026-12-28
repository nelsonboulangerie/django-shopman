"""A linha que a vitrine do canal recusa não desconta dos outros itens em outro dia (DEV-2026-1998).

O pacote leva 2 brioches. A sacola tem 1 pacote e 1 brioche para hoje, e a fornada de quarta
tem 10. Trocando para quarta, a sacola deixa de fora o pacote recusado: sobram os 10.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from shopman.storefront.tests.test_leitura_igual_a_sacola import (  # noqa: F401 (_clock é fixture)
    TUESDAY,
    WEDNESDAY,
    _cart,
    _clock,
    _menu,
    _shop,
    _wrong,
)

pytestmark = pytest.mark.django_db


def _window(sku: str):
    from shopman.offerman.models import ListingItem

    return ListingItem.objects.filter(product__sku=sku)


def _with_jam(channel: str) -> None:
    """O pacote passa a levar também 1 geleia, à venda na vitrine e com estoque."""
    from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
    from shopman.stockman.models import Position, Quant

    _shop(channel, margin=0)
    jam = Product.objects.create(sku="GELEIA", name="GELEIA", base_price_q=900, is_published=True, is_sellable=True)
    ProductComponent.objects.create(parent=Product.objects.get(sku="PACOTE"), component=jam, qty=1)
    ListingItem.objects.create(listing=Listing.objects.get(ref=channel), product=jam, price_q=900)
    Quant.objects.create(sku="GELEIA", position=Position.objects.get(ref="vitrine"), _quantity=5)


@pytest.mark.parametrize("channel", ["web", "whatsapp", "pdv"])
@pytest.mark.parametrize(("change", "left"), [
    ("nada", 8),
    ("pacote pausado", 10),
    ("pacote fora da vitrine", 10),
    ("geleia pausada", 10),
    # O que vai dentro do pacote não precisa estar na vitrine: o pacote segue e leva os 2 dele.
    ("geleia fora da vitrine", 8),
])
def test_o_brioche_so_desconta_o_pacote_que_vai_junto(channel, change, left):
    _with_jam(channel)
    key = _cart(channel, {"PACOTE": 1, "BRIOCHE": 1}, TUESDAY)
    who, _, how = change.partition(" ")
    if how == "fora da vitrine":
        _window(who.upper()).delete()
    elif how:
        _window(who.upper()).update(is_sellable=False)

    assert _menu(channel, key, WEDNESDAY)["BRIOCHE"] == left
    # A sacola de verdade: aceita os que o cardápio diz, e recusa um a mais.
    assert [wrong for wrong in _wrong(channel, key, days=(WEDNESDAY,)) if wrong[1] == "BRIOCHE"] == []


def test_a_vitrine_vem_na_consulta_das_reservas():
    """Três linhas a mais na sacola não abrem consulta nova à vitrine."""
    _with_jam("web")

    def reads(lines) -> int:
        key = _cart("web", lines, TUESDAY)
        with CaptureQueriesContext(connection) as seen:
            _menu("web", key, WEDNESDAY)
        return sum("offerman_listingitem" in query["sql"] for query in seen)

    assert reads({"QUEIJO": 1}) == reads({"QUEIJO": 1, "PACOTE": 1, "BRIOCHE": 1, "GELEIA": 1})
