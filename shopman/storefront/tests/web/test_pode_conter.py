"""O que o produto PODE conter (a fôrma untada com óleo de soja) não é o que ele contém, e não some (DEV-2026-1635).

As leituras são por dicionário e o dado entra cru no metadata, para o aceite falhar por assertion onde a chave não existe.
"""
from __future__ import annotations

import pytest
from django.contrib import admin
from django.test import Client, RequestFactory
from shopman.offerman.models import Product

from shopman.shop.conversational.commerce_read import ShopmanCommerceRead
from shopman.shop.models import Shop
from shopman.shop.services import account as account_service
from shopman.shop.services import attributes
from shopman.storefront.presentation.allergen_language import AllergenLanguage
from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _declare(product, contains, may_contain):
    if contains is not None:
        attributes.set(product, "alergenos", contains, save=False)
    if may_contain is not None:
        product.metadata = {**(product.metadata or {}), "allergens_may_contain": may_contain}
    product.save()


def _menu_and_page(client, sku):
    menu = client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"]
    return next(i for i in menu if i["sku"] == sku), client.get(f"/api/v1/storefront/products/{sku}/").json()["product"]


@pytest.mark.parametrize(
    ("contains", "may_contain", "notice"),
    [
        pytest.param(["glúten"], ["soja"], "Pode conter: soja.", id="linha propria"),
        pytest.param(["glúten", "soja"], ["soja", "leite"], "Pode conter: leite.", id="contem vence"),
        pytest.param(None, ["soja"], "Pode conter: soja.", id="sem lista de alergenos"),
        pytest.param(["glúten"], None, "", id="sem a chave"),
    ],
)
def test_the_product_page_says_it_apart_from_what_the_product_contains(
    client: Client, listing_item, product, contains, may_contain, notice,
):
    _declare(product, contains, may_contain)
    _item, page = _menu_and_page(client, product.sku)
    assert page.get("may_contain_notice") == notice
    assert ("Pode conter" in page["seo_description"]) is bool(notice)
    assert list((page["allergen"] or {}).get("allergens", [])) == (contains or [])


@pytest.mark.parametrize(
    ("pref", "contains", "may_contain", "warnings", "traces"),
    [
        pytest.param("sem_gluten", [], ["glúten"], ["Pode conter glúten"], ["glúten"], id="gluten"),
        pytest.param("sem_lactose", ["glúten"], ["leite", "soja"], ["Pode conter leite"], ["leite"], id="lactose"),
        pytest.param("sem_nozes", [], ["castanhas"], ["Pode conter castanhas"], ["castanhas"], id="nozes"),
        # A grafia que a ficha técnica trouxe do insumo, fora da lista canônica.
        pytest.param("sem_nozes", [], ["castanha de caju"], ["Pode conter castanha de caju"], ["castanha de caju"], id="grafia"),
        # A composição conflita: o motivo é ela, e o contato só completa o aviso.
        pytest.param("sem_nozes", ["avelã"], ["castanhas"], ["Contém avelã", "Pode conter castanhas"], [], id="os dois"),
        # Vegano é a receita, não o contato; e o que o cliente não evita não vira aviso.
        pytest.param("vegano", [], ["leite"], [], [], id="vegano"),
        pytest.param("sem_gluten", [], ["soja"], [], [], id="nao evita"),
        pytest.param("sem_gluten", [], None, [], [], id="sem a chave"),
    ],
)
def test_who_avoids_it_is_warned_with_its_own_reason(
    client: Client, customer, listing_item, product, pref, contains, may_contain, warnings, traces,
):
    _declare(product, contains, may_contain)
    _login_as_customer(client, customer)
    account_service.set_food_preference(customer.ref, pref, enabled=True)
    item, page = _menu_and_page(client, product.sku)
    assert item["dietary_warnings"] == page["dietary_warnings"] == warnings
    assert item.get("dietary_may_contain") == traces


@pytest.mark.parametrize(
    ("contains", "may_contain", "said"),
    [
        (["glúten"], ["soja"], "glúten; pode conter soja"),
        (None, ["soja"], "lista ainda não cadastrada; pode conter soja"),
        (["glúten"], None, "glúten"),
        (None, None, None),
    ],
)
def test_the_concierge_reading_of_the_product_says_it_too(product, contains, may_contain, said):
    Shop.objects.update_or_create(pk=1, defaults={"name": "Casa", "food_safety_notice": "Cozinha compartilhada."})
    Shop.objects.get(pk=1).save()  # o ``save`` esvazia o cache da ``Shop.load``
    _declare(product, contains, may_contain)
    fact = ShopmanCommerceRead(channel_ref="web", safety_language=AllergenLanguage()).safety(None, product.sku, "soja")
    assert fact.value["item_allergens"] == said
    # "Tem soja?": a leitura só responde quando a casa disse algo sobre soja; senão, a pergunta vai à equipe.
    assert fact.value["covered"] is bool(may_contain)


def _admin_form(product, **data):
    from django.contrib.auth.models import User

    request = RequestFactory().get("/")
    request.user = User(is_superuser=True, is_staff=True)
    model_admin = admin.site._registry[Product]
    fields = [str(f) for _name, opts in model_admin.get_fieldsets(request, product) for f in opts["fields"]]
    return fields, model_admin.get_form(request, product)(
        data={
            "sku": product.sku, "name": product.name, "unit": product.unit, "base_price_q": "0,80",
            "availability_policy": product.availability_policy, "is_published": "on", "is_sellable": "on",
            "social_condition": "new", "allergens_text": "glúten", "metadata": "{}", **data,
        },
        instance=product,
    )


def test_a_person_sees_and_edits_it_beside_the_allergens_in_the_admin(product):
    fields, form = _admin_form(product, may_contain_text="soja, leite")
    assert "may_contain_text" in fields
    assert fields.index("may_contain_text") == fields.index("allergens_text") + 1
    assert form.is_valid(), form.errors
    form.save()
    saved = Product.objects.get(pk=product.pk)
    assert saved.metadata["allergens_may_contain"] == ["soja", "leite"]
    assert attributes.get(saved, "alergenos") == ["glúten"]

    _fields, reopened = _admin_form(saved, may_contain_text="sojja")
    assert reopened.fields["may_contain_text"].initial == "soja, leite"
    assert "sojja" in str(reopened.errors["may_contain_text"])  # digitação errada é recusada com a lista à vista

    _fields, emptied = _admin_form(Product.objects.get(pk=product.pk), may_contain_text="")
    assert emptied.is_valid(), emptied.errors
    emptied.save()
    assert "allergens_may_contain" not in Product.objects.get(pk=product.pk).metadata
