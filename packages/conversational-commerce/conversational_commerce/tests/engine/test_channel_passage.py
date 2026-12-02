"""A passagem entre os canais da casa (OC-18): o link pedido, a sacola trazida de volta e o aviso dito uma vez.

O leitor dá o ato (``ask_other_channel``, ``ask_this_channel``, ``decline_other_channel``); nenhuma lista de
palavras decide no meio do turno. O fato da sacola de lá vem da porta (``commerce_read.cart_elsewhere``), e o
efeito, do executor (``send_link``, ``bring_cart``), pelo recibo.
"""

from __future__ import annotations

from conversational_commerce.engine import Engine, Ports
from conversational_commerce.profile.test_profile import build_test_profile
from conversational_commerce.testing.fakes import FakeWorld, Fault
from conversational_commerce.testing.journeys import j4
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import WITH_MODEL

ME = j4.CTX.subject
SITE = {"text:send the website": {"acts": [{"act": "ask_other_channel", "fields": {}}]}}
BRING = {"text:bring my cart here": {"acts": [{"act": "ask_this_channel", "fields": {"cart": True}}]}}
HERE = {"text:i'd rather order here": {"acts": [{"act": "ask_this_channel", "fields": {}}]}}
DECLINE = {"text:no website": {"acts": [{"act": "decline_other_channel", "fields": {}}]}}
HI = {"text:hi": {"acts": [{"act": "greet", "fields": {}}]}}
HOURS = {"text:when do you open?": {"acts": [{"act": "ask_hours", "fields": {}}]}}
SCRIPT = {**SITE, **BRING, **HERE, **DECLINE, **HI, **HOURS}
WHERE = "Your cart is on web, with 3 items (XTS 13.50)."
OFFER = " I can bring the items here if you like."


def _engine(world):
    ports = Ports.from_world(world)
    ports.model = ScriptedModel(world.clock, SCRIPT)
    return Engine(ports, build_test_profile(**WITH_MODEL), subject_of=j4.subject)


def _world(*, here: bool = True, there: dict | None = None):
    world = FakeWorld()
    world.state.passage = True
    if not here:
        world.state.carts["cart-1"] = {}
    if there is not None:
        world.state.elsewhere[ME] = {"ref": "web-1", "channel": "web", "items": {"ITEM-A": "3"}, **there}
    return world


def _say(engine, mid: str, text: str):
    return engine.turn(j4.CTX, j4.message(mid, text))


def test_asking_for_the_website_sends_the_link_and_the_cart_goes_along():
    result = _say(_engine(_world()), "m1", "send the website")
    assert result.chosen_moves == ["send_link"]
    assert result.text == "Continue on the website: https://shop.example/l/0001\nYour cart goes along."


def test_each_request_is_a_new_link():
    world = _world()
    engine = _engine(world)
    first = _say(engine, "m1", "send the website")
    second = _say(engine, "m2", "send the website")
    assert first.text != second.text  # o link é de uso único: o pedido novo nunca recebe o de antes
    assert world.commerce_execute.effects == 2


def test_the_link_without_a_cart_carries_nothing():
    result = _say(_engine(_world(here=False)), "m1", "send the website")
    assert result.text == "Continue on the website: https://shop.example/l/0001"


def test_the_link_with_the_cart_already_there_says_so():
    result = _say(_engine(_world(here=False, there={"can_bring": True})), "m1", "send the website")
    assert result.text == "Continue on the website: https://shop.example/l/0001\nYour cart is already on the website."


def test_bringing_the_cart_here_merges_and_shows_the_cart():
    world = _world(there={"can_bring": True, "moved_from_here": True})
    result = _say(_engine(world), "m1", "bring my cart here")
    assert result.chosen_moves == ["bring_cart"]
    assert world.state.carts["cart-1"] == {"ITEM-A": "5"}  # o mesmo item soma
    assert result.text.startswith("I brought the items here.\n5 × Item A")
    assert ME not in world.state.elsewhere


def test_asking_twice_brings_once():
    world = _world(there={"can_bring": True})
    engine = _engine(world)
    _say(engine, "m1", "bring my cart here")
    again = _say(engine, "m2", "bring my cart here")
    assert again.chosen_moves == ["inform"]
    assert again.text.startswith("Your cart is already here.\n5 × Item A")


def test_without_the_right_to_bring_it_the_cart_stays_there_and_nothing_is_offered():
    world = _world(here=False, there={"can_bring": False})
    result = _say(_engine(world), "m1", "bring my cart here")
    assert result.chosen_moves == ["inform"]
    assert result.text == f"Sure, let's continue here.\n{WHERE}"
    assert world.state.elsewhere[ME]["items"] == {"ITEM-A": "3"}


def test_declining_the_website_never_brings_the_cart_and_says_where_it_is():
    world = _world(here=False, there={"can_bring": True})
    result = _say(_engine(world), "m1", "no website")
    assert result.chosen_moves == ["inform"]
    assert result.text == f"Sure, let's continue here.\n{WHERE}{OFFER}"
    assert ME in world.state.elsewhere


def test_staying_here_with_a_cart_shows_the_cart_and_never_the_website():
    result = _say(_engine(_world()), "m1", "i'd rather order here")
    assert result.text.startswith("Sure, let's continue here.\n2 × Item A")
    assert "website" not in result.text


def test_asking_for_a_cart_that_does_not_exist_says_so():
    result = _say(_engine(_world(here=False)), "m1", "bring my cart here")
    assert result.text == "I couldn't find an open cart on the website. What would you like to order?"


def test_staying_here_with_nothing_anywhere_asks_what_to_order():
    result = _say(_engine(_world(here=False)), "m1", "i'd rather order here")
    assert result.text == "Sure, let's continue here. What would you like to order?"


def test_the_cart_accepted_there_is_told_once_before_the_answer():
    world = _world(here=False, there={"can_bring": True, "moved_from_here": True})
    engine = _engine(world)
    first = _say(engine, "m1", "when do you open?")
    assert first.text.startswith(WHERE + OFFER + "\n\n")
    again = _say(engine, "m2", "when do you open?")
    assert "Your cart is on web" not in again.text


def test_after_a_courtesy_the_notice_comes_after_it():
    world = _world(here=False, there={"can_bring": False, "moved_from_here": True})
    result = _say(_engine(world), "m1", "hi")
    assert result.text.endswith("\n\n" + WHERE)


def test_a_cart_built_there_is_not_announced_unasked():
    world = _world(here=False, there={"can_bring": True})  # não saiu desta conversa
    result = _say(_engine(world), "m1", "hi")
    assert "Your cart is on web" not in (result.text or "")


def test_a_house_without_the_passage_reads_nothing_and_answers_with_the_limitation():
    world = _world(here=False, there={"can_bring": True, "moved_from_here": True})
    world.state.passage = False
    engine = _engine(world)
    assert "Your cart is on web" not in (_say(engine, "m1", "hi").text or "")
    result = _say(engine, "m2", "bring my cart here")
    assert result.chosen_moves == ["inform_limitation"]


def test_a_failing_source_never_becomes_no_cart():
    world = _world(here=False, there={"can_bring": True})
    world.faults.arm("cart_elsewhere", Fault.SOURCE_FAILED)
    result = _say(_engine(world), "m1", "bring my cart here")
    assert "bring_cart" not in result.chosen_moves
    assert "couldn't find" not in (result.text or "")
