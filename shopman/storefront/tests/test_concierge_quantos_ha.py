# ruff: noqa: F401, F811
"""A Concierge diz quantos há, pela conta que aceita ou recusa o pedido (#6118, #6119)."""

from __future__ import annotations

import json
from datetime import time
from decimal import Decimal

import pytest
from django.test import override_settings
from shopman.orderman.models import Session

from shopman.shop.models import Shop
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
ASK = "Quantas unidades você gostaria?"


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


def _ten(name="Brioche", ref="BRI"):
    _product(ref, name, "stock_only", stock=1)
    _seed_stock(ref, Decimal(9))


def _cart():
    return {item["sku"]: item["qty"] for item in Session.objects.get(state="open").items}


def test_the_number_said_is_accepted_and_one_more_is_refused_with_it(say):
    _ten()
    assert "Tenho 10 disponíveis." in say("tem brioche?", _ask("brioche"))
    assert say("quero 11 brioche", _want("brioche", 11)) == f"Tenho 10 “Brioche” disponíveis. {ASK}"
    assert "10 × “Brioche”" in say("quero 10 brioche", _want("brioche", 10))
    assert _cart() == {"BRI": 10}


@pytest.mark.parametrize(("answer", "act", "qty"), [
    ("10", {"act": "change_quantity", "qty": 10}, 10), ("então 8", {"act": "change_quantity", "qty": 8}, 8),
    ("8 brioches", {"act": "change_quantity", "qty": 8, "product": "brioche"}, 8),
    ("sim", {"act": "affirm"}, 10), ("pode ser", {"act": "affirm"}, 10),
    ("essas mesmo", {"act": "change_quantity"}, 10),
])
@pytest.mark.parametrize("held", [0, 3])
def test_the_answer_goes_to_the_cart(say, answer, act, qty, held):
    _ten()
    if held:
        say("quero 3 brioche", _want("brioche", 3))
    assert say("quero 50 brioche", _want("brioche", 50)) == f"Tenho 10 “Brioche” disponíveis. {ASK}"
    assert f"{qty} × “Brioche”" in say(answer, act)
    assert _cart() == {"BRI": qty}


def test_one_left_and_none_left(say):
    _product("BRI", "Brioche", "stock_only", stock=1)
    assert say("quero 5 brioche", _want("brioche", 5)) == f"Tenho 1 “Brioche” disponível. {ASK}"
    assert "1 × “Brioche”" in say("sim", {"act": "affirm"})
    assert say("mais 2 brioche", _want("brioche", 2)) == "“Brioche” não está disponível agora."


def test_what_is_already_in_the_cart_counts(say):
    _ten()
    say("quero 3 brioche", _want("brioche", 3))
    assert "Tenho 10 disponíveis." in say("tem brioche?", _ask("brioche"))
    assert "7 × “Brioche”" in say("7", {"act": "change_quantity", "qty": 7})
    assert say("mais 4 brioche", _want("brioche", 4)) == f"Tenho 10 “Brioche” disponíveis. {ASK}"
    assert "10 × “Brioche”" in say("mais 3 brioche", _want("brioche", 3))


@pytest.mark.parametrize("answer", [("10", {"act": "change_quantity", "qty": 10}), ("sim", {"act": "affirm"})])
def test_the_other_line_of_the_same_message_waits(say, answer):
    _ten()
    _ten("Croissant", "CRO")
    assert say("50 brioche e 2 croissant", _want("brioche", 50), _want("croissant", 2)) == (
        f"Tenho 10 “Brioche” disponíveis. {ASK}")
    assert "2 × “Croissant”" in say(*answer)
    assert _cart() == {"BRI": 10, "CRO": 2}


def test_two_lines_that_do_not_fit_are_asked_one_at_a_time(say):
    _ten()
    _ten("Croissant", "CRO")
    say("50 brioche e 60 croissant", _want("brioche", 50), _want("croissant", 60))
    assert say("sim", {"act": "affirm"}) == f"Tenho 10 “Croissant” disponíveis. {ASK}"
    say("4", {"act": "change_quantity", "qty": 4})
    assert _cart() == {"BRI": 10, "CRO": 4}


def test_no_drops_the_question(say):
    _ten()
    say("quero 50 brioche", _want("brioche", 50))
    print(say("não", {"act": "deny"}))
    assert not Session.objects.filter(state="open").exclude(items=[]).exists() or _cart() == {}


def test_what_has_no_number_keeps_the_phrase_of_today(say, monkeypatch):
    """A recusa sem número certo (parte de uma fornada futura): a frase de hoje, com a equipe."""
    from shopman.shop.conversational.commerce_read import ShopmanCommerceRead, Unknown

    monkeypatch.setattr(ShopmanCommerceRead, "_orderable", lambda *a: Unknown(reason="not_supported"))
    _ten()
    assert say("quero 50 brioche", _want("brioche", 50)).endswith("Quer que eu chame alguém da equipe?")


def _day(day):
    return {"act": "choose_fulfillment", "day": day, "mode": "pickup"}


@pytest.fixture
def closed_day():
    """Um dia fechado daqui a três: a loja abre todo dia, menos nele."""
    from datetime import timedelta

    from django.utils import timezone

    day = timezone.localdate() + timedelta(days=3)
    shop = Shop.objects.get()
    shop.opening_hours = {name: {"open": "09:00", "close": "18:00"} for name in (
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}
    shop.defaults = {**(shop.defaults or {}), "closed_dates": [{"date": day.isoformat(), "label": "Feriado"}]}
    shop.save()
    return day


@pytest.mark.parametrize("closing", [False, True])
def test_the_closed_day_says_the_next_one_and_asks_the_day(say, closed_day, closing):
    from datetime import timedelta

    _ten()
    say("quero 2 brioche", _want("brioche", 2))
    if closing:
        print(say("pode fechar", {"act": "place_order"}))
    said = say("para o dia fechado", _day(closed_day.strftime("%d/%m")))
    print(said)
    opens = closed_day + timedelta(days=1)
    assert said.startswith("Não abrimos ") and f"{opens.day}/{opens.month}" in said and "(Feriado)" in said
    assert said.endswith("Para quando é o pedido? Hoje, amanhã ou outro dia (dia/mês)?")
    print(say("no dia seguinte", _day(opens.strftime("%d/%m"))))
    assert Session.objects.get(state="open").data["delivery_date"] == opens.isoformat()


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
