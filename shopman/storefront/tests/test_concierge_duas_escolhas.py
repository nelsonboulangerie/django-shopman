# ruff: noqa: F401, F811
"""Duas escolhas no mesmo turno (#3597, decisão da coordenação, 24/11/2026).

"1 brioche e 1 campagne oval" (observação do ar, 23/11/2026) pede duas coisas, e a resposta
mostrava só a última pergunta: o brioche sumia. Duas escolhas no mesmo turno são uma mensagem só,
uma pergunta por item, na ordem em que o cliente pediu. O cliente responde as duas de uma vez ou
uma por vez, e nada se perde.

O "oval" da fala real distingue (coordenação, 24/11/2026): o Pain de Campagne é o oval, o
Redondo o contradiz e o de passas é variante. Esse vai direto à sacola, e só o brioche pergunta.

"campagne" sozinho também vai direto ao Pain de Campagne desde 30/11/2026 (coordenação: "para um pedido no
singular, o certo é o Pain de Campagne", o único que o pedido nomeia por inteiro). As duas escolhas no mesmo
turno se provam com "focaccia", que nenhuma das duas da casa é por inteiro.
"""

from __future__ import annotations

import pytest

from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _listed,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_intents import _act
from shopman.storefront.tests.test_concierge_sacola import _cart, _turn

pytestmark = pytest.mark.django_db

SAID = "1 brioche e 1 focaccia"
CAMPAGNE = "1 brioche e 1 campagne"
REAL = "1 brioche e 1 campagne oval"


@pytest.fixture
def menu(surface, settings, monkeypatch):
    from shopman.storefront.concierge import intents

    settings.SHOPMAN_CONCIERGE = CONCIERGE_SETTINGS
    monkeypatch.setattr(intents, "_model", lambda: "modelo-de-teste")
    _listed("BRBB", "Brioche Burger Bun", stock="20")
    _listed("BRCH", "Brioche Chocolat", stock="20")
    _listed("CPG", "Pain de Campagne", stock="20")
    _listed("CPR", "Campagne Redondo", stock="20")
    _listed("CPX", "Campagne Passas & Castanhas", stock="20")
    _listed("FOA", "Focaccia Alecrim", stock="20")
    _listed("FOC", "Focaccia Cebola Roxa", stock="20")


def _ask(conversation):
    return _turn(conversation, SAID, [_act("order", SAID, SAID, 0)])


def test_both_choices_come_in_one_message_in_the_order_asked(conversation, outbox, menu):
    reply = _ask(conversation)

    assert "Para “brioche”: “Brioche Chocolat” ou “Brioche Burger Bun”?" in reply, reply
    focaccia = next(line for line in reply.splitlines() if line.startswith("Para “focaccia”: "))
    for name in ("“Focaccia Alecrim”", "“Focaccia Cebola Roxa”"):
        assert name in focaccia, reply
    assert reply.index("Para “brioche”") < reply.index("Para “focaccia”"), reply
    assert _cart(conversation) == {}


def test_answering_both_at_once_puts_both(conversation, outbox, menu):
    _ask(conversation)

    said = "o burger bun e a de alecrim"
    reply = _turn(conversation, said, [_act("order", "1 Brioche Burger Bun e 1 Focaccia Alecrim",
                                              "1 Brioche Burger Bun e 1 Focaccia Alecrim", 0)])

    assert _cart(conversation) == {"BRBB": 1, "FOA": 1}, reply
    assert "Para “" not in reply, reply


def test_answering_one_at_a_time_keeps_the_other_question(conversation, outbox, menu):
    _ask(conversation)

    first = _turn(conversation, "o burger bun", [_act("order", "1 Brioche Burger Bun", "Brioche Burger Bun", 1)])

    assert _cart(conversation) == {"BRBB": 1}, first
    assert "Para “focaccia”: " in first, first
    assert "Para “brioche”" not in first, first

    second = _turn(conversation, "a de cebola", [_act("order", "1 Focaccia Cebola Roxa", "Focaccia Cebola Roxa", 1)])

    assert _cart(conversation) == {"BRBB": 1, "FOC": 1}, second
    assert "Para “" not in second, second


def test_the_real_phrase_puts_the_oval_and_asks_only_the_brioche(conversation, outbox, menu):
    """"oval" elimina o Redondo, que o contradiz, e o Pain de Campagne vence a variante de passas."""
    reply = _turn(conversation, REAL, [_act("order", REAL, REAL, 0)])

    assert _cart(conversation) == {"CPG": 1}, reply
    assert "Qual deles? 1) Brioche Chocolat; 2) Brioche Burger Bun" in reply, reply
    assert "Redondo" not in reply and "Passas" not in reply, reply


def test_a_bare_campagne_is_the_pain_de_campagne_and_only_the_brioche_asks(conversation, outbox, menu):
    """"campagne" no singular é o Pain de Campagne (coordenação, 30/11/2026): vai direto, e só o brioche pergunta."""
    reply = _turn(conversation, CAMPAGNE, [_act("order", CAMPAGNE, CAMPAGNE, 0)])

    assert _cart(conversation) == {"CPG": 1}, reply
    assert "Qual deles? 1) Brioche Chocolat; 2) Brioche Burger Bun" in reply, reply
