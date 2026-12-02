"""Cancelar e acrescentar a um pedido já feito, pelo motor (O7 (a), v2 4.7: termos antes da confirmação).

O pedido de mudar o pedido é cotado pela porta (``quote_change``) e apresentado (``present_change``): a pergunta fica
no ar presa ao hash dos termos do pedido como a mudança o deixa. O "sim" do turno seguinte executa (``cancel_order``,
``amend_order``), o "não" mantém, e a confirmação de outra época não autoriza. O pedido que o domínio recusa
(fora do autoatendimento) não é apresentado: quem responde é a limitação, com a equipe.
"""

from __future__ import annotations

import pytest

from conversational_commerce.engine import Engine, Ports
from conversational_commerce.profile.test_profile import build_test_profile
from conversational_commerce.testing.fakes import FakeWorld
from conversational_commerce.testing.journeys import j4
from conversational_commerce.testing.journeys.runner import ScriptedModel

from ..engine.helpers import WITH_MODEL

SCRIPT = {
    "text:cancel my order": {"acts": [{"act": "cancel_order", "fields": {}}]},
    "text:add 2 b to my order": {"acts": [{"act": "add_to_order", "fields": {"item": "ITEM-B", "quantity": "2"}}]},
    "text:yes": {"acts": [{"act": "affirm", "fields": {}}]},
    "text:no": {"acts": [{"act": "deny", "fields": {}}]},
}


def _world(**order):
    world = FakeWorld()
    world.state.carts["cart-1"] = {"ITEM-A": "2"}
    ports = Ports.from_world(world)
    terms = ports.commerce_read.quote(j4.CTX, "cart-1")
    world.state.orders["ord-1"] = {"ref": "ord-1", "subject": "customer-1", "terms_hash": terms.hash,
                                   "state": "placed", **order}
    world.state.carts["cart-1"] = {}
    return world


def _talk(world, *texts):
    """Os turnos, com o mesmo mundo (o estado de diálogo vive no armazenamento dele) e identificadores únicos."""
    ports = Ports.from_world(world)
    ports.model = ScriptedModel(world.clock, SCRIPT)
    engine = Engine(ports, build_test_profile(**WITH_MODEL), subject_of=j4.subject)
    results = []
    for text in texts:
        world.said = getattr(world, "said", 0) + 1
        results.append(engine.turn(j4.CTX, j4.message(f"m{world.said}", text)))
        world.clock.advance(30)
    return results


def test_cancel_asks_first_bound_to_the_order_then_yes_cancels():
    world = _world()
    [asked] = _talk(world, "cancel my order")
    assert asked.chosen_moves == ["present_change"]
    assert asked.reply.template_ids == ("present_change.cancel_order",)
    assert world.state.orders["ord-1"]["state"] == "placed", "perguntar não cancela"
    [done] = _talk(world, "yes")
    assert done.chosen_moves == ["cancel_order"]
    assert done.reply.template_ids == ("cancel_order.done",)
    assert world.state.orders["ord-1"]["state"] == "cancelled"


def test_no_keeps_the_order():
    world = _world()
    _, kept = _talk(world, "cancel my order", "no")
    assert kept.reply.template_ids == ("acknowledge.change_declined",)
    assert "ord-1" in kept.text
    assert world.state.orders["ord-1"]["state"] == "placed"


def test_an_order_outside_self_service_goes_to_the_team_never_asked():
    world = _world(self_service=False)
    [result] = _talk(world, "cancel my order")
    assert "present_change" not in result.chosen_moves
    assert result.reply.template_ids == ("inform_limitation.offer_team",)


def test_a_yes_that_answers_nothing_cancels_nothing():
    world = _world()
    _talk(world, "yes")
    assert world.state.orders["ord-1"]["state"] == "placed"


def test_the_order_changed_after_the_question_refuses_the_yes():
    world = _world()
    _talk(world, "cancel my order")
    world.state.current_terms["ord-1"] = "sha256:" + "0" * 64  # o pedido mudou no sistema de registro
    [done] = _talk(world, "yes")
    assert world.state.orders["ord-1"]["state"] == "placed"
    assert "cancel_order.done" not in (done.reply.template_ids if done.reply else ())


@pytest.mark.parametrize("answer", ["yes"])
def test_add_to_order_asks_with_the_new_total_then_yes_adds(answer):
    world = _world()
    asked, done = _talk(world, "add 2 b to my order", answer)
    assert asked.reply.template_ids == ("present_change.amend_order",)
    assert done.chosen_moves == ["amend_order"]
    assert "2 × Item B" in done.text and "ord-1" in done.text
    order = world.state.orders["ord-1"]
    terms = Ports.from_world(world).commerce_read.quotes[order["terms_hash"]]
    assert {item.ref: item.quantity.value for item in terms.items} == {"ITEM-A": "2", "ITEM-B": "2"}


# ── o desconto (R7): A4, perguntado antes, um por sacola ─────────────────────────────────────────────

DISCOUNT = {"text:a discount?": {"acts": [{"act": "ask_discount", "fields": {}}]}}


def _cart_world():
    world = FakeWorld()
    world.state.carts["cart-1"] = {"ITEM-A": "2"}
    return world


def test_a_discount_is_offered_with_before_and_after_then_yes_applies_it():
    SCRIPT.update(DISCOUNT)
    world = _cart_world()
    [asked] = _talk(world, "a discount?")
    assert asked.reply.template_ids == ("present_change.grant_discount",)
    assert "cart-1" not in world.state.discounted, "perguntar não concede"
    [done] = _talk(world, "yes")
    assert done.chosen_moves == ["grant_discount"]
    assert done.reply.template_ids == ("grant_discount.done",)
    assert "cart-1" in world.state.discounted


def test_a_second_discount_is_never_offered():
    SCRIPT.update(DISCOUNT)
    world = _cart_world()
    world.state.discounted.add("cart-1")
    [result] = _talk(world, "a discount?")
    assert "present_change" not in result.chosen_moves
    assert result.reply.template_ids == ("inform_limitation.offer_team",)
