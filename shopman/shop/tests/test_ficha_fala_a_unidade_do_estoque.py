"""A ficha pede o pão na unidade em que o estoque o conta: um croque tira um quinto, não 60 pães (DEV-2026-1620)."""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec
from io import StringIO

import pytest
from django.apps import apps
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem
from shopman.offerman.models import Product
from shopman.stockman import stock

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters.cost import RecipeCostBackend
from shopman.shop.services import made_to_order
from shopman.shop.tests.test_made_to_order_ingredient_consumption import (  # noqa: F401
    _cancelar,
    _pedido,
    _saldo,
    _ticket,
    catalogo,
    deposito,
)

pytestmark = pytest.mark.django_db

SEED = pathlib.Path(__file__).resolve().parents[3] / "config/management/commands/seed.py"
MIGRATION = "shopman.shop.migrations.0158_ficha_em_peca"
#: O que o alpha tinha: (produto, pão, gramas, peso do pão no cadastro, fração certa). A Baguete Lanche
#: aqui já pesa 142 g, como o cadastro vai dizer: o Jambon-Beurre segue 1 peça.
ALPHA = (
    ("CQMO", "CPG", "60", 300, "0.200"), ("CQMA", "CPG", "60", 300, "0.200"), ("CQCOM", "CPG", "60", 300, "0.200"),
    ("QJQT", "FORMA", "110", 350, "0.314"), ("PERDU", "BRNT", "26", 210, "0.124"), ("JB", "BGL", "230", 142, "1.000"),
)


def _seed_table(name):
    for node in ast.walk(ast.parse(SEED.read_text())):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return node.value.elts
    raise AssertionError(f"{name} não está no seed")


def _seed_lines():
    """(produto, insumo, quantidade, unidade) de cada linha de ficha do seed que gasta um produto da casa."""
    for sku, unit in ((row.elts[0].value, row.elts[4].value) for row in _seed_table("products_data")):
        Product.objects.get_or_create(sku=sku, defaults={"name": sku, "base_price_q": 1, "unit": unit})
    house = set(Product.objects.values_list("sku", flat=True))
    for node in _seed_table("recipes_data"):
        recipe = {key.value: value for key, value in zip(node.keys, node.values, strict=True) if key is not None}
        units = ast.literal_eval(recipe["units"]) if "units" in recipe else {}
        for line in recipe["items"].elts:
            sku = line.elts[0].value
            if sku in house:
                noted = "notes" in recipe and ast.literal_eval(recipe["notes"]).get(sku)
                assert sku not in units or noted, f"{recipe['output_sku'].value}: {sku} em peça, sem nota das gramas"
                yield recipe["output_sku"].value, sku, Decimal(line.elts[1].args[0].value), units.get(sku, "g")


def _recipe(output_sku, input_sku, quantity, unit) -> RecipeItem:
    recipe = Recipe.objects.create(
        ref=f"ficha-{output_sku.lower()}", name=output_sku, output_sku=output_sku, batch_size=1,
        production_mode=ProductionMode.MADE_TO_ORDER,
    )
    return RecipeItem.objects.create(recipe=recipe, input_sku=input_sku, quantity=quantity, unit=unit)


def test_toda_ficha_do_seed_passa_pela_regra_de_unidade_do_core():
    refused = []
    for output_sku, input_sku, quantity, unit in _seed_lines():
        try:
            RecipeItem(input_sku=input_sku, quantity=quantity, unit=unit).clean()
        except ValidationError as error:
            refused.append(f"{output_sku}: {input_sku} {quantity} {unit} ({error.messages[0]})")
    assert refused == []


@pytest.mark.parametrize(("sku", "bread", "sold", "left"), [("CQMO", "CPG", 1, "11.8"), ("QJQT", "FORMA", 3, "11.058")])
def test_a_venda_tira_a_fracao_do_pao_e_cancelar_devolve_a_mesma(deposito, sku, bread, sold, left):  # noqa: F811
    _recipe(*next(line for line in _seed_lines() if line[:2] == (sku, bread)))
    stock.receive(quantity=Decimal("12"), sku=bread, position=deposito, reason="fornada")
    order = _pedido("UM-LANCHE", [(sku, sold)])
    _ticket(order, [{"line_id": "1", "sku": sku, "qty": sold}])

    record = made_to_order.consume(order)
    assert _saldo(bread) == Decimal(left)
    assert "shortfalls" not in record

    _cancelar(order)
    made_to_order.settle_cancellation(order)
    assert _saldo(bread) == Decimal("12")


