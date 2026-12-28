# ruff: noqa: F401, F811
"""A resposta curta de quem compra leva ao próximo passo (DEV-2026-1776).

"Sim" a "Quer mais alguma coisa?", a "Quantas unidades você quer?" ou a "Você vai retirar ou prefere entrega?" ouvia
"Nós que agradecemos! Qualquer coisa, é só chamar.": a Nice se despedia no meio da compra. E "quero pão francês", sem o
número, ouvia "Isso eu não consigo fazer por aqui".
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order, Session

from shopman.storefront.tests.test_concierge_engine import conversation, customer, outbox, surface
from shopman.storefront.tests.test_concierge_sem_pedido import (
    BUY,
    CLOSE,
    DAY,
    MODE,
    PIX,
    TIME,
    WAITING,
    WHEN,
    _act,
    placed,
    talk,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

YES = _act("affirm")
BYE = "Nós que agradecemos!"
WHAT = "Desculpe, não entendi bem. Pode me dizer o que você gostaria?"
HOW_MANY = "Quantas unidades você quer?"


def _cart():
    return [int(line["qty"]) for session in Session.objects.all() for line in session.items]


@pytest.mark.parametrize("waiting", ["qual dia", "retirada ou entrega", "qual horário", "qual pagamento", "qual endereço"])
@pytest.mark.parametrize("text", ["sim", "pode ser", "claro", "ok"])
def test_a_yes_to_a_question_of_the_closing_repeats_the_question(talk, waiting, text):
    before, following = WAITING[waiting]
    talk("quero 2 pão francês", BUY)
    for said, act in before:
        talk(said, act)
    assert talk(text, YES).startswith(following)


@pytest.mark.parametrize(("text", "answer"), [
    ("sim", WHAT), ("quero mais", WHAT), ("quero sim", WHAT), ("claro", WHAT),
    ("ok", WHEN), ("beleza", WHEN), ("perfeito", WHEN), ("certo, pode ser", WHEN),
])
def test_after_the_cart_wanting_more_asks_what_and_agreeing_goes_on(talk, text, answer):
    talk("quero 2 pão francês", BUY)
    assert talk(text, YES).startswith(answer)
    assert _cart() == [2]


def test_the_agreed_day_goes_on_with_the_closing(talk):
    talk("quero 2 pão francês", BUY)
    talk(*DAY)
    assert talk("ok", YES).startswith("Você vai retirar")


@pytest.mark.parametrize(("text", "act"), [
    ("sim", YES), ("quero", _act("change_quantity", change="set")),
    ("quero sim", _act("change_quantity", product="pão francês", change="set")),
])
def test_wanting_the_item_the_house_offered_takes_one(talk, text, act):
    """E o número que vem depois acerta a quantidade."""
    assert HOW_MANY in talk("tem pão francês?", _act("ask_item", product="pão francês"))
    assert "1 × “Pão Francês”" in talk(text, act)
    talk("3", _act("change_quantity", qty=3, change="set"))
    assert _cart() == [3]


@pytest.mark.parametrize("change", ["set", ""])
def test_a_product_without_how_many_is_asked_how_many(talk, change):
    assert HOW_MANY in talk("quero pão francês", _act("change_quantity", product="pão francês", change=change))
    assert "2 × “Pão Francês”" in talk("2", _act("change_quantity", qty=2, change="set"))


def test_a_product_we_do_not_have_is_said(talk):
    assert talk("quero pizza", _act("change_quantity", product="pizza", change="set")).startswith("Não temos “pizza”")


def test_the_yes_beside_another_answer_does_not_say_goodbye(talk):
    talk("quero 2 pão francês", BUY)
    said = talk("sim, mais 1 pão francês", YES, _act("change_quantity", product="pão francês", qty=1, change="add"))
    assert "3 × “Pão Francês”" in said and BYE not in said


def test_the_yes_that_answers_still_answers(talk):
    """Ao resumo, registra; depois, e a quem só perguntou o horário, "ok" segue cortesia."""
    talk("quero 2 pão francês", BUY)
    for step in (CLOSE, DAY, MODE, TIME, PIX):
        talk(*step)
    talk("sim", YES)
    assert Order.objects.count() == 1
    assert talk("ok", YES).startswith(BYE)


def test_the_yes_to_nothing_asked_is_a_courtesy(talk):
    from shopman.shop.models import Shop

    shop = Shop.load()
    shop.opening_hours = {day: {"open": "09:00", "close": "18:00"} for day in ("tuesday", "wednesday", "thursday")}
    shop.save()
    assert "?" not in talk("que horas abrem?", _act("ask_hours"))
    assert talk("ok", YES).startswith(BYE)
