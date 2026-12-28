from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import Client as DjangoClient
from django.utils import timezone
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product

from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db


def test_api_storefront_menu_returns_projection_contract(client):
    product = _seed_surface()

    resp = client.get("/api/v1/storefront/menu/")

    assert resp.status_code == 200
    data = resp.json()
    assert data["catalog"]["has_items"] is True
    assert data["catalog"]["items"][0]["sku"] == product.sku
    assert data["catalog"]["items"][0]["availability"] in {
        "available",
        "low_stock",
        "planned_ok",
        "unavailable",
    }
    assert data["cart"]["is_empty"] is True
    cart_checkout = next(action for action in data["cart"]["actions"] if action["ref"] == "checkout")
    assert cart_checkout["kind"] == "link"
    assert cart_checkout["enabled"] is False
    assert cart_checkout["reason"] == "Sacola vazia."


def test_api_storefront_cart_is_the_only_read_that_sets_csrf_cookie(client):
    """O token só serve para mutação: quem precisa dele busca na sacola."""
    _seed_surface()

    menu = client.get("/api/v1/storefront/menu/")
    cart = client.get("/api/v1/storefront/cart/")

    assert menu.status_code == 200
    assert "csrftoken" not in menu.cookies
    assert cart.status_code == 200
    assert "csrftoken" in cart.cookies


def test_api_storefront_catalog_does_not_rebuild_cart(client, monkeypatch):
    product = _seed_surface()

    def cart_path_called(_request):
        raise AssertionError("catalog-only endpoint rebuilt the cart")

    monkeypatch.setattr("shopman.storefront.api.surface._cart_payload", cart_path_called)

    resp = client.get("/api/v1/storefront/catalog/")

    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == {"catalog"}
    assert data["catalog"]["items"][0]["sku"] == product.sku


def test_api_storefront_checkout_returns_projection_contract(client):
    _seed_surface()

    resp = client.get("/api/v1/storefront/checkout/")

    assert resp.status_code == 200
    data = resp.json()["checkout"]
    assert data["cart"]["is_empty"] is True
    assert data["has_pickup"] is True
    assert data["has_delivery"] is True
    assert data["default_payment_method"]
    assert data["support_whatsapp_url"].startswith("https://wa.me/")
    assert isinstance(data["payment_methods"], list)
    assert isinstance(data["pickup_slots"], list)
    if data["pickup_slots"]:
        slot = data["pickup_slots"][0]
        assert {"ref", "label", "starts_at", "enabled", "reason", "is_earliest"}.issubset(slot)
    assert "csrftoken" not in resp.cookies


def test_api_storefront_checkout_projection_requires_login_for_anonymous_cart(client):
    product = _seed_surface(stock_qty=Decimal("10"))

    add = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 1}),
        content_type="application/json",
    )
    assert add.status_code == 200

    resp = client.get("/api/v1/storefront/checkout/")

    assert resp.status_code == 200
    checkout = resp.json()["checkout"]
    action = next(candidate for candidate in checkout["actions"] if candidate["ref"] == "checkout")
    assert checkout["is_authenticated"] is False
    assert checkout["requires_authentication"] is True
    assert checkout["auth_action"]["href"] == "/login?next=/checkout"
    assert checkout["cart"]["items_count"] == 1
    assert action["label"] == "Enviar pedido"
    assert action["enabled"] is False
    assert action["reason"] == "Entre por telefone para continuar."
    assert action["payload_schema"]["required"] == [
        "name",
        "phone",
        "fulfillment_type",
        "payment_method",
    ]


def test_api_cart_sku_qty_accepts_authenticated_session_with_csrf_header():
    product = _seed_surface(stock_qty=Decimal("10"))
    user = get_user_model().objects.create_user(username="staff", password="secret")
    client = DjangoClient(enforce_csrf_checks=True)
    client.force_login(user)

    cart = client.get("/api/v1/storefront/cart/")
    token = cart.cookies["csrftoken"].value
    add = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 1}),
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token,
    )

    assert add.status_code == 200
    assert add.json()["cart"]["items_count"] == 1


