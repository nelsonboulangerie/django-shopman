"""A tela mostra a Massa de Forma que a produção usa, e publicar uma cópia não muda a ficha (DEV-2026-1647)."""

from __future__ import annotations

from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec

import pytest
from django.apps import apps
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeItem, RecipeVersion
from shopman.craftsman.services import recipe_book as craftsman

from shopman.backstage.services import recipe_book

pytestmark = pytest.mark.django_db
NAME = "shopman.backstage.migrations.0124_massa_de_forma_igual_a_ficha"


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que põe a Massa de Forma igual à ficha em uso"
    return import_module(NAME)


def _sheet(ref, sku, batch, lines):
    sheet = Recipe.objects.create(ref=ref, name=ref, output_sku=sku, batch_size=batch, meta={"output_unit": "g"})
    for line in lines:
        RecipeItem.objects.create(recipe=sheet, **line)
    return sheet


def _live():
    """O alpha em 24/12/2026: a ficha certa, a versão 2 convertida com outro sentido e a digital de antes."""
    craftsman.bootstrap_entry_from_recipe(
        _sheet("massa-yudane", "YUDANE", 1900, [{"input_sku": sku, "quantity": 1000} for sku in ("FARINHA-ANACONDA-PREMIUM", "AGUA-FILTRADA")]),
    )
    sheet = _sheet("massa-forma", "MASSA-FORMA", 8200, _migration().SHEET.values())
    entry = craftsman.bootstrap_entry_from_recipe(sheet)
    craftsman.publish_version(_copy(entry))
    version = RecipeVersion.objects.get(entry=entry, number=2)
    amounts = {"FARINHA-ANACONDA-PREMIUM": "4900", "AGUA-FILTRADA": "500"}
    lines = [line for line in version.formula["ingredients"] if line["sku"] not in ("YUDANE", *amounts)]
    for sku, grams in amounts.items():
        role = "flour" if sku.startswith("FARINHA") else "liquid"
        lines.append(_line(sku, role, "additional", {"kind": "fixed", "unit": "g", "target": grams}))
    share = {"kind": "ratio", "basis": {"kind": "flour"}, "target": "10.204"}
    lines.append({**_line("YUDANE", "other", "included", share), "recipe_version_ref": "massa-yudane@1"})
    for index, line in enumerate(lines, start=1):
        line["ref"] = f"ingredient-{index}"
    RecipeVersion.objects.filter(pk=version.pk).update(formula={**version.formula, "ingredients": lines})
    # No alpha, a linha do yudane não guarda a que versão da receita dele se liga.
    RecipeItem.objects.filter(recipe=sheet, input_sku="YUDANE").update(meta={})
    return sheet


def _line(sku, role, composition, quantity):
    amount = {**quantity, "minimum": quantity["target"], "maximum": quantity["target"]}
    return {"sku": sku, "name": sku, "role": role, "composition": composition, "quantity": amount, "recipe_version_ref": ""}


def _copy(entry):
    current = RecipeEntry.objects.get(pk=entry.pk).current_version
    return craftsman.create_version(
        entry, formula=current.formula, yield_quantity=current.yield_quantity, yield_unit=current.yield_unit,
        source={"kind": "manual", "copied_from": current.version_ref},
    )


def _grams():
    return {item.input_sku: item.quantity for item in RecipeItem.objects.filter(recipe__ref="massa-forma")}


def _measured():
    return {sku: line["quantity"] for sku, line in _migration().SHEET.items()}


def _warned(monkeypatch):
    """O que a migração disse no log, uma frase por aviso."""
    said = []
    monkeypatch.setattr(_migration().logger, "warning", lambda message, *args: said.append(message % args))
    return said


def _other(value):
    """Um valor diferente do que está lá, do mesmo tipo. Tipo que ninguém previu reprova."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, dict):
        return {**value, "note": "a conferir com o dono"}
    if isinstance(value, Decimal):
        return value / 2
    if isinstance(value, int):
        return value + 50
    assert isinstance(value, str), f"falta dizer como mudar {value!r}"
    return "kg" if value == "g" else "AGUA-FILTRADA"


def test_publicar_uma_copia_deixa_as_quantidades_como_estao(monkeypatch):
    warned = _warned(monkeypatch)
    migration, sheet = _migration(), _live()
    migration.forwards(apps, None)
    assert warned == []
    migration.forwards(apps, None)
    assert len(warned) == 1 and "versão em uso é 3, esperada 2" in warned[0]

    entry = RecipeEntry.objects.get(ref="massa-forma")
    assert (entry.current_version.number, entry.current_version.notes) == (3, migration.REASON)
    assert entry.versions.get(number=2).status == RecipeVersion.Status.SUPERSEDED
    shown = {line["sku"]: Decimal(line["quantity"]["target"]) for line in entry.current_version.formula["ingredients"]}
    assert shown == _measured()
    assert _grams() == _measured()

    recipe_book.publish(_copy(entry), actor="gerente")
    assert _grams() == _measured()
    sheet.refresh_from_db()
    assert sheet.batch_size == 8200


def test_sem_a_migracao_a_copia_cortaria_o_yudane_pela_metade():
    _live()
    recipe_book.publish(_copy(RecipeEntry.objects.get(ref="massa-forma")), actor="gerente")
    assert round(_grams()["YUDANE"]) == 500


def test_qualquer_campo_que_a_casa_mudou_segura_a_migracao_e_e_dito(monkeypatch):
    """Percorre a mesma lista que a guarda usa: campo novo no modelo entra aqui sozinho."""
    warned = _warned(monkeypatch)
    _live()
    entry, fields = RecipeEntry.objects.get(ref="massa-forma"), _migration().line_fields(RecipeItem)
    assert {"input_sku", "quantity", "unit", "usable_factor", "is_optional", "sort_order", "meta"} <= set(fields)
    line = RecipeItem.objects.get(recipe__ref="massa-forma", input_sku="YUDANE")
    for field in fields:
        before = getattr(line, field)
        RecipeItem.objects.filter(pk=line.pk).update(**{field: _other(before)})
        warned.clear()
        _migration().forwards(apps, None)
        assert RecipeEntry.objects.get(pk=entry.pk).current_version_id == entry.current_version_id, field
        assert len(warned) == 1 and f"YUDANE: {field} " in warned[0], (field, warned)
        RecipeItem.objects.filter(pk=line.pk).update(**{field: before})

    warned.clear()
    _migration().forwards(apps, None)
    assert warned == [] and RecipeEntry.objects.get(pk=entry.pk).current_version.number == 3


def test_linha_nova_e_versao_nova_seguram_a_migracao_e_sao_ditas(monkeypatch):
    warned = _warned(monkeypatch)
    sheet = _live()
    entry = RecipeEntry.objects.get(ref="massa-forma")
    extra = RecipeItem.objects.create(recipe=sheet, input_sku="AGUA-FILTRADA", quantity=Decimal("0.25"), unit="L")
    _migration().forwards(apps, None)
    assert RecipeEntry.objects.get(pk=entry.pk).current_version_id == entry.current_version_id
    assert "AGUA-FILTRADA: input_sku não estava na ficha medida" in warned[0]
    extra.delete()

    craftsman.publish_version(_copy(entry))
    before = RecipeEntry.objects.get(pk=entry.pk).current_version_id
    _migration().forwards(apps, None)
    assert RecipeEntry.objects.get(pk=entry.pk).current_version_id == before
    assert "versão em uso é 3, esperada 2" in warned[1]


def test_banco_sem_a_receita_nao_avisa_nada(monkeypatch):
    warned = _warned(monkeypatch)
    _migration().forwards(apps, None)
    assert warned == []
