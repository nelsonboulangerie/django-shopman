"""A migração troca só NCM e CEST, e só dos cinco que ainda têm o valor de antes (DEV-2026-1607)."""

from importlib import import_module

from django.apps import apps
from shopman.offerman.models import Product

migration = import_module("shopman.backstage.migrations.0117_fiscal_agua_duga_coffee_cola")


def product(sku: str, ncm: str, cest: str) -> Product:
    return Product.objects.create(
        sku=sku, name=f"Produto {sku}", base_price_q=600, is_published=True, is_sellable=True,
        metadata={
            "fiscal": {"ncm": ncm, "cest": cest, "unit": "UN", "profile": "standard"},
            "social": {"brand": "Marca"},
        },
    )


def rows() -> dict[str, dict]:
    return {row["sku"]: row for row in Product.objects.values()}


def test_troca_so_o_ncm_e_o_cest_dos_cinco(db):
    for sku, (before, _after) in migration.CHANGES.items():
        product(sku, *before)
    expected = rows()
    for sku, (_before, (ncm, cest)) in migration.CHANGES.items():
        fiscal = expected[sku]["metadata"]["fiscal"]
        fiscal.update(ncm=ncm, cest=cest)
        if not cest:
            del fiscal["cest"]

    migration.forwards(apps, None)

    assert rows() == expected
    migration.forwards(apps, None)
    assert rows() == expected


def test_nao_toca_em_valor_curado_em_produto_sem_fiscal_nem_em_outro_sku(db):
    product("AGUA-GAS-PRATA-310", "22011000", "0300505")
    product("RELISH-PEPINO-DUGA-320", "20011000", "1709001")
    product("BERINJELA-DUGA-320", "20059900", "1709201")
    product("COLA", "22021000", "1701000")
    Product.objects.create(sku="AGUA-MINERAL-PRATA-310", name="Água", base_price_q=600)
    product("RELISH-CEBOLA-DUGA-320", "20019000", "1709000")
    before = rows()

    migration.forwards(apps, None)

    assert rows() == before
