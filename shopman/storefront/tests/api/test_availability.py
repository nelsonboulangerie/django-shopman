"""Tests for GET /api/v1/availability/<sku>/ — WP-CL2-11."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.urls import reverse
from shopman.offerman.models import Product

from shopman.shop.models import Shop


@pytest.fixture(autouse=True)
def _shop(db):
    return Shop.objects.create(
        name="Demo Bakery",
        brand_name="Demo Bakery",
        short_name="Demo",
        tagline="Padaria Artesanal",
        primary_color="#C5A55A",
        default_ddd="43",
        city="Londrina",
        state_code="PR",
    )


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def product(db):
    return Product.objects.create(
        sku="PAO-001",
        name="Pão Francês",
        base_price_q=80,
        is_published=True,
        is_sellable=True,
    )


AVAILABLE_RESULT = {
    "ok": True,
    "available_qty": Decimal("100"),
    "orderable_ceiling": Decimal("100"),
    "is_tracked": True,
    "is_paused": False,
    "is_planned": False,
    "breakdown": {"ready": Decimal("100"), "in_production": Decimal("0")},
    "error_code": None,
    "is_bundle": False,
    "failed_sku": None,
}

SOLD_OUT_RESULT = {
    "ok": False,
    "available_qty": Decimal("0"),
    "orderable_ceiling": Decimal("0"),
    "is_tracked": True,
    "is_paused": False,
    "is_planned": False,
    "breakdown": {"ready": Decimal("0"), "in_production": Decimal("0")},
    "error_code": "insufficient_supply",
    "is_bundle": False,
    "failed_sku": None,
}

NOT_IN_LISTING_RESULT = {
    "ok": False,
    "available_qty": Decimal("0"),
    "orderable_ceiling": Decimal("0"),
    "is_tracked": None,
    "is_paused": False,
    "is_planned": False,
    "breakdown": {"ready": Decimal("0"), "in_production": Decimal("0")},
    "error_code": "not_in_listing",
    "is_bundle": False,
    "failed_sku": None,
}


@pytest.mark.django_db
class TestAvailabilityView:
    def _url(self, sku: str) -> str:
        return reverse("api-availability", kwargs={"sku": sku})

    def test_404_nonexistent_sku(self, client):
        resp = client.get(self._url("DOES-NOT-EXIST"))
        assert resp.status_code == 404

    def test_available_sku(self, client, product):
        with patch("shopman.storefront.api.availability.avail_service.check", return_value=AVAILABLE_RESULT):
            resp = client.get(self._url(product.sku))
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["badge_class"] == "badge-available"
        assert data["badge_text"] == "Disponível"
        assert data["is_bundle"] is False
        assert data["available_qty"] == "100"
        assert data["orderable_ceiling"] == "100"
        assert data["is_tracked"] is True

    def test_untracked_sku_preserves_null_factual_and_policy_quantities(self, client, product):
        result = {
            **AVAILABLE_RESULT,
            "available_qty": None,
            "orderable_ceiling": None,
            "is_tracked": False,
        }
        with patch("shopman.storefront.api.availability.avail_service.check", return_value=result):
            resp = client.get(self._url(product.sku))

        assert resp.status_code == 200
        assert resp.json()["available_qty"] is None
        assert resp.json()["orderable_ceiling"] is None
        assert resp.json()["is_tracked"] is False

    def test_sold_out_sku(self, client, product):
        with patch("shopman.storefront.api.availability.avail_service.check", return_value=SOLD_OUT_RESULT):
            resp = client.get(self._url(product.sku))
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        # AVAILABILITY-PLAN §2: um único rótulo "Não disponível agora" para qualquer
        # estado não-orderável (esgotado, pausado, fora do canal).
        assert data["badge_class"] == "badge-unavailable"
        assert data["badge_text"] == "Não disponível agora"

    def test_not_in_listing(self, client, product):
        with patch("shopman.storefront.api.availability.avail_service.check", return_value=NOT_IN_LISTING_RESULT):
            resp = client.get(self._url(product.sku))
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert data["badge_class"] == "badge-unavailable"
        assert data["badge_text"] == "Não disponível agora"

    def test_cache_prevents_double_call(self, client, product):
        with patch("shopman.storefront.api.availability.avail_service.check", return_value=AVAILABLE_RESULT) as mock_check:
            client.get(self._url(product.sku))
            client.get(self._url(product.sku))
        # check() should only be called once (second call hits cache)
        assert mock_check.call_count == 1

    def test_channel_param_passed_to_check(self, client, product):
        with patch("shopman.storefront.api.availability.avail_service.check", return_value=AVAILABLE_RESULT) as mock_check:
            client.get(self._url(product.sku) + "?channel=web")
        mock_check.assert_called_once_with(product.sku, Decimal("1"), channel_ref="web")

    def test_no_auth_required(self, client, product):
        """Endpoint is public — no credentials needed."""
        with patch("shopman.storefront.api.availability.avail_service.check", return_value=AVAILABLE_RESULT):
            resp = client.get(self._url(product.sku))
        assert resp.status_code == 200

    def test_url_resolves_correctly(self, db):
        url = reverse("api-availability", kwargs={"sku": "PAO-001"})
        assert url == "/api/v1/availability/PAO-001/"
