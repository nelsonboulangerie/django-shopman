"""Quem marcou Vegetariano ou Vegano vê a carne pela dieta dos insumos da ficha, e o que ninguém provou não passa (#5861).

As leituras são por dicionário, para o aceite falhar por assertion onde a chave não existe.
"""
from __future__ import annotations

import pytest
from django.test import Client
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeItem

from shopman.shop.services import account as account_service
from shopman.shop.services import attributes
from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

NOT_VEGETARIAN = ["Não é vegetariano"]
NOT_VEGAN = ["Não é vegano"]


def _recipe(output_sku: str, items: dict[str, str | None]) -> None:
    """Uma ficha ativa; cada insumo com a dieta que a linha declara (``None`` = não declara)."""
    recipe = Recipe.objects.create(ref=f"ficha-{output_sku}".lower(), name=output_sku, output_sku=output_sku, batch_size=1)
    for input_sku, diet in items.items():
        RecipeItem.objects.create(
            recipe=recipe, input_sku=input_sku, quantity=1, unit="g", meta={"allergens": [], "diet": diet} if diet else {},
        )


def _see(client: Client, customer, sku: str, pref: str) -> tuple[list[str], bool]:
    """O aviso, igual no cardápio e na página, e se o cardápio diz que a dieta não foi informada."""
    _login_as_customer(client, customer)
    account_service.set_food_preference(customer.ref, pref, enabled=True)
    menu = client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"]
    item = next(i for i in menu if i["sku"] == sku)
    page = client.get(f"/api/v1/storefront/products/{sku}/").json()["product"]
    assert item["dietary_warnings"] == page["dietary_warnings"]
    return item["dietary_warnings"], item.get("dietary_unknown")


@pytest.mark.parametrize(
    ("items", "tags", "pref", "warnings", "unknown"),
    [
        pytest.param({"PAO": "vegan", "PRESUNTO": "animal"}, [], "vegetariano", NOT_VEGETARIAN, False, id="presunto"),
        pytest.param({"PAO": "vegan", "PRESUNTO": "animal"}, [], "vegano", NOT_VEGAN, False, id="presunto-vegano"),
        # Falta a dieta de um insumo, e a carne do outro já basta.
        pytest.param({"PAO": None, "BACON": "animal"}, [], "vegetariano", NOT_VEGETARIAN, False, id="carne-basta"),
        pytest.param({"FARINHA": "vegan", "MEL": "vegetarian"}, [], "vegetariano", [], False, id="mel-vegetariano"),
        pytest.param({"FARINHA": "vegan", "MEL": "vegetarian"}, [], "vegano", NOT_VEGAN, False, id="mel-vegano"),
        pytest.param({"FARINHA": "vegan"}, [], "vegano", [], False, id="tudo-vegetal"),
        pytest.param({"FARINHA": "vegan", "RECHEIO": None}, [], "vegetariano", [], True, id="insumo-sem-dieta"),
        # A ficha incompleta também vence: a etiqueta não afirma o que falta provar.
        pytest.param({"PAO": "vegan", "RECHEIO": None}, ["100% vegetal"], "vegetariano", [], True, id="etiqueta-nao-cobre"),
        pytest.param({"FARINHA": "vegan", "RECHEIO": "suíno"}, [], "vegetariano", [], True, id="dieta-que-nao-existe"),
        pytest.param(None, [], "vegetariano", [], True, id="sem-ficha-e-sem-etiqueta"),
        pytest.param(None, ["100% vegetal"], "vegetariano", [], False, id="sem-ficha-com-etiqueta"),
        pytest.param(None, ["vegetariano"], "vegano", [], True, id="etiqueta-nao-responde-vegano"),
        # A ficha vence a etiqueta escrita antes de a carne entrar.
        pytest.param({"BACON": "animal"}, ["100% vegetal"], "vegetariano", NOT_VEGETARIAN, False, id="ficha-vence"),
        pytest.param(None, [], "sem_gluten", [], False, id="quem-nao-perguntou-de-dieta"),
    ],
)
def test_the_diet_of_the_ingredients_answers(
    client, customer, listing_item, product, items, tags, pref, warnings, unknown
):
    if items is not None:
        _recipe(product.sku, items)
    attributes.set(product, "alergenos", [], source="manual")
    attributes.set(product, "dieta", tags, source="manual")

    assert _see(client, customer, product.sku, pref) == (warnings, unknown)


def test_the_meat_inside_a_sub_recipe_counts(client, customer, listing_item, product):
    _recipe("RECHEIO-DE-FRANGO", {"FRANGO": "animal"})
    _recipe(product.sku, {"FARINHA": "vegan", "RECHEIO-DE-FRANGO": "vegan"})

    assert _see(client, customer, product.sku, "vegetariano") == (NOT_VEGETARIAN, False)


def test_the_ingredient_record_wins_over_the_line_of_the_recipe(client, customer, listing_item, product):
    _recipe(product.sku, {"GELATINA": "vegan"})
    Material.objects.create(sku="GELATINA", name="Gelatina", unit="g", metadata={"diet": "animal"})

    assert _see(client, customer, product.sku, "vegetariano") == (NOT_VEGETARIAN, False)


def test_a_recipe_line_with_a_malformed_note_proves_nothing(client, customer, listing_item, product):
    _recipe(product.sku, {"FARINHA": "vegan"})
    RecipeItem.objects.update(meta=["diet"])

    assert _see(client, customer, product.sku, "vegetariano") == ([], True)


def test_the_menu_reads_the_recipes_in_bulk_and_only_for_who_asked(
    client, customer, listing_item, product, django_assert_max_num_queries, monkeypatch
):
    from shopman.shop.projections import catalog_context

    assert hasattr(catalog_context, "recipe_diets"), "a leitura da dieta pela ficha existe"
    for number in range(8):
        _recipe(f"PAO-{number}", {"FARINHA": "vegan", "MASSA-MAE": "vegan"})
    _recipe("MASSA-MAE", {"FARINHA": "vegan"})
    with django_assert_max_num_queries(3):
        diets = catalog_context.recipe_diets([f"PAO-{number}" for number in range(8)])
    assert diets == {f"PAO-{number}": "vegan" for number in range(8)}

    read = []
    monkeypatch.setattr(catalog_context, "recipe_diets", lambda skus: read.append(set(skus)) or {})
    _see(client, customer, product.sku, "sem_gluten")
    assert read == [], "quem não perguntou de dieta não lê ficha"
    _see(client, customer, product.sku, "vegetariano")
    assert [product.sku in skus for skus in read] == [True, True], "o cardápio e a página"
