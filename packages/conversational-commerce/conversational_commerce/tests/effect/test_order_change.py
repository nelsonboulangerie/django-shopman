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


# ── o desconto (R7): A4 pela linha do teto, aplicado e anunciado sem pergunta, um por sacola ──────────

DISCOUNT = {"text:a discount?": {"acts": [{"act": "ask_discount", "fields": {}}]}}


def _cart_world():
    world = FakeWorld()
    world.state.carts["cart-1"] = {"ITEM-A": "2"}
    return world


def test_a_discount_is_applied_and_announced_with_before_and_after_never_asked():
    """Desconto só favorece o cliente: se comunica, não se pergunta (dono, 02/12/2026)."""
    SCRIPT.update(DISCOUNT)
    world = _cart_world()
    [done] = _talk(world, "a discount?")
    assert done.chosen_moves == ["grant_discount"]
    assert done.reply.template_ids == ("grant_discount.done",)
    assert "cart-1" in world.state.discounted
    assert not done.text.rstrip().endswith("?"), "nada a confirmar"


def test_a_second_discount_is_never_offered():
    SCRIPT.update(DISCOUNT)
    world = _cart_world()
    world.state.discounted.add("cart-1")
    [result] = _talk(world, "a discount?")
    assert "present_change" not in result.chosen_moves
    assert result.reply.template_ids == ("inform_limitation.offer_team",)


def test_a_refusal_with_the_domain_reason_says_that_reason_and_offers_the_team(monkeypatch):
    """O domínio recusa com motivo ("tem um Pix esperando"): a Nice diz o motivo, não só "não consigo"."""
    from conversational_commerce.ports import ChangeRefusal
    from conversational_commerce.testing.fakes.commerce import FakeCommerceRead

    reason = "This order has a payment waiting with the current amount."
    monkeypatch.setattr(FakeCommerceRead, "quote_change",
                        lambda self, ctx, action, subject, parameters: ChangeRefusal(action=action, reason=reason))
    [refused] = _talk(_world(), "add 2 b to my order")
    assert refused.chosen_moves == ["inform_limitation"]
    assert refused.reply.template_ids == ("inform_limitation.change_refused",)
    assert refused.text.startswith(reason)
