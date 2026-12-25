"""O óleo do recheio é de girassol, e a soja da forma untada segue em "pode conter" (DEV-2026-1638)."""

from __future__ import annotations

from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec

import pytest
from django.apps import apps
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeItem
from shopman.offerman.models import Product

from config.management.commands.apply_search_presence import PUBLIC_FAQ
from shopman.shop.models import FAQEntry, Shop
from shopman.shop.services import attributes

pytestmark = pytest.mark.django_db
NAME = "shopman.backstage.migrations.0122_oleo_de_girassol_no_recheio"


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que leva o óleo de girassol ao banco vivo"
    return import_module(NAME)


def _oil(sku, name, allergens, saturated):
    nutrition = {
        "energy_kcal": 884, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 100,
        "saturated_fat_g": saturated, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 0,
    }
    return Material.objects.create(
        sku=sku, name=name, unit="g", metadata={"allergens": allergens, "diet": "vegan", "nutrition": nutrition},
    )


def _live():
    """O banco vivo depois da 0121: ficha com óleo de soja, e o "pode conter" já gravado."""
    soy = _oil("OLEO-SOJA", "Óleo de soja", ["soja"], 15.6)
    _oil("OLEO-GIRASSOL", "Óleo de girassol", [], 10)
    filling = Recipe.objects.create(
        ref="recheio-frango", name="Recheio de Frango", output_sku="RECHEIO-FRANGO", batch_size=Decimal("200"), meta={"output_unit": "g"},
    )
    RecipeItem.objects.create(
        recipe=filling, input_sku="OLEO-SOJA", quantity=Decimal("200"), unit="g", meta={"label": "Óleo de soja", **soy.metadata},
    )
    for sku, own_table in (("FFGO", True), ("FFGOP", False)):
        product = Product.objects.create(
            sku=sku, name=sku, base_price_q=2000, unit_weight_g=100, ingredients_text="Óleo de soja, Colorau.",
            nutrition_facts={"serving_size_g": 100, "saturated_fat_g": 15.6, "auto_filled": not own_table},
        )
        attributes.set(product, "alergenos", ["soja"], source="recipe")
        attributes.set_may_contain(product, ["soja"])
        pastry = Recipe.objects.create(ref=sku.lower(), name=sku, output_sku=sku, batch_size=1)
        RecipeItem.objects.create(recipe=pastry, input_sku="RECHEIO-FRANGO", quantity=100, unit="g")
    Shop.objects.create(name="Loja", food_safety_notice=_migration().NOTICE[0])
    FAQEntry.objects.create(question="E quanto a alérgenos?", answer=_migration().ANSWER[0], search_terms="glúten, trigo")
    return filling


def _says(sku):
    product = Product.objects.get(sku=sku)
    contains = attributes.get(product, "alergenos")
    return contains, attributes.may_contain(product, contains)


def test_a_ficha_diz_girassol_e_o_cliente_le_pode_conter_soja():
    migration, filling = _migration(), _live()
    assert _says("FFGO") == (["soja"], ())

    migration.forwards(apps, None)
    migration.forwards(apps, None)

    line = filling.items.get()
    assert (line.input_sku, line.quantity, line.unit) == ("OLEO-GIRASSOL", Decimal("200"), "g")
    assert (line.meta["label"], line.meta["allergens"]) == ("Óleo de girassol", [])
    current = RecipeEntry.objects.get(ref="recheio-frango").current_version
    assert current.formula["ingredients"][0]["sku"] == "OLEO-GIRASSOL"
    assert current.notes == migration.REASON
    assert _says("FFGO") == _says("FFGOP") == ([], ("soja",))
    whole, mini = Product.objects.get(sku="FFGO"), Product.objects.get(sku="FFGOP")
    # A tabela da ficha se refaz; a que a casa escreveu fica, e só a palavra muda no texto.
    assert mini.ingredients_text == "Óleo de girassol."
    assert mini.nutrition_facts["saturated_fat_g"] == 10
    assert whole.ingredients_text == "Óleo de girassol, Colorau."
    assert whole.nutrition_facts["saturated_fat_g"] == 15.6
    notice = Shop.objects.get().food_safety_notice
    assert "Untamos formas, placas e caixas de massa com óleo de soja" in notice
    assert "mostarda, sulfitos" in notice
    entry = FAQEntry.objects.get()
    assert (entry.answer, entry.search_terms) == (migration.ANSWER[1], "glúten, trigo, soja, mostarda, sulfitos")
    assert Material.objects.get(sku="OLEO-SOJA").is_active


def test_a_lista_escrita_a_mao_e_a_nota_da_linha_ficam(monkeypatch):
    """A lista que veio da ficha se refaz; a escrita à mão fica, e a migração avisa no log."""
    migration, filling = _migration(), _live()
    attributes.set(Product.objects.get(sku="FFGO"), "alergenos", ["soja"], source="manual")
    line = filling.items.get()
    filling.items.update(meta={**line.meta, "note": "conferir a marca"})
    warned: list[str] = []
    monkeypatch.setattr(migration.logger, "warning", lambda message, *args: warned.append(message % args))

    migration.forwards(apps, None)

    assert _says("FFGO") == (["soja"], ())
    assert _says("FFGOP") == ([], ("soja",))
    assert len(warned) == 1 and "FFGO tem alérgeno ou dieta escritos à mão" in warned[0]
    line = filling.items.get()
    assert (line.meta["label"], line.meta["note"]) == ("Óleo de girassol", "conferir a marca")


def test_o_que_a_casa_ja_mudou_fica():
    migration, filling = _migration(), _live()
    filling.items.update(quantity=Decimal("150"))
    Shop.objects.update(food_safety_notice="Outro aviso.")
    FAQEntry.objects.update(answer="Outra resposta.")

    migration.forwards(apps, None)

    # A ficha segue com óleo de soja, e o folhado segue dizendo soja.
    assert filling.items.get().input_sku == "OLEO-SOJA"
    assert _says("FFGO") == (["soja"], ())
    assert "Óleo de soja" in Product.objects.get(sku="FFGO").ingredients_text
    assert (Shop.objects.get().food_safety_notice, FAQEntry.objects.get().answer) == ("Outro aviso.", "Outra resposta.")


def test_o_banco_novo_nasce_com_os_mesmos_textos():
    from pathlib import Path

    seed = Path(import_module("config.management.commands.seed").__file__).read_text()
    joined = "".join(part.strip().strip('"') if part.strip().startswith('"') else part for part in seed.splitlines())
    assert _migration().NOTICE[1] in joined
    [entry] = [entry for entry in PUBLIC_FAQ if entry["answer"] == _migration().ANSWER[1]]
    assert set(_migration().SEARCH_TERMS) <= set(entry["search_terms"].split(", "))
