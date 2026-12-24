"""A migração troca só NCM e CEST dos 21, e nenhum vizinho do mesmo NCM muda (DEV-2026-1609)."""

from importlib import import_module

from django.apps import apps
from shopman.offerman.models import Product

migration = import_module("shopman.backstage.migrations.0115_fiscal_folhados_tonicas_hot_dog_soda")

#: Produtos do mesmo NCM que ficam como estão.
VIZINHOS = {
    "TRADI": ("19059090", "1706200"),
    "FENDU": ("19059090", "1706200"),
    "MIB": ("19059090", "1706200"),
    "BRRSN": ("19059090", "1706200"),
    "DIJON": ("19059090", "1706200"),
    "SP": ("22029900", ""),
    "COLA": ("22029900", ""),
    "TONICA-GINGER-WEWI-255": ("22021000", "0301000"),
    "REFRI-COLA-COCACOLA-350": ("22021000", "0301002"),
    "JB": ("16024100", "1707904"),
}


def product(sku: str, ncm: str, cest: str) -> None:
    Product.objects.create(
        sku=sku, name=f"Produto {sku}", base_price_q=600, is_published=True, is_sellable=True,
        metadata={
            "fiscal": {"ncm": ncm, "unit": "UN", "profile": "standard", **({"cest": cest} if cest else {})},
            "social": {"brand": "Marca"},
        },
    )


def rows() -> dict[str, dict]:
    return {row["sku"]: row for row in Product.objects.values()}


def test_troca_so_o_ncm_e_o_cest_dos_21_e_nenhum_vizinho(db):
    assert len(migration.CHANGES) == 21
    for sku, (before, _after) in migration.CHANGES.items():
        product(sku, *before)
    for sku, fiscal in VIZINHOS.items():
        product(sku, *fiscal)
    expected = rows()
    for sku, (_before, (ncm, cest)) in migration.CHANGES.items():
        fiscal = expected[sku]["metadata"]["fiscal"]
        fiscal["ncm"] = ncm
        fiscal.pop("cest", None)
        if cest:
            fiscal["cest"] = cest

    migration.forwards(apps, None)

    assert rows() == expected
    migration.forwards(apps, None)
    assert rows() == expected


def test_nao_toca_em_valor_curado_nem_em_produto_sem_fiscal(db):
    product("TONICA-ROSE-WEWI-255", "22021000", "0301100")
    product("CRO", "19059090", "1706400")
    product("HOD", "16010000", "1707700")
    product("SDLA", "22029900", "1711200")
    Product.objects.create(sku="MDLN", name="Madeleine", base_price_q=600)
    before = rows()

    migration.forwards(apps, None)

    assert rows() == before
