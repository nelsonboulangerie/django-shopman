"""O cardápio leva o aviso geral da casa, do cadastro da loja, para acompanhar o filtro de restrições."""
from __future__ import annotations

from dataclasses import asdict

import pytest

from shopman.shop.models import Shop
from shopman.storefront.presentation import build_catalog, build_product_detail

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.mark.parametrize("notice", ["Pode conter traços de soja, mostarda e sulfitos.", ""])
def test_the_menu_carries_the_notice_written_in_the_shop_record(shop_instance, listing_item, product, notice):
    shop = Shop.load()
    shop.food_safety_notice = notice
    shop.save()

    catalog = asdict(build_catalog(channel_ref="web"))

    assert catalog.get("food_safety_notice") == notice
    assert build_product_detail(sku=product.sku, channel_ref="web").trace_notice == notice
