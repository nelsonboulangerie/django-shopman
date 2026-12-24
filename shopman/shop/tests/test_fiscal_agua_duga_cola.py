"""Água Prata, Duga e Coffee Cola saem na NFC-e com o código que as descreve (DEV-2026-1607)."""

from io import StringIO

import pytest
from django.core.management import call_command
from shopman.fiscalman.classification import from_metadata
from shopman.offerman.models import Collection, Listing, Product

from config.management.commands.apply_grocery_catalog import apply_grocery

#: sku → (perfil, NCM, CEST)
REVENDA = {
    "AGUA-GAS-PRATA-310": ("tax_substitution", "22011000", "0300504"),
    "AGUA-MINERAL-PRATA-310": ("tax_substitution", "22011000", "0300504"),
    "RELISH-PEPINO-DUGA-320": ("standard", "20011000", "1709000"),
    "BERINJELA-DUGA-320": ("standard", "20019000", "1709000"),
}


def test_a_mercearia_grava_o_codigo_que_descreve_cada_produto(db):
    Collection.objects.create(ref="mercearia", name="Mercearia", is_active=True)
    Collection.objects.create(ref="bebidas-geladas", name="Bebidas geladas", is_active=True)
    Listing.objects.create(ref="pdv", name="pdv", is_active=True)
    # A sem gás nasce no seed; a tabela da Mercearia só a classifica.
    Product.objects.create(sku="AGUA-MINERAL-PRATA-310", name="Água", unit="un", base_price_q=600)

    apply_grocery(apply=True)

    for sku, expected in REVENDA.items():
        classification = from_metadata(Product.objects.get(sku=sku).metadata)
        assert (classification.profile, classification.ncm, classification.cest) == expected, sku
        assert classification.warnings() == [], sku


def test_a_coffee_cola_segue_o_caminho_das_bebidas_do_balcao(db):
    for sku in ("COLA", "SP"):
        Product.objects.create(
            sku=sku, name=sku, unit="un", base_price_q=600,
            metadata={"fiscal": {"profile": "standard", "ncm": "21011200", "unit": "UN"}},
        )

    call_command("apply_fiscal_ncm", "--apply", stdout=StringIO())

    cola, espresso = (Product.objects.get(sku=sku).metadata["fiscal"] for sku in ("COLA", "SP"))
    assert cola == espresso == {"profile": "standard", "ncm": "22029900", "unit": "UN"}


@pytest.mark.parametrize(("ncm", "cest", "fica"), [
    ("21011200", "1701000", ""),  # o de suco, como estava no alpha: não é do NCM novo
    ("21011200", "9999999", ""),  # a tabela oficial não conhece
    ("21011200", "1711400", "1711400"),  # vale para o 2202.99.00: quem escreveu à mão decide
    ("22029900", "1701000", "1701000"),  # o NCM já era o certo: o comando não toca
])
def test_o_cest_do_ncm_antigo_cai_com_a_troca_e_a_saida_diz(db, ncm, cest, fica):
    Product.objects.create(
        sku="COLA", name="Coffee Cola", unit="un", base_price_q=600,
        metadata={"fiscal": {"profile": "standard", "ncm": ncm, "unit": "UN", "cest": cest}},
    )
    out = StringIO()

    call_command("apply_fiscal_ncm", "--apply", stdout=out)

    fiscal = Product.objects.get(sku="COLA").metadata["fiscal"]
    assert (fiscal["ncm"], fiscal.get("cest", "")) == ("22029900", fica)
    dropped = [line for line in out.getvalue().splitlines() if "saiu" in line]
    assert len(dropped) == (0 if fica else 1)
    assert all("Coffee Cola" in line and cest in line for line in dropped)