def _as_in_alpha():
    for output_sku, input_sku, grams, weight, _fraction in ALPHA:
        Product.objects.update_or_create(
            sku=input_sku, defaults={"name": input_sku, "base_price_q": 1, "unit": "un", "unit_weight_g": weight},
        )
        _recipe(output_sku, input_sku, Decimal(grams), "g")


def test_a_migracao_troca_grama_por_peca_so_no_valor_de_hoje():
    assert find_spec(MIGRATION), "falta a migração das fichas do alpha"
    _as_in_alpha()
    curated = _recipe("OUTRO", "CPG", Decimal("60"), "g")
    RecipeItem.objects.filter(recipe__output_sku="CQCOM").update(quantity=Decimal("75"))
    import_module(MIGRATION).forwards(apps, None)
    import_module(MIGRATION).forwards(apps, None)  # de novo não muda nada

    found = {item.recipe.output_sku: item for item in RecipeItem.objects.select_related("recipe")}
    for output_sku, _input_sku, grams, weight, fraction in ALPHA:
        item = found[output_sku]
        if output_sku == "CQCOM":  # a casa já mudou este: não é mais o valor que se corrige
            assert (item.quantity, item.unit) == (Decimal("75"), "g")
            continue
        assert (item.quantity, item.unit) == (Decimal(fraction), "un")
        assert f"{grams} g" in item.meta["note"]
        assert item.meta["unit_weight_g"] == item.meta["grams_per_unit"] == weight
        item.clean()
    assert found["OUTRO"].quantity == curated.quantity


def test_o_custo_do_croque_conta_um_quinto_do_pao(monkeypatch):
    from shopman.shop.adapters import cost

    whole = cost._cost_per_output_unit
    monkeypatch.setattr(
        cost, "_cost_per_output_unit", lambda sku, *, depth: Decimal(500) if sku == "CPG" else whole(sku, depth=depth),
    )
    _recipe(*next(line for line in _seed_lines() if line[:2] == ("CQMO", "CPG")))
    assert RecipeCostBackend().get_cost("CQMO") == 100  # um quinto de R$ 5,00


def test_a_ficha_errada_no_banco_vira_aviso_e_fecha_corrigida():
    from shopman.shop.services import sku_namespace

    def cycle():
        cache.clear()
        call_command("check_watchman_alerts", group="fast", stdout=StringIO())
        return list(
            OperatorAlert.objects.filter(resolved_at__isnull=True, message__contains="CQMO pede CPG")
        )

    Product.objects.update_or_create(sku="CPG", defaults={"name": "Campagne", "base_price_q": 1, "unit": "un"})
    item = _recipe("CQMO", "CPG", Decimal("60"), "g")
    bread = _recipe("CPG", "MASSA-SEM-CADASTRO", Decimal("300"), "g").recipe
    Recipe.objects.filter(pk=bread.pk).update(batch_size=280, meta={"output_unit": "g"})
    alerts = cycle()
    assert len(alerts) == 1 and "\u2014" not in alerts[0].message
    assert "CQMO pede CPG em g, e o estoque conta em un; CPG rende em g, e o estoque conta em un." in alerts[0].message
    assert "MASSA-SEM-CADASTRO" not in alerts[0].message  # insumo sem cadastro não tem unidade a divergir

    RecipeItem.objects.filter(pk=item.pk).update(quantity=Decimal("0.2"), unit="un")
    assert sku_namespace.find_recipe_unit_mismatches() == ["CPG rende em g, e o estoque conta em un"]
    Recipe.objects.filter(pk=bread.pk).update(batch_size=1, meta={"output_unit": "un"})
    assert cycle() == []
