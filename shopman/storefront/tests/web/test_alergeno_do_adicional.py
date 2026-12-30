"""O adicional também tem alérgeno (#6339): a opção diz o que ELA traz, antes da escolha, e a linha da sacola soma o produto e as escolhas.

Tudo sai do insumo que a opção gasta e do cadastro dele em Compras; sem um dos dois, ninguém informou. As leituras são por
dicionário, para o aceite falhar por assertion onde a chave não existe.
"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest
from shopman.buyman.models import Material
from shopman.offerman.models import Product
from shopman.stockman import stock
from shopman.stockman.models import Position, PositionKind

from shopman.shop.services import attributes
from shopman.storefront.tests.api.test_auth_session import _login_as_customer
from shopman.storefront.tests.web.conftest import _ensure_listing_item
from shopman.storefront.tests.web.test_sem_ovo_e_sem_soja import _mark

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

UNKNOWN = "Alérgenos não informados"
#: opção: (insumo que gasta, metadata dele em Compras). ``None``: sem insumo na opção, ou insumo sem cadastro de alérgeno.
OPTIONS = {
    "con-panna": ("NATA", {"diet": "vegetarian", "allergens": ["leite"]}),
    "ovo-frito": ("OVOS", {"diet": "vegetarian", "allergens": ["ovos"]}),
    "duplo": ("CAFE", {"diet": "vegan", "allergens": []}),
    "granulado": ("GRANULADO", {}),
    "gelado": (None, None),
}
#: o que cada restrição lê em cada opção.
READS = {
    "sem_lactose": {"con-panna": ["Contém lactose"], "ovo-frito": [], "duplo": [], "granulado": [UNKNOWN], "gelado": [UNKNOWN]},
    "sem_ovo": {"con-panna": [], "ovo-frito": ["Contém ovos"], "duplo": [], "granulado": [UNKNOWN], "gelado": [UNKNOWN]},
    "vegano": {"con-panna": ["Não é vegano"], "ovo-frito": ["Não é vegano"], "duplo": [],
               "granulado": ["Dieta não informada", UNKNOWN], "gelado": ["Dieta não informada", UNKNOWN]},
}


def _definition(ref):
    sku, _metadata = OPTIONS[ref]
    return {"ref": ref, "label": ref, "price_q": 300, "available": True,
            "consumes": [{"sku": sku, "qty": "10", "unit": "g"}] if sku else []}


@pytest.fixture
def espresso(client, channel, customer):
    """Conferido: sem alérgeno e 100% vegetal. O que aparecer na tela veio da opção."""
    _login_as_customer(client, customer)
    for sku, metadata in OPTIONS.values():
        if sku:
            Material.objects.create(sku=sku, name=sku, unit="g", metadata=metadata)
    product = Product.objects.create(
        sku="SP", name="Espresso", base_price_q=800, is_published=True, is_sellable=True,
        metadata={"option_groups": [{"ref": "preparo", "label": "Preparo", "min": 0, "max": 2,
                                     "options": [_definition(ref) for ref in OPTIONS]}]})
    attributes.set(product, "alergenos", [], source="manual")
    attributes.set(product, "dieta", ["100% vegetal"], source="manual")
    _ensure_listing_item(channel, product, price_q=800)
    position, _ = Position.objects.get_or_create(
        ref="loja", defaults={"name": "Loja", "kind": PositionKind.PHYSICAL, "is_saleable": True})
    stock.receive(quantity=Decimal("50"), sku="SP", position=position, target_date=None, reason="teste")
    return product


def _badges(shown: dict) -> list[str]:
    return [*shown.get("dietary_warnings", ["sem a chave"]), *shown.get("dietary_missing", ["sem a chave"])]


def _options(item: dict) -> dict[str, list[str]]:
    return {option["ref"]: _badges(option) for option in item["option_groups"][0]["options"]}


def _menu_item(client) -> dict:
    return next(i for i in client.get("/api/v1/storefront/catalog/").json()["catalog"]["items"] if i["sku"] == "SP")


def _add(client, *refs):
    answer = client.post("/api/v1/cart/lines/", content_type="application/json", data=json.dumps(
        {"sku": "SP", "qty": 1, "options": [{"group": "preparo", "ref": ref} for ref in refs]}))
    assert answer.status_code == 200, answer.content[:300]


def _lines(client) -> dict[str, list[str]]:
    items = client.get("/api/v1/storefront/cart/").json()["cart"]["items"]
    return {item["options_summary"].replace("+ ", ""): _badges(item) for item in items}


@pytest.mark.parametrize("pref", READS)
def test_each_option_says_what_it_brings_and_the_line_says_what_was_chosen(client, customer, espresso, pref):
    _mark(customer, pref)
    item = _menu_item(client)
    assert _options(item) == READS[pref]
    assert _options(client.get("/api/v1/storefront/products/SP/").json()["product"]) == READS[pref]
    assert _badges(item) == [], "o produto conferido não ganha o selo da opção que ninguém escolheu"

    for ref in OPTIONS:
        _add(client, ref)
    assert _lines(client) == READS[pref]


def test_the_line_sums_the_product_and_every_choice(client, customer, espresso):
    """O que a opção contém não se repete como "pode conter" do produto."""
    espresso.metadata["allergens_may_contain"] = ["leite", "soja"]
    espresso.save()
    _mark(customer, "sem_lactose", "sem_ovo", "sem_soja")
    _add(client, "con-panna", "ovo-frito")
    assert set(next(iter(_lines(client).values()))) == {"Contém lactose", "Contém ovos", "Pode conter soja"}


def test_the_line_follows_the_record_and_the_option_that_left_keeps_what_it_recorded(client, customer, espresso):
    _mark(customer, "sem_lactose")
    _add(client, "gelado")
    _add(client, "con-panna")
    group = espresso.metadata["option_groups"][0]
    group["options"] = [{**_definition("gelado"), "consumes": _definition("con-panna")["consumes"]}]
    espresso.save()
    assert _lines(client) == {"gelado": ["Contém lactose"], "con-panna": ["Contém lactose"]}


def test_the_line_keeps_what_the_choice_was_made_of_even_when_the_product_is_archived(client, customer, espresso):
    _mark(customer, "sem_lactose")
    _add(client, "con-panna")
    espresso.metadata["option_groups"][0]["options"] = [{**_definition("con-panna"), "consumes": _definition("duplo")["consumes"]}]
    espresso.save()
    assert _lines(client) == {"con-panna": ["Contém lactose"]}, "a sacola já gravou a nata"
    espresso.is_active = False
    espresso.save()
    assert "Contém lactose" in _lines(client)["con-panna"]


def test_who_marked_nothing_reads_the_options_as_before_and_the_public_snapshot_never_carries_the_notice(client, customer, espresso):
    from shopman.storefront.continuum import catalog_structure_state_from_projection

    def public():
        catalog = client.get("/api/v1/storefront/catalog/").json()["catalog"]
        return catalog_structure_state_from_projection(catalog)["items"]["SP"]["option_groups"]

    before = _menu_item(client)["option_groups"]
    assert set(before[0]["options"][0]) == {"ref", "label", "price_q", "available"}
    _mark(customer, "sem_lactose")
    assert _options(_menu_item(client)) == READS["sem_lactose"]
    assert public() == before
