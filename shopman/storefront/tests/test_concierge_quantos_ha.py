# ruff: noqa: F401, F811
"""A Concierge diz quantos há, pela conta que aceita ou recusa o pedido (#6118, #6119)."""

from __future__ import annotations

import json
from datetime import time
from decimal import Decimal

import pytest
from django.test import override_settings
from shopman.orderman.models import Session

from shopman.shop.models import Conversation, Shop
from shopman.shop.projections import ready_promise
from shopman.storefront.concierge import model_reader, service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    _seed_stock,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_mudanca_no_pedido import order_class_on
from shopman.storefront.tests.test_concierge_quanto_custa import _product
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)
TEAM = "Quer que eu chame alguém da equipe?"


@pytest.fixture
def say(conversation, outbox, order_on_air, monkeypatch):
    from shopman.storefront.tests.test_concierge_model_reader import FakeAI

    Shop.objects.update(conversational_live_inform=True, conversational_live_handoff=True)
    acts, real, count = [], type(model_reader.NiceReader()), iter(range(99))
    monkeypatch.setattr(model_reader, "NiceReader",
                        lambda: real(client=FakeAI(raw=json.dumps({"acts": acts})), model="m", gate=lambda t: ""))
    blank = {"product": "", "qty": 0, "change": "", "day": "", "mode": "", "time": "", "payment": ""}

    def run(text, *said):
        acts[:] = [{**blank, "span": text, **act} for act in said]
        with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
            _receive(conversation, text, f"ha-{next(count)}")
            service.run_turn(conversation.pk, _binding(conversation).pk)
        return outbox.sent[-1]
    return run


def _ask(name):
    return {"act": "ask_item", "product": name}


def _want(name, qty):
    return {"act": "change_quantity", "product": name, "qty": qty, "change": "add"}


@pytest.mark.parametrize(("stock", "policy", "said"), [
    (24, "stock_only", " Tenho 24 disponíveis."), (1, "stock_only", " Tenho 1 disponível."), (5, "demand_ok", ""),
    (None, "demand_ok", ""),
])
def test_the_count_is_said_only_when_it_is_known(say, stock, policy, said, monkeypatch):
    monkeypatch.setattr(ready_promise, "_read_grid", lambda day, *, now: (time(0), time(23, 59)))
    _product("BRI", "Brioche", policy, stock=1 if stock else None)
    if stock and stock > 1:
        _seed_stock("BRI", Decimal(stock - 1))
    assert say("tem brioche?", _ask("brioche")) == f"Tem, sim. “Brioche” R$ 15,00 cada.{said} Quantas unidades você gostaria?"


def test_the_number_said_is_accepted_and_one_more_is_refused_with_it(say):
    _product("BRI", "Brioche", "stock_only", stock=1)
    _seed_stock("BRI", Decimal(9))
    assert "Tenho 10 disponíveis." in say("tem brioche?", _ask("brioche"))
    assert say("quero 11 brioche", _want("brioche", 11)) == f"Tenho 10 “Brioche” agora. {TEAM}"
    assert "10 × “Brioche”" in say("quero 10 brioche", _want("brioche", 10))
    assert Session.objects.get(state="open").items[0]["qty"] == 10


def test_what_is_already_in_the_cart_is_discounted(say):
    _product("BRI", "Brioche", "stock_only", stock=1)
    _seed_stock("BRI", Decimal(9))
    say("quero 3 brioche", _want("brioche", 3))
    assert "Tenho 7 disponíveis." in say("tem brioche?", _ask("brioche"))
    assert say("mais 8 brioche", _want("brioche", 8)) == f"Tenho 10 “Brioche” agora. {TEAM}"
    assert "10 × “Brioche”" in say("mais 7 brioche", _want("brioche", 7))


def test_yes_after_the_refusal_calls_the_team(say, conversation):
    _product("BRI", "Brioche", "stock_only", stock=1)
    say("quero 11 brioche", _want("brioche", 11))
    say("sim", {"act": "affirm"})
    assert Conversation.objects.get(pk=conversation.pk).state == Conversation.State.HANDOFF


def test_two_items_and_the_alternative_say_no_count(say):
    _product("BRI", "Brioche", "stock_only", stock=1)
    _product("CRO", "Croissant", "stock_only", stock=1)
    assert say("tem brioche e croissant?", _ask("brioche"), _ask("croissant")) == (
        "“Brioche” (R$ 15,00) está disponível hoje.\n\n“Croissant” (R$ 15,00) está disponível hoje.")


def test_what_is_partly_in_a_later_batch_says_no_count(say, monkeypatch):
    from shopman.shop.services import availability

    _product("BRI", "Brioche", "stock_only", stock=1)
    decide = availability.decide
    monkeypatch.setattr(availability, "decide", lambda *a, **k: {
        **(found := decide(*a, **k)), "orderable_ceiling": found["orderable_ceiling"] + 20})
    assert "Tenho" not in say("tem brioche?", _ask("brioche"))
