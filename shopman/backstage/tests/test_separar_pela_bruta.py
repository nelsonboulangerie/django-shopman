"""A lista de separar mede o insumo pela bruta, a mesma conta de abrir o lote e de baixar do estoque.

A cebola da ficha rende 40%: 280 g limpos no produto são 700 g de cebola na mão e no estoque.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

import pytest
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.stockman import Position
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.projections.production import build_production_mise_en_place, build_production_weighing

pytestmark = pytest.mark.django_db


@pytest.fixture
def recheio(db):
    recheio = Recipe.objects.create(
        ref="recheio-br", name="Recheio", output_sku="RECHEIO-BR", batch_size=D("1000"), meta={"output_unit": "g"}
    )
    RecipeItem.objects.create(recipe=recheio, input_sku="CEBOLA-BR", quantity=D("280"), unit="g", usable_factor=D("0.4"))
    RecipeItem.objects.create(recipe=recheio, input_sku="QUEIJO-BR", quantity=D("300"), unit="g")
    return recheio


def _estoque(sku, gramas):
    deposito = Position.objects.get_or_create(ref="deposito-br", defaults={"name": "Depósito"})[0]
    StockMovements.receive(quantity=D(gramas), sku=sku, position=deposito, reason="t")


def _linhas(**modo):
    return {linha.sku: linha for linha in build_production_mise_en_place(selected_date=date.today(), **modo).lines}


@pytest.mark.parametrize("modo", [{}, {"expand": True}], ids=["direto", "até o insumo"])
def test_a_cebola_que_so_da_para_a_limpa_falta(recheio, modo):
    _estoque("CEBOLA-BR", 500)  # sobra para os 280 g limpos, falta para os 700 g brutos
    _estoque("QUEIJO-BR", 300)
    craft.plan(recheio, D("1000"), date=date.today())

    cebola, queijo = (_linhas(**modo)[sku] for sku in ("CEBOLA-BR", "QUEIJO-BR"))

    assert cebola.is_short
    assert (cebola.quantity_display, cebola.missing_display) == ("700\u00a0g", "200\u00a0g")
    assert cebola.annotation == "(≈ 280\u00a0g limpos)"
    assert (queijo.quantity_display, queijo.annotation, queijo.is_short) == ("300\u00a0g", "", False)


def test_a_quebra_por_receita_soma_o_total_da_linha(recheio):
    craft.plan(recheio, D("1000"), date=date.today())

    assert [parte.quantity_display for parte in _linhas()["CEBOLA-BR"].breakdown] == ["700\u00a0g"]


def test_a_perda_vale_dentro_do_preparo_do_pao(recheio):
    pao = Recipe.objects.create(ref="pao-br", name="Pão", output_sku="PAO-BR", batch_size=D("10"))
    RecipeItem.objects.create(recipe=pao, input_sku="RECHEIO-BR", quantity=D("500"), unit="g")
    craft.plan(pao, D("10"), date=date.today())

    # Quem limpa e pesa segue lendo a limpa: 28% do recheio, como o ticket diz.
    [ticket] = [t for t in build_production_weighing(selected_date=date.today()).tickets if t.recipe_ref == "recheio-br"]
    limpa = next(i for i in ticket.ingredients if i.sku == "CEBOLA-BR")
    cebola = _linhas(expand=True)["CEBOLA-BR"]
    assert D(cebola.quantity_display.split("\u00a0")[0].replace(",", ".")) == pytest.approx(
        D(limpa.theoretical_g) / D("0.4"), abs=D("1")
    )
