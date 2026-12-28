"""O combo sem ficha própria responde pela dieta dos componentes: dois pães vegetarianos são vegetarianos (#5886)."""
from __future__ import annotations

import pytest
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product, ProductComponent

from shopman.shop.services import attributes
from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

BREAD = {"FARINHA": "vegan", "OVOS": "vegetarian"}


def _recipe(output_sku: str, items: dict[str, str | None]) -> None:
    recipe = Recipe.objects.create(ref=f"ficha-{output_sku}".lower(), name=output_sku, output_sku=output_sku, batch_size=1)
    for input_sku, diet in items.items():
        RecipeItem.objects.create(
            recipe=recipe, input_sku=input_sku, quantity=1, unit="g", meta={"allergens": [], "diet": diet} if diet else {},
        )


def _bundle(parent: Product, *recipes: dict[str, str | None] | None) -> None:
    """Um componente por ficha; ``None`` é o componente sem ficha (a embalagem do presente, uma revenda)."""
    for n, items in enumerate(recipes):
        component = Product.objects.create(sku=f"PARTE-{n}", name=f"Parte {n}", base_price_q=100)
        ProductComponent.objects.create(parent=parent, component=component, qty=2)
        if items is not None:
            _recipe(component.sku, items)


@pytest.mark.parametrize(
    ("parts", "tags", "pref", "warnings", "unknown"),
    [
        pytest.param([BREAD], [], "vegetariano", [], False, id="dois-paes"),
        pytest.param([BREAD], [], "vegano", ["Não é vegano"], False, id="tem-ovo"),
        pytest.param([{"FARINHA": "vegan"}, BREAD], [], "vegano", ["Não é vegano"], False, id="um-dos-dois-tem-ovo"),
        pytest.param([BREAD, {"BACON": "animal"}], [], "vegetariano", ["Não é vegetariano"], False, id="um-tem-carne"),
        pytest.param([None, {"BACON": "animal"}], [], "vegetariano", ["Não é vegetariano"], False, id="carne-basta"),
        # Sem prova de todos, o combo não afirma: segue não informado, ou vale a etiqueta dele.
        pytest.param([BREAD, None], [], "vegetariano", [], True, id="componente-sem-ficha"),
        pytest.param([BREAD, {"RECHEIO": None}], [], "vegetariano", [], True, id="ficha-que-nao-prova"),
        # A ficha incompleta vence a etiqueta, como no item sem combo (#5861).
        pytest.param([BREAD, {"RECHEIO": None}], ["vegetariano"], "vegetariano", [], True, id="etiqueta-nao-cobre"),
        pytest.param([BREAD, None], ["vegetariano"], "vegetariano", [], False, id="a-etiqueta-do-combo-responde"),
    ],
)
def test_the_bundle_answers_with_the_diet_of_its_components(
    client, customer, listing_item, product, parts, tags, pref, warnings, unknown,
):
    _bundle(product, *parts)
    attributes.set(product, "alergenos", [], source="manual")
    attributes.set(product, "dieta", tags, source="manual")
    _login_as_customer(client, customer)
    answer = client.post(
        "/api/v1/account/preferences/food/", {"key": pref, "enabled": True}, content_type="application/json",
    )
    assert answer.status_code == 200

    menu = client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"]
    item = next(i for i in menu if i["sku"] == product.sku)
    page = client.get(f"/api/v1/storefront/products/{product.sku}/").json()["product"]

    assert (item["dietary_warnings"], item["dietary_unknown"]) == (warnings, unknown)
    assert page["dietary_warnings"] == warnings
