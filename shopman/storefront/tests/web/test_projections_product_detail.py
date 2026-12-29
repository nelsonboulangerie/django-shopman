"""Unit tests for shopman.shop.projections.product_detail.

Reuses the storefront web fixtures (collection, listing, product, etc.)
from ``tests/web/conftest.py``. Mirrors the CatalogProjection tests: the
PDP builder shares the same listing + availability assumptions.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.offerman.models import ListingItem, Product

from shopman.shop.models import Promotion
from shopman.shop.projections.types import Availability
from shopman.shop.services import attributes
from shopman.storefront.presentation import build_product_detail
from shopman.storefront.presentation.product_detail import (
    AllergenInfoProjection,
    ConservationInfoProjection,
    ProductDetailProjection,
    build_product_recommendations,
)

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


DEFAULT_LOW_STOCK_THRESHOLD = Decimal("5")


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
        target_date=date.today(),
        reason="pdp projection test seed",
    )


def _publish_on_listing(listing, product: Product, price_q: int | None = None) -> None:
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
# Basic shape
# ──────────────────────────────────────────────────────────────────────


class TestBuildProductDetailShape:
    def test_returns_none_for_unknown_sku(self):
        assert build_product_detail(sku="does-not-exist", channel_ref="web") is None

    def test_returns_none_for_unpublished_product(self, product_unpublished):
        assert build_product_detail(sku=product_unpublished.sku, channel_ref="web") is None

    def test_basic_shape(self, listing, collection, collection_item, product):
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert isinstance(proj, ProductDetailProjection)
        assert proj.sku == product.sku
        assert proj.slug == product.sku
        assert proj.name == "Pão Francês"
        assert proj.quote.final_unit_price_q == 80
        assert proj.quote.list_unit_price_q == 80
        assert proj.quote.adjustments == ()
        assert proj.max_qty == 999
        assert proj.is_bundle is False
        assert proj.components == ()

    def test_commercial_identity_comes_from_the_catalog(self, listing, product):
        """Marca/GTIN/MPN são os do Catálogo do Gestor — a mesma fonte do feed Google/Meta."""
        product.metadata = {"social": {
            "brand": "St. Dalfour", "gtin": "4006381333931", "mpn": "SD-MINI", "condition": "new",
        }}
        product.save()
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert (proj.brand, proj.gtin, proj.mpn, proj.item_condition) == (
            "St. Dalfour", "4006381333931", "SD-MINI", "new",
        )

    def test_commercial_identity_not_informed_stays_empty(self, listing, product):
        """Sem marca no Catálogo a PDP não supõe a da loja: a casa também revende."""
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert (proj.brand, proj.gtin, proj.mpn) == ("", "", "")
        assert proj.item_condition == "new"

    def test_projection_is_immutable(self, listing, collection, collection_item, product):
        from dataclasses import FrozenInstanceError

        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        with pytest.raises(FrozenInstanceError):
            proj.name = "x"  # type: ignore[misc]

    def test_listing_price_wins_over_base(self, listing, product, listing_item):
        # listing_item fixture seeds price_q=90
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.quote.final_unit_price_q == 90

    def test_breadcrumb_category_is_first_collection(
        self, listing, collection, collection_item, product,
    ):
        _publish_on_listing(listing, product)
        collection.metadata = {**(collection.metadata or {}), "icon": "wheat"}
        collection.save(update_fields=["metadata"])
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.breadcrumb_category is not None
        assert proj.breadcrumb_category.ref == "paes"
        assert proj.breadcrumb_category.name == "Pães"
        # O ícone do cadastro (``metadata.icon``), não um palpite pelo ``ref`` (#3253).
        assert proj.breadcrumb_category.icon == "wheat"
        assert proj.breadcrumb_category.url == "/menu#paes"

    def test_pdp_exposes_primary_collection_color_and_icon(
        self, listing, collection, product,
    ):
        """Cor + ícone da coleção PRIMÁRIA vestem o hero-fallback da PDP sem foto."""
        from shopman.offerman.models import CollectionItem

        collection.metadata = {"color": "#B49B7F", "icon": "wheat"}
        collection.save()
        CollectionItem.objects.create(
            collection=collection, product=product, sort_order=1, is_primary=True,
        )
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.category_color == "#B49B7F"
        assert proj.category_icon == "wheat"

    def test_pdp_without_primary_collection_has_no_category_dressing(
        self, listing, collection, collection_item, product,
    ):
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.category_color is None
        assert proj.category_icon is None


# ──────────────────────────────────────────────────────────────────────
# Availability
# ──────────────────────────────────────────────────────────────────────


class TestAvailability:
    def test_available_when_stock_seeded(self, listing, product):
        _publish_on_listing(listing, product)
        _seed_stock(product.sku, Decimal("50"))
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.availability is Availability.AVAILABLE
        assert proj.availability_label == "Disponível"
        assert proj.can_add_to_cart is True
        assert proj.available_qty == 50

    def test_low_stock_under_threshold(self, listing, product):
        _publish_on_listing(listing, product)
        # O limiar é a % do SKU sobre o dia dele (#3376): 100% de 4 = 4.
        product.metadata = {**(product.metadata or {}), "running_low_percent": 100}
        product.save(update_fields=["metadata"])
        _seed_stock(product.sku, DEFAULT_LOW_STOCK_THRESHOLD - Decimal("1"))
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.availability is Availability.LOW_STOCK
        assert proj.can_add_to_cart is True

    def test_channel_paused_renders_the_page_as_unavailable(self, listing, product):
        """Pausar não é ocultar: o item continua na vitrine e continua tendo PDP.

        Enquanto o portão do canal exigia ``is_sellable``, o card do cardápio
        (que mostra o pausado como "Não disponível agora", de propósito) linkava para uma
        PDP que devolvia 404 no toque.
        """
        ListingItem.objects.create(
            listing=listing,
            product=product,
            price_q=product.base_price_q,
            is_published=True,
            is_sellable=False,
        )
        _seed_stock(product.sku, Decimal("50"))

        proj = build_product_detail(sku=product.sku, channel_ref="web")

        assert proj is not None, "pausado no canal não pode virar 404"
        assert proj.availability is Availability.UNAVAILABLE
        assert proj.can_add_to_cart is False
        assert proj.is_paused is True
        # Pausa é decisão do operador — nem aqui vira promessa de volta.
        assert proj.is_notifiable is False

    def test_hidden_in_channel_is_a_404(self, listing, product):
        """Ocultar (o antigo "despublicar") É o eixo do sumiço."""
        ListingItem.objects.create(
            listing=listing,
            product=product,
            price_q=product.base_price_q,
            is_published=False,
            is_sellable=True,
        )

        assert build_product_detail(sku=product.sku, channel_ref="web") is None

    def test_absent_from_the_channel_is_a_404(self, listing, product):
        """Sem linha no listing, o produto nunca foi para esta vitrine."""
        assert build_product_detail(sku=product.sku, channel_ref="web") is None

    def test_unsellable_product_is_unavailable(self, listing, product_unavailable):
        _publish_on_listing(listing, product_unavailable)
        proj = build_product_detail(
            sku=product_unavailable.sku, channel_ref="web",
        )
        assert proj is not None
        assert proj.availability is Availability.UNAVAILABLE
        assert proj.can_add_to_cart is False

    def test_demand_ok_has_no_stepper_ceiling(self, listing, product):
        """``demand_ok`` promete pela demanda, não pela prateleira: teto é None.

        Lendo ``total_promisable`` cru, a PDP projetava ``available_qty: 0`` num
        item "Disponível" e adicionável — e o "+" morria no primeiro toque com
        "Só temos 0 disponíveis". O card já guardava contra isso; a PDP não.
        """
        from unittest.mock import patch

        _publish_on_listing(listing, product)
        raw = {"is_tracked": True, "availability_policy": "demand_ok", "total_promisable": Decimal("0")}
        with patch(
            "shopman.storefront.presentation.product_detail._availability",
            return_value=raw,
        ):
            proj = build_product_detail(sku=product.sku, channel_ref="web")

        assert proj is not None
        assert proj.availability is Availability.AVAILABLE
        assert proj.can_add_to_cart is True
        assert proj.available_qty is None

    def test_planned_batch_uses_the_known_queue_capacity(self, listing, product):
        """Encomenda: o plano informa quantas unidades ainda cabem na fila."""
        from unittest.mock import patch

        _publish_on_listing(listing, product)
        raw = {
            "is_tracked": True,
            "availability_policy": "planned_ok",
            "total_promisable": Decimal("10"),
            "ready_physical": Decimal("0"),
            "is_planned": True,
        }
        with patch(
            "shopman.storefront.presentation.product_detail._availability",
            return_value=raw,
        ):
            proj = build_product_detail(sku=product.sku, channel_ref="web")

        assert proj is not None
        assert proj.availability is Availability.PLANNED_OK
        assert proj.can_add_to_cart is True
        assert proj.available_qty == 10


# ──────────────────────────────────────────────────────────────────────
# Promotions
# ──────────────────────────────────────────────────────────────────────


class TestPromotions:
    def test_active_auto_promotion_reflected(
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
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.quote.adjustments
        assert proj.quote.list_unit_price_q == 80
        assert proj.quote.final_unit_price_q == 64  # 80 - 20%
        assert proj.quote.adjustments[0].badge_label


# ──────────────────────────────────────────────────────────────────────
# Allergens / Conservation
# ──────────────────────────────────────────────────────────────────────


class TestCartAnnotation:
    """``qty_in_cart`` should mirror the visitor's open cart for the PDP SKU."""

    def test_qty_in_cart_zero_without_request(self, listing, product):
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.qty_in_cart == 0

    def test_qty_in_cart_reflects_cart_session(
        self, listing, collection, collection_item, cart_session, product,
    ):
        from django.test import RequestFactory

        rf = RequestFactory()
        request = rf.get(f"/produto/{product.sku}/")
        request.session = cart_session.session  # type: ignore[attr-defined]

        proj = build_product_detail(
            sku=product.sku, channel_ref="web", request=request,
        )
        assert proj is not None
        assert proj.qty_in_cart == 2


