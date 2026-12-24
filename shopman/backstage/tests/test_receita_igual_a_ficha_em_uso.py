"""A versão publicada na tela Receitas é a ficha que a produção usa (DEV-2026-1634)."""

from __future__ import annotations

import re
from decimal import Decimal
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

import pytest
from django.apps import apps
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeItem, RecipeVersion
from shopman.craftsman.services.recipe_book import create_version, execution_in_sync

from shopman.backstage.projections.recipe_book import build_recipe_book, build_recipe_entry
from shopman.backstage.services import recipe_book as service

pytestmark = pytest.mark.django_db

NAME = "shopman.backstage.migrations.0119_receitas_iguais_a_ficha_em_uso"
OLD = {
    "anchor": {"kind": "total"}, "basis_g": None, "standardized": False,
    "ingredients": [{
        "ref": "ingredient-1", "sku": "SOBRECOXA", "name": "Sobrecoxa", "role": "other", "composition": "additional",
        "recipe_version_ref": "",
        "quantity": {"kind": "fixed", "minimum": "3600", "target": "3600", "maximum": "3600", "unit": "g"},
    }],
}


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que põe a tela Receitas igual à ficha em uso"
    return import_module(NAME)


def version_from_sheet(recipe, *, reason):
    assert hasattr(service, "version_from_sheet"), "falta o serviço que põe a versão igual à ficha em uso"
    return service.version_from_sheet(recipe, reason=reason)


def _sheet(ref, sku, items, batch="1000", **meta):
    recipe = Recipe.objects.create(
        ref=ref, name=ref, output_sku=sku, batch_size=Decimal(batch), meta={"output_unit": "g", **meta},
    )
    for order, (input_sku, quantity, optional) in enumerate(items):
        RecipeItem.objects.create(
            recipe=recipe, input_sku=input_sku, quantity=Decimal(quantity), unit="g", sort_order=order, is_optional=optional,
        )
    return recipe


def _old_entry(ref, sku, *, published=True):
    """A entrada como está no banco vivo: versão 1 do cadastro inicial, sem impressão digital."""
    entry = RecipeEntry.objects.create(ref=ref, name=ref, output_sku=sku)
    version = create_version(entry, formula=OLD, yield_quantity="3200", yield_unit="g", source={"kind": "ficha", "recipe_ref": ref})
    if published:
        RecipeVersion.objects.filter(pk=version.pk).update(status="published")
        entry.current_version = version
        entry.save()
    return entry


def _sheets():
    return list(Recipe.objects.order_by("pk").values()), list(RecipeItem.objects.order_by("pk").values())


def test_a_tela_passa_a_mostrar_a_ficha_em_uso_e_a_ficha_nao_muda():
    _sheet("recheio-frango", "RECHEIO", [("SASSAMI", "1000", False), ("OLEO", "200", False)])
    _sheet("folhado", "FOLHADO", [("RECHEIO", "900", False), ("SALSA", "150", True)])
    entry = _old_entry("recheio-frango", "RECHEIO")
    draft = create_version(entry, formula=OLD, yield_quantity="1", yield_unit="g", label="Rascunho de gente")
    before = _sheets()

    _migration().forwards(apps, None)
    _migration().forwards(apps, None)

    assert _sheets() == before
    entry.refresh_from_db()
    current = entry.current_version
    assert (current.number, current.status, current.label) == (3, "published", "Como a produção faz hoje")
    assert [(i["sku"], i["quantity"]["target"]) for i in current.formula["ingredients"]] == [("SASSAMI", "1000"), ("OLEO", "200")]
    assert _migration().REASON in current.notes
    assert entry.versions.get(number=1).status == "superseded"
    assert entry.versions.get(number=1).formula == OLD
    draft.refresh_from_db()
    assert (draft.number, draft.status) == (2, "draft")
    assert entry.versions.count() == 3
    # A ficha sem entrada aparece na tela, e aponta para a versão nova do recheio.
    assert {card.ref for card in build_recipe_book().entries} == {"recheio-frango", "folhado"}
    folhado = RecipeEntry.objects.get(ref="folhado").current_version
    assert folhado.formula["ingredients"][0]["recipe_version_ref"] == "recheio-frango@3"
    assert "Opcional na ficha, fora da fórmula: SALSA 150 g." in folhado.notes
    assert build_recipe_entry("recheio-frango").execution_in_sync


def test_a_massa_do_campagne_com_castanhas_deixa_de_ser_opcional():
    recipe = _sheet("campagne-passas-castanhas", "CPX", [("MASSA-CAMPAGNE", "1000", True)])

    _migration().forwards(apps, None)

    assert not recipe.items.get().is_optional
    version = RecipeEntry.objects.get(ref="campagne-passas-castanhas").current_version
    assert [i["sku"] for i in version.formula["ingredients"]] == ["MASSA-CAMPAGNE"]
    assert version.notes == _migration().DOUGH_REASON


