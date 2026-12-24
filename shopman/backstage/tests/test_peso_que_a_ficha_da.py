"""O peso anunciado não passa da massa da ficha, no seed e no banco vivo."""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal
from importlib import import_module
from math import ceil

from django.apps import apps
from django.conf import settings
from django.db.migrations.loader import MigrationLoader
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product

from shopman.shop.services.unit_weight_from_recipe import derive_unit_weight

#: SKU: (peso de antes, ficha, massa, gramas de massa).
WEIGHED = {
    "BGL": (230, "baguete-lanche", "MASSA-CIABATTA", 260),
    "BRBB": (100, "brioche-burger-bun", "MASSA-BRIOCHE", 60),
    "HOL": (80, "pao-hot-dog", "MASSA-BUTTER", 60),
    "KUBB": (90, "kuro-pan-burger", "MASSA-KUROPAN", 90),
}


def migration():
    found = [
        name for app, name in MigrationLoader(None).disk_migrations
        if app == "backstage" and name.endswith("peso_e_texto_que_o_seed_ja_corrigiu")
    ]
    assert found, "o banco vivo não recebe o peso e o texto que o seed já corrigiu"
    return import_module(f"shopman.backstage.migrations.{found[0]}")


def seed_assignment(name: str) -> ast.expr:
    tree = ast.parse((pathlib.Path(settings.BASE_DIR) / "config/management/commands/seed.py").read_text("utf-8"))
    return next(
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name
    )


def test_no_seed_nenhum_peso_digitado_passa_da_massa_da_ficha():
    """Só a ficha de linhas em grama, com o recheio: preparo em peça ou volume não se soma sem ponte."""
    typed = {row.elts[0].value: getattr(row.elts[8], "value", None) for row in seed_assignment("products_data").elts}
    waiting = {"CO"}  # o creme do Cornet espera os números do dono (#5852)
    over, checked = {}, 0
    for row in seed_assignment("recipes_data").elts:
        fields = {key.value: value for key, value in zip(row.keys, row.values, strict=True)}
        optional = {item.value for item in fields["optional"].elts} if "optional" in fields else set()
        sku, lines = fields["output_sku"].value, [line.elts for line in fields["items"].elts]
        if not typed.get(sku) or "production_mode" in fields or "units" in fields:
            continue
        checked += 1
        takes = sum(Decimal(qty.args[0].value) for ref, qty, *_ in lines if ref.value not in optional)
        raw = takes / Decimal(fields["batch_size"].args[0].value)
        if typed[sku] > raw:
            over[sku] = f"anuncia {typed[sku]} g, a ficha leva {raw} g"

    assert checked >= 40, "a varredura não encontrou fichas: o filtro quebrou?"
    assert set(over) == waiting, over


def _alpha():
    # As massas do banco vivo: a amanteigada rende menos do que leva.
    for dough, yields, takes in (("MASSA-CIABATTA", 1000, 1000), ("MASSA-BRIOCHE", 8000, 8040),
                                 ("MASSA-BUTTER", 8500, 8898), ("MASSA-KUROPAN", 8200, 8756)):
        recipe = Recipe.objects.create(
            ref=dough.lower(), name=dough, output_sku=dough, batch_size=yields, meta={"output_unit": "g"},
        )
        RecipeItem.objects.create(recipe=recipe, input_sku="FARINHA", quantity=takes, unit="g")
    for sku, weight in (("MELON", 100), ("MELSA", 200), ("BRBB2", 200), ("HOL4", 320), ("JB", 250),
                        ("AGUA-MINERAL-PRATA-310", 310), ("OUTRO", 100), *((s, w[0]) for s, w in WEIGHED.items())):
        portion = {"HOL": 80, "HOL4": 80, "KUBB": 90, "AGUA-MINERAL-PRATA-310": 500}.get(sku, 100)
        Product.objects.create(
            sku=sku, name=sku, unit="un", base_price_q=900, unit_weight_g=weight,
            nutrition_facts={"serving_size_g": portion, "servings_per_container": 3 if sku == "BGL" else 1,
                             "energy_kcal": 330.0, "auto_filled": False},
        )
    for sku, (_weight, ref, dough, grams) in WEIGHED.items():
        recipe = Recipe.objects.create(ref=ref, name=sku, output_sku=sku, batch_size=1)
        RecipeItem.objects.create(recipe=recipe, input_sku=dough, quantity=grams, unit="g")
    texts = migration().TEXTS
    for sku, fields in texts.items():
        Product.objects.filter(sku=sku).update(**{field: old for field, (old, _new) in fields.items()})


