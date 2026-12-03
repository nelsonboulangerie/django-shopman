"""Unit tests for shopman.shop.projections.cart.

Uses the `cart_session` fixture (from conftest.py) which seeds a cart with
the default product, so the projection builder has a real Orderman session
+ ListingItem + stock to work against.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest
from django.test import RequestFactory
from shopman.orderman.models import Session

from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
from shopman.storefront.presentation import build_cart
from shopman.storefront.presentation.cart import (
    CartItemProjection,
    CartProjection,
    MinimumOrderProgressProjection,
)

pytestmark = pytest.mark.django_db


def _request_with_cart_session(client):
    """Build a RequestFactory request wearing the session key of ``client``.

    ``cart_session`` in conftest returns a Django test client that has
    already POSTed to /cart/set-qty/. We need a plain ``HttpRequest`` whose
    ``request.session`` holds the same ``cart_session_key``; the projection
    builder reads it via ``CartService.get_cart(request)``.
    """
    rf = RequestFactory()
    request = rf.get("/carrinho/")
    request.session = client.session  # type: ignore[attr-defined]
    return request


# ──────────────────────────────────────────────────────────────────────
# Empty cart
# ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def something_to_order(monkeypatch):
    """Há o que pedir (OC-04): a sacola vazia fala pela copy do momento."""
    from shopman.storefront.presentation import cart as cart_presentation
    from shopman.storefront.presentation.catalog import CatalogOrdering
    from shopman.storefront.presentation.promise import OrderingProjection

    monkeypatch.setattr(
        cart_presentation,
        "build_ordering",
        lambda **_kw: CatalogOrdering(OrderingProjection("now", "2026-11-17", "hoje"), frozenset({"PAO"})),
    )


class TestEmptyCart:
    def test_empty_cart_has_stable_shape(self, client):
        rf = RequestFactory()
        request = rf.get("/carrinho/")
        request.session = client.session  # type: ignore[attr-defined]

        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert isinstance(proj, CartProjection)
        assert proj.is_empty is True
        assert proj.items == ()
        assert proj.items_count == 0
        assert proj.subtotal_q == 0
        assert proj.subtotal_display == "R$ 0,00"
        assert proj.grand_total_q == 0
        assert proj.has_discount is False
        assert proj.has_unavailable_items is False
        assert proj.coupon_code is None
        assert proj.minimum_order_progress is None
        assert proj.upsell is None
        checkout = next(action for action in proj.actions if action.ref == "checkout")
        assert checkout.kind == "link"
        assert checkout.enabled is False
        assert checkout.reason == "Sacola vazia."
        assert checkout.href == "/finalizar"

    def test_empty_cart_carries_omotenashi_copy(self, client, something_to_order):
        """A sacola vazia fala pelo registro, não por string na tela."""
        rf = RequestFactory()
        request = rf.get("/carrinho/")
        request.session = client.session  # type: ignore[attr-defined]

        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.empty_title
        assert proj.empty_message

    def test_empty_copy_honours_admin_override(self, client, something_to_order):
        """O operador reescreve o estado vazio pelo Admin, sem deploy."""
        from shopman.shop.models import OmotenashiCopy

        OmotenashiCopy.objects.create(
            key="CART_EMPTY",
            moment="*",
            audience="*",
            title="Sacola vazia, dia cheio",
            message="Escolha um pão e nós cuidamos do resto.",
        )
        rf = RequestFactory()
        request = rf.get("/carrinho/")
        request.session = client.session  # type: ignore[attr-defined]

        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.empty_title == "Sacola vazia, dia cheio"
        assert proj.empty_message == "Escolha um pão e nós cuidamos do resto."

    def test_nothing_to_order_is_the_plain_empty_state(self, client):
        """Nada para pedir (OC-04): o vazio simples, sem convite nem frase de encomenda.

        Nem a copy do momento ("Você pode encomendar para o próximo dia", "Ainda dá
        tempo") nem o override do Admin entram: o "Me avise" vive em cada item.
        """
        from shopman.shop.models import OmotenashiCopy

        OmotenashiCopy.objects.create(
            key="CART_EMPTY", moment="*", audience="*", title="Ainda dá tempo", message="Peça já.",
        )
        rf = RequestFactory()
        request = rf.get("/carrinho/")
        request.session = client.session  # type: ignore[attr-defined]

        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.ordering is not None and proj.ordering.state == "none"
        assert (proj.empty_title, proj.empty_message) == ("Sacola vazia", "")
        [continue_action] = [a for a in proj.actions if a.ref == "continue_shopping"]
        assert continue_action.label == "Ver cardápio"

    def test_populated_cart_skips_empty_copy(self, cart_session):
        """Sacola com itens não resolve a copy do vazio — o bloco nem renderiza."""
        request = _request_with_cart_session(cart_session)

        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.is_empty is False
        assert proj.empty_title == ""
        assert proj.empty_message == ""


# ──────────────────────────────────────────────────────────────────────
# Populated cart
# ──────────────────────────────────────────────────────────────────────


class TestPopulatedCart:
    def test_basic_shape(self, cart_session, product):
        # cart_session added 2x product at the resolved unit price.
        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.is_empty is False
        assert len(proj.items) == 1
        item = proj.items[0]
        assert isinstance(item, CartItemProjection)
        assert item.sku == product.sku
        assert item.name == "Pão Francês"
        assert item.qty == 2
        assert item.unit_price_q > 0
        assert item.total_price_q == item.unit_price_q * 2
        assert item.price_display.startswith("R$ ")
        assert item.line_total_display.startswith("R$ ")
        assert item.line_total_struck_display is None
        assert item.is_available is True
        assert item.availability_warning is None

        assert proj.items_count == 2
        assert proj.subtotal_q == item.total_price_q
        assert proj.grand_total_q == item.total_price_q
        checkout = next(action for action in proj.actions if action.ref == "checkout")
        assert checkout.label == "Finalizar pedido"
        assert checkout.href == "/finalizar"
        if proj.minimum_order_progress is not None:
            assert checkout.enabled is False
            assert checkout.reason == f"Faltam {proj.minimum_order_progress.remaining_display} para o pedido mínimo."
        else:
            assert checkout.enabled is True
            assert checkout.reason == ""

    def test_projection_is_immutable(self, cart_session):
        from dataclasses import FrozenInstanceError

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        with pytest.raises(FrozenInstanceError):
            proj.items_count = 99  # type: ignore[misc]

    def test_item_is_immutable(self, cart_session):
        from dataclasses import FrozenInstanceError

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        with pytest.raises(FrozenInstanceError):
            proj.items[0].qty = 99  # type: ignore[misc]

    def test_upsell_never_suggests_what_cannot_be_added(self, cart_session, croissant):
        """Sugerir esgotado é convite que termina em 409.

        O trilho desenha o CTA ativo sem receber campo de disponibilidade, e a
        folha de erro então diz "Ficou indisponível enquanto você escolhia" —
        falso: já estava. A disponibilidade vira filtro de candidato.

        O motor mudou (o adicional é do `projections.suggestions` desde a F1 do
        WP-SUGESTÃO), o portão não: é ele que este teste guarda.
        """
        from unittest.mock import patch

        from shopman.offerman.models import Listing, ListingItem

        from shopman.shop.models import ProductAffinity
        from shopman.shop.projections.suggestions import COMPLEMENT, suggest

        # `cart_session` já criou o listing do canal; pedir a fixture colidiria.
        listing = Listing.objects.get(ref=STOREFRONT_CHANNEL_REF)
        ListingItem.objects.get_or_create(
            listing=listing, product=croissant,
            defaults={"price_q": 800, "is_published": True, "is_sellable": True},
        )

        # O histórico associa o croissant ao que está na sacola: é o que o
        # coloca na fila de candidatos para o portão então julgar.
        from django.utils import timezone
        ProductAffinity.objects.create(
            sku_a="PAO", sku_b=croissant.sku, together_count=10,
            score=10.0, lift=3.0, window_days=365, computed_at=timezone.now(),
        )

        esgotado = {
            "is_tracked": True,
            "availability_policy": "planned_ok",
            "total_promisable": Decimal("0"),
            "is_planned": False,
        }
        with patch(
            "shopman.shop.projections.cart._availability",
            return_value=({croissant.sku: esgotado}, {}),
        ):
            assert suggest(
                COMPLEMENT, cart_skus={"PAO"}, channel_ref=STOREFRONT_CHANNEL_REF,
            ) == ()

        disponivel = {"is_tracked": True, "availability_policy": "demand_ok"}
        with patch(
            "shopman.shop.projections.cart._availability",
            return_value=({croissant.sku: disponivel}, {}),
        ):
            found = suggest(
                COMPLEMENT, cart_skus={"PAO"}, channel_ref=STOREFRONT_CHANNEL_REF,
            )

        assert found and found[0].sku == croissant.sku

    def test_upsell_includes_unit_price_for_surface_mutation(
        self, cart_session, croissant, monkeypatch,
    ):
        from shopman.shop.projections.cart import UpsellSuggestionProjection

        def fake_upsell(cart_skus, *, channel_ref):
            return UpsellSuggestionProjection(
                sku=croissant.sku,
                name=croissant.name,
                unit_price_q=800,
                image_url=None,
                reasons=("affinity:PAO",),
            )

        monkeypatch.setattr("shopman.shop.projections.cart._upsell", fake_upsell)

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.upsell is not None
        assert proj.upsell.sku == croissant.sku
        assert proj.upsell.unit_price_q == 800
        assert proj.upsell.price_display == "R$ 8,00"


# ──────────────────────────────────────────────────────────────────────
# Availability — own-hold correction
# ──────────────────────────────────────────────────────────────────────


class TestAvailabilityOwnHoldCorrection:
    """Regression: a cart line is only flagged unavailable when the shortage
    is real (external), not when the customer's own hold is the reason
    ``total_promisable`` hit zero.

    Previously the cart compared ``total_promisable < line.qty`` without
    knowing that ``total_promisable`` excludes the session's own hold.
    A customer who bought the entire physical stock saw a sold-out warning
    next to their own N units — nonsensical.
    """

    def test_cart_holding_all_physical_stock_shows_no_warning(
        self, client, channel, product,
    ):
        """Stock=5, cart=5 (all reserved by own hold) → no warning."""
        from datetime import date
        from decimal import Decimal

        from shopman.stockman import stock
        from shopman.stockman.models import Position, PositionKind

        from shopman.storefront.tests.web.conftest import _ensure_listing_item

        _ensure_listing_item(channel, product, price_q=90)
        position, _ = Position.objects.get_or_create(
            ref="loja",
            defaults={
                "name": "Loja Principal",
                "kind": PositionKind.PHYSICAL,
                "is_saleable": True,
            },
        )
        stock.receive(
            quantity=Decimal("5"),
            sku=product.sku,
            position=position,
            target_date=date.today(),
            reason="own-hold regression seed",
        )

        resp = client.put(
            f"/api/v1/cart/skus/{product.sku}/",
            data=json.dumps({"qty": 5}),
            content_type="application/json",
        )
        assert resp.status_code in (200, 201), (
            "adding all available stock must succeed — hold protects the qty"
        )

        request = _request_with_cart_session(client)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert len(proj.items) == 1
        item = proj.items[0]
        assert item.qty == 5
        assert item.is_available is True, (
            "session holding all its own stock must NOT be flagged unavailable"
        )
        assert item.availability_warning is None


class TestUnavailableLineOffersTheBell:
    """A linha que caiu por FALTA ganha o "Me avise" ali mesmo.

    Antes, a sacola pintava a foto em sépia, escrevia "Indisponível" em vermelho,
    travava o stepper — e a única saída era a lixeira. O sino existia no cardápio
    e na PDP, mas o payload da sacola não carregava o campo que o habilita.
    """

    def _cart_with_availability(self, client, sku, raw):
        from unittest.mock import patch

        request = _request_with_cart_session(client)
        with patch(
            "shopman.shop.projections.cart._availability",
            return_value=({sku: raw}, {}),
        ):
            return build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

    def test_external_stockout_line_offers_the_bell(self, cart_session, product):
        proj = self._cart_with_availability(cart_session, product.sku, {
            "availability_policy": "planned_ok",
            "is_tracked": True,
            "total_promisable": Decimal("0"),
            "is_planned": False,
        })
        item = proj.items[0]

        assert item.is_available is False
        assert item.availability_warning == "Não disponível agora"
        assert item.is_notifiable is True
        assert item.is_notify_subscribed is False

    def test_paused_line_never_promises_a_comeback(self, cart_session, product):
        """Pausa é decisão do operador. Mesmo "Não disponível agora" na tela, sem sino."""
        proj = self._cart_with_availability(cart_session, product.sku, {
            "availability_policy": "planned_ok",
            "is_tracked": True,
            "total_promisable": Decimal("0"),
            "is_paused": True,
        })
        item = proj.items[0]

        assert item.is_available is False
        assert item.is_notifiable is False

    def test_unsellable_product_never_promises_a_comeback(self, cart_session, product):
        """Pausa comercial mora no produto — o mapa do Stockman não a enxerga."""
        product.is_sellable = False
        product.save(update_fields=["is_sellable"])

        proj = self._cart_with_availability(cart_session, product.sku, {
            "availability_policy": "planned_ok",
            "is_tracked": True,
            "total_promisable": Decimal("0"),
            "is_planned": False,
        })
        item = proj.items[0]

        assert item.is_available is False
        assert item.is_notifiable is False

    def test_partial_stock_keeps_the_clamp_instead_of_the_bell(self, cart_session, product):
        """Sobrou 1 de 2: o avanço é "Usar 1 disponível", não esperar a volta."""
        proj = self._cart_with_availability(cart_session, product.sku, {
            "availability_policy": "planned_ok",
            "is_tracked": True,
            "total_promisable": Decimal("1"),
            "is_planned": False,
        })
        item = proj.items[0]

        assert item.is_available is False
        assert item.available_qty == 1
        assert item.is_notifiable is False


class TestAwaitingConfirmationIsNotUnavailable:
    """Regression (incidente da baguete, 2026-07-14): linha em planned-hold
    ("Aguardando confirmação") NÃO conta como indisponível.

    Sem estoque pronto mas com produção planejada, o add cria um hold
    planejado indefinido — a falta de pronta-entrega é exatamente o que o
    selo da linha já explica. Contá-la em ``has_unavailable`` disparava o
    banner "estoque mudou" e bloqueava o checkout JUNTO do selo acolhedor:
    beco sem saída. O commit adota o hold planejado, então o checkout pode
    seguir (AVAILABILITY-PLAN §5 bloqueia só por Indisponível).
    """

    def test_planned_hold_line_does_not_raise_banner_nor_block_checkout(
        self, client, channel, product,
    ):
        from datetime import date
        from decimal import Decimal

        from shopman.stockman import stock
        from shopman.stockman.models import Position, PositionKind

        from shopman.storefront.tests.web.conftest import _ensure_listing_item

        _ensure_listing_item(channel, product, price_q=90)
        position, _ = Position.objects.get_or_create(
            ref="loja",
            defaults={
                "name": "Loja Principal",
                "kind": PositionKind.PHYSICAL,
                "is_saleable": True,
            },
        )
        # Fornada planejada pra HOJE (quant target-dated, ainda não realizada);
        # NENHUM estoque pronto.
        stock.plan(
            quantity=Decimal("10"),
            product=product,
            target_date=date.today(),
            position=position,
            reason="fornada planejada (teste baguete)",
        )

        resp = client.put(
            f"/api/v1/cart/skus/{product.sku}/",
            data=json.dumps({"qty": 2}),
            content_type="application/json",
        )
        assert resp.status_code in (200, 201), (
            "com produção planejada, o add deve aceitar (hold planejado)"
        )

        request = _request_with_cart_session(client)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert len(proj.items) == 1
        item = proj.items[0]
        assert item.is_awaiting_confirmation is True, "linha deve estar em espera de materialização"
        assert proj.has_awaiting_confirmation_items is True
        assert proj.has_unavailable_items is False, (
            "aguardando confirmação NÃO é indisponível — banner não pode disparar"
        )
        checkout = next(action for action in proj.actions if action.ref == "checkout")
        assert checkout.reason != "Revise os itens que não estão disponíveis agora antes de finalizar."
        # WP-D: a linha em lista de espera diz PARA QUANDO a fornada está prevista.
        assert item.planned_for_date == date.today().isoformat()
        assert item.planned_for_notice == "Previsto para hoje"

    def test_planned_for_notice_display_variants(self):
        """WP-D: display da data prevista — hoje / amanhã / dia da semana.

        A sacola só ancora em fornada de HOJE no add; datas futuras chegam
        aqui quando o hold é re-ancorado (materialização parcial, encomenda
        adotada de volta). A presentation cobre todas.
        """
        from datetime import date, timedelta

        from django.utils import formats

        from shopman.storefront.presentation.cart import _planned_for_display

        today = date.today()
        tomorrow = today + timedelta(days=1)
        later = today + timedelta(days=3)

        assert _planned_for_display(today.isoformat()) == "hoje"
        assert _planned_for_display(tomorrow.isoformat()) == "amanhã"
        assert _planned_for_display(later.isoformat()) == (
            f"{formats.date_format(later, 'l')}, {formats.date_format(later, 'd/m')}"
        )
        assert _planned_for_display(None) is None
        assert _planned_for_display("nonsense") is None

    def test_planned_hold_never_promises_today_when_store_closed(
        self, client, channel, product,
    ):
        """Bug de produção: com a loja fechada a sacola dizia "Previsto pra hoje"
        enquanto o acompanhamento dizia "Estamos fechados". O read-side fixa o piso
        fulfillável — uma fornada datada para HOJE vira "amanhã" com a loja fechada.

        Fechamento determinístico (independe do relógio): hoje é ``closed_date``."""
        from datetime import date, timedelta
        from decimal import Decimal

        from shopman.stockman import stock
        from shopman.stockman.models import Position, PositionKind

        from shopman.shop.models import Shop
        from shopman.storefront.tests.web.conftest import _ensure_listing_item

        today = date.today()
        tomorrow = today + timedelta(days=1)
        shop = Shop.load()
        # Fechado hoje de forma determinística (independe do relógio): hoje é
        # feriado. O closed_date só é respeitado com horário regular configurado.
        shop.opening_hours = {
            d: {"open": "08:00", "close": "18:00"}
            for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        }
        shop.defaults = {**(shop.defaults or {}), "closed_dates": [{"date": today.isoformat(), "label": "Feriado"}]}
        shop.save(update_fields=["opening_hours", "defaults"])

        _ensure_listing_item(channel, product, price_q=90)
        position, _ = Position.objects.get_or_create(
            ref="loja",
            defaults={"name": "Loja Principal", "kind": PositionKind.PHYSICAL, "is_saleable": True},
        )
        stock.plan(
            quantity=Decimal("10"), product=product, target_date=today,
            position=position, reason="fornada planejada (loja fechada)",
        )
        resp = client.put(
            f"/api/v1/cart/skus/{product.sku}/",
            data=json.dumps({"qty": 2}),
            content_type="application/json",
        )
        assert resp.status_code in (200, 201)

        request = _request_with_cart_session(client)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        item = proj.items[0]

        assert item.is_awaiting_confirmation is True
        # Loja fechada hoje → a fornada de HOJE é prometida para o próximo dia
        # operante, nunca "hoje" (consistente com o acompanhamento).
        assert item.planned_for_date == tomorrow.isoformat()
        assert item.planned_for_notice == "Previsto para amanhã"


# ──────────────────────────────────────────────────────────────────────
# Minimum order progress
# ──────────────────────────────────────────────────────────────────────


def _set_shop_rules(**rules_q):
    """Set ``shop.defaults.rules`` cents policies for one test."""
    from shopman.shop.models import Shop

    shop = Shop.load()
    shop.defaults = shop.defaults or {}
    shop.defaults.setdefault("rules", {}).update(rules_q)
    shop.save(update_fields=["defaults"])


class TestMinimumOrderProgress:
    def test_progress_shown_when_minimum_set(self, cart_session):
        # Set the general minimum to R$ 50,00 (5000q); the cart is R$ 1,80 → way below.
        _set_shop_rules(minimum_order_q=5000)

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.minimum_order_progress is not None
        progress = proj.minimum_order_progress
        assert isinstance(progress, MinimumOrderProgressProjection)
        assert progress.minimum_q == 5000
        assert progress.remaining_q == 5000 - proj.subtotal_q
        assert progress.minimum_display == "R$ 50,00"
        assert 0 <= progress.percent <= 100
        checkout = next(action for action in proj.actions if action.ref == "checkout")
        assert checkout.enabled is False
        assert checkout.reason == f"Faltam {progress.remaining_display} para o pedido mínimo."

    def test_no_progress_when_minimum_off(self, cart_session):
        # 0/absent = no minimum (footgun fixed: no magic R$ 10,00 fallback).
        _set_shop_rules(minimum_order_q=0)

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.minimum_order_progress is None
        checkout = next(action for action in proj.actions if action.ref == "checkout")
        assert checkout.enabled is True
        assert checkout.reason == ""


class TestDeliveryMinimumProgress:
    def test_progress_shown_when_below(self, cart_session):
        _set_shop_rules(delivery_minimum_q=5000)

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.delivery_minimum_progress is not None
        assert proj.delivery_minimum_progress.minimum_q == 5000
        # General checkout is NOT blocked by the delivery-only minimum.
        checkout = next(action for action in proj.actions if action.ref == "checkout")
        assert checkout.enabled is True

    def test_none_when_off(self, cart_session):
        _set_shop_rules(delivery_minimum_q=0)
        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.delivery_minimum_progress is None

    def test_coupon_does_not_disqualify_delivery_minimum(self, cart_session):
        # Cupom promocional NÃO pode tirar a elegibilidade de entrega: o mínimo olha
        # o valor ANTES do cupom (subtotal + desconto do cupom). Bug "R$30 bloqueado".
        session = Session.objects.get(channel_ref=STOREFRONT_CHANNEL_REF, state="open")
        session.data = {**(session.data or {}), "coupon_code": "TESTE"}
        session.pricing = {"coupon": {"discount_q": 1000}}
        session.save(update_fields=["data", "pricing"])

        request = _request_with_cart_session(cart_session)
        subtotal_q = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF).subtotal_q

        # Mínimo ENTRE o subtotal e (subtotal + cupom): sem o cupom contaria como abaixo,
        # mas como o cupom é somado de volta, fica elegível (sem bloqueio).
        _set_shop_rules(delivery_minimum_q=subtotal_q + 500)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.delivery_minimum_progress is None

        # Acima do valor pré-cupom também → aí sim bloqueia (sanidade).
        _set_shop_rules(delivery_minimum_q=subtotal_q + 5000)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.delivery_minimum_progress is not None


class TestFreeDeliveryProgress:
    def test_progress_shown_when_below(self, cart_session):
        _set_shop_rules(free_delivery_above_q=5000)

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.free_delivery_progress is not None
        assert proj.free_delivery_progress.threshold_q == 5000
        assert proj.free_delivery_progress.remaining_q == 5000 - proj.subtotal_q

    def test_none_when_off(self, cart_session):
        _set_shop_rules(free_delivery_above_q=0)
        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.free_delivery_progress is None


# ──────────────────────────────────────────────────────────────────────
# Discount lines
# ──────────────────────────────────────────────────────────────────────


class TestDiscounts:
    def test_discount_line_reflected(self, cart_session):
        # Inject a fake discount breakdown into the Orderman session so the
        # builder has a pricing snapshot to translate. This mirrors what
        # DiscountModifier would write during modify_session().
        session = Session.objects.get(channel_ref=STOREFRONT_CHANNEL_REF, state="open")
        session.pricing = {
            "discount": {
                "total_discount_q": 40,
                "items": [
                    {
                        "sku": "PAO-FRANCES",
                        "name": "Promoção Teste",
                        "type": "promotion",
                        "qty": 2,
                        "discount_q": 20,
                        "original_price_q": 100,
                    },
                ],
            },
        }
        session.save(update_fields=["pricing"])

        request = _request_with_cart_session(cart_session)
        proj = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.has_discount is True
        assert proj.discount_total_q == 40
        assert proj.discount_total_display == "R$ 0,40"
        assert len(proj.discount_lines) == 1
        row = proj.discount_lines[0]
        assert row.label == "Promoção Teste"
        assert row.amount_q == 40
        assert row.amount_display == "R$ 0,40"
