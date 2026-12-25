"""Publicar não apaga da ficha o que a fórmula não conhece: opcional, nota e aproveitamento (DEV-2026-1657)."""

from decimal import Decimal

import pytest
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeItem
from shopman.craftsman.services import recipe_book as craftsman

from shopman.backstage.services.recipe_book import publish

pytestmark = pytest.mark.django_db


def whole_sheet(sheet):
    """A cabeça e as linhas da ficha com os campos tirados do modelo: campo novo que se perca ao publicar reprova.

    Fica de fora a chave, o vínculo com a versão, a data, e a ordem das linhas, que segue a da fórmula.
    """
    def fields(obj, skipped, links):
        read = {f.name: getattr(obj, f.name) for f in obj._meta.concrete_fields if f.name not in ("id", *skipped)}
        return {**read, "meta": {key: value for key, value in obj.meta.items() if key not in links}}

    return fields(sheet, ("updated_at",), ("version_ref", "output_unit")), {
        line.input_sku: fields(line, ("recipe", "sort_order"), ("recipe_version_ref", "composition")) for line in sheet.items.all()
    }


@pytest.fixture
def cornet():
    """O Cornet do seed: baunilha na fórmula, chocolate como alternativa, e a nota de cada linha."""
    cream = Recipe.objects.create(
        ref="creme-baunilha", name="Creme", output_sku="CREME-BAUNILHA", batch_size=1000, meta={"output_unit": "g"},
    )
    RecipeItem.objects.create(recipe=cream, input_sku="LEITE", quantity=1000, unit="g")
    sheet = Recipe.objects.create(ref="cornet", name="Cornet", output_sku="CORNET", batch_size=1000, meta={"output_unit": "g"})
    for sku, grams, factor, optional, note in (
        ("MASSA", 960, "1", False, ""),
        ("CREME-BAUNILHA", 40, "0.9", False, "Recheio do dia"),
        ("CREME-CHOCOLATE", 40, "0.8", True, "Alternativa ao de baunilha"),
    ):
        RecipeItem.objects.create(
            recipe=sheet, input_sku=sku, quantity=grams, unit="g", usable_factor=Decimal(factor), is_optional=optional,
            meta={"allergens": ["leite"], **({"note": note} if note else {})},
        )
    return craftsman.bootstrap_entry_from_recipe(sheet)


def _sheet():
    return whole_sheet(Recipe.objects.get(ref="cornet"))


def _note(sku):
    return _sheet()[1].get(sku, {"meta": {}})["meta"].get("note")


def _publish(change=None):
    """Copia a versão em uso, muda o que ``change`` mandar em cada linha e publica."""
    entry = RecipeEntry.objects.get(ref="cornet")
    ingredients = [{**line, **(change or {}).get(line["sku"], {})} for line in entry.current_version.formula["ingredients"]]
    formula = {**entry.current_version.formula, "ingredients": ingredients}
    source = {"kind": "manual", "copied_from": entry.current_version.version_ref}
    return publish(craftsman.create_version(entry, formula=formula, yield_quantity="1000", yield_unit="g", source=source))


def test_a_copia_deixa_cada_linha_como_estava(cornet):
    before = _sheet()
    for _ in range(2):
        sheet = _publish()
        assert _sheet() == before
        assert craftsman.execution_in_sync(RecipeEntry.objects.get(ref="cornet").current_version, sheet)


@pytest.mark.parametrize("sku", ["MASSA", "CREME-BAUNILHA"])
def test_a_nota_escrita_na_tela_vale_e_a_apagada_la_some(cornet, sku):
    _publish({sku: {"note": "Nova nota"}})
    assert _note(sku) == "Nova nota"
    assert _note("CREME-CHOCOLATE") == "Alternativa ao de baunilha"

    _publish({sku: {"note": ""}})
    assert _note(sku) is None


def test_o_opcional_que_entra_na_formula_deixa_de_ser_opcional(cornet):
    _publish({"CREME-BAUNILHA": {"sku": "CREME-CHOCOLATE", "name": "Creme de Chocolate", "recipe_version_ref": ""}})
    lines = _sheet()[1]
    assert set(lines) == {"MASSA", "CREME-CHOCOLATE"}
    assert lines["CREME-CHOCOLATE"]["is_optional"] is False
