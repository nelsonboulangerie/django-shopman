"""Unit tests for shopman.shop.projections.catalog.

Reuses the storefront web fixtures (collection, listing, product, etc.)
from ``tests/web/conftest.py``. All tests that want products in the
projection MUST request the ``listing`` fixture — the builder no longer
falls back when the channel's Listing is missing.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.offerman.models import CollectionItem, ListingItem, Product

from shopman.shop.models import Promotion
from shopman.shop.projections.types import Availability
from shopman.shop.services import attributes
from shopman.storefront.presentation import build_catalog
from shopman.storefront.presentation.catalog import (
    CatalogItemProjection,
    CatalogProjection,
)

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


# Low-stock threshold lives on ChannelConfig.Stock. Tests assume the default
# (no Channel row → default cascata = 5). Seed below-threshold for LOW_STOCK.
DEFAULT_LOW_STOCK_THRESHOLD = Decimal("5")


def _seed_stock(sku: str, qty: Decimal) -> None:
    """Seed physical stock so the availability service returns a positive quant."""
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
        target_date=date.today(),
        reason="projection test seed",
    )


def _publish_on_listing(listing, product: Product, price_q: int | None = None) -> None:
    """Ensure a product is published on the given listing (no-op if already is).

    ``price_q=None`` falls back to ``product.base_price_q``.
    """
    ListingItem.objects.get_or_create(
        listing=listing,
        product=product,
        defaults={
            "price_q": price_q if price_q is not None else product.base_price_q,
            "is_published": True,
            "is_sellable": True,
        },
    )


# ──────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────


def _find_item(projection: CatalogProjection, sku: str) -> CatalogItemProjection | None:
    for item in projection.items:
        if item.sku == sku:
            return item
    return None


# ──────────────────────────────────────────────────────────────────────
# Basic shape
# ──────────────────────────────────────────────────────────────────────


class TestBuildCatalogShape:
    def test_empty_catalog_without_listing(self):
        """With no Listing seeded, build_catalog returns an empty projection."""
        proj = build_catalog(channel_ref="web")
        assert isinstance(proj, CatalogProjection)
        assert proj.items == ()
        assert proj.sections == ()
        # #2361: o cardápio não leva mais ``featured`` (a loja nunca o leu).
        assert not hasattr(proj, "featured")
        assert proj.has_items is False
        assert proj.active_category_ref is None

    def test_projection_is_immutable(self, listing, collection, collection_item, product):
        from dataclasses import FrozenInstanceError

        _publish_on_listing(listing, product)
        proj = build_catalog(channel_ref="web")
        with pytest.raises(FrozenInstanceError):
            proj.items = ()  # type: ignore[misc]

    def test_categories_exposed_with_icons(self, collection):
        # O ícone é o do cadastro (``metadata.icon``, nome Lucide), não um palpite
        # pelo ``ref`` (#3253).
        collection.metadata = {**(collection.metadata or {}), "icon": "wheat"}
        collection.save(update_fields=["metadata"])
        proj = build_catalog(channel_ref="web")
        assert proj.categories
        pao_cat = next((c for c in proj.categories if c.ref == "paes"), None)
        assert pao_cat is not None
        assert pao_cat.name == "Pães"
        assert pao_cat.icon == "wheat"
        assert pao_cat.url == "/menu#paes"

    def test_category_without_icon_in_the_cadastro_has_none(self, collection):
        collection.metadata = {k: v for k, v in (collection.metadata or {}).items() if k != "icon"}
        collection.save(update_fields=["metadata"])
        proj = build_catalog(channel_ref="web")
        pao_cat = next(c for c in proj.categories if c.ref == "paes")
        # Sem ícone no cadastro, vazio: a tela escolhe o padrão dela.
        assert pao_cat.icon == ""


# ──────────────────────────────────────────────────────────────────────
# Item projection fields
# ──────────────────────────────────────────────────────────────────────


class TestCatalogItemProjection:
    def test_item_shape_fields(self, listing, collection, collection_item, product):
        _publish_on_listing(listing, product)
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.sku == product.sku
        assert item.slug == product.sku
        assert item.name == "Pão Francês"
        assert item.quote.final_unit_price_q == 80
        assert item.quote.list_unit_price_q == 80
        assert item.quote.adjustments == ()
        assert item.unit_weight_label is None
        assert item.category == "paes"
        # Builder should return the item even when stock was never seeded.
        assert item.availability_label  # pt-BR label always present

    def test_item_projects_unit_weight_label(self, listing, collection, collection_item, product):
        product.unit_weight_g = 100
        product.save(update_fields=["unit_weight_g"])
        _publish_on_listing(listing, product)

        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)

        assert item is not None
        assert item.unit_weight_label == "peça de ~100 g"

    def test_item_search_terms_include_remote_purchase_facts(
        self, listing, collection, collection_item, product,
    ):
        from shopman.storefront.services.catalog import search_index

        product.ingredients_text = "Farinha de trigo, água, fermento natural, sal."
        attributes.set(product, "alergenos", ["glúten"], save=False)
        attributes.set(product, "dieta", ["100% vegetal"], save=False)
        product.save(update_fields=["ingredients_text", "metadata"])
        _publish_on_listing(listing, product)

        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert "fermento natural" in " ".join(item.search_terms)
        assert "glúten" in item.search_terms
        assert "100% vegetal" in item.search_terms

        record = next(r for r in search_index(proj) if r["sku"] == product.sku)
        assert "fermento natural" in " ".join(record["terms"])
        assert "100% vegetal" in record["terms"]

    def test_available_when_stock_seeded(self, listing, collection, collection_item, product):
        _publish_on_listing(listing, product)
        _seed_stock(product.sku, Decimal("50"))
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.availability is Availability.AVAILABLE
        assert item.availability_label == "Disponível"
        assert item.can_add_to_cart is True

    def test_low_stock_when_under_threshold(
        self, listing, collection, collection_item, product,
    ):
        _publish_on_listing(listing, product)
        _seed_stock(product.sku, DEFAULT_LOW_STOCK_THRESHOLD - Decimal("1"))
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.availability is Availability.LOW_STOCK
        assert item.availability_label == "Últimas unidades"
        assert item.can_add_to_cart is True

    def test_unsellable_product_is_unavailable(self, listing, product_unavailable):
        _publish_on_listing(listing, product_unavailable)
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product_unavailable.sku)
        assert item is not None
        assert item.availability is Availability.UNAVAILABLE
        assert item.availability_label == "Não disponível agora"
        assert item.can_add_to_cart is False

    def test_unpublished_product_is_hidden(self, listing, product_unpublished):
        # Even if we try to attach it to the listing, is_published=False on the
        # Product excludes it.
        _publish_on_listing(listing, product_unpublished)
        proj = build_catalog(channel_ref="web")
        skus = {item.sku for item in proj.items}
        assert product_unpublished.sku not in skus

    def test_listing_price_wins_over_base_price(
        self, listing, collection, collection_item, product, listing_item,
    ):
        # listing_item fixture is priced at 90, while product.base_price_q is 80.
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.quote.final_unit_price_q == 90


# ──────────────────────────────────────────────────────────────────────
# Sections / grouping
# ──────────────────────────────────────────────────────────────────────


class TestSections:
    def test_sections_grouped_by_collection(
        self, listing, collection, collection_item, product,
    ):
        _publish_on_listing(listing, product)
        proj = build_catalog(channel_ref="web")
        assert len(proj.sections) >= 1
        pao_section = next(
            (s for s in proj.sections if s.category and s.category.ref == "paes"),
            None,
        )
        assert pao_section is not None
        assert product.sku in pao_section.skus

    def test_uncategorized_section(self, listing, croissant):
        # croissant exists but is not attached to any collection.
        _publish_on_listing(listing, croissant)
        proj = build_catalog(channel_ref="web")
        uncat = next((s for s in proj.sections if s.category is None), None)
        assert uncat is not None
        assert croissant.sku in uncat.skus

    def test_collection_filter_isolates_section(
        self, listing, collection, collection_item, product, croissant,
    ):
        _publish_on_listing(listing, product)
        _publish_on_listing(listing, croissant)
        proj = build_catalog(channel_ref="web", collection_ref="paes")
        assert proj.active_category_ref == "paes"
        assert len(proj.sections) == 1
        section = proj.sections[0]
        assert section.category is not None
        assert section.category.ref == "paes"
        skus = set(section.skus)
        assert product.sku in skus
        assert croissant.sku not in skus  # croissant is uncategorized

    def test_sections_carry_skus_and_every_section_sku_has_a_card_in_items(
        self, listing, collection, collection_item, product, croissant, monkeypatch,
    ):
        """P5: a seção diz QUAIS cards mostra; o card mora uma vez só, em ``items``.

        A superfície resolve o SKU pelo índice de ``items``. A dinâmica pode
        resolver SKU que não está no cardápio (fora da listagem do canal): ele
        não entra na seção, para nenhuma seção apontar para um card que a tela
        não acha. E nenhuma seção carrega card inteiro no payload.
        """
        from shopman.shop import dynamic_collections as dyn
        from shopman.shop.models import Shop
        from shopman.storefront.api.projections import projection_data

        _publish_on_listing(listing, product)
        _publish_on_listing(listing, croissant)

        class _Destaque:
            meta = dyn.DynamicCollectionMeta(
                ref="destaque-teste", label="Destaque", icon="star", description="",
            )

            def resolve(self, channel_ref, limit=20):
                return [croissant.sku, "SKU-FORA-DO-CARDAPIO", product.sku]

        monkeypatch.setitem(dyn._registry, "destaque-teste", _Destaque())
        shop = Shop.load() or Shop.objects.create(name="Padaria Teste")
        shop.defaults = {**(shop.defaults or {}), "menu": {"dynamic_collections": ["destaque-teste"]}}
        shop.save()

        proj = build_catalog(channel_ref="web")
        dynamic = next(s for s in proj.sections if s.is_dynamic)
        # Ordem da dinâmica preservada; o SKU sem card fica de fora.
        assert dynamic.skus == (croissant.sku, product.sku)

        item_skus = {item.sku for item in proj.items}
        for section in proj.sections:
            assert section.skus, section.ref
            assert set(section.skus) <= item_skus, section.ref

        data = projection_data(proj)
        for section in data["sections"]:
            assert "items" not in section
            assert all(isinstance(sku, str) for sku in section["skus"])


# ──────────────────────────────────────────────────────────────────────
# Promotions
# ──────────────────────────────────────────────────────────────────────


class TestPromotions:
    def test_active_auto_promotion_marks_item(
        self, listing, collection, collection_item, product,
    ):
        _publish_on_listing(listing, product)
        now = timezone.now()
        Promotion.objects.create(
            ref="testao-20-off",
            name="Testão 20% OFF",
            type="percent",
            value=20,
            skus=[product.sku],
            is_active=True,
            valid_from=now - timedelta(hours=1),
            valid_until=now + timedelta(hours=1),
        )

        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.quote.adjustments
        assert item.quote.list_unit_price_q == 80
        assert item.quote.final_unit_price_q == 64  # 80 - 20%
        assert item.quote.adjustments[0].badge_label


class TestVitrineCartPriceParity:
    """The menu card and the cart must price a SKU identically — both resolve
    through the same ``contextual_price`` path. Guards against the
    ``product_cards`` divergence (promo via private Core methods) returning.
    """

    def test_promo_price_matches_between_vitrine_and_cart(
        self, client, channel, listing, collection, collection_item, product,
    ):
        from shopman.shop.projections.cart import build_cart as build_cart_data
        from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
        from shopman.storefront.presentation import build_catalog_items_for_skus

        _publish_on_listing(listing, product)
        now = timezone.now()
        Promotion.objects.create(
            ref="parity-25-off",
            name="Parity 25% OFF",
            type="percent",
            value=25,
            skus=[product.sku],
            is_active=True,
            valid_from=now - timedelta(hours=1),
            valid_until=now + timedelta(hours=1),
        )

        # Add the promo SKU to a real cart and resolve both reads.
        client.put(
            f"/api/v1/cart/skus/{product.sku}/",
            data=json.dumps({"qty": 1}),
            content_type="application/json",
        )
        cart = build_cart_data(client.session.get("cart_session_key"), STOREFRONT_CHANNEL_REF)
        cart_line = next(line for line in cart.lines if line.sku == product.sku)

        vitrine = build_catalog_items_for_skus(
            [product.sku], channel_ref=STOREFRONT_CHANNEL_REF,
        )[0]

        # 80 - 25% = 60, identical on both surfaces.
        assert vitrine.quote.adjustments
        assert vitrine.quote.final_unit_price_q == 60
        assert cart_line.unit_price_q == vitrine.quote.final_unit_price_q


# ──────────────────────────────────────────────────────────────────────
# Multiple items
# ──────────────────────────────────────────────────────────────────────


class TestCartAnnotation:
    """`qty_in_cart` should mirror the open cart when a request is passed."""

    def test_qty_in_cart_zero_without_request(
        self, listing, collection, collection_item, product,
    ):
        _publish_on_listing(listing, product)
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.qty_in_cart == 0

    def test_qty_in_cart_zero_when_cart_empty(
        self, listing, collection, collection_item, product,
    ):
        from django.test import RequestFactory

        _publish_on_listing(listing, product)
        rf = RequestFactory()
        request = rf.get("/menu/")
        from django.contrib.sessions.backends.db import SessionStore
        request.session = SessionStore()  # type: ignore[attr-defined]

        proj = build_catalog(channel_ref="web", request=request)
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.qty_in_cart == 0

    def test_qty_in_cart_reflects_cart_session(
        self, listing, collection, collection_item, cart_session, product,
    ):
        """After /cart/set-qty/ puts 2 units in the session, the projection
        should report ``qty_in_cart == 2`` for that SKU."""
        from django.test import RequestFactory

        rf = RequestFactory()
        request = rf.get("/menu/")
        request.session = cart_session.session  # type: ignore[attr-defined]

        proj = build_catalog(channel_ref="web", request=request)
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.qty_in_cart == 2

    def test_qty_in_cart_zero_for_other_skus(
        self, listing, collection, collection_item, cart_session, product, croissant,
    ):
        from django.test import RequestFactory

        _publish_on_listing(listing, croissant)

        rf = RequestFactory()
        request = rf.get("/menu/")
        request.session = cart_session.session  # type: ignore[attr-defined]

        proj = build_catalog(channel_ref="web", request=request)
        other = _find_item(proj, croissant.sku)
        assert other is not None
        assert other.qty_in_cart == 0


class TestMultipleItemsInCollection:
    def test_multiple_products_order_and_price(
        self, listing, collection, collection_item, product,
    ):
        _publish_on_listing(listing, product)
        second = Product.objects.create(
            sku="PAO-DE-QUEIJO",
            name="Pão de Queijo",
            base_price_q=350,
            is_published=True,
            is_sellable=True,
        )
        CollectionItem.objects.create(
            collection=collection, product=second, sort_order=2,
        )
        _publish_on_listing(listing, second)

        proj = build_catalog(channel_ref="web")
        pao_section = next(
            (s for s in proj.sections if s.category and s.category.ref == "paes"),
            None,
        )
        assert pao_section is not None
        skus = list(pao_section.skus)
        assert product.sku in skus
        assert second.sku in skus
        second_item = _find_item(proj, second.sku)
        assert second_item is not None
        assert second_item.quote.final_unit_price_q == 350


class TestAvailabilityNotifiability:
    """WP-2: distinguir, dentro de UNAVAILABLE, pausado vs esgotado-de-verdade.

    Patcha a disponibilidade bruta (motor) para exercitar os 3 casos sem semear
    estados físicos de estoque.
    """

    def _product(self, sku, *, sellable=True):
        return Product.objects.create(
            sku=sku, name="Pão Teste", base_price_q=500,
            is_published=True, is_sellable=sellable,
        )

    def _build(self, sku, raw_avail, channel):
        from unittest.mock import patch

        from shopman.storefront.presentation.catalog import build_catalog_items_for_skus
        # Toda leitura do Stockman diz se o ledger conhece o SKU; estes casos
        # são todos de SKU rastreado (sem ledger tem caso próprio na promessa).
        raw_avail = {"is_tracked": True, **raw_avail}
        with patch(
            "shopman.storefront.presentation.catalog._batch_availability",
            return_value={sku: raw_avail},
        ):
            return build_catalog_items_for_skus([sku], channel_ref=channel.ref)[0]

    def test_available_is_not_paused_nor_notifiable(self, channel):
        self._product("NOTIF-AV")
        item = self._build("NOTIF-AV", {"availability_policy": "demand_ok"}, channel)
        assert item.availability == Availability.AVAILABLE
        assert item.is_paused is False
        assert item.is_notifiable is False

    def test_paused_is_paused_but_not_notifiable(self, channel):
        self._product("NOTIF-PA")
        item = self._build("NOTIF-PA", {"is_tracked": True, "is_paused": True}, channel)
        assert item.availability == Availability.UNAVAILABLE
        assert item.is_paused is True
        assert item.is_notifiable is False

    def test_true_stockout_is_notifiable(self, channel):
        self._product("NOTIF-SO")
        item = self._build(
            "NOTIF-SO",
            {"is_tracked": True, "availability_policy": "planned_ok", "total_promisable": Decimal("0"), "is_planned": False},
            channel,
        )
        assert item.availability == Availability.UNAVAILABLE
        assert item.is_paused is False
        assert item.is_notifiable is True

    def test_planned_batch_card_uses_the_known_queue_capacity(self, channel):
        """A quantidade planejada é o teto honesto da fila, nunca ilimitada."""
        self._product("NOTIF-PLANNED")
        item = self._build(
            "NOTIF-PLANNED",
            {
            "is_tracked": True,
                "availability_policy": "planned_ok",
                "total_promisable": Decimal("10"),
                "ready_physical": Decimal("0"),
                "is_planned": True,
            },
            channel,
        )
        assert item.availability == Availability.PLANNED_OK
        assert item.can_add_to_cart is True
        assert item.available_qty == 10

    def test_fully_reserved_planned_batch_is_not_orderable(self, channel):
        self._product("NOTIF-PLANNED-FULL")
        item = self._build(
            "NOTIF-PLANNED-FULL",
            {
            "is_tracked": True,
                "availability_policy": "planned_ok",
                "total_promisable": Decimal("0"),
                "ready_physical": Decimal("0"),
                "is_planned": True,
            },
            channel,
        )
        assert item.availability == Availability.UNAVAILABLE
        assert item.can_add_to_cart is False
        assert item.available_qty == 0

    def test_fully_held_ready_stock_does_not_mask_a_future_only_offer(self, channel):
        self._product("NOTIF-READY-HELD")
        item = self._build(
            "NOTIF-READY-HELD",
            {
            "is_tracked": True,
                "availability_policy": "planned_ok",
                "total_promisable": Decimal("10"),
                "available": Decimal("0"),
                "ready_physical": Decimal("5"),
                "is_planned": True,
            },
            channel,
        )
        assert item.availability == Availability.PLANNED_OK
        assert item.available_qty == 10

    def test_bundle_with_ready_capacity_is_available_even_with_a_future_plan(self):
        from shopman.shop.projections import catalog_context

        raw = catalog_context.bundle_availability_from_components(
            [
                (
                    Decimal("1"),
                    {
                        "availability_policy": "planned_ok",
                        "total_promisable": Decimal("15"),
                        "available": Decimal("5"),
                        "ready_physical": Decimal("5"),
                        "is_planned": True,
                        "is_tracked": True,
                    },
                )
            ]
        )

        assert raw is not None
        resolved = catalog_context.basic_availability(
            raw,
            is_sellable=True,
            low_stock_threshold=DEFAULT_LOW_STOCK_THRESHOLD,
        )
        assert raw["available"] == Decimal("5")
        assert resolved.status == "available"

    def test_not_sellable_is_not_notifiable(self, channel):
        self._product("NOTIF-NS", sellable=False)
        item = self._build(
            "NOTIF-NS",
            {"is_tracked": True, "availability_policy": "planned_ok", "total_promisable": Decimal("0")},
            channel,
        )
        assert item.is_notifiable is False

    def test_listing_paused_is_unavailable_even_with_stock(self, channel, listing):
        product = self._product("NOTIF-LISTING-PA")
        ListingItem.objects.create(
            listing=listing,
            product=product,
            price_q=product.base_price_q,
            is_published=True,
            is_sellable=False,
        )
        item = self._build(
            product.sku,
            {
            "is_tracked": True,
                "availability_policy": "planned_ok",
                "total_promisable": Decimal("50"),
                "is_planned": False,
            },
            channel,
        )
        assert item.availability == Availability.UNAVAILABLE
        assert item.can_add_to_cart is False
        assert item.is_paused is True
        assert item.is_notifiable is False

    def test_own_hold_does_not_make_the_card_lie(self, cart_session, channel, product):
        """Quem tem as últimas unidades na sacola continua vendo o card vendável.

        ``total_promisable`` já desconta o hold da PRÓPRIA sessão, então o card do
        cardápio dizia "Não disponível agora" (com sino "Me avise") para o SKU que a pessoa
        acabou de reservar — enquanto PDP e sacola, que corrigem o hold próprio,
        diziam o contrário sobre o mesmo SKU no mesmo segundo. Pior: o stepper com
        "2" era SUBSTITUÍDO pelo sino, e não dava para diminuir a partir do card.
        """
        from unittest.mock import patch

        from django.test import RequestFactory

        from shopman.storefront.presentation.catalog import build_catalog_items_for_skus

        request = RequestFactory().get("/menu/")
        request.session = cart_session.session  # type: ignore[attr-defined]

        raw = {
            "availability_policy": "planned_ok",
            "total_promisable": Decimal("0"),  # zerado PELO hold desta sessão
            "is_planned": False,
            "is_tracked": True,
        }
        with patch(
            "shopman.storefront.presentation.catalog._batch_availability",
            return_value={product.sku: raw},
        ):
            item = build_catalog_items_for_skus(
                [product.sku], channel_ref=channel.ref, request=request,
            )[0]

        assert item.qty_in_cart == 2
        # Com as 2 unidades devolvidas, o card volta a ser vendável (aqui LOW_STOCK,
        # que é a leitura honesta de "restam 2") — o que não pode é UNAVAILABLE.
        assert item.availability != Availability.UNAVAILABLE
        assert item.can_add_to_cart is True
        assert item.is_notifiable is False
        # O teto do stepper volta somado, senão o "+" trava em 0 com 2 na sacola.
        assert item.available_qty == 2


class TestAdHocSkuCardsRespectTheChannelGate:
    """Favoritos, cross-sell e trilhos da home montam cards a partir de uma lista
    explícita de SKUs — e escapavam do portão do canal que o cardápio aplica.

    Um SKU que nunca foi para a vitrine (ou que foi OCULTO nela) nascia com card,
    preço e "Adicionar" ativo; o toque caía na PDP em 404 e o add falhava.
    """

    def _product(self, sku):
        return Product.objects.create(
            sku=sku, name="Pão Teste", base_price_q=500,
            is_published=True, is_sellable=True,
        )

    def _cards(self, sku, channel):
        from shopman.storefront.presentation.catalog import build_catalog_items_for_skus

        return build_catalog_items_for_skus([sku], channel_ref=channel.ref)

    def test_sku_absent_from_the_listing_does_not_become_a_card(self, channel, listing):
        product = self._product("ADHOC-ABSENT")
        assert self._cards(product.sku, channel) == ()

    def test_sku_hidden_in_the_listing_does_not_become_a_card(self, channel, listing):
        product = self._product("ADHOC-HIDDEN")
        ListingItem.objects.create(
            listing=listing, product=product, price_q=product.base_price_q,
            is_published=False, is_sellable=True,
        )
        assert self._cards(product.sku, channel) == ()

    def test_paused_sku_still_becomes_a_card(self, channel, listing):
        """Pausar não é ocultar: o item continua na vitrine, dizendo "Não disponível agora"."""
        product = self._product("ADHOC-PAUSED")
        ListingItem.objects.create(
            listing=listing, product=product, price_q=product.base_price_q,
            is_published=True, is_sellable=False,
        )
        items = self._cards(product.sku, channel)

        assert len(items) == 1
        assert items[0].availability == Availability.UNAVAILABLE
        assert items[0].is_paused is True

    def test_channel_without_a_listing_keeps_working(self, channel):
        """Canal interno/fallback (ex.: PDV) não tem Listing — nada é filtrado."""
        product = self._product("ADHOC-NO-LISTING")
        assert len(self._cards(product.sku, channel)) == 1


class TestChoiceGroup:
    """``choice_group`` vem de ``Product.metadata["choice_group"]`` (dado do Admin).

    A projeção NÃO funde os itens: cada um segue inteiro, com preço e
    disponibilidade próprios; quem junta no cartão é a superfície.
    """

    def test_item_exposes_the_group_name_normalized(self, listing, product):
        product.metadata = {"choice_group": "  Chás   da casa "}
        product.save(update_fields=["metadata"])
        _publish_on_listing(listing, product)
        item = _find_item(build_catalog(channel_ref="web"), product.sku)
        assert item is not None
        assert item.choice_group == "Chás da casa"

    def test_item_without_group_stays_alone(self, listing, product):
        _publish_on_listing(listing, product)
        item = _find_item(build_catalog(channel_ref="web"), product.sku)
        assert item is not None
        assert item.choice_group is None

    def test_malformed_group_is_ignored(self, listing, product):
        product.metadata = {"choice_group": ["Chás"]}
        product.save(update_fields=["metadata"])
        _publish_on_listing(listing, product)
        item = _find_item(build_catalog(channel_ref="web"), product.sku)
        assert item is not None
        assert item.choice_group is None

    def test_group_travels_in_the_continuum_structure(self, listing, product):
        from shopman.storefront.api.projections import projection_data
        from shopman.storefront.continuum import catalog_structure_state_from_projection

        product.metadata = {"choice_group": "Chás da casa"}
        product.save(update_fields=["metadata"])
        _publish_on_listing(listing, product)
        state = catalog_structure_state_from_projection(
            projection_data(build_catalog(channel_ref="web")),
        )
        assert state["items"][product.sku]["choice_group"] == "Chás da casa"


class TestCategoryPresentation:
    """``category_color``/``category_icon`` vêm da coleção PRIMÁRIA do produto.

    É o contrato do card-fallback de produto sem foto (fundo na cor da
    categoria + ícone Lucide + SKU). Coleção não-primária não veste o card.
    """

    def test_item_exposes_primary_collection_color_and_icon(
        self, listing, collection, product,
    ):
        collection.metadata = {"color": "#B49B7F", "icon": "wheat"}
        collection.save()
        CollectionItem.objects.create(
            collection=collection, product=product, sort_order=1, is_primary=True,
        )
        _publish_on_listing(listing, product)
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.category_color == "#B49B7F"
        assert item.category_icon == "wheat"

    def test_non_primary_collection_does_not_dress_the_card(
        self, listing, collection, collection_item, product,
    ):
        # A fixture ``collection_item`` NÃO é primária: mesmo com metadata na
        # coleção, o card não herda cor/ícone de uma membership secundária.
        collection.metadata = {"color": "#B49B7F", "icon": "wheat"}
        collection.save()
        _publish_on_listing(listing, product)
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.category_color is None
        assert item.category_icon is None

    def test_primary_collection_without_metadata_yields_none(
        self, listing, collection, product,
    ):
        CollectionItem.objects.create(
            collection=collection, product=product, sort_order=1, is_primary=True,
        )
        _publish_on_listing(listing, product)
        proj = build_catalog(channel_ref="web")
        item = _find_item(proj, product.sku)
        assert item is not None
        assert item.category_color is None
        assert item.category_icon is None