def test_api_cart_sku_qty_requires_origin_or_referer_for_secure_authenticated_session():
    product = _seed_surface(stock_qty=Decimal("10"))
    user = get_user_model().objects.create_user(username="secure-staff", password="secret")
    client = DjangoClient(enforce_csrf_checks=True)
    client.force_login(user)

    cart = client.get("/api/v1/storefront/cart/", secure=True)
    token = cart.cookies["csrftoken"].value
    missing_referer = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 1}),
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=token,
    )

    assert missing_referer.status_code == 403

    with_origin = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 1}),
        content_type="application/json",
        secure=True,
        HTTP_X_CSRFTOKEN=token,
        HTTP_ORIGIN="https://testserver",
    )

    assert with_origin.status_code == 200


def test_api_cart_sku_qty_sets_absolute_qty_and_returns_cart_projection(client):
    product = _seed_surface(stock_qty=Decimal("10"))

    add = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 2}),
        content_type="application/json",
    )

    assert add.status_code == 200
    add_data = add.json()
    assert add_data["ok"] is True
    assert add_data["line"]["qty"] == 2
    assert add_data["summary"]["count"] == 2
    assert add_data["cart"]["items_count"] == 2
    assert add_data["cart"]["items"][0]["sku"] == product.sku
    # A asserção só pelo SKU deixou passar meses de linhas sem nome: ela é
    # verdadeira tanto com `name="Pão Francês"` quanto com `name=""`.
    assert add_data["cart"]["items"][0]["name"] == product.name
    cart_checkout = next(action for action in add_data["cart"]["actions"] if action["ref"] == "checkout")
    assert cart_checkout["label"] == "Finalizar pedido"
    assert cart_checkout["href"] == "/finalizar"
    if add_data["cart"]["minimum_order_progress"]:
        assert cart_checkout["enabled"] is False
        assert cart_checkout["reason"].startswith("Faltam ")
    else:
        assert cart_checkout["enabled"] is True
        assert cart_checkout["reason"] == ""

    remove = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 0}),
        content_type="application/json",
    )

    assert remove.status_code == 200
    remove_data = remove.json()
    assert remove_data["line"]["qty"] == 0
    assert remove_data["cart"]["is_empty"] is True


def test_api_cart_sku_qty_persists_the_product_name_on_the_stored_line(client):
    """O nome do produto tem que ficar GRAVADO na linha, não só na resposta.

    O `line["name"]` da resposta cai para `intent.product.name` mesmo quando a
    linha gravada está vazia, então ele não prova nada. Quem lê o nome depois
    é o `OrderItem`, e dele o Gestor e o KDS: com `SessionItem.name=""` o
    balcão passa a ler o SKU ("PAO-FRANCES") no lugar de "Pão Francês".
    """
    from shopman.orderman.models import SessionItem

    product = _seed_surface(stock_qty=Decimal("10"))

    resp = client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 2}),
        content_type="application/json",
    )

    assert resp.status_code == 200
    stored = list(SessionItem.objects.filter(sku=product.sku).values_list("name", flat=True))
    assert stored == [product.name]


def test_api_cart_sku_qty_stock_error_returns_rich_payload(client):
    from shopman.shop.services.cart import CartUnavailableError

    product = _seed_surface(stock_qty=Decimal("10"))
    stock_error = CartUnavailableError(
        sku=product.sku,
        requested_qty=5,
        available_qty=2,
        error_code="below_stock",
        is_paused=False,
        substitutes=[{"sku": "ALT-PAO", "name": "Pão alternativo", "reason": "Mais estoque"}],
    )

    with patch("shopman.storefront.services.cart_mutations.CartService.add_item", side_effect=stock_error):
        response = client.put(
            f"/api/v1/cart/skus/{product.sku}/",
            data=json.dumps({"qty": 5}),
            content_type="application/json",
        )

    assert response.status_code == 409
    data = response.json()
    assert data["title"] == "Revise este item"
    assert data["detail"] == "Estoque disponível agora: 2 unidades disponíveis."
    assert data["name"] == product.name
    assert data["items"] == [
        {
            "sku": product.sku,
            "name": product.name,
            "requested_qty": 5,
            "available_qty": 2,
            "reason": "Estoque disponível agora: 2 unidades disponíveis.",
        }
    ]
    assert data["actions"][0]["ref"] == "set_available_qty"
    assert data["actions"][0]["label"] == "Usar 2 unidades disponíveis"
    assert data["actions"][0]["payload_schema"]["properties"]["qty"]["const"] == 2
    assert data["substitutes"][0]["name"] == "Pão alternativo"


