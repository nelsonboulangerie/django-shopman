"""Folhado não é pão, tônica é refrigerante, hot dog não tem CEST (DEV-2026-1609)."""

from io import StringIO

import pytest
from django.core.management import call_command
from shopman.fiscalman.classification import from_metadata
from shopman.offerman.models import Collection, Listing, Product

from config.management.commands.apply_fiscal_ncm import HOUSE_CEST_BY_NCM, house_cest_for
from config.management.commands.apply_grocery_catalog import apply_grocery

NAO_E_PAO = (
    "CRO", "CRP", "PCHOC", "CRPQ", "BICH", "CN", "MA", "FFGO", "FFGOP", "MDLN",
    "CQMO", "CQMA", "CQCOM", "QJQT", "MELSA", "PERDU",
)
E_PAO = ("TRADI", "FENDU", "TABAT", "TRABB", "MIB", "BRRSN", "BRNT", "COC", "DELI", "DIJON", "PRODUTO-NOVO")


def product(sku: str, ncm: str) -> None:
    Product.objects.create(
        sku=sku, name=sku, unit="un", base_price_q=1000,
        metadata={"fiscal": {"profile": "standard", "ncm": ncm, "unit": "UN"}},
    )


def test_o_comando_separa_o_pao_do_que_nao_e_pao_no_mesmo_ncm(db):
    for sku in (*NAO_E_PAO, *E_PAO):
        product(sku, "19059090")
    product("SDLA", "22029900")
    product("SP", "22029900")
    product("HOD", "19059090")

    call_command("apply_fiscal_ncm", "--apply", stdout=StringIO())

    fiscal = {p.sku: from_metadata(p.metadata) for p in Product.objects.all()}
    assert {sku for sku, c in fiscal.items() if c.cest == "1706201"} == set(NAO_E_PAO)
    assert {sku for sku, c in fiscal.items() if c.cest == "1706200"} == set(E_PAO)
    assert (fiscal["SDLA"].ncm, fiscal["SDLA"].cest) == ("22021000", "")
    assert (fiscal["SP"].ncm, fiscal["SP"].cest) == ("22029900", "")
    assert (fiscal["HOD"].ncm, fiscal["HOD"].cest) == ("16010000", "")
    assert [sku for sku, c in fiscal.items() if c.warnings()] == []


@pytest.mark.parametrize("sku", NAO_E_PAO)
def test_a_lista_por_produto_so_vale_no_ncm_do_pao(sku):
    for ncm, cest in HOUSE_CEST_BY_NCM.items():
        if ncm != "19059090":
            assert house_cest_for(ncm, sku) == cest


def test_banco_novo_nasce_com_as_duas_tonicas_como_refrigerante_em_vidro(db):
    Collection.objects.create(ref="mercearia", name="Mercearia", is_active=True)
    Collection.objects.create(ref="bebidas-geladas", name="Bebidas geladas", is_active=True)
    Listing.objects.create(ref="pdv", name="pdv", is_active=True)

    apply_grocery(apply=True)

    for sku, gtin in (("TONICA-ORIGINAL-WEWI-255", "7898950338457"), ("TONICA-ROSE-WEWI-255", "7898950338464")):
        tonica = Product.objects.get(sku=sku)
        assert tonica.metadata["fiscal"] == {
            "profile": "tax_substitution", "ncm": "22021000", "unit": "UN", "cest": "0301000",
        }, sku
        assert (tonica.base_price_q, tonica.unit_weight_g, tonica.metadata["social"]["gtin"]) == (1500, 255, gtin), sku
        assert "mercearia" not in tonica.keywords.names(), sku
