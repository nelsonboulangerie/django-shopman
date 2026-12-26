"""O texto de ingredientes diz a farinha e o sal que a casa usa, e troca só o que ainda está como estava (DEV-2026-1705)."""

import ast
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

import pytest
from django.apps import apps
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product

from shopman.backstage.services.recipe_book import material_profiles_for

NAME = "shopman.backstage.migrations.0132_texto_de_ingredientes_com_os_nomes_certos"
TODAY = "Farinha de trigo T65, Água filtrada, Fermento natural (levain), Sal marinho, Malte."
RIGHT = "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Sal refinado, Farinha de trigo integral."


pytestmark = pytest.mark.django_db


def the_migration():
    assert find_spec(NAME) is not None, "falta a migração do texto de ingredientes"
    return import_module(NAME)


def product(sku, text):
    return Product.objects.create(
        sku=sku, name=sku, base_price_q=1000, ingredients_text=text,
        nutrition_facts={"energy_kcal": 243.0, "serving_size_g": 100, "auto_filled": False},
    )


def line(ref, sku, label=None):
    recipe, _ = Recipe.objects.get_or_create(ref=ref, defaults={"name": ref, "output_sku": ref.upper(), "batch_size": 1})
    meta = {"allergens": ["glúten"], "note": "a conferir", **({"label": label} if label else {})}
    return RecipeItem.objects.create(recipe=recipe, input_sku=sku, quantity=100, unit="g", meta=meta)


def label_of(item):
    item.refresh_from_db()
    assert item.meta["note"] == "a conferir", "a linha da ficha só muda no rótulo"
    return item.meta.get("label")


def test_troca_so_o_texto_que_ainda_esta_igual_e_conta_no_historico():
    migration = the_migration()
    bread, edited = product("TRADI", TODAY), product("BAT", "Farinha, água, levain e sal.")

    migration.forwards(apps, None)

    bread.refresh_from_db()
    edited.refresh_from_db()
    assert bread.ingredients_text == RIGHT
    assert bread.nutrition_facts == {"energy_kcal": 243.0, "serving_size_g": 100, "auto_filled": False}
    assert "DEV-2026-1705" in bread.history.first().history_change_reason
    assert edited.ingredients_text == "Farinha, água, levain e sal."

    migration.forwards(apps, None)
    assert bread.history.count() == 2, "rodar de novo não regrava"


def test_o_rotulo_da_ficha_e_corrigido_e_a_volta_devolve_tudo():
    migration = the_migration()
    bread = product("TRADI", TODAY)
    flour = line("massa-pita", "FARINHA-NOVARA-T55", "Farinha de trigo T65")
    house = line("massa-forma", "FARINHA-ANACONDA-PREMIUM", "Farinha de trigo T55")
    salt = line("massa-pita", "SAL-REFINADO", "Sal marinho")
    unlabelled = line("massa-ciabatta", "FARINHA-NOVARA-T55")
    lines = (flour, house, salt, unlabelled)
    anaconda = Material.objects.create(
        sku="FARINHA-ANACONDA-PREMIUM", name="Farinha de trigo premium", unit="g", metadata={"brand": "Anaconda"},
    )

    migration.forwards(apps, None)

    assert [label_of(item) for item in lines] == [
        "Farinha de trigo T55", "Farinha de trigo", "Sal refinado", "Farinha de trigo T55",
    ]
    anaconda.refresh_from_db()
    assert anaconda.metadata == {"brand": "Anaconda", "label": "Farinha de trigo", "label_before": ""}
    assert anaconda.name == "Farinha de trigo premium"

    migration.backwards(apps, None)

    assert [label_of(item) for item in lines] == ["Farinha de trigo T65", "Farinha de trigo T55", "Sal marinho", None]
    assert not any("label_before" in item.meta for item in lines), "a volta não deixa marca"
    anaconda.refresh_from_db()
    bread.refresh_from_db()
    assert anaconda.metadata == {"brand": "Anaconda"}
    assert bread.ingredients_text == TODAY


def test_a_volta_nao_mexe_no_que_a_ida_nao_trocou():
    migration = the_migration()
    bread = product("TRADI", RIGHT)
    flour = line("massa-pita", "FARINHA-NOVARA-T55", "Farinha de trigo T55")
    anaconda = Material.objects.create(
        sku="FARINHA-ANACONDA-PREMIUM", name="Farinha de trigo premium", unit="g", metadata={"label": "Farinha de trigo"},
    )

    migration.forwards(apps, None)
    migration.backwards(apps, None)

    bread.refresh_from_db()
    anaconda.refresh_from_db()
    assert bread.ingredients_text == RIGHT
    assert bread.history.count() == 1
    assert label_of(flour) == "Farinha de trigo T55"
    assert anaconda.metadata == {"label": "Farinha de trigo"}


def test_nenhum_texto_novo_traz_nome_interno_codigo_ou_nome_antigo():
    migration = the_migration()
    assert len(migration.TEXTS) == 37
    for sku, (_before, after) in migration.TEXTS.items():
        for wrong in ("premium", "T65", "marinho", "Malte", "FARINHA-", "AGUA-", "\u2014"):
            assert wrong not in after, f"{sku}: {wrong}"


def test_linha_nova_da_ficha_nasce_com_o_nome_que_o_cliente_le():
    Material.objects.create(
        sku="FARINHA-ANACONDA-PREMIUM", name="Farinha de trigo premium", unit="g", metadata={"label": "Farinha de trigo"},
    )
    Material.objects.create(sku="AGUA-FILTRADA", name="Água filtrada", unit="g")
    formula = {"ingredients": [{"sku": "FARINHA-ANACONDA-PREMIUM"}, {"sku": "AGUA-FILTRADA"}]}

    labels = {sku: profile.get("label") for sku, profile in material_profiles_for(formula).items()}

    assert labels == {"FARINHA-ANACONDA-PREMIUM": "Farinha de trigo", "AGUA-FILTRADA": "Água filtrada"}


def test_o_seed_separa_o_nome_interno_do_nome_do_rotulo():
    source = Path(import_module("config.management.commands.seed").__file__).read_text()
    profiles = next(
        ast.literal_eval(node.value) for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "INGREDIENT_PROFILES"
    )
    anaconda = profiles["FARINHA-ANACONDA-PREMIUM"]
    assert (anaconda.get("name"), anaconda["label"]) == ("Farinha de trigo premium", "Farinha de trigo")
    assert [sku for sku, profile in profiles.items() if "premium" in profile["label"].lower()] == []