def test_api_storefront_recommendations_has_a_query_budget(client, django_assert_num_queries):
    """Orçamento do ENDPOINT: middleware, auth e portão do canal entram na conta.

    A projeção já tem orçamento próprio (related_products, 4 consultas em
    test_projections_product_detail.py). Aqui o que se trava é o custo que a PDP
    paga depois do SSR, que é o número que aparece no TTFB da seção.
    """
    _seed_surface()
    _seed_cross_sell()

    # 30 = 27 + as duas leituras da promessa de quando (WP-L01), uma vez por
    # lote: a hora de pronto declarada (``ready_from``) e a observada (fornadas
    # terminadas). O dia da fornada e o estoque de hoje vêm do memo do request.
    # + a fornada mais recente de cada SKU, para o selo "Fornada pronta há 12 min"
    # (#2807), uma por lote (``catalog_context.last_finished_by_sku``).
    # 33 = 30 + a régua de "Últimas" do SKU (#3376), uma vez por lote: o saldo do
    # dia, a % de cada SKU e o que saiu hoje (``running_low.day_thresholds``).
    # 26 = 33 - as leituras que se repetiam no mesmo pedido (#6031): cadastro do
    # produto (3), listing (2), linha do canal (1) e coleções (1).
    with django_assert_num_queries(26):
        response = client.get("/api/v1/storefront/products/PAO-FRANCES/recommendations/")

    assert response.status_code == 200
    # Com seis candidatos e quatro cards, o custo é o MESMO de dois cards: as
    # leituras de catálogo, estoque e preço são por lote ("IN (...)"), não por
    # item. É isso que o orçamento trava.
    assert len(response.json()["recommendations"]["items"]) == 4


def test_api_public_recommendations_twin_costs_no_extra_query(client, django_assert_num_queries):
    """A gêmea não acrescenta consulta: ela só recusa credencial e carimba cache."""
    _seed_surface()
    _seed_cross_sell()

    with django_assert_num_queries(26):
        response = client.get("/api/v1/storefront/public/products/PAO-FRANCES/recommendations/")

    assert response.status_code == 200


def _seed_cross_sell() -> None:
    """Seis candidatos que dividem a palavra-chave: mais que os quatro cards do rail.

    O orçamento só vale alguma coisa se o cenário for o pior caso do endpoint, e o
    pior caso é a lista cheia: é com candidato sobrando que um N+1 apareceria.
    """
    listing = Listing.objects.get(ref="web")
    for index in range(6):
        sku = f"SUGESTAO-{index}"
        candidate = Product.objects.create(
            sku=sku, name=f"Sugestão {index}", base_price_q=700 + index,
            is_published=True, is_sellable=True,
        )
        candidate.keywords.add("pao")
        ListingItem.objects.create(
            listing=listing, product=candidate, price_q=700 + index,
            is_published=True, is_sellable=True,
        )
    Product.objects.get(sku="PAO-FRANCES").keywords.add("pao")


def _seed_surface(*, stock_qty: Decimal | None = None) -> Product:
    Shop.objects.create(
        name="Demo Bakery",
        brand_name="Demo Bakery",
        short_name="Demo",
        phone="554333231997",
        defaults={
            "pickup_slots": [
                {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
                {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
                {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"},
            ]
        },
    )
    Channel.objects.create(ref="web", name="Loja Online")
    listing = Listing.objects.create(ref="web", name="Web", is_active=True, priority=10)
    collection = Collection.objects.create(name="Pães", ref="paes", is_active=True, sort_order=1)
    product = Product.objects.create(
        sku="PAO-FRANCES",
        name="Pão Francês",
        base_price_q=90,
        is_published=True,
        is_sellable=True,
    )
    CollectionItem.objects.create(collection=collection, product=product, sort_order=1)
    ListingItem.objects.create(
        listing=listing,
        product=product,
        price_q=90,
        is_published=True,
        is_sellable=True,
    )
    if stock_qty is not None:
        _seed_stock(product.sku, stock_qty)
    return product


def _seed_stock(sku: str, qty: Decimal) -> None:
    from shopman.stockman import stock
    from shopman.stockman.models import Position, PositionKind

    position, _ = Position.objects.get_or_create(
        ref="loja",
        defaults={
            "name": "Loja Principal",
            "kind": PositionKind.PHYSICAL,
            "is_saleable": True,
        },
    )
    stock.receive(
        quantity=qty,
        sku=sku,
        position=position,
        target_date=timezone.localdate(),
        reason="api storefront surface test seed stock",
    )
