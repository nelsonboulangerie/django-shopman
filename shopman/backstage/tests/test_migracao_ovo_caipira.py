"""O croque gasta o ovo caipira e continua dizendo ao cliente que tem ovos (DEV-2026-2054)."""

from __future__ import annotations

import ast
from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

import pytest
from django.apps import apps
from shopman.buyman.models import Material, MaterialConversion
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeItem
from shopman.offerman.models import Product

from shopman.shop.services.dietary_from_recipe import aggregate_dietary_from_recipe, allergen_gaps, derived_label
from shopman.shop.services.nutrition_from_recipe import _build_ingredients_text
from shopman.shop.services.recipe_bom import expand_recipe_items

pytestmark = pytest.mark.django_db
NAME = "shopman.backstage.migrations.0135_ovo_caipira_no_croque"
EGG = {
    "allergens": ["ovos"], "diet": "vegetarian",
    "nutrition": {"energy_kcal": 155, "carbohydrates_g": 1.1, "proteins_g": 13, "total_fat_g": 11},
}
CROQUES = {"croque-madame": "CQMA", "croque-complet": "CQCOM"}


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que leva o ovo caipira ao banco vivo"
    return import_module(NAME)


def _sheet(ref, sku, grams, **extra):
    sheet = Recipe.objects.create(ref=ref, name=ref, output_sku=sku, batch_size=1, meta={"output_unit": "un"}, **extra)
    RecipeItem.objects.create(recipe=sheet, input_sku="OVOS", quantity=grams, unit="g", meta={"label": "Ovos", "note": "da casa", **EGG})
    RecipeItem.objects.create(
        recipe=sheet, input_sku="QUEIJO", quantity=52, unit="g", meta={"label": "Queijo", "allergens": ["leite"], "diet": "vegetarian"},
    )
    return sheet


def _live():
    """O alpha em 29/12: as duas fichas, o adicional, e uma massa que usa o mesmo ovo de caixa."""
    Material.objects.create(
        sku="OVOS", name="Ovos", unit="g", shelf_life_days=28,
        metadata={**EGG, "brand": "JR Ovos", "supplier": "jr-ovos", "purchase": {"cost_origin": {}}},
    )
    for ref, sku in CROQUES.items():
        Product.objects.create(sku=sku, name=sku, base_price_q=4000)
        _sheet(ref, sku, 50)
    _sheet("massa-brioche", "MASSA-BRIOCHE", 50)
    Product.objects.create(sku="CQMO", name="Croque Monsieur", base_price_q=3500, metadata={"option_groups": [{
        "ref": "adicionais", "label": "Adicionais", "min": 0, "max": 2, "options": [
            {"ref": "ovo-frito", "label": "Ovo frito", "price_q": 400, "available": True, "consumes": [{"sku": "OVOS", "qty": "50", "unit": "g"}]},
            {"ref": "salada", "label": "Salada", "price_q": 300, "available": True, "consumes": [{"sku": "RUCULA", "qty": "10", "unit": "g"}]},
        ],
    }]})


def _egg_of(ref):
    return RecipeItem.objects.get(recipe__ref=ref, input_sku__startswith="OVO")


def _options():
    return Product.objects.get(sku="CQMO").metadata["option_groups"][0]["options"]


def _consumed():
    return {
        **{ref: _egg_of(ref).input_sku for ref in [*CROQUES, "massa-brioche"]},
        "ovo-frito": _options()[0]["consumes"][0]["sku"],
    }


def _customer_reads(sheet) -> str:
    return _build_ingredients_text(expand_recipe_items(sheet))


def _listen(monkeypatch) -> list[str]:
    lines: list[str] = []
    monkeypatch.setattr(_migration().logger, "warning", lambda message, *args: lines.append(message % args))
    return lines


BOX = dict.fromkeys([*CROQUES, "massa-brioche", "ovo-frito"], "OVOS")
FREE_RANGE = {**dict.fromkeys(BOX, "OVO-CAIPIRA"), "massa-brioche": "OVOS"}


