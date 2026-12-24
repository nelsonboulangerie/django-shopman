"""A migração dos sucos Éssere só mexe no ``metadata`` dos seis (DEV-2026-1598)."""

from importlib import import_module

import pytest
from django.apps import apps
from shopman.offerman.models import Listing, ListingItem, Product

from config.management.commands.apply_grocery_catalog import GROCERY

migration = import_module("shopman.backstage.migrations.0111_sucos_essere_ncm_cest")


def test_a_migracao_grava_o_mesmo_que_a_tabela():
    table = {i.sku: (i.ncm, i.gtin) for i in GROCERY if i.sku.startswith("SUCO-")}
    assert migration.JUICES == table
    assert {i.cest for i in GROCERY if i.sku in table} == {migration.CEST}


@pytest.mark.django_db
def test_reclassifica_os_seis_e_nao_toca_em_preco_venda_nem_curadoria():
    pdv = Listing.objects.create(ref="pdv", name="pdv", is_active=True)
    legacy = {"fiscal": {"ncm": "20098919", "unit": "UN", "profile": "standard"}}
    curated = {"fiscal": {"ncm": "20098919", "unit": "UN", "profile": "standard", "cest": "1701100"}}
    for code, metadata in (("SUCO-UVA-ESSERE-300", legacy), ("SUCO-MACA-ESSERE-300", curated), ("OUTRO", legacy)):
        product = Product.objects.create(
            sku=code, name=code, base_price_q=1600, is_published=True, is_sellable=False, metadata=metadata,
        )
        ListingItem.objects.create(listing=pdv, product=product, price_q=1500, is_published=True, is_sellable=True)

    migration.forwards(apps, None)

    uva = Product.objects.get(sku="SUCO-UVA-ESSERE-300")
    assert uva.metadata["fiscal"] == {"ncm": "20096100", "unit": "UN", "profile": "standard", "cest": "1701000"}
    assert uva.metadata["social"]["gtin"] == "751320341631"
    assert (uva.base_price_q, uva.is_published, uva.is_sellable) == (1600, True, False)
    assert Product.objects.get(sku="SUCO-MACA-ESSERE-300").metadata["fiscal"] == curated["fiscal"]
    assert Product.objects.get(sku="OUTRO").metadata == legacy
    assert set(ListingItem.objects.values_list("price_q", "is_published", "is_sellable")) == {(1500, True, True)}
