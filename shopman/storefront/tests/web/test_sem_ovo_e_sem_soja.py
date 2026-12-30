"""Sem Ovo e Sem Soja (dono, 28/12/2026): a marca só aparece no item que tem, pode ter ou não informa o que o cliente
evita, igual no cardápio, na página do produto e na sacola. O item conferido e sem o alérgeno não mostra nada (#5868).

As leituras são por dicionário, para o aceite falhar por assertion onde a chave não existe.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest
from shopman.guestman.contrib.preferences import PreferenceService
from shopman.guestman.contrib.preferences.models import CustomerPreference
from shopman.stockman import stock
from shopman.stockman.models import Position, PositionKind

from shopman.shop.projections import cart as cart_data
from shopman.shop.services import attributes
from shopman.storefront.tests.api.test_auth_session import _login_as_customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

EGG, SOY = ("sem_ovo", "ovos"), ("sem_soja", "soja")


@pytest.fixture
def signed_in(client, customer):
    _login_as_customer(client, customer)
    return customer


@pytest.fixture
def in_cart(client, listing_item, product):
    position, _ = Position.objects.get_or_create(
        ref="loja", defaults={"name": "Loja", "kind": PositionKind.PHYSICAL, "is_saleable": True})
    stock.receive(quantity=Decimal("20"), sku=product.sku, position=position, target_date=None, reason="teste")
    answer = client.put(f"/api/v1/cart/skus/{product.sku}/", json.dumps({"qty": 1}), content_type="application/json")
    assert answer.status_code == 200, answer.content[:300]
    return product


def _mark(customer, *keys):
    """Grava como a loja grava, sem passar pela tela: antes desta mudança a tela recusava as duas chaves."""
    for key in keys:
        PreferenceService.set_preference(
            customer.ref, "alimentar", key, value=True, preference_type="restriction", source="storefront_settings")


def _label(product, contains, traces=()):
    if contains is not None:
        attributes.set(product, "alergenos", contains, source="manual")
    product.refresh_from_db()
    product.metadata = {**(product.metadata or {}), "allergens_may_contain": list(traces)}
    product.save()


def _badges(shown: dict) -> list[str]:
    return [*shown.get("dietary_warnings", ["sem a chave"]), *shown.get("dietary_missing", ["sem a chave"])]


def _everywhere(client, sku) -> dict[str, list[str]]:
    menu = client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"]
    return {
        "cardápio": _badges(next(i for i in menu if i["sku"] == sku)),
        "produto": _badges(client.get(f"/api/v1/storefront/products/{sku}/").json()["product"]),
        "sacola": _badges(client.get("/api/v1/storefront/cart/").json()["cart"]["items"][0]),
    }


@pytest.mark.parametrize(("pref", "name"), [EGG, SOY])
@pytest.mark.parametrize("state", ["tem", "pode conter", "não informado", "não tem"])
def test_the_four_states_read_the_same_on_the_menu_the_page_and_the_cart(client, signed_in, in_cart, pref, name, state):
    contains, traces, badges = {
        "tem": ([name, "leite"], [], [f"Contém {name}"]),
        "pode conter": (["leite"], [name], [f"Pode conter {name}"]),
        "não informado": (None, [], ["Alérgenos não informados"]),
        "não tem": (["leite"], [], []),
    }[state]
    _label(in_cart, contains, traces)
    _mark(signed_in, pref)

    assert _everywhere(client, in_cart.sku) == {"cardápio": badges, "produto": badges, "sacola": badges}
    item = next(i for i in client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"] if i["sku"] == in_cart.sku)
    assert item.get("dietary_answer") == {
        "tem": "contains", "pode conter": "may_contain", "não informado": "unknown", "não tem": "free"}[state]


def test_who_marked_nothing_sees_no_badge(client, signed_in, in_cart):
    _label(in_cart, None, ["soja"])
    assert _everywhere(client, in_cart.sku) == {"cardápio": [], "produto": [], "sacola": []}


def test_the_supplier_spelling_counts(client, signed_in, in_cart):
    _label(in_cart, None, ["Lecitina de soja", "ovo em pó"])
    _mark(signed_in, "sem_ovo", "sem_soja")
    expected = ["Pode conter Lecitina de soja", "Pode conter ovo em pó", "Alérgenos não informados"]
    assert set(map(tuple, _everywhere(client, in_cart.sku).values())) == {tuple(expected)}


def test_the_suggested_item_brings_its_own_badge(client, signed_in, in_cart, croissant, monkeypatch):
    _label(in_cart, ["leite"])
    _label(croissant, ["ovos"])
    _mark(signed_in, "sem_ovo")
    monkeypatch.setattr(cart_data, "_upsell", lambda skus, *, channel_ref: cart_data.UpsellSuggestionProjection(
        sku=croissant.sku, name=croissant.name, unit_price_q=800, image_url=None))

    assert _badges(client.get("/api/v1/storefront/cart/").json()["cart"]["upsell"]) == ["Contém ovos"]


def test_the_cart_says_when_the_restrictions_could_not_be_read(client, signed_in, in_cart, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("banco fora")

    _label(in_cart, ["ovos"])
    _mark(signed_in, "sem_ovo")
    monkeypatch.setattr(PreferenceService, "get_preferences", boom)
    assert _everywhere(client, in_cart.sku)["sacola"] == ["Não conseguimos ler suas restrições agora"]


def test_the_account_offers_both_and_says_which_do_not_change_the_menu_yet(client, signed_in):
    offered = {p["key"]: p for p in client.get("/api/v1/account/summary/").json()["food_preferences"]}
    assert {"sem_ovo", "sem_soja"} <= set(offered)
    assert [offered["sem_ovo"]["label"], offered["sem_soja"]["label"]] == ["Sem Ovo", "Sem Soja"]
    assert {key for key, pref in offered.items() if pref.get("changes_menu") is False} == {"sem_acucar", "organico", "integral"}


def test_what_the_customer_had_marked_stays_as_it_was(client, signed_in, in_cart):
    """Quem já tinha marcas, inclusive as que ainda não mudam o cardápio, continua com as mesmas, e nenhuma nova."""
    _mark(signed_in, "sem_lactose", "sem_acucar", "integral")
    rows = CustomerPreference.objects.filter(customer__ref=signed_in.ref).order_by("pk")
    before = list(rows.values())

    _everywhere(client, in_cart.sku)
    summary = client.get("/api/v1/account/summary/").json()["food_preferences"]

    assert "sem_ovo" in {p["key"] for p in summary}
    assert {p["key"] for p in summary if p["is_active"]} == {"sem_lactose", "sem_acucar", "integral"}
    assert list(rows.values()) == before
