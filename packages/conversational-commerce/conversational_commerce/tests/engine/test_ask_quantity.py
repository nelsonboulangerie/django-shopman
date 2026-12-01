""""Tem X?" com X à venda confirma e pergunta quantos; "2" na resposta põe dois na sacola (D-046, O1c).

O passo seguinte do que o cliente pediu não é iniciativa comercial: não passa pelo ``recommend`` e não conta no
limite de uma oferta não pedida (v2 4.1). A pergunta fica no ar um turno só, e só quando "2" diz de qual item.
"""

from __future__ import annotations

import dataclasses

from conversational_commerce.engine import Engine, Ports
from conversational_commerce.profile.test_profile import build_test_profile
from conversational_commerce.testing.fakes import FakeWorld
from conversational_commerce.testing.journeys import j4
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import WITH_MODEL

ASK_B = {"text:do you have b?": {"acts": [{"act": "ask_item", "fields": {"item": "ITEM-B"}}]}}
TWO = {"text:2": {"acts": [{"act": "change_quantity", "fields": {"quantity": "2"}}]}}


def _engine(world, script, subject=j4.subject):
    return Engine(_ports(world, script), build_test_profile(**WITH_MODEL), subject_of=subject)


def _ports(world, script):
    ports = Ports.from_world(world)
    ports.model = ScriptedModel(world.clock, script)
    return ports


def _set(world, ref: str, **changes) -> None:
    world.state.items[ref] = dataclasses.replace(world.state.items[ref], **changes)


def test_available_item_is_confirmed_with_how_many():
    world = FakeWorld()
    _set(world, "ITEM-B", on_hand="3")
    result = _engine(world, ASK_B).turn(j4.CTX, j4.message("m1", "do you have b?"))
    assert result.chosen_moves == ["inform"]  # nenhum recommend: o passo seguinte do item pedido
    assert result.text == "Yes, Item B is available today: XTS 12.00. How many would you like?"


def test_the_answer_two_puts_two_of_the_asked_item_in_the_cart():
    world = FakeWorld()
    turn_engine = _engine(world, {**ASK_B, **TWO})
    turn_engine.turn(j4.CTX, j4.message("m1", "do you have b?"))
    result = turn_engine.turn(j4.CTX, j4.message("m2", "2"))
    assert result.chosen_moves == ["change_cart"]
    assert world.state.carts["cart-1"]["ITEM-B"] == "2"


def test_item_from_a_later_hour_asks_to_set_aside():
    world = FakeWorld()
    result = _engine(world, ASK_B).turn(j4.CTX, j4.message("m1", "do you have b?"))
    assert result.text == ("Yes, Item B is available today from 15:00: XTS 12.00. "
                           "How many should I set aside for you?")


def test_two_items_do_not_ask_how_many():
    """Com dois itens, "2" não diria de qual: confirma cada um, sem pergunta."""
    world = FakeWorld()
    script = {"text:a and b?": {"acts": [{"act": "ask_item", "fields": {"item": "ITEM-A"}},
                                         {"act": "ask_item", "fields": {"item": "ITEM-B"}}]}}
    result = _engine(world, script).turn(j4.CTX, j4.message("m1", "a and b?"))
    assert result.reply.template_ids == ("inform.item_available", "inform.item_available_from")


def test_without_a_cart_the_question_is_not_asked():
    world = FakeWorld()
    no_cart = lambda ctx, event: dataclasses.replace(j4.subject(ctx, event), cart_ref=None)  # noqa: E731
    result = _engine(world, ASK_B, subject=no_cart).turn(j4.CTX, j4.message("m1", "do you have b?"))
    assert result.reply.template_ids == ("inform.item_available_from",)


def test_the_question_lasts_one_turn():
    """Depois de outra fala, "2" sem item não é mais a resposta: nada entra na sacola."""
    world = FakeWorld()
    hours = {"text:hours?": {"acts": [{"act": "ask_hours", "fields": {}}]}}
    turn_engine = _engine(world, {**ASK_B, **TWO, **hours})
    turn_engine.turn(j4.CTX, j4.message("m1", "do you have b?"))
    turn_engine.turn(j4.CTX, j4.message("m2", "hours?"))
    result = turn_engine.turn(j4.CTX, j4.message("m3", "2"))
    assert "ITEM-B" not in world.state.carts["cart-1"]
    assert "change_cart" not in result.chosen_moves
