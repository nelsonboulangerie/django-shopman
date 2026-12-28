"""A página de produto não pergunta a mesma coisa duas vezes ao banco (#6031).

Em 27/12/2026 cerca de 160 leituras de produto e sugestões chegaram juntas, as 8 conexões
do processo acabaram e nove viraram 500. Cada página relia no mesmo pedido o cadastro, a
linha do canal, as coleções e as promoções. A carga se mede com
``scripts/rajada_paginas_produto.py``; aqui fica o que a sustenta: o teto de consultas, e a
prova de que não reler dentro do pedido não muda a resposta.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.guestman.models import Customer, PriceTier, PriceTierAdvantage
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product, ProductComponent
from shopman.stockman import stock
from shopman.stockman.models import Position, Quant

from shopman.shop import request_memo
from shopman.shop.projections import catalog_context
from shopman.storefront.tests.api.test_storefront_surface import _seed_stock, _seed_surface
from shopman.storefront.tests.security.conftest import login_as_customer

pytestmark = pytest.mark.django_db

API = "/api/v1/storefront"
SKUS = ("PAO-FRANCES", "BAGUETE", "CIABATTA", "FOLHADO", "SEM-ESTOQUE", "PAUSADO", "AMANHA", "CESTA")
#: Consultas por leitura, medidas neste arquivo em 27/12/2026, produto a produto.
#: Estourar quer dizer que uma leitura voltou a se repetir: ache a repetida antes de subir o número.
#: A rota com sessão (``products``) lê também a sacola. O conjunto (CESTA) lê os componentes.
CEILINGS = {
    "public/products": {"product": 19, "bundle": 30, "recommendations": 27},
    "products": {"product": 38, "bundle": 49, "recommendations": 27},
}


@pytest.fixture
def shelf():
    cache.clear()  # o limite de leitura anônima por IP conta no cache
    _seed_surface(stock_qty=Decimal("20"))
    listing = Listing.objects.get(ref="web")
    collection = Collection.objects.get(ref="paes")
    for order, sku in enumerate(SKUS[1:], start=2):
        product = Product.objects.create(
            sku=sku, name=sku.title(), base_price_q=100 * order, is_published=True, is_sellable=sku != "PAUSADO",
            availability_policy="planned_ok" if sku == "AMANHA" else "stock_only",
        )
        CollectionItem.objects.create(collection=collection, product=product, sort_order=order, is_primary=True)
        ListingItem.objects.create(
            listing=listing, product=product, price_q=90 * order, is_published=True, is_sellable=True,
        )
        if sku == "AMANHA":
            stock.receive(
                quantity=Decimal("9"), sku=sku, position=Position.objects.first(),
                target_date=timezone.localdate() + timedelta(days=1), reason="fornada de amanhã",
            )
        elif sku != "CESTA":
            _seed_stock(sku, Decimal(20 if sku == "BAGUETE" else order))
    stock.adjust(Quant.objects.get(sku="SEM-ESTOQUE"), Decimal("0"), reason="vendeu tudo")
    cesta = Product.objects.get(sku="CESTA")
    for sku in ("BAGUETE", "CIABATTA"):
        ProductComponent.objects.create(parent=cesta, component=Product.objects.get(sku=sku), qty=Decimal("1"))
    for product in Product.objects.all():
        product.keywords.add("pao")
    yield listing
    cache.clear()


def _member() -> Client:
    """Cliente de um grupo que tem uma coleção só dele, com um produto que ninguém mais vê."""
    tier = PriceTier.objects.create(ref="equipe", name="Equipe", priority=1)
    only_theirs = Collection.objects.create(ref="da-equipe", name="Da equipe", is_active=True, sort_order=0)
    CollectionItem.objects.filter(product__sku="FOLHADO").delete()
    CollectionItem.objects.create(
        collection=only_theirs, product=Product.objects.get(sku="FOLHADO"), sort_order=1, is_primary=True,
    )
    PriceTierAdvantage.objects.create(
        tier=tier, kind=PriceTierAdvantage.Kind.EXCLUSIVE_COLLECTIONS, config={"collection_refs": [only_theirs.ref]},
    )
    customer = Customer.objects.create(ref="CLI-ANA", first_name="Ana", phone="+5543999990001")
    customer.price_tiers.set([tier])
    client = Client()
    login_as_customer(client, customer)
    return client


def _with_cart(client: Client) -> Client:
    for sku in ("BAGUETE", "CESTA"):
        response = client.put(f"/api/v1/cart/skus/{sku}/", data=json.dumps({"qty": 1}), content_type="application/json")
        assert response.status_code in (200, 201), (sku, response.content[:200])
    return client


def _read(client: Client, path: str) -> tuple[int, dict]:
    cache.clear()
    response = client.get(path)
    body = response.json()
    body.pop("server_now_iso", None)
    return response.status_code, body


def _queries(client: Client, path: str) -> int:
    assert client.get(path).status_code == 200, path  # aquece os caches do processo
    with CaptureQueriesContext(connection) as queries:
        assert client.get(path).status_code == 200, path
    return len(queries.captured_queries)


@pytest.mark.parametrize("prefix", list(CEILINGS))
def test_each_product_page_stays_under_the_query_ceiling(shelf, client, prefix):
    ceiling = CEILINGS[prefix]
    over = {}
    for sku in SKUS:
        page = f"{API}/{prefix}/{sku}/"
        for kind, path in (("bundle" if sku == "CESTA" else "product", page), ("recommendations", f"{page}recommendations/")):
            count = _queries(client, path)
            print(f"{path}: {count} consultas")
            if count > ceiling[kind]:
                over[path] = f"{count} > {ceiling[kind]}"
    assert not over, f"consultas acima do teto: {over}"


def test_not_reading_twice_does_not_change_any_answer(shelf, monkeypatch):
    """Produto, sugestões, cardápio, home, sacola e checkout: o memo do pedido só poupa leitura."""
    visitors = {"sem sessão": Client(), "sacola": _with_cart(Client()), "grupo": _with_cart(_member())}
    pages = [f"{API}/products/{sku}/{tail}" for sku in SKUS for tail in ("", "recommendations/")]
    pages += [f"{API}/{page}/" for page in ("catalog", "catalog/paes", "menu", "home", "cart", "checkout")]
    remembered = {(who, page): _read(client, page) for who, client in visitors.items() for page in pages}

    monkeypatch.setattr(request_memo, "stock_bucket", lambda key: None)
    for (who, page), answer in remembered.items():
        assert _read(visitors[who], page) == answer, (who, page)

    # O cenário exercita os casos que a página distingue, e o produto que só o grupo vê.
    seen = {
        (body["product"]["availability"], body["product"]["is_paused"], body["product"]["is_bundle"])
        for (_, page), (status, body) in remembered.items()
        if status == 200 and "/products/" in page and "recommendations" not in page
    }
    assert len(seen) >= 4, seen
    assert remembered["sem sessão", f"{API}/products/FOLHADO/"][0] == 404
    assert remembered["grupo", f"{API}/products/FOLHADO/"][0] == 200


@pytest.mark.parametrize("prefix", ["products", "public/products"])
def test_what_the_house_changes_shows_on_the_next_page(shelf, client, prefix):
    """Nada passa de um pedido para outro: preço, pausa e produto oculto valem na leitura seguinte."""
    page = f"{API}/{prefix}/BAGUETE/"
    rail = f"{page}recommendations/"
    before = client.get(page).json()["product"]
    assert client.get(rail).status_code == 200
    item = ListingItem.objects.filter(listing=shelf, product__sku="BAGUETE")

    item.update(price_q=777, is_sellable=False)
    after = client.get(page).json()["product"]
    assert (before["is_paused"], after["is_paused"]) == (False, True)
    assert after["quote"]["final_unit_price_q"] == 777

    item.update(is_published=False)
    assert client.get(page).status_code == 404
    assert client.get(rail).status_code == 404
    others = client.get(f"{API}/{prefix}/CIABATTA/recommendations/").json()["recommendations"]["items"]
    assert "BAGUETE" not in [other["sku"] for other in others]


def test_a_write_in_the_same_request_is_read_again(shelf):
    """O memo é o das leituras: a primeira escrita desliga, e a leitura seguinte vai ao banco."""
    with request_memo.request_memo_scope(), request_memo.stock_reads_scope():
        assert catalog_context.listing_sellable_map(["BAGUETE"], "web") == {"BAGUETE": True}
        with CaptureQueriesContext(connection) as queries:
            catalog_context.listing_sellable_map(["BAGUETE"], "web")
        assert not queries.captured_queries, "releu a linha do canal no mesmo pedido"
        ListingItem.objects.filter(product__sku="BAGUETE").update(is_sellable=False)
        assert catalog_context.listing_sellable_map(["BAGUETE"], "web") == {"BAGUETE": False}
