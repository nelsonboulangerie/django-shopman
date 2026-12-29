"""A casa planeja o pão: "Por preparo" traz a massa E as partes que a massa leva prontas.

A massa e o levain são os de ``test_pesagem_pela_mistura_final``: 1.720 g de massa levam 200 g de
levain, que são 100 g de farinha e 100 g de água.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem

from shopman.backstage.projections.production import build_production_weighing
from shopman.backstage.tests.test_pesagem_pela_mistura_final import _publicar_levain, _publicar_massa

pytestmark = pytest.mark.django_db


@pytest.fixture
def pao(db):
    _publicar_levain()
    massa, _ = _publicar_massa()
    pao = Recipe.objects.create(ref="pao-mf", output_sku="PAO-MF", name="Pão MF", batch_size=D("4"))
    RecipeItem.objects.create(recipe=pao, input_sku="MASSA-MF", quantity=D("1720"), unit="g")
    return pao, massa


def _tickets(**recorte):
    """Os gramas de cada linha, por preparo. Dois tickets do mesmo preparo reprovam aqui."""
    tickets = build_production_weighing(selected_date=date.today(), **recorte).tickets
    assert len({t.recipe_ref for t in tickets}) == len(tickets)
    return {t.recipe_ref: {i.sku: D(i.theoretical_g) for i in t.ingredients} for t in tickets}


def test_o_pao_planejado_traz_a_massa_e_o_levain_dela(pao):
    craft.plan(pao[0], D("8"), date=date.today())

    tickets = _tickets()

    assert tickets["massa-mf"]["LEVAIN-MF"] == D("400")
    assert tickets.get("levain-mf") == {"FARINHA-T55": D("200"), "AGUA-FILTRADA": D("200")}


def test_dois_paes_da_mesma_massa_somam_o_levain_uma_vez_cada(pao):
    outro = Recipe.objects.create(ref="outro-mf", output_sku="OUTRO-MF", name="Outro MF", batch_size=D("1"))
    RecipeItem.objects.create(recipe=outro, input_sku="MASSA-MF", quantity=D("860"), unit="g")
    craft.plan(pao[0], D("4"), date=date.today())
    craft.plan(outro, D("1"), date=date.today())

    assert _tickets().get("levain-mf") == {"FARINHA-T55": D("150"), "AGUA-FILTRADA": D("150")}


def test_o_recorte_por_preparo_acha_a_parte(pao):
    craft.plan(pao[0], D("4"), date=date.today())

    assert set(_tickets(base_recipe="LEVAIN-MF")) == {"levain-mf"}


def test_a_massa_com_lote_proprio_nao_pesa_o_levain_duas_vezes(pao):
    craft.plan(pao[1], D("1720"), date=date.today())

    assert _tickets().get("levain-mf") == {"FARINHA-T55": D("100"), "AGUA-FILTRADA": D("100")}