def test_a_ficha_mudada_depois_ganha_versao_e_o_carimbo_acompanha():
    recipe = _sheet("recheio", "RECHEIO", [("OLEO-SOJA", "1000", False)], version_ref="recheio@1")
    _old_entry("recheio", "RECHEIO")
    version_from_sheet(recipe, reason="Primeira.")
    assert version_from_sheet(recipe, reason="De novo.") is None

    recipe.items.update(input_sku="OLEO-GIRASSOL")
    version = version_from_sheet(recipe, reason="O óleo do recheio é de girassol.")

    recipe.refresh_from_db()
    assert version.version_ref == recipe.meta["version_ref"] == "recheio@3"
    assert execution_in_sync(version, recipe)


def test_ficha_sem_entrada_com_carimbo_velho_ganha_uma_versao_so():
    recipe = _sheet("recheio", "RECHEIO", [("OLEO", "1000", False)], version_ref="recheio@7")

    version_from_sheet(recipe, reason="Primeira.")

    assert build_recipe_entry("recheio").execution_in_sync
    assert version_from_sheet(recipe, reason="De novo.") is None


@pytest.mark.parametrize("draft", [False, True])
def test_a_entrada_acompanha_o_nome_e_o_sku_da_ficha_menos_com_rascunho_aberto(draft):
    recipe = _sheet("recheio", "RECHEIO", [("OLEO", "1000", False)])
    version_from_sheet(recipe, reason="Base.")
    entry = RecipeEntry.objects.get(ref="recheio")
    if draft:
        create_version(entry, formula=OLD, yield_quantity="1", yield_unit="g")
    Recipe.objects.filter(pk=recipe.pk).update(output_sku="RECHEIO-NOVO", name="Recheio Novo")

    version = version_from_sheet(recipe, reason="Trocou o SKU.")

    entry.refresh_from_db()
    assert (entry.output_sku, entry.name) == (("RECHEIO", "recheio") if draft else ("RECHEIO-NOVO", "Recheio Novo"))
    assert ("Antes na tela: recheio, RECHEIO." in version.notes) is not draft


def test_so_o_nome_da_ficha_mudou_e_a_tela_acompanha():
    recipe = _sheet("recheio", "RECHEIO", [("OLEO", "1000", False)])
    version_from_sheet(recipe, reason="Base.")
    Recipe.objects.filter(pk=recipe.pk).update(name="Recheio Novo")

    version = version_from_sheet(recipe, reason="Trocou o nome.")

    assert RecipeEntry.objects.get(ref="recheio").name == "Recheio Novo"
    assert version.notes == "Trocou o nome.\n\nAntes na tela: recheio."
    assert version_from_sheet(recipe, reason="De novo.") is None


TOUCHES = re.compile(
    r'\.(?:batch_size|quantity|steps|output_sku|name) = |"quantity"|Recipe(?:Item)?\.objects\.create'
    r"|update\([^)]*(?:quantity|input_sku|is_optional|batch_size|steps|output_sku|\bname)=",
)


def _silent(folder, first):
    texts = {path.name: path.read_text() for path in sorted(folder.glob("[0-9]*.py")) if int(path.name[:4]) >= first}
    return [
        name for name, text in texts.items()
        if re.search(r"""["']Recipe(Item)?["']""", text) and TOUCHES.search(text) and "version_from_sheet" not in text
    ]


def test_migracao_que_mexe_em_ficha_deixa_a_versao_da_tela_junto():
    """Foi por migração que as fichas andaram sem a tela saber. Daqui em diante, não."""
    root = Path(__file__).resolve().parents[3]
    silent = [
        name for folder, first in (
            ("shopman/backstage", 119), ("shopman/shop", 159), ("packages/craftsman/shopman/craftsman", 25),
        ) for name in _silent(root / folder / "migrations", first)
    ]
    assert silent == [], "Mude a ficha numa migração do Backstage e chame `version_from_sheet` depois."


@pytest.mark.parametrize("change", [
    "Recipe.objects.filter(ref='baguete').update(batch_size=2)", "recipe.steps = []", "Recipe.objects.filter(ref='baguete').update(name='Nova')",
    "RecipeItem.objects.create(recipe=recipe)",
])
def test_a_trava_pega_a_ficha_mudada_por_qualquer_campo(tmp_path, change):
    path = tmp_path / "0025_muda_ficha.py"
    path.write_text(f"Recipe = apps.get_model('craftsman', 'Recipe')\n{change}\n")
    assert _silent(tmp_path, 25) == [path.name]
    path.write_text(path.read_text() + "version_from_sheet(recipe, reason='Dono.')\n")
    assert _silent(tmp_path, 25) == []
