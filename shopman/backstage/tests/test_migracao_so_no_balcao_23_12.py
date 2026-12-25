"""A migração 0110 leva ao banco vivo a decisão de 23/12/2026 (DEV-2026-1594)."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from shopman.offerman.models import Product

from shopman.backstage.projections.pos import _load_products

pytestmark = pytest.mark.django_db


def test_a_migracao_leva_ao_banco_vivo_o_mesmo_que_o_comando():
    """O alpha recebe a decisão pela migração; depois dela, o comando não tem o que fazer."""
    import importlib

    from django.apps import apps
    from shopman.offerman.models import Listing, ListingItem

    listings = {ref: Listing.objects.get_or_create(ref=ref, defaults={"name": ref})[0] for ref in ("pdv", "web", "ifood")}
    from shopman.backstage.models import ProductAlias

    Product.objects.create(sku="BGGP", name="BGGP", unit="un", base_price_q=900, is_published=False)  # sem célula
    wewi = Product.objects.create(sku="REFRI-LEMONSOUR-WEWI-255", name="Lemon Sour", unit="un", base_price_q=1500)
    alias = ProductAlias.objects.create(source="yooga", external_sku="", external_name="Lemon Sour Wewi 255ml", status="proposed")
    for sku in ("MA", "QUEIJO-BRIE-ILEDEFRANCE-25"):
        produto = Product.objects.create(sku=sku, name=sku, unit="un", base_price_q=1300, is_published=sku != "MA")
        for listing in listings.values():
            ListingItem.objects.create(listing=listing, product=produto, price_q=1300, is_published=True, is_sellable=True)

    importlib.import_module("shopman.backstage.migrations.0110_so_no_balcao_e_de_paras_23_12").forwards(apps, None)

    assert {"MA", "BGGP"} <= {p.sku for p in _load_products()}
    assert not Product.objects.get(sku="QUEIJO-BRIE-ILEDEFRANCE-25").is_published
    assert not ListingItem.objects.filter(product__sku="MA", listing__ref__in=("web", "ifood"), is_sellable=True).exists()
    saida = StringIO()
    call_command("apply_catalog_decisions", stdout=saida)
    # A migração deixou tudo como a decisão de 23/12 pedia. O que o comando ainda faria é só a
    # Maçã, que em 24/12 o dono tirou também do balcão (0127).
    fica = [line.split()[0] for line in saida.getvalue().splitlines() if line.startswith("  ")]
    assert fica == ["MA"], saida.getvalue()
    alias.refresh_from_db()
    assert (alias.product_id, alias.status) == (wewi.pk, "confirmed")
    saida = StringIO()
    call_command("repoint_product_aliases", stdout=saida)
    assert "Nada a reapontar" in saida.getvalue()
