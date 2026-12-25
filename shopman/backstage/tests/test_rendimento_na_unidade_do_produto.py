"""A ficha só vai para a produção com o rendimento na unidade em que o produto se vende (DEV-2026-1627)."""

from __future__ import annotations

import json
from decimal import Decimal
from importlib import import_module
from uuid import uuid4

import pytest
from django.apps import apps
from django.contrib.auth.models import Permission, User
from django.db.migrations.loader import MigrationLoader
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeVersion
from shopman.craftsman.services import recipe_book as craftsman
from shopman.offerman.models import Product

from shopman.backstage.tests.production_grants import grant_production_operator

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/recipes/"
BY_PIECE = "Este produto é vendido por peça. Diga quantas peças a receita rende."
BY_KILO = "Este produto é vendido por quilo. Diga quantos quilos a receita rende."


@pytest.fixture
def editor(client):
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Loja Rendimento")
    user = grant_production_operator(User.objects.create_user("gerente-rende", password="pw", is_staff=True))
    user.user_permissions.add(Permission.objects.get(content_type__app_label="craftsman", codename="change_recipe"))
    client.force_login(User.objects.get(pk=user.pk))
    return client


def recipe(sku: str, quantity: str, unit: str, ref: str = "a-ficha") -> RecipeEntry:
    for ingredient in ("MASSA-CIABATTA", "GERGELIM"):
        Material.objects.get_or_create(sku=ingredient, defaults={"name": ingredient, "unit": "g"})
    lines = [
        {
            "ref": f"ingredient-{ingredient.lower()}", "sku": ingredient, "name": ingredient, "role": role,
            "recipe_version_ref": "", "composition": "additional",
            "quantity": {"kind": "fixed", "minimum": grams, "target": grams, "maximum": grams, "unit": "g"},
        }
        for ingredient, role, grams in (("MASSA-CIABATTA", "flour", 280), ("GERGELIM", "inclusion", 20))
    ]
    entry = craftsman.create_entry(ref=ref, name=ref, kind="bread", output_sku=sku)
    craftsman.create_version(
        entry, formula={"anchor": {"kind": "flour"}, "basis_g": None, "standardized": False, "ingredients": lines},
        yield_quantity=quantity, yield_unit=unit,
    )
    return entry


def publish(client):
    return client.post(
        f"{URL}a-ficha/versions/1/publish/", json.dumps({"new_output_sku": True}),
        content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )


@pytest.mark.parametrize(("sold", "quantity", "unit", "says"), [
    ("un", "280", "g", BY_PIECE),
    ("kg", "10", "un", BY_KILO),
    ("mg", "1", "kg", "Este produto está cadastrado em mg, e receita nenhuma rende nessa unidade. Corrija a unidade dele no Catálogo."),
])
def test_publicar_na_unidade_errada_e_recusado_e_diz_o_que_fazer(editor, sold, quantity, unit, says):
    Product.objects.create(sku="PAO", name="Pão", unit=sold)
    recipe("PAO", quantity, unit)

    response = publish(editor)

    assert response.status_code == 400, response.content
    assert (response.json()["field"], response.json()["detail"]) == ("yield_unit", says)
    assert not Recipe.objects.filter(output_sku="PAO").exists()
    assert RecipeVersion.objects.get(entry__ref="a-ficha").status == RecipeVersion.Status.DRAFT
    entry = editor.get(f"{URL}a-ficha/").json()["entry"]
    assert (entry["output_unit"], entry["output_unit_ask"]) == ("" if sold == "mg" else sold, says), "a tela não sabe em que unidade abrir"


@pytest.mark.parametrize(("sold", "quantity", "unit"), [("un", "12", "un"), ("kg", "0.25", "kg"), (None, "250", "g")])
def test_a_unidade_do_produto_publica_e_a_massa_segue_em_peso(editor, sold, quantity, unit):
    if sold:
        Product.objects.create(sku="SAIDA", name="Saída", unit=sold)
    recipe("SAIDA", quantity, unit)

    response = publish(editor)

    assert response.status_code == 200, response.content
    assert Recipe.objects.get(output_sku="SAIDA").batch_size == Decimal(quantity)


def migrate():
    found = [name for app, name in MigrationLoader(None).disk_migrations if app == "backstage" and "baguete_gergelim" in name]
    assert found, "a Baguete Gergelim do banco vivo continua rendendo 280 g"
    import_module(f"shopman.backstage.migrations.{found[0]}").forwards(apps, None)


def test_a_baguete_gergelim_volta_a_render_uma_peca(db):
    Product.objects.create(sku="BGG", name="Baguete Gergelim", unit="un")
    entry = recipe("BGG", "280", "g", ref="baguete-gergelim")
    craftsman.publish_version(entry.versions.get())

    migrate()
    migrate()

    sheet = Recipe.objects.get(output_sku="BGG")
    version = RecipeVersion.objects.get(entry=entry, status="published")
    assert (sheet.batch_size, sheet.meta["output_unit"], sheet.meta["capacity_per_day"]) == (1, "un", 36)
    assert (version.number, version.yield_quantity, version.yield_unit) == (2, 1, "un")
    assert version.notes.count("vendido por peça") == 1, "quem editou não vê por que mudou"
    assert {line.input_sku: line.quantity for line in sheet.items.all()} == {"MASSA-CIABATTA": 280, "GERGELIM": 20}
    assert craftsman.execution_in_sync(version, sheet), "a tela acusaria edição por fora"


@pytest.mark.parametrize(("quantity", "unit", "sesame"), [("4", "un", 20), ("280", "g", 60)])
def test_a_ficha_que_a_casa_ja_mudou_fica(db, quantity, unit, sesame):
    entry = recipe("BGG", quantity, unit, ref="baguete-gergelim")
    craftsman.publish_version(entry.versions.get())
    Recipe.objects.get(output_sku="BGG").items.filter(input_sku="GERGELIM").update(quantity=sesame)
    before = (Recipe.objects.values().get(output_sku="BGG"), RecipeVersion.objects.values().get(entry=entry))

    migrate()

    assert (Recipe.objects.values().get(output_sku="BGG"), RecipeVersion.objects.values().get(entry=entry)) == before