def test_o_alergeno_ovos_e_o_texto_do_cliente_ficam():
    _migration()
    _live()
    sheets = {sku: Recipe.objects.get(ref=ref) for ref, sku in CROQUES.items()}
    before = {sku: (derived_label(sheet), _customer_reads(sheet)) for sku, sheet in sheets.items()}

    _migration().forwards(apps, None)

    for sku, sheet in sheets.items():
        product = Product.objects.get(sku=sku)
        assert (derived_label(sheet), _customer_reads(sheet)) == before[sku]
        assert "ovos" in derived_label(sheet)["alergenos"]
        assert "Ovos" in before[sku][1] and "caipira" not in before[sku][1].lower()
        aggregate_dietary_from_recipe(product)
        assert "ovos" in product.metadata["attributes"]["alergenos"]["value"]
    assert allergen_gaps(list(CROQUES.values())) == []
    # O adicional não tem ficha: o alérgeno dele é o do insumo que ele gasta.
    [spent] = _options()[0]["consumes"]
    assert Material.objects.get(sku=spent["sku"]).metadata["allergens"] == ["ovos"]
    # Sem o rótulo na linha, o cliente lê o do cadastro, que também não diz "caipira".
    RecipeItem.objects.filter(input_sku="OVO-CAIPIRA").update(meta={})
    assert "caipira" not in _customer_reads(sheets["CQMA"]).lower()
    assert "ovos" in derived_label(Recipe.objects.get(ref="croque-complet"))["alergenos"]


def test_so_o_croque_passa_a_gastar_o_ovo_caipira(monkeypatch):
    warned = _listen(monkeypatch)
    _live()
    option_before = _options()

    _migration().forwards(apps, None)
    _migration().forwards(apps, None)

    assert (_consumed(), warned) == (FREE_RANGE, [])
    for ref in CROQUES:
        line = _egg_of(ref)
        assert (line.quantity, line.unit, line.meta["note"]) == (Decimal("50"), "g", "da casa")
        entry = RecipeEntry.objects.get(ref=ref)
        assert "OVO-CAIPIRA" in {item["sku"] for item in entry.current_version.formula["ingredients"]}
        assert (entry.current_version.notes, entry.versions.count()) == (_migration().REASON, 1)
    option_before[0]["consumes"][0]["sku"] = "OVO-CAIPIRA"
    assert _options() == option_before

    egg = Material.objects.get(sku="OVO-CAIPIRA")
    assert (egg.name, egg.unit, egg.shelf_life_days) == ("Ovo caipira vermelho", "g", 28)
    # Fornecedor, marca e custo são do ovo de caixa: não se copiam.
    assert egg.metadata == {"label": "Ovos", **EGG}
    [counted] = MaterialConversion.objects.filter(material=egg)
    assert (counted.label, counted.to_base_factor, counted.kind, counted.supplier) == ("Ovo", Decimal("50"), "approximate", None)


def test_a_volta_devolve_o_consumo_e_guarda_o_insumo(monkeypatch):
    warned = _listen(monkeypatch)
    _live()
    _migration().forwards(apps, None)
    Material.objects.filter(sku="OVO-CAIPIRA").update(shelf_life_days=21)

    _migration().backwards(apps, None)
    _migration().backwards(apps, None)

    assert (_consumed(), warned) == (BOX, [])
    assert RecipeEntry.objects.get(ref="croque-madame").current_version.notes == _migration().UNDONE
    assert Material.objects.get(sku="OVO-CAIPIRA").shelf_life_days == 21
    _migration().forwards(apps, None)
    assert _consumed() == FREE_RANGE


