"""Publicar a receita não apaga o aproveitamento que a casa mediu (DEV-2026-1627)."""

from contextlib import suppress
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.craftsman.services import recipe_book as craftsman

from shopman.backstage.services.exceptions import RecipeBookServiceError
from shopman.backstage.services.recipe_book import publish

pytestmark = pytest.mark.django_db


def _line(sku, grams):
    quantity = {"kind": "fixed", "minimum": grams, "target": grams, "maximum": grams, "unit": "g"}
    return {"ref": sku.lower(), "sku": sku, "name": sku, "role": "other", "composition": "additional", "recipe_version_ref": "", "quantity": quantity}


@pytest.fixture
def filling():
    """O Recheio de Frango do alpha: tomate sem sementes e cebola descascada."""
    sheet = Recipe.objects.create(
        ref="recheio-frango", name="Recheio de Frango", output_sku="RECHEIO", batch_size=Decimal("1000"), meta={"output_unit": "g"},
    )
    for sku, grams, factor in (("FRANGO", 1000, "1"), ("TOMATE", 760, "0.63"), ("CEBOLA", 760, "0.85")):
        RecipeItem.objects.create(recipe=sheet, input_sku=sku, quantity=grams, unit="g", usable_factor=Decimal(factor))
    return craftsman.bootstrap_entry_from_recipe(sheet)


def _draft(entry, *lines):
    formula = {**entry.current_version.formula, **({"ingredients": list(lines)} if lines else {})}
    entry.refresh_from_db()
    source = {"kind": "manual", "copied_from": entry.current_version.version_ref}
    return craftsman.create_version(entry, formula=formula, yield_quantity="1000", yield_unit="g", source=source)


def _factors(entry):
    return dict(Recipe.objects.get(ref=entry.ref).items.values_list("input_sku", "usable_factor"))


def _gross(entry):
    """O que sai do estoque para uma receita."""
    return {item.input_sku: item.gross_quantity for item in Recipe.objects.get(ref=entry.ref).items.all()}


def test_republicar_nao_muda_a_baixa_do_estoque(filling):
    before, digest = _gross(filling), craftsman.execution_digest(Recipe.objects.get(ref=filling.ref))
    assert before["TOMATE"] == Decimal("1206.349")

    sheet = publish(_draft(filling))

    assert _gross(filling) == before
    assert _factors(filling) == {"FRANGO": 1, "TOMATE": Decimal("0.63"), "CEBOLA": Decimal("0.85")}
    assert craftsman.execution_digest(sheet) == digest
    filling.refresh_from_db()
    assert craftsman.execution_in_sync(filling.current_version, sheet)


def test_insumo_novo_nasce_com_1_e_o_que_sai_nao_deixa_rastro(filling):
    publish(_draft(filling, _line("TOMATE", 500), _line("ALHO", 600)))
    assert _factors(filling) == {"TOMATE": Decimal("0.63"), "ALHO": 1}

    publish(_draft(filling, _line("CEBOLA", 1100)))
    assert _factors(filling) == {"CEBOLA": 1}


def test_falha_ao_gravar_o_aproveitamento_desfaz_a_publicacao(filling, monkeypatch):
    draft, before = _draft(filling, _line("TOMATE", 1200)), _factors(filling)
    clean = RecipeItem.full_clean

    def refuse(item, *args, **kwargs):
        if item.usable_factor != 1:
            raise ValidationError({"usable_factor": "Recusado."})
        return clean(item, *args, **kwargs)

    monkeypatch.setattr(RecipeItem, "full_clean", refuse)
    with suppress(RecipeBookServiceError):
        publish(draft)

    assert _factors(filling) == before
    draft.refresh_from_db()
    assert draft.status == "draft"
