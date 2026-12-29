"""Falhou a leitura das restrições do cliente: a loja diz que não sabe, e nenhum item passa por compatível (#5957).

As leituras são por dicionário, para o aceite falhar por assertion onde a chave não existe.
"""
from __future__ import annotations

import pytest

from shopman.shop.services import account as account_service
from shopman.shop.services import attributes
from shopman.storefront.services import favorites
from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

UNREAD = ["Não conseguimos ler suas restrições agora"]


@pytest.fixture
def milk_bread(customer, listing_item, product):
    """Item com leite e lista conferida, para quem marcou Sem Lactose: é o que voltava como compatível."""
    attributes.set(product, "alergenos", ["leite"], source="manual")
    account_service.set_food_preference(customer.ref, "sem_lactose", enabled=True)
    favorites.add(customer.ref, product.sku)
    return product


def _fail(monkeypatch):
    from shopman.guestman.contrib.preferences import PreferenceService

    def boom(*args, **kwargs):
        raise RuntimeError("banco fora")

    monkeypatch.setattr(PreferenceService, "get_preferences", boom)


def _menu(client, sku):
    return next(i for i in client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"] if i["sku"] == sku)


def _favorite(client, sku):
    return next(i for i in client.get("/api/v1/account/favorites/").json()["items"] if i["sku"] == sku)


def _page(client, sku):
    return client.get(f"/api/v1/storefront/products/{sku}/").json()["product"]


@pytest.mark.parametrize("reader", [_menu, _favorite, _page])
def test_every_reader_says_it_could_not_read_the_restrictions(client, customer, milk_bread, monkeypatch, reader):
    _login_as_customer(client, customer)
    assert reader(client, milk_bread.sku)["dietary_warnings"] == ["Contém lactose"]

    _fail(monkeypatch)
    assert reader(client, milk_bread.sku)["dietary_warnings"] == UNREAD


@pytest.mark.parametrize("reader", [_menu, _favorite])
def test_the_card_tells_the_filter_that_nobody_knows(client, customer, milk_bread, monkeypatch, reader):
    _login_as_customer(client, customer)
    assert reader(client, milk_bread.sku).get("dietary_unread") is False

    _fail(monkeypatch)
    assert reader(client, milk_bread.sku).get("dietary_unread") is True


def test_who_did_not_sign_in_has_no_restriction_to_read(client, milk_bread, monkeypatch):
    _fail(monkeypatch)
    item = _menu(client, milk_bread.sku)
    assert (item["dietary_warnings"], item.get("dietary_unread")) == ([], False)


def test_the_account_does_not_show_the_marks_as_off(client, customer, milk_bread, monkeypatch):
    """A chave desligada diria "não marcou", e tocar nela apagaria a restrição que está salva."""
    _login_as_customer(client, customer)
    marked = [p["key"] for p in client.get("/api/v1/account/summary/").json()["food_preferences"] if p["is_active"]]
    assert marked == ["sem_lactose"]

    _fail(monkeypatch)
    assert client.get("/api/v1/account/summary/").json()["food_preferences"] == []