class TestAllergenAndConservation:
    def test_allergen_panel_populated_from_the_registry(self, listing, product):
        attributes.set(product, "alergenos", ["glúten", "leite"], save=False)
        attributes.set(product, "dieta", ["100% vegetal"], save=False)
        attributes.set(product, "porcoes", "2 pessoas")
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert isinstance(proj.allergen, AllergenInfoProjection)
        assert proj.allergen.allergens == ("glúten", "leite")
        assert proj.allergen.dietary_info == ("100% vegetal",)
        assert proj.allergen.serves == "2 pessoas"
        assert proj.allergen.has_any is True

    def test_gallery_populated_from_metadata(self, listing, product):
        product.metadata = {
            "gallery": [
                "https://menu.example/img/products/ct2.webp",
                "",
                42,
            ],
        }
        product.save()
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        # Vazios caem; valores não-string são coagidos (a projection não julga).
        assert proj.gallery == ("https://menu.example/img/products/ct2.webp", "42")

    def test_gallery_empty_when_metadata_absent_or_malformed(self, listing, product):
        product.metadata = {"gallery": "not-a-list"}
        product.save()
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.gallery == ()

    def test_purchase_measurements_from_the_registry(self, listing, product):
        product.unit_weight_g = 400
        # `approx_dimensions` segue chave do catálogo; a porção é atributo.
        product.metadata = {"approx_dimensions": "aprox. 24 x 12 x 10 cm"}
        attributes.set(product, "porcoes", "2 a 4 pessoas", save=False)
        product.save()
        _publish_on_listing(listing, product)

        proj = build_product_detail(sku=product.sku, channel_ref="web")

        assert proj is not None
        assert proj.unit_weight_label == "peça de ~400 g"
        assert proj.approx_dimensions_label == "aprox. 24 x 12 x 10 cm"
        assert proj.allergen is not None
        assert proj.allergen.serves == "2 a 4 pessoas"

    def test_the_made_to_order_promise_reaches_the_product_page(self, listing, product):
        """O selo vive na FICHA, que é onde se decide — e onde os atributos
        constantes já moram (alérgenos, restrições, peso, medidas).

        Ele não foi para o selo do card do cardápio de propósito: lá o slot é de
        exceção ("Últimas unidades", "Lista de espera", "Pausado"), e a regra
        está escrita em `menu.ts` — *"Badge só quando informa: disponível é o
        estado default e não ganha selo."* Esta frase é constante e vale para ~1
        em cada 4 produtos da casa.
        """
        product.metadata = {"made_to_order": True}
        product.save()
        _publish_on_listing(listing, product)

        proj = build_product_detail(sku=product.sku, channel_ref="web")

        assert proj is not None
        assert proj.is_made_to_order is True
        assert proj.made_to_order_label == "Preparado na hora"

    def test_a_product_the_house_did_not_declare_carries_no_promise(self, listing, product):
        """A contraprova, e ela é o ponto inteiro do desenho.

        O selo já foi deduzido de ``availability_policy == "demand_ok"``, que é
        conferência de ESTOQUE. Um pão marcado assim por razão de saldo ganhava
        uma promessa que ninguém tinha feito. Quem declara é a casa, e só ela.
        """
        from shopman.offerman.models import AvailabilityPolicy

        product.availability_policy = AvailabilityPolicy.DEMAND_OK
        product.metadata = {}
        product.save()
        _publish_on_listing(listing, product)

        proj = build_product_detail(sku=product.sku, channel_ref="web")

        assert proj is not None
        assert proj.is_made_to_order is False
        assert proj.made_to_order_label == ""

    def test_allergen_is_none_when_metadata_empty(self, listing, product):
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.allergen is None

    def test_conservation_panel_same_day(self, listing, product):
        product.shelf_life_days = 0
        product.storage_tip = "Consumir fresco."
        product.unit_weight_g = 150
        product.save()
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert isinstance(proj.conservation, ConservationInfoProjection)
        assert proj.conservation.shelf_life_label == "Melhor consumido no mesmo dia"
        assert proj.conservation.storage_tip == "Consumir fresco."
        assert proj.unit_weight_label == "peça de ~150 g"

    def test_conservation_plural_days(self, listing, product):
        product.shelf_life_days = 3
        product.save()
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.conservation is not None
        assert proj.conservation.shelf_life_label == "Conserva bem por 3 dias"

    def test_conservation_none_when_empty(self, listing, product):
        _publish_on_listing(listing, product)
        proj = build_product_detail(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.conservation is None


class TestCrossSell:
    """"Você também pode gostar" — lateral discovery via shared keywords,
    rendered with the canonical catalog card (one card shape)."""

    def test_cross_sell_surfaces_keyword_relatives(self, listing, product, croissant):
        _publish_on_listing(listing, product)
        _publish_on_listing(listing, croissant)
        product.keywords.add("fermentação natural")
        croissant.keywords.add("fermentação natural")

        proj = build_product_recommendations(sku=product.sku, channel_ref="web")
        assert proj is not None
        cross_sell_skus = {item.sku for item in proj.items}
        assert croissant.sku in cross_sell_skus
        assert product.sku not in cross_sell_skus  # never recommends itself
        # Título via registro omotenashi (PRODUCT_CROSS_SELL_HEADING) — o
        # operador reescreve no Admin sem tocar na tela.
        assert proj.heading == "Você também pode gostar"

    def test_cross_sell_empty_without_shared_keywords(self, listing, product, croissant):
        _publish_on_listing(listing, product)
        _publish_on_listing(listing, croissant)
        # No keywords → nothing to relate on.
        proj = build_product_recommendations(sku=product.sku, channel_ref="web")
        assert proj is not None
        assert proj.items == ()

    def test_main_product_does_not_build_recommendations(self, listing, product, monkeypatch):
        from shopman.shop.projections import catalog_context
        _publish_on_listing(listing, product)
        def forbidden(*args, **kwargs):
            raise AssertionError("PDP principal não deve ler recomendações")
        monkeypatch.setattr(catalog_context, "related_products", forbidden)
        assert build_product_detail(sku=product.sku, channel_ref="web") is not None

    def test_recommendations_require_a_visible_product(self, listing, product):
        assert build_product_recommendations(sku=product.sku, channel_ref="web") is None
        _publish_on_listing(listing, product)
        product.is_published = False
        product.save(update_fields=["is_published"])
        assert build_product_recommendations(sku=product.sku, channel_ref="web") is None

    def test_keyword_queries_are_bounded_as_candidates_grow(self, product, django_assert_num_queries):
        from django.contrib.contenttypes.models import ContentType

        from shopman.shop.projections.catalog_context import related_products
        ContentType.objects.get_for_model(Product)
        product.keywords.add("comum", "principal")
        for index in range(24):
            candidate = Product.objects.create(
                sku=f"REC-{index}", name=f"Sugestão {index:02}", base_price_q=500,
                is_published=True, is_sellable=True,
            )
            candidate.keywords.add("comum")
        with django_assert_num_queries(4):
            result = related_products(product, limit=6)
        assert len(result) == 6
        assert product.sku not in [p.sku for p in result]

    @pytest.mark.parametrize("hidden_count", [0, 1, 3])
    def test_reuses_selected_products_with_identical_cards(self, listing, product, monkeypatch, hidden_count):
        from shopman.offerman.service import CatalogService

        from shopman.shop.projections import catalog_context
        from shopman.storefront.api.projections import projection_data
        from shopman.storefront.presentation.catalog import build_catalog_items_for_skus

        _publish_on_listing(listing, product)
        product.keywords.add("comum", "principal")
        for index in range(26):
            candidate = Product.objects.create(
                sku=f"REUSE-{index}", name=f"Sugestão {index:02}", base_price_q=500 + index,
                is_published=index != 3, is_sellable=index != 4,
            )
            candidate.keywords.add("comum", *(["principal"] if index % 2 else []))
            _publish_on_listing(listing, candidate)
        # Referência anterior: limita os candidatos ANTES de pontuar, e mantém
        # a ordem natural nos empates. O candidato 25 não pode furar esse limite.
        keywords = set(product.keywords.names())
        candidates = CatalogService.search(keywords=list(keywords), limit=24)
        scored = [
            (len(keywords & set(p.keywords.names())), p.sku)
            for p in candidates if p.sku != product.sku
        ]
        scored.sort(key=lambda pair: pair[0], reverse=True)
        expected_skus = [sku for score, sku in scored[:6] if score]
        ListingItem.objects.filter(
            listing=listing, product__sku__in=expected_skus[:hidden_count],
        ).update(is_published=False)
        expected = projection_data(build_catalog_items_for_skus(expected_skus, channel_ref="web")[:4])

        def reread(*args, **kwargs):
            raise AssertionError("Recomendações não devem reler os produtos selecionados")

        monkeypatch.setattr(catalog_context, "products_by_sku", reread)
        actual = build_product_recommendations(sku=product.sku, channel_ref="web")
        assert actual is not None
        assert [item.sku for item in actual.items] == [item["sku"] for item in expected]
        assert projection_data(actual.items) == expected

    def test_api_separates_detail_from_recommendations(self, client, listing, product, croissant):
        _publish_on_listing(listing, product)
        _publish_on_listing(listing, croissant)
        product.keywords.add("comum")
        croissant.keywords.add("comum")
        response = client.get(f"/api/v1/storefront/products/{product.sku}/")
        assert response.status_code == 200
        assert "cross_sell" not in response.json()["product"]
        response = client.get(f"/api/v1/storefront/products/{product.sku}/recommendations/")
        assert response.status_code == 200
        assert [item["sku"] for item in response.json()["recommendations"]["items"]] == [croissant.sku]
        assert client.get("/api/v1/storefront/products/MISSING/recommendations/").status_code == 404


def test_pdp_hold_reads_do_not_grow_with_stock_lots(product, listing_item):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from shopman.stockman.models import Batch, Position, PositionKind, Quant

    from shopman.shop.config import QUALITY_OK_GRADE_REFS
    from shopman.shop.request_memo import request_memo_scope, stock_reads_scope

    position = Position.objects.create(ref="pdp-lots", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    Batch.objects.create(sku=product.sku, ref="lot-0", quality_grade_ref=QUALITY_OK_GRADE_REFS[0])
    Quant.objects.create(sku=product.sku, position=position, batch="lot-0", _quantity=10)

    def measure():
        with request_memo_scope(), stock_reads_scope(), CaptureQueriesContext(connection) as queries:
            result = build_product_detail(sku=product.sku, channel_ref="web")
        holds = [q for q in queries if '"stockman_hold"' in q["sql"]]
        return result, len(holds)

    first, few = measure()
    for index in range(1, 12):
        Batch.objects.create(sku=product.sku, ref=f"lot-{index}", quality_grade_ref=QUALITY_OK_GRADE_REFS[0])
        Quant.objects.create(sku=product.sku, position=position, batch=f"lot-{index}", _quantity=10)
    many, lots = measure()
    assert first.available_qty == 10
    assert many.available_qty == 120
    assert lots == few == 1
