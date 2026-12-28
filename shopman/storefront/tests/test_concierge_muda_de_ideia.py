# ruff: noqa: F401, F811
"""Quem volta atrás é atendido: "tira 1", "mais 1", "tira 1" de novo mexe na sacola de novo (DEV-2026-1792).

O pedido repetido tinha a chave do primeiro e recebia o recibo dele: a sacola não mudava, a Concierge respondia "Pronto,
a sacola foi atualizada", e o pedido saía com o item ou o pagamento errado.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from django.test import override_settings
from shopman.orderman.models import Order, Session

from shopman.shop.models import Shop
from shopman.shop.tests.test_conversational_execute_postgres import world
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

CLOSING = (("pode fechar", {"act": "place_order"}), ("quarta", {"act": "choose_fulfillment", "day": "wednesday"}),
           ("vou buscar", {"act": "choose_fulfillment", "mode": "pickup"}),
           ("às 15h", {"act": "choose_fulfillment", "time": "15:00"}))


class _AI:
    def __init__(self, act):
        self.act, self.messages = act, self

    def create(self, **request):
        blank = {"span": "", "product": "", "qty": 0, "change": "", "day": "", "mode": "", "time": "", "payment": ""}
        body = {"acts": [{**blank, **self.act}], "choice": 0}
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(body))])


def _cart(qty, change):
    return {"act": "change_quantity", "product": "pão francês", "qty": qty, "change": change}


def _pay(method):
    return {"act": "choose_payment", "payment": method}


@pytest.fixture
def talk(order_on_air, outbox, monkeypatch):
    from shopman.storefront.concierge import model_reader, profile

    shop = Shop.load()
    for field in profile.SWITCH_FIELD.values():
        setattr(shop, field, True)
    shop.save()
    real, count = type(model_reader.NiceReader()), [0]

    def say(text, act):
        monkeypatch.setattr(model_reader, "NiceReader", lambda: real(client=_AI(act), model="m", gate=lambda t: ""))
        count[0] += 1
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            _receive(order_on_air, text, f"volta-atras-{count[0]}")
            service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
        return outbox.sent[-1]

    return say


def _units():
    return sum(int(line["qty"]) for line in Session.objects.latest("pk").items)


def test_the_cart_follows_every_change_of_mind(talk):
    talk("quero 2 pão francês", _cart(2, "add"))
    for text, act, expected in (("tira 1 pão francês", _cart(1, "remove"), 1), ("mais 1 pão francês", _cart(1, "add"), 2),
                                ("tira 1 pão francês", _cart(1, "remove"), 1), ("mais 1 pão francês", _cart(1, "add"), 2)):
        said = talk(text, act)
        assert _units() == expected and f"{expected} × “Pão Francês”" in said


def test_what_left_the_cart_comes_back(talk):
    talk("quero 1 pão francês", _cart(1, "add"))
    talk("mais 1 pão francês", _cart(1, "add"))
    talk("tira o pão francês", _cart(0, "remove_all"))
    assert _units() == 0
    assert "2 × “Pão Francês”" in talk("quero 2 pão francês", _cart(2, "add")) and _units() == 2


def test_the_order_is_paid_the_way_the_customer_chose_last(talk):
    talk("quero 2 pão francês", _cart(2, "add"))
    for step in CLOSING:
        talk(*step)
    for text, method in (("pix", "pix"), ("cartão", "card"), ("melhor pix", "pix")):
        said = talk(text, _pay(method))
    assert "Pagamento: Pix" in said and "Posso registrar?" in said
    talk("sim", {"act": "affirm"})
    assert Order.objects.get().data["payment"]["method"] == "pix"


def test_the_day_goes_back_too(talk):
    talk("quero 2 pão francês", _cart(2, "add"))
    for step in (*CLOSING, ("pix", _pay("pix")), ("melhor quinta", {"act": "choose_fulfillment", "day": "thursday"}),
                 ("às 15h", {"act": "choose_fulfillment", "time": "15:00"})):
        talk(*step)
    day = Session.objects.latest("pk").data["delivery_date"]
    talk("quarta mesmo", {"act": "choose_fulfillment", "day": "wednesday"})
    assert Session.objects.latest("pk").data["delivery_date"] < day


def test_the_same_command_is_still_done_once(world):
    """A retentativa do MESMO comando encontra o recibo dele; o pedido registrado segue com a chave de sempre."""
    from shopman.shop.conversational import ledgers

    assert hasattr(ledgers, "DurableReceiptLedger")
    _clock, command = world
    ledger, (_grant, first), (_other, again) = ledgers.DurableReceiptLedger(), command(), command()
    kept = ledger.register(first)
    assert ledger.register(first) is kept and ledger.register(again) is not kept
    assert not {"commit_order", "repeat_order", "cancel_order"} & ledgers.REPEATABLE_ACTIONS
