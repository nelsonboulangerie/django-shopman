"""A ficha do Campagne Passas & Castanhas com os números do dono (DEV-2026-1642)."""

from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec

from django.apps import apps
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeItem
from shopman.craftsman.services import recipe_book as craftsman
from shopman.offerman.models import Product

from shopman.backstage.projections.product_promise import build_product_promise
from shopman.shop.services import attributes
from shopman.shop.services.unit_weight_from_recipe import fill_unit_weight_from_recipe

NAME = "shopman.backstage.migrations.0126_campagne_passas_castanhas"


def _state():
    return [list(model.objects.order_by("pk").values()) for model in (Material, Product, RecipeItem, Recipe, RecipeEntry)]


def test_a_ficha_o_peso_e_os_alergenos_sao_os_do_dono(db, monkeypatch):
    assert find_spec(NAME) is not None, "falta a migração da ficha do Campagne Passas & Castanhas"
    migration = import_module(NAME)
    Material.objects.create(sku="PASSAS", name="Uvas-passas", unit="g", metadata={"diet": "vegan", "allergens": []})
    product = Product.objects.create(
        sku="CPX", name="Campagne", unit="un", base_price_q=3300, unit_weight_g=500,
        ingredients_text="Farinha, castanhas. CONTÉM: glúten e castanhas.",
        nutrition_facts={"energy_kcal": 275.0, "serving_size_g": 100, "auto_filled": False},
    )
    attributes.set(product, "alergenos", ["glúten"], source="manual")
    sheet = Recipe.objects.create(
        ref=migration.REF, name=migration.TO_REVIEW, output_sku="CPX", batch_size=1,
        meta={"output_unit": "un", "version_ref": f"{migration.REF}@1"},
    )
    RecipeItem.objects.create(recipe=sheet, input_sku="MASSA-CAMPAGNE", quantity=300, unit="g", meta={"allergens": ["glúten"], "note": "Massa do dia"})
    old_note = {"allergens": [], "note": "Recheio de 150 g em partes iguais, a conferir com o dono"}
    RecipeItem.objects.create(recipe=sheet, input_sku="PASSAS", quantity=50, unit="g", meta=old_note)
    entry = craftsman.bootstrap_entry_from_recipe(sheet)

    migration.forwards(apps, None)

    sheet.refresh_from_db()
    assert dict(sheet.items.filter(is_optional=False).values_list("input_sku", "quantity")) == {
        "MASSA-CAMPAGNE": 450, "PASSAS": 75, "CASTANHA-CAJU": Decimal("37.5"), "CASTANHA-DO-PARA": Decimal("37.5"),
    }
    entry = RecipeEntry.objects.get(ref=migration.REF)
    assert (sheet.name, entry.name) == ("Campagne Passas & Castanhas",) * 2
    assert entry.current_version.notes == f"{migration.REASON}\n\nAntes na tela: {migration.TO_REVIEW}."
    assert {i.input_sku: i.meta["note"] for i in sheet.items.all() if i.meta.get("note")} == {"MASSA-CAMPAGNE": "Massa do dia"}
    assert craftsman.execution_in_sync(entry.current_version, sheet)

    product.refresh_from_db()
    assert attributes.get(product, "alergenos") == ["glúten", "castanha-de-caju", "castanha-do-brasil"]
    assert product.ingredients_text.endswith("CONTÉM: glúten, castanha-de-caju e castanha-do-brasil.")
    RecipeItem.objects.filter(input_sku="MASSA-CAMPAGNE").update(quantity=600)
    assert fill_unit_weight_from_recipe(product) is False, "o peso é o que a casa garante, não a conta da ficha"
    weight = next(fact for fact in build_product_promise(product).facts if fact.fact == "unit_weight")
    assert weight.value == "500 g"
    assert not weight.is_stale, "o peso está assinado sobre a versão nova"
    assert weight.note.startswith("Peso garantido; sai em média 550 g.")

    after, warned = _state(), []
    monkeypatch.setattr(migration.logger, "warning", lambda message, *args: warned.append(message % args))
    migration.forwards(apps, None)
    assert _state() == after
    assert warned == [f"0126: a ficha {migration.REF} ficou como estava: nome '{migration.NAME}', ativa True"]


def test_com_rascunho_aberto_o_nome_da_tela_espera_quem_o_abriu(db):
    assert find_spec(NAME) is not None, "falta a migração da ficha do Campagne Passas & Castanhas"
    migration = import_module(NAME)
    sheet = Recipe.objects.create(ref=migration.REF, name=migration.TO_REVIEW, output_sku="CPX", batch_size=1, meta={"output_unit": "un"})
    RecipeItem.objects.create(recipe=sheet, input_sku="MASSA-CAMPAGNE", quantity=300, unit="g")
    entry = craftsman.bootstrap_entry_from_recipe(sheet)
    now = entry.current_version
    draft = craftsman.create_version(entry, formula=now.formula, yield_quantity=now.yield_quantity, yield_unit=now.yield_unit)

    migration.forwards(apps, None)

    entry.refresh_from_db()
    assert (entry.name, entry.current_version.notes) == (migration.TO_REVIEW, migration.REASON)
    assert entry.versions.get(pk=draft.pk).status == draft.status
