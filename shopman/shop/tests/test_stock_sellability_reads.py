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
