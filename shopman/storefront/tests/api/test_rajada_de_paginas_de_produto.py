"""Muitas páginas de produto abertas ao mesmo tempo não refazem a leitura do estoque (#6031).

Em 27/12/2026 um robô abriu quase todas as páginas de produto em menos de um minuto. Cada
uma lia sozinha preço, estoque e promessa (mais de 30 consultas no produto e outras 30 nas
sugestões), as 8 conexões do processo acabaram e nove chamadas viraram 500. A carga de
verdade se mede com ``scripts/rajada_paginas_produto.py``; aqui fica o que a sustenta.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product, ProductComponent
from shopman.stockman import stock
from shopman.stockman.models import Quant

from shopman.storefront.tests.api.test_storefront_surface import _seed_stock, _seed_surface

pytestmark = pytest.mark.django_db

PUBLIC = "/api/v1/storefront/public/products"
PRIVATE = "/api/v1/storefront/products"
SKUS = ("PAO-FRANCES", "BAGUETE", "CIABATTA", "FOLHADO", "SEM-ESTOQUE", "PAUSADO", "CESTA")
#: Medido em 27/12: 6 no produto simples, 9 no conjunto e 5 nas sugestões. Antes, mais de 30.
QUERY_CEILING = 10
#: O que muda com a venda: lido uma vez para a rajada, não por página.
LIVE_TABLES = ("stockman_quant", "stockman_hold", "stockman_move", "shop_promotion", "crafting_work_order")


@pytest.fixture
def shelf():
    cache.clear()  # o limite de leitura anônima por IP conta no cache
    _seed_surface(stock_qty=Decimal("20"))
    listing = Listing.objects.get(ref="web")
    collection = Collection.objects.get(ref="paes")
    for order, sku in enumerate(SKUS[1:], start=2):
        product = Product.objects.create(
            sku=sku, name=sku.title(), base_price_q=100 * order, is_published=True, is_sellable=sku != "PAUSADO",
            availability_policy="stock_only",
        )
        CollectionItem.objects.create(collection=collection, product=product, sort_order=order)
        ListingItem.objects.create(
            listing=listing, product=product, price_q=90 * order, is_published=True, is_sellable=True,
        )
        if sku != "CESTA":
            _seed_stock(sku, Decimal(order))
    stock.adjust(Quant.objects.get(sku="SEM-ESTOQUE"), Decimal("0"), reason="vendeu tudo")
    cesta = Product.objects.get(sku="CESTA")
    for sku in ("BAGUETE", "CIABATTA"):
        ProductComponent.objects.create(parent=cesta, component=Product.objects.get(sku=sku), qty=Decimal("1"))
    for product in Product.objects.all():
        product.keywords.add("pao")
    yield listing
    cache.clear()


def _pages(skus):
    for sku in skus:
        yield f"{PUBLIC}/{sku}/"
        yield f"{PUBLIC}/{sku}/recommendations/"


def _start_a_burst(client):
    for path in _pages(SKUS):
        assert client.get(path).status_code == 200


def test_the_next_pages_of_a_burst_do_not_read_stock_again(shelf, client):
    _start_a_burst(client)

    for path in _pages(SKUS):
        with CaptureQueriesContext(connection) as queries:
            assert client.get(path).status_code == 200
        sql = [query["sql"] for query in queries.captured_queries]
        assert len(sql) <= QUERY_CEILING, f"{path}: {len(sql)} consultas"
        assert not [query for query in sql if any(table in query for table in LIVE_TABLES)], path


def test_every_public_page_says_the_same_as_the_live_reading(shelf, client):
    """Simples, conjunto, esgotado e pausado: a página da rajada não muda o que a loja diz."""
    _start_a_burst(client)
    seen = set()
    for sku in SKUS:
        live = Client().get(f"{PRIVATE}/{sku}/").json()["product"]
        assert client.get(f"{PUBLIC}/{sku}/").json()["product"] == live, sku
        rail = Client().get(f"{PRIVATE}/{sku}/recommendations/").json()
        assert client.get(f"{PUBLIC}/{sku}/recommendations/").json() == rail, sku
        assert rail["recommendations"]["items"], sku
        seen.add((live["availability"], live["is_paused"], live["is_bundle"]))
    assert len(seen) >= 4, seen


def test_a_product_hidden_from_the_store_stays_not_found(shelf, client):
    ListingItem.objects.filter(listing=shelf, product__sku="FOLHADO").update(is_published=False)

    for path in _pages(["FOLHADO", "NAO-EXISTE"]):
        assert client.get(path).status_code == 404, path
