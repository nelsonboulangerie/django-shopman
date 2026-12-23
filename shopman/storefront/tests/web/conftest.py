"""Fixtures for storefront (channels.web) view tests."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.utils import timezone
from shopman.guestman.models import Customer, CustomerAddress
from shopman.offerman.models import Collection, CollectionItem, Listing, ListingItem, Product
from shopman.orderman.models import Order, OrderItem

from shopman.shop.models import Channel, Shop


@pytest.fixture(autouse=True)
def _clear_rate_limit_cache():
    """Reset rate limit counters before each test to prevent bleed between tests."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def shop_instance(db):
    """Create a default Shop singleton for all web tests."""
    return Shop.objects.create(
        name="Demo Bakery",
        brand_name="Demo Bakery",
        short_name="Demo",
        tagline="Padaria Artesanal",
        primary_color="#C5A55A",
        default_ddd="43",
        city="Londrina",
        state_code="PR",
        food_safety_notice=(
            "Produzido em cozinha compartilhada. Pode conter traços de leite, ovos, "
            "castanha-do-brasil, castanha de caju, gergelim e pimenta-do-reino."
        ),
        defaults={
            "pickup_slots": [
                {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
                {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
                {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"},
            ]
        },
    )

# ── Offerman ──────────────────────────────────────────────────────────


@pytest.fixture
def collection(db):
    return Collection.objects.create(
        name="Pães", ref="paes", is_active=True, sort_order=1,
    )


@pytest.fixture
def collection_inactive(db):
    return Collection.objects.create(
        name="Sazonais", ref="sazonais", is_active=False, sort_order=99,
    )


@pytest.fixture
def product(db):
    return Product.objects.create(
        sku="PAO-FRANCES",
        name="Pão Francês",
        base_price_q=80,
        is_published=True,
        is_sellable=True,
    )


@pytest.fixture
def product_unavailable(db):
    return Product.objects.create(
        sku="BOLO-ESPECIAL",
        name="Bolo Especial",
        base_price_q=5000,
        is_published=True,
        is_sellable=False,
    )


@pytest.fixture
def product_unpublished(db):
    return Product.objects.create(
        sku="RASCUNHO",
        name="Rascunho",
        base_price_q=100,
        is_published=False,
        is_sellable=True,
    )


@pytest.fixture
def croissant(db):
    return Product.objects.create(
        sku="CROISSANT",
        name="Croissant",
        base_price_q=800,
        is_published=True,
        is_sellable=True,
    )


@pytest.fixture
def collection_item(collection, product):
    return CollectionItem.objects.create(
        collection=collection, product=product, sort_order=1,
    )


@pytest.fixture
def listing(db):
    return Listing.objects.create(
        ref="web", name="Web", is_active=True, priority=10,
    )


@pytest.fixture
def listing_item(listing, product):
    return ListingItem.objects.create(
        listing=listing, product=product, price_q=90, is_published=True, is_sellable=True,
    )


# ── Orderman ─────────────────────────────────────────────────────────


def _grant_order_access(client, order_ref: str) -> None:
    from shopman.shop.services.customer_orders import ORDER_ACCESS_SESSION_KEY

    session = client.session
    refs = list(session.get(ORDER_ACCESS_SESSION_KEY) or [])
    if order_ref not in refs:
        refs.append(order_ref)
    session[ORDER_ACCESS_SESSION_KEY] = refs
    session.save()


@pytest.fixture
def channel(db):
    # ``update_or_create``: o teste marcado com ``@pytest.mark.channels("web")``
    # já materializou a linha; esta fixture só lhe dá o nome da loja.
    channel, _ = Channel.objects.update_or_create(ref="web", defaults={"name": "Loja Online"})
    return channel


@pytest.fixture
def order(channel, client):
    order = Order.objects.create(
        ref="ORD-001",
        channel_ref=channel.ref,
        status="new",
        total_q=1600,
        handle_type="phone",
        handle_ref="5543999990001",
        data={},
    )
    _grant_order_access(client, order.ref)
    return order


@pytest.fixture
def order_with_payment(channel, client):
    order = Order.objects.create(
        ref="ORD-PAY-001",
        channel_ref=channel.ref,
        status="new",
        total_q=2500,
        handle_type="phone",
        handle_ref="5543999990001",
        data={
            "payment": {
                "method": "pix",
                "status": "pending",
                "amount_q": 2500,
                "pix_code": "00020126...",
            },
        },
    )
    _grant_order_access(client, order.ref)
    return order


@pytest.fixture
def order_paid(channel, client):
    order = Order.objects.create(
        ref="ORD-PAID-001",
        channel_ref=channel.ref,
        status="accepted",
        total_q=2500,
        handle_type="phone",
        handle_ref="5543999990001",
        data={
            "payment": {
                "method": "pix",
                "status": "captured",
                "amount_q": 2500,
            },
        },
    )
    _grant_order_access(client, order.ref)
    return order


@pytest.fixture
def order_items(order, product, croissant):
    OrderItem.objects.create(
        order=order, line_id="line-1", sku=product.sku, name=product.name,
        qty=10, unit_price_q=80, line_total_q=800,
    )
    OrderItem.objects.create(
        order=order, line_id="line-2", sku=croissant.sku, name=croissant.name,
        qty=2, unit_price_q=800, line_total_q=1600,
    )
    return order


# ── Customers ─────────────────────────────────────────────────────────


@pytest.fixture
def customer(db):
    return Customer.objects.create(
        ref="CUST-001",
        first_name="João",
        last_name="Silva",
        phone="5543999990001",
    )


@pytest.fixture
def customer_address(customer):
    return CustomerAddress.objects.create(
        customer=customer,
        label="home",
        formatted_address="Rua das Flores 123 - Centro - Londrina",
        route="Rua das Flores",
        street_number="123",
        neighborhood="Centro",
        city="Londrina",
        is_default=True,
    )


# ── Cart helpers ──────────────────────────────────────────────────────


def _seed_stock_for_product_sku(sku: str) -> None:
    """Estoque pronto para testes de checkout (WP-S3 valida estoque no servidor)."""
    try:
        from shopman.stockman import stock
        from shopman.stockman.models import Position, PositionKind
    except ImportError:
        return
    try:
        position, _ = Position.objects.get_or_create(
            ref="loja",
            defaults={
                "name": "Loja Principal",
                "kind": PositionKind.PHYSICAL,
                "is_saleable": True,
            },
        )
        stock.receive(
            quantity=Decimal("1000"),
            sku=sku,
            position=position,
            target_date=timezone.localdate(),  # o dia da loja, o do Core; nunca o do sistema (DEV-2026-1567)
            reason="web test seed stock",
        )
    except Exception:
        pass


def _ensure_listing_item(channel: Channel, product: Product, price_q: int) -> None:
    """Garante ListingItem(published+available) no listing do canal.

    `availability.check` valida membership no listing do canal: sem isso o
    PUT /api/v1/cart/skus/<sku>/ devolve 422 (`error_code=not_in_listing`).
    """
    listing_obj, _ = Listing.objects.get_or_create(
        ref=channel.ref,
        defaults={"name": channel.ref, "is_active": True, "priority": 10},
    )
    ListingItem.objects.get_or_create(
        listing=listing_obj,
        product=product,
        defaults={"price_q": price_q, "is_published": True, "is_sellable": True},
    )


@pytest.fixture
def cart_session(client, channel, product):
    """Add an item to the cart and return the client with active session."""
    _seed_stock_for_product_sku(product.sku)
    _ensure_listing_item(channel, product, price_q=90)
    client.put(
        f"/api/v1/cart/skus/{product.sku}/",
        data=json.dumps({"qty": 2}),
        content_type="application/json",
    )
    return client


@pytest.fixture
def cart_session_delivery(client, channel, croissant):
    """Cart with enough value for delivery (min R$ 20,00). Uses croissant (R$ 8,00 x 4 = R$ 32,00)."""
    _seed_stock_for_product_sku(croissant.sku)
    _ensure_listing_item(channel, croissant, price_q=800)
    client.put(
        f"/api/v1/cart/skus/{croissant.sku}/",
        data=json.dumps({"qty": 4}),
        content_type="application/json",
    )
    return client
