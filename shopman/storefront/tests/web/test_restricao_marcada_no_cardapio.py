"""O cardápio diz se o cliente marcou restrição, haja ou não conflito, e a chave da tela aparece por isso (#5866).

As leituras são por dicionário, para o aceite falhar por assertion onde a chave não existe.
"""
from __future__ import annotations

import pytest

from shopman.shop.services import account as account_service
from shopman.shop.services import attributes
from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _catalog(client) -> dict:
    return client.get("/api/v1/storefront/catalog/").json()["catalog"]


@pytest.mark.parametrize("pref", ["sem_gluten", "sem_lactose", "sem_nozes", "vegano", "vegetariano"])
def test_the_catalog_says_the_customer_has_a_restriction_without_any_conflict(client, customer, listing_item, product, pref):
    """Item sem lista conferida e sem conflito: antes, este cardápio era igual ao de quem não marcou nada."""
    attributes.set(product, "dieta", ["100% vegetal"], source="manual")
    _login_as_customer(client, customer)
    assert _catalog(client).get("has_food_restrictions") is False
    account_service.set_food_preference(customer.ref, pref, enabled=True)

    catalog = _catalog(client)
    item = next(i for i in catalog["items"] if i["sku"] == product.sku)
    assert (item["dietary_warnings"], item["dietary_unknown"], item["allergens_status"]) == ([], False, "unknown")
    assert catalog.get("has_food_restrictions") is True


@pytest.mark.parametrize("pref", ["organico", "integral", "sem_acucar"])
def test_a_preference_the_filter_cannot_answer_does_not_offer_it(client, customer, listing_item, pref):
    _login_as_customer(client, customer)
    account_service.set_food_preference(customer.ref, pref, enabled=True)
    assert _catalog(client).get("has_food_restrictions") is False


def test_who_did_not_sign_in_has_no_restriction(client, listing_item):
    assert _catalog(client).get("has_food_restrictions") is False


def test_contains_wins_over_may_contain_with_the_supplier_spelling(client, listing_item, product):
    """A ficha escreve "castanha-de-caju"; o "pode conter" não repete o que o item já contém."""
    product.metadata = {**(product.metadata or {}), "allergens_may_contain": ["castanha de caju", "soja"]}
    product.save()
    assert attributes.may_contain(product, ["Castanha-de-Caju"]) == ("soja",)
    assert attributes.may_contain(product, ["glúten"]) == ("castanha de caju", "soja")
