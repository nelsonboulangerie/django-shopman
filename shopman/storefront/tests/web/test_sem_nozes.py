"""Quem marcou "Sem Nozes" é avisado de toda castanha, pelo nome, onde quer que o item apareça (#5868)."""
from __future__ import annotations

import pytest
from django.test import Client

from shopman.shop.attribute_defaults import ALERGENOS_CANONICOS
from shopman.shop.policies import dietary
from shopman.shop.services import account as account_service
from shopman.shop.services import attributes
from shopman.storefront.presentation import account
from shopman.storefront.presentation.dietary import dietary_notices
from shopman.storefront.services import favorites
from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

#: O que NÃO é castanha no vocabulário da casa. Alérgeno novo em ``ALERGENOS_CANONICOS`` reprova o teste até alguém
#: dizer de que lado ele fica: castanha nova sem regra é castanha sem aviso.
NOT_NUTS = {
    "glúten", "trigo", "centeio", "cevada", "aveia", "crustáceos", "ovos", "peixes", "soja", "leite", "gergelim",
    "sulfitos", "látex natural", "mostarda", "pimenta-do-reino",
}
#: Opções que a conta oferece e que ainda não mudam nada na loja. A Conta diz isso ao lado delas (dono, 28/12/2026).
WITHOUT_RULE = {"sem_acucar", "organico", "integral"}


@pytest.mark.parametrize("allergen", ALERGENOS_CANONICOS)
def test_every_nut_of_the_vocabulary_warns_by_name_and_nothing_else_does(allergen):
    expected = () if allergen in NOT_NUTS else (f"Contém {allergen}",)
    label = {"allergens": (allergen,), "allergens_status": "informed", "allergens_may_contain": (), "dietary_info": ()}
    assert dietary_notices({"sem_nozes"}, [(label, None)]).warnings == expected


def test_every_preference_offered_has_a_rule():
    offered = {key for key, _label in account.FOOD_PREFERENCE_OPTIONS}
    assert offered - set(dietary.answerable(offered)) == WITHOUT_RULE


def _warnings(client, sku):
    """Os avisos do item no cardápio, na página do produto e nos favoritos, como o cliente os recebe."""
    menu = client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"]
    page = client.get(f"/api/v1/storefront/products/{sku}/").json()["product"]
    shelf = client.get("/api/v1/account/favorites/").json()["items"]
    return [next(i for i in menu if i["sku"] == sku)["dietary_warnings"], page["dietary_warnings"],
            next(i for i in shelf if i["sku"] == sku)["dietary_warnings"]]


def test_the_customer_reads_it_on_the_menu_the_page_and_the_favorites(client: Client, customer, listing_item, product):
    attributes.set(product, "alergenos", ["glúten", "castanha-de-caju", "amendoim"])
    _login_as_customer(client, customer)
    favorites.toggle(customer.ref, product.sku)
    assert _warnings(client, product.sku) == [[], [], []]  # sem a restrição marcada, nada muda

    account_service.set_food_preference(customer.ref, "sem_nozes", enabled=True)

    assert _warnings(client, product.sku) == [["Contém castanha-de-caju", "Contém amendoim"]] * 3
