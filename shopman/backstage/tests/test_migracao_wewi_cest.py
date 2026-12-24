"""A migração do CEST dos Wewi troca só o CEST, e só dos quatro (DEV-2026-1602)."""

from importlib import import_module

import pytest
from django.apps import apps
from shopman.offerman.models import Collection, Listing, Product

from config.management.commands.apply_grocery_catalog import apply_grocery
from shopman.shop.tests.test_wewi_cest import WEWI, as_in_alpha, snapshot

migration = import_module("shopman.backstage.migrations.0113_wewi_cest_vidro_descartavel")


@pytest.fixture
def shelves(db):
    Collection.objects.create(ref="mercearia", name="Mercearia", is_active=True)
    Collection.objects.create(ref="bebidas-geladas", name="Bebidas geladas", is_active=True)
    for ref in ("pdv", "web", "whatsapp", "ifood"):
        Listing.objects.create(ref=ref, name=ref, is_active=True)


def test_no_vivo_a_migracao_troca_so_o_cest_e_o_comando_nao_muda_mais_nada(shelves):
    for sku in WEWI:
        as_in_alpha(sku)
    before = {sku: snapshot(sku) for sku in WEWI}
    migration.forwards(apps, None)
    after = {sku: snapshot(sku) for sku in WEWI}
    for sku in WEWI:
        before[sku][0]["metadata"]["fiscal"]["cest"] = "0301000"
    assert after == before

    report = apply_grocery(apply=True)

    assert {sku: snapshot(sku) for sku in WEWI} == after
    assert not [c for c in report["conflicts"] if c[0] in WEWI]
    assert not [line for line in report["updated"] if line[0] in WEWI]


def test_a_migracao_nao_toca_em_cest_curado_nem_em_outro_sku(shelves):
    curated = as_in_alpha("REFRI-GUARANA-WEWI-255")
    curated.metadata["fiscal"]["cest"] = "0301001"
    curated.save()
    tonica = Product.objects.create(
        sku="TONICA-ORIGINAL-WEWI-255", name="Tônica", base_price_q=1500,
        metadata={"fiscal": {"ncm": "22021000", "cest": "0301100", "profile": "tax_substitution"}},
    )

    migration.forwards(apps, None)

    curated.refresh_from_db()
    tonica.refresh_from_db()
    assert curated.metadata["fiscal"]["cest"] == "0301001"
    assert tonica.metadata["fiscal"]["cest"] == "0301100"
