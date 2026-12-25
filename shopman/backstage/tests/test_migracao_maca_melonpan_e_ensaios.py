"""As decisões do dono de 24/12/2026 chegam ao banco vivo, só onde o valor é o antigo (DEV-2026-1637)."""

from __future__ import annotations

from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec

import pytest
from django.apps import apps
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeItem
from shopman.offerman.models import Product

from shopman.shop.services import attributes

pytestmark = pytest.mark.django_db
NAME = "shopman.backstage.migrations.0127_maca_melonpan_e_ensaios"


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que leva as decisões do dono ao banco vivo"
    return import_module(NAME)


def _warned(monkeypatch):
    """O que a migração disse no log, uma frase por aviso."""
    said = []
    monkeypatch.setattr(_migration().logger, "warning", lambda message, *args: said.append(message % args))
    return said


def _product(sku, short="", **fields):
    return Product.objects.create(sku=sku, name=sku, base_price_q=1000, short_description=short, **fields)


def _sheet(ref, sku, input_sku):
    recipe = Recipe.objects.create(ref=ref, name=ref, output_sku=sku, batch_size=Decimal("1"))
    RecipeItem.objects.create(recipe=recipe, input_sku=input_sku, quantity=Decimal("30"), unit="g")
    RecipeEntry.objects.create(ref=ref, name=ref, output_sku=sku)
    return recipe


def test_as_decisoes_chegam_ao_banco_vivo(monkeypatch):
    warned = _warned(monkeypatch)
    _product("MA", "Doce de maçã da casa", ingredients_text="Farinha, maçã, canela.")
    _product("CN", "Folhado recheado, dobrado em meia-lua")
    _sheet("maca", "MA", "RECHEIO-MACA")
    RecipeEntry.objects.filter(ref="maca").update(notes="Nota da casa")
    chausson = _sheet("folhado-dia", "CN", "RECHEIO-MACA")
    _product("MELON", _migration().SHORT["MELON"][0])
    _product("MELSA", "Texto que a casa já trocou")
    _product("BGG")
    _sheet("baguete-gergelim", "BGG", "GERGELIM")
    Material.objects.create(sku="BGG", name="Baguete Gergelim", unit="un")
    _product("ENSAIO-PAO-1")

    _migration().forwards(apps, None)

    apple = Product.objects.get(sku="MA")
    assert (apple.is_published, apple.ingredients_text) == (False, _migration().APPLE_TEXT)
    assert apple.short_description == "Massa amanteigada no formato de maçã, com recheio de creme"
    assert attributes.get(apple, "alergenos") == ["glúten", "leite", "ovos"]
    assert not Recipe.objects.get(ref="maca").is_active
    entry = RecipeEntry.objects.get(ref="maca")
    assert (entry.is_active, entry.notes) == (False, f"Nota da casa\n\n{_migration().APPLE_REASON}")
    chausson.refresh_from_db()
    assert chausson.is_active and Product.objects.get(sku="CN").is_published
    assert "massa amanteigada" in Product.objects.get(sku="MELON").short_description
    assert Product.objects.get(sku="MELSA").short_description == "Texto que a casa já trocou"
    assert not Material.objects.get(sku="BGG").is_active
    rehearsal = Product.objects.get(sku="ENSAIO-PAO-1")
    assert (rehearsal.is_published, rehearsal.is_sellable) == (False, False)
    assert warned == ["0127: MELSA ficou como estava, porque a descrição dele mudou"]


def test_o_que_a_casa_ja_mudou_fica_e_o_log_diz(monkeypatch):
    warned = _warned(monkeypatch)
    _product("MA", "Maçã com creme, volta em janeiro")
    recipe = _sheet("maca", "MA", "RECHEIO-MACA")
    Material.objects.create(sku="BGG", name="Baguete Gergelim", unit="un")

    _migration().forwards(apps, None)

    assert Product.objects.get(sku="MA").is_published
    recipe.refresh_from_db()
    assert recipe.is_active
    assert Material.objects.get(sku="BGG").is_active
    assert [line.split(":")[0] for line in warned] == ["0127", "0127"]
    assert "MA ficou" in warned[0] and "BGG segue ativa" in warned[1]