@pytest.mark.parametrize("change, kept", [
    ("quantidade", "croque-madame"), ("outro ovo junto", "croque-madame"), ("ficha desligada", "croque-madame"),
    ("adicional com outra quantidade", "ovo-frito"), ("adicional com outra unidade", "ovo-frito"),
])
def test_o_que_a_casa_ja_mudou_fica_e_vai_para_o_log(monkeypatch, change, kept):
    warned = _listen(monkeypatch)
    _live()
    madame = Recipe.objects.get(ref="croque-madame")
    sandwich = Product.objects.get(sku="CQMO")
    entry = sandwich.metadata["option_groups"][0]["options"][0]["consumes"][0]
    if change == "quantidade":
        madame.items.filter(input_sku="OVOS").update(quantity=100)
    elif change == "outro ovo junto":
        RecipeItem.objects.create(recipe=madame, input_sku="OVO-CAIPIRA", quantity=10, unit="g", meta=EGG)
    elif change == "ficha desligada":
        Recipe.objects.filter(pk=madame.pk).update(is_active=False)
    else:
        entry.update({"qty": "60"} if "quantidade" in change else {"qty": "0.05", "unit": "kg"})
        sandwich.save(update_fields=["metadata"])
    lines = list(madame.items.order_by("pk").values_list("input_sku", "quantity"))
    options = _options()

    _migration().forwards(apps, None)

    assert list(madame.items.order_by("pk").values_list("input_sku", "quantity")) == (
        lines if kept == "croque-madame" else [("OVO-CAIPIRA", 50), ("QUEIJO", 52)]
    )
    assert (_options() == options) is (kept == "ovo-frito")
    assert _egg_of("croque-complet").input_sku == "OVO-CAIPIRA"
    assert len(warned) == 1 and kept in warned[0]


def test_ovo_caipira_ja_cadastrado_sem_alergeno_nao_entra_no_croque(monkeypatch):
    warned = _listen(monkeypatch)
    _live()
    Material.objects.create(sku="OVO-CAIPIRA", name="Ovo caipira", unit="g", metadata={"allergens": []})

    _migration().forwards(apps, None)

    assert _consumed() == BOX
    assert len(warned) == 1 and "alérgeno" in warned[0]


def test_banco_sem_os_insumos_da_casa_nao_ganha_nada(monkeypatch):
    warned = _listen(monkeypatch)
    _migration().forwards(apps, None)
    _migration().backwards(apps, None)
    assert (Material.objects.count(), warned) == (0, [])


def test_o_banco_novo_nasce_igual():
    """Lê o seed como dado: rodá-lo custa minutos."""
    migration = _migration()
    tree = ast.parse(Path(import_module("config.management.commands.seed").__file__).read_text())
    named = {
        node.targets[0].id: node.value for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
    }
    eggs = {}
    for recipe in named["recipes_data"].elts:
        fields = {key.value: value for key, value in zip(recipe.keys, recipe.values, strict=True)}
        eggs[fields["ref"].value] = [
            (line.elts[0].value, ast.unparse(line.elts[1])) for line in fields["items"].elts if line.elts[0].value.startswith("OVO")
        ]
    assert eggs["croque-madame"] == eggs["croque-complet"] == [("OVO-CAIPIRA", "Decimal('50')")]
    assert {ref for ref, lines in eggs.items() if ("OVO-CAIPIRA" in dict(lines))} == set(migration.SHEETS)

    [fried] = [option for option in ast.literal_eval(named["option_groups"])["CQMO"][0]["options"] if option["ref"] == "ovo-frito"]
    assert fried["consumes"] == [{"sku": "OVO-CAIPIRA", "qty": "50", "unit": "g"}]
    profiles, attrs = ast.literal_eval(named["INGREDIENT_PROFILES"]), ast.literal_eval(named["material_attrs"])
    assert profiles["OVO-CAIPIRA"] == {**profiles["OVOS"], "name": migration.NAME, "label": migration.LABEL}
    assert attrs["OVO-CAIPIRA"] == attrs["OVOS"]
    conversions = dict(zip([key.value for key in named["counting_conversions"].keys], named["counting_conversions"].values, strict=True))
    assert ast.unparse(conversions["OVO-CAIPIRA"]) == "('Ovo', Decimal('50'), Source.ESTIMATE)"