def test_o_peso_passa_a_ser_o_da_ficha_e_segue_a_ficha(db):
    _alpha()
    migration().forwards(apps, None)
    migration().forwards(apps, None)

    weights = dict(Product.objects.values_list("sku", "unit_weight_g"))
    for sku, (_weight, ref, *_dough) in WEIGHED.items():
        assert weights[sku] == derive_unit_weight(Recipe.objects.get(ref=ref)).announced_g, sku
    assert {sku: weights[sku] for sku in ("MELON", "MELSA", "BRBB2", "HOL4", "JB", "OUTRO")} == {
        "MELON": None, "MELSA": None, "BRBB2": 2 * weights["BRBB"], "HOL4": 4 * weights["HOL"], "JB": 250, "OUTRO": 100,
    }

    RecipeItem.objects.filter(recipe__ref="pao-hot-dog").update(quantity=100)
    Recipe.objects.get(ref="pao-hot-dog").save()
    assert Product.objects.get(sku="HOL").unit_weight_g == 87, "a ficha mudou e o peso ficou para trás"


def test_a_porcao_e_a_da_peca_e_o_texto_e_o_do_seed(db):
    _alpha()
    migration().forwards(apps, None)

    products = {product.sku: product for product in Product.objects.all()}
    for sku in WEIGHED:
        facts, weight = products[sku].nutrition_facts, products[sku].unit_weight_g
        assert facts["servings_per_container"] == max(1, ceil(weight / facts["serving_size_g"])), sku
    assert (products["BRBB"].nutrition_facts["serving_size_g"], products["BRBB"].nutrition_facts["energy_kcal"]) == (50, 165)
    assert products["HOL4"].nutrition_facts["serving_size_g"] == products["HOL"].nutrition_facts["serving_size_g"] == 52
    for row in seed_assignment("products_data").elts:
        sku, text = row.elts[0].value, row.elts[2].value
        if sku in migration().TEXTS:
            assert products[sku].short_description == text
    assert products["AGUA-MINERAL-PRATA-310"].ingredients_text == "Água mineral natural sem gás."
    assert set(products["BGL"].keywords.names()) == {"pao", "baguete", "levain", "lanche", "individual"}
    assert products["BGL"].metadata["approx_dimensions"] == "aprox. 26 x 5 x 4 cm"


def test_a_ficha_que_pede_a_peca_acompanha_o_peso_dela(db):
    """O Jambon-Beurre leva 1 Baguete Lanche: a linha dizia 230 g, e o pão passou a pesar 142."""
    _alpha()
    sandwich = Recipe.objects.create(ref="jambon-beurre", name="JB", output_sku="JB", batch_size=1)
    old = {"unit_weight_g": 230, "grams_per_unit": 230, "note": "pão inteiro"}
    lines = {
        name: RecipeItem.objects.create(recipe=recipe, input_sku="BGL", quantity=1, unit="un", meta=meta)
        for name, recipe, meta in (
            ("antiga", sandwich, old),
            ("sem peso", Recipe.objects.create(ref="r2", name="R2", output_sku="R2", batch_size=1), {}),
            ("da casa", Recipe.objects.create(ref="r3", name="R3", output_sku="R3", batch_size=1), {"unit_weight_g": 200}),
        )
    }

    migration().forwards(apps, None)

    weight = Product.objects.get(sku="BGL").unit_weight_g
    now = {name: RecipeItem.objects.get(pk=line.pk) for name, line in lines.items()}
    assert now["antiga"].meta == {"unit_weight_g": weight, "grams_per_unit": weight, "note": "pão inteiro"}
    assert now["sem peso"].meta == {"unit_weight_g": weight, "grams_per_unit": weight}
    assert now["da casa"].meta == {"unit_weight_g": 200}
    assert {line.quantity for line in now.values()} == {1}


def test_o_que_a_casa_ja_editou_fica(db):
    _alpha()
    Product.objects.filter(sku="BRBB").update(unit_weight_g=90, short_description="Texto da casa")
    Product.objects.filter(sku="BGL").update(short_description="Texto da casa", unit_weight_g=200)
    sandwich = Recipe.objects.create(ref="jambon-beurre", name="JB", output_sku="JB", batch_size=1)
    line = RecipeItem.objects.create(recipe=sandwich, input_sku="BGL", quantity=1, unit="un", meta={"unit_weight_g": 230})
    RecipeItem.objects.filter(recipe__ref="baguete-lanche").update(quantity=200)
    before = Product.objects.filter(sku="BRBB").values().get()

    migration().forwards(apps, None)

    assert Product.objects.filter(sku="BRBB").values().get() == before
    # O pacote e a linha do sanduíche seguem o peso que a casa deu à peça.
    assert Product.objects.get(sku="BRBB2").unit_weight_g == 180
    line.refresh_from_db()
    assert line.meta == {"unit_weight_g": 200, "grams_per_unit": 200}
    assert Product.objects.get(sku="BGL").short_description == "Texto da casa"
    assert RecipeItem.objects.get(recipe__ref="baguete-lanche").quantity == 200
