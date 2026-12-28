# ruff: noqa: F401, F811
""" "O que vocês têm?" recebe o cardápio, e "quanto deu?" a sacola (DEV-2026-1778).

Sem produto na fala, o motor não tinha o que consultar: o cliente que chega perguntando o que a casa tem ouvia
"Desculpe, não entendi bem".
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.storefront.concierge.channel_reading import asks_for_the_menu
from shopman.storefront.tests.test_concierge_engine import conversation, customer, outbox, surface
from shopman.storefront.tests.test_concierge_sem_pedido import BUY, CLOSE, DAY, MODE, PIX, TIME, _act, talk
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

NOT_READ = "Desculpe, não entendi bem."


@pytest.mark.parametrize(("text", "read_as"), [
    ("o que vocês têm?", "ask_item"), ("o que tem hoje?", "unknown"), ("me manda o cardápio", "unknown"),
    ("tem cardápio?", "ask_item"), ("quais são as opções?", "ask_recommendation"), ("o que vcs vendem?", "ask_item"),
    ("o que mais vocês têm?", "ask_item"),
])
def test_asking_for_everything_receives_the_menu(talk, text, read_as):
    assert talk(text, _act(read_as)).startswith("Continue no site:")
    talk("quero 2 pão francês", BUY)
    assert "/menu" in talk(text, _act(read_as))


@pytest.mark.parametrize(("text", "read_as"), [
    ("quanto deu?", "ask_price"), ("quanto fica tudo?", "unknown"), ("qual o total?", "ask_price"),
    ("quanto é?", "ask_price"),
])
def test_how_much_without_a_product_is_the_cart(talk, text, read_as):
    talk("quero 2 pão francês", BUY)
    said = talk(text, _act(read_as))
    assert "2 × “Pão Francês”" in said and "Total: R$ 1,80" in said


def test_asking_the_total_at_the_summary_keeps_the_question_on_air(talk):
    talk("quero 2 pão francês", BUY)
    for step in (CLOSE, DAY, MODE, TIME, PIX):
        talk(*step)
    assert "Total: R$ 1,80" in talk("quanto deu?", _act("ask_price"))
    talk("sim", _act("affirm"))
    assert Order.objects.count() == 1


def test_a_product_in_the_question_stays_the_product(talk):
    talk("quero 2 pão francês", BUY)
    assert talk("tem pizza no cardápio?", _act("ask_item", product="pizza")).startswith("Não temos “pizza”")
    assert "“Pão Francês” (R$ 0,90)" in talk("quanto custa o pão francês?", _act("ask_price", product="pão francês"))


def test_what_is_not_about_the_house_is_still_not_read(talk):
    talk("quero 2 pão francês", BUY)
    assert talk("blá blá", _act("unknown")).startswith(NOT_READ)


@pytest.mark.parametrize("text", [
    "o cardápio não abre", "não quero o cardápio", "#menu NB-1234", "o que você indica?", "quero 2 pães",
    "o que veio errado?",
])
def test_what_is_not_the_menu(text):
    assert not asks_for_the_menu(text)
