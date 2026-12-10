"""A leitura em lote do portão de venda degrada para o SKU a SKU, não derruba o pedido."""

from __future__ import annotations

from unittest.mock import Mock, patch

from shopman.shop.services.stock import _sellability_reads_for_hold


def test_bulk_listing_failure_falls_back_to_per_sku():
    catalog = Mock()
    catalog.bulk_bundle_skus.return_value = set()
    stock = Mock()
    stock.get_availability_for_skus.return_value = {
        "SKU-1": {"is_tracked": True, "is_paused": False},
    }
    validator = Mock()
    validator.get_sku_infos.return_value = {"SKU-1": object()}
    with (
        patch("shopman.shop.services.stock.get_adapter", return_value=catalog),
        patch(
            "shopman.shop.services.availability._listing_items_for_skus",
            side_effect=RuntimeError("bulk listing unavailable"),
        ),
        patch(
            "shopman.shop.services.availability._sku_in_channel_listing",
            return_value={"is_sellable": True},
        ),
        patch(
            "shopman.stockman.adapters.sku_validation.get_sku_validator",
            return_value=validator,
        ),
    ):
        components, reads = _sellability_reads_for_hold(
            [{"sku": "SKU-1", "qty": 1}],
            stock,
            "web",
            need_sellability=True,
        )

    assert components == [[{"sku": "SKU-1", "qty": 1}]]
    assert reads["listing"] == {"SKU-1": {"is_sellable": True}}


def test_bulk_reads_cover_all_skus_once_including_bundle_root():
    catalog = Mock()
    catalog.bulk_bundle_skus.return_value = {"BUNDLE-1"}
    stock = Mock()
    stock.get_availability_for_skus.return_value = {
        "BUNDLE-1": {"is_tracked": False, "is_paused": False},
        "SKU-2": {"is_tracked": True, "is_paused": False},
        "COMP-1": {"is_tracked": True, "is_paused": False},
    }
    validator = Mock()
    validator.get_sku_infos.return_value = {
        "BUNDLE-1": object(),
        "SKU-2": object(),
        "COMP-1": object(),
    }

    def _expand(sku, qty):
        if sku == "BUNDLE-1":
            return [{"sku": "COMP-1", "qty": qty}]
        return [{"sku": sku, "qty": qty}]

    with (
        patch("shopman.shop.services.stock.get_adapter", return_value=catalog),
        patch(
            "shopman.shop.services.stock._expand_if_bundle",
            side_effect=_expand,
        ),
        patch(
            "shopman.shop.services.availability._listing_items_for_skus",
            return_value={"BUNDLE-1": True, "SKU-2": True, "COMP-1": True},
        ),
        patch(
            "shopman.stockman.adapters.sku_validation.get_sku_validator",
            return_value=validator,
        ),
    ):
        _, reads = _sellability_reads_for_hold(
            [{"sku": "BUNDLE-1", "qty": 1}, {"sku": "SKU-2", "qty": 1}],
            stock,
            "web",
            need_sellability=True,
        )

    assert set(reads["known"]) == {"BUNDLE-1", "SKU-2", "COMP-1"}
    stock.get_availability_for_skus.assert_called_once()
    assert set(stock.get_availability_for_skus.call_args.args[0]) == {"BUNDLE-1", "SKU-2", "COMP-1"}
