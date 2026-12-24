"""Alérgeno nunca informado não é "conferido e sem alérgenos" (#5851).

O cardápio leva o quanto a lista responde (``allergens_status``), e a página do produto e a descrição para
buscadores dizem o que falta. As leituras são por dicionário para o aceite falhar por assertion onde a chave não existe.
"""
from __future__ import annotations

from dataclasses import asdict

import pytest

from shopman.shop.services import attributes
from shopman.storefront.presentation import build_catalog, build_product_detail

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

NOT_INFORMED = "Alérgenos: não informado. Pergunte à equipe."
PARTIAL = "Outros alérgenos: não informado. Pergunte à equipe."


@pytest.mark.parametrize(
    ("values", "source", "reviewed", "status", "notice"),
    [
        pytest.param(None, None, None, "unknown", NOT_INFORMED, id="nunca informado"),
        pytest.param([], "manual", True, "informed", "", id="conferido e sem alergenos"),
        pytest.param(["glúten"], "manual", True, "informed", "", id="conferido com lista"),
        pytest.param(["glúten"], "recipe", False, "partial", PARTIAL, id="gravado e nao revisado"),
        pytest.param([], "recipe", False, "unknown", NOT_INFORMED, id="vazio que ninguem revisou"),
        pytest.param(["glúten"], "recipe", True, "informed", "", id="da ficha, ja revisado"),
    ],
)
def test_the_state_of_the_list_reaches_the_menu_the_page_and_the_search_description(
    listing_item, product, values, source, reviewed, status, notice,
):
    if values is not None:
        attributes.set(product, "alergenos", values, source=source, reviewed=reviewed)

    item = asdict(next(i for i in build_catalog(channel_ref="web").items if i.sku == product.sku))
    page = asdict(build_product_detail(sku=product.sku, channel_ref="web"))

    assert item.get("allergens_status") == status
    assert page.get("allergens_notice") == notice
    assert list(item["allergens"]) == (values or [])
    if notice:
        assert notice in page["seo_description"]
    else:
        assert "não informado" not in page["seo_description"]
    for allergen in values or []:
        assert f"Atenção a alergias: {allergen}." in page["seo_description"]
