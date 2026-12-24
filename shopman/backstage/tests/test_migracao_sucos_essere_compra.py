"""Os sucos Éssere vendidos no alpha viram compráveis, e nada mais muda (DEV-2026-1600)."""

from importlib import import_module

import pytest
from django.apps import apps
from django.db.migrations.loader import MigrationLoader
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.stockman.models import Move, Quant

from shopman.shop.checks import check_sku_namespace_coherence

FIVE = [f"SUCO-{flavor}-ESSERE-300" for flavor in ("ABACAXI", "LARANJA", "MACA", "MARACUJA", "UVA")]
GOIABA = "SUCO-GOIABA-ESSERE-300"


def purchase_migration():
    found = [
        name for app, name in MigrationLoader(None).disk_migrations
        if app == "backstage" and name.endswith("sucos_essere_cadastro_de_compra")
    ]
    assert found, "o alpha não recebe o cadastro de compra dos cinco sucos"
    return import_module(f"shopman.backstage.migrations.{found[0]}")


@pytest.mark.django_db
def test_cria_so_o_cadastro_de_compra_dos_cinco():
    migration = purchase_migration()
    pdv = Listing.objects.create(ref="pdv", name="pdv", is_active=True)
    for code in (*FIVE, GOIABA, "OUTRO"):
        product = Product.objects.create(
            sku=code, name=f"Nome de {code}", unit="un", base_price_q=1600, is_published=True, is_sellable=True,
        )
        ListingItem.objects.create(listing=pdv, product=product, price_q=1600, is_published=True, is_sellable=True)
    Material.objects.create(sku=GOIABA, name="Nome da nota", unit="un", is_active=False)
    before = list(Product.objects.order_by("sku").values())
    listed = list(ListingItem.objects.order_by("pk").values())
    stock = (Quant.objects.count(), Move.objects.count())

    migration.forwards(apps, None)
    migration.forwards(apps, None)

    created = {m.sku: (m.name, m.unit, m.is_active) for m in Material.objects.filter(sku__in=FIVE)}
    assert created == {code: (f"Nome de {code}", "un", True) for code in FIVE}
    goiaba = Material.objects.get(sku=GOIABA)
    assert (goiaba.name, goiaba.is_active) == ("Nome da nota", False)
    assert set(Material.objects.values_list("sku", flat=True)) == {*FIVE, GOIABA}
    assert check_sku_namespace_coherence(None) == []
    assert list(Product.objects.order_by("sku").values()) == before
    assert list(ListingItem.objects.order_by("pk").values()) == listed
    assert (Quant.objects.count(), Move.objects.count()) == stock
    assert not Supplier.objects.exists() and not SupplierMaterialCost.objects.exists()
