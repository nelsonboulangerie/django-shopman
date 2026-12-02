"""Pagar de novo e remontar o pedido vencido (OC-12), pelo motor (DEV-2026-136).

- ``pay_again`` → ``repay_order`` (A2), alvo o sujeito: o domínio escolhe o pedido que espera pagamento e diz o
  que vale; a resposta é a dele, pelo recibo.
- O pedido vencido sem pagamento não renasce: o recibo oferece remontá-lo (``offers``), e o "sim" do turno seguinte
  é ``repeat_order`` (A2), que põe o pedido no carrinho e não faz pedido.
- Sem pedido que espere pagamento, nada acontece, e a resposta não afirma efeito.
- A reclamação que o efeito resolveu (``settles``) não ganha a limitação; a que o domínio recusou, ganha.
"""

from __future__ import annotations

import dataclasses

from conversational_commerce.testing.fakes import FakeWorld
from conversational_commerce.testing.journeys import j4
from conversational_commerce.testing.journeys.runner import JourneyStep, run_journey

from .helpers import CTX, engine


def _step(mid, *acts):
    return JourneyStep(message=j4.message(mid, mid), understanding={"acts": list(acts)},
                       expect_moves=(), expect_text=(), advance_seconds=30)


AGAIN = _step("pay-again", {"act": "pay_again"})
PIX_AGAIN = _step("pix-again", {"act": "pay_again", "fields": {"method": "pix"}})
YES = _step("yes", {"act": "affirm"})
REPEAT = _step("repeat", {"act": "repeat_order"})


def _world(state="awaiting_payment"):
    world = FakeWorld()
    world.state.orders["order-9"] = {"ref": "order-9", "subject": "customer-1", "state": state,
                                     "items": {"ITEM-B": "3"}}
    return world


def test_pay_again_goes_to_the_domain_and_the_reply_is_its_answer():
    turn_engine, world = engine(steps=(PIX_AGAIN,), world=_world())
    result = turn_engine.turn(CTX, PIX_AGAIN.message)
    assert [c.action for c in result.commands] == ["repay_order"]
    assert result.commands[0].targets == ("customer-1",) and dict(result.commands[0].parameters) == {"method": "pix"}
    assert result.reply.template_ids == ("repay_order.retried",)
    assert result.text == "Done: a new payment for order order-9 is ready. Track it: order-9."
    assert world.state.orders["order-9"]["payment"] == 1


def test_without_an_order_to_pay_nothing_happens_and_the_reply_claims_no_effect():
    turn_engine, world = engine(steps=(AGAIN,), world=FakeWorld())
    result = turn_engine.turn(CTX, AGAIN.message)
    assert [r.status for r in result.receipts] == ["failure"]
    assert not any(t.startswith("repay_order.") for t in result.reply.template_ids)


def test_an_expired_order_is_offered_and_yes_puts_it_in_the_cart_without_placing_it():
    steps = (AGAIN, YES)
    turn_engine, world = engine(steps=steps, world=_world("payment_expired"))
    asked, yes = (r.result for r in run_journey(turn_engine, CTX, list(steps)))
    assert asked.reply.template_ids == ("repay_order.expired_cancelled",)
    assert [c.action for c in yes.commands] == ["repeat_order"]
    assert yes.text.startswith("Done: order order-9 is in your cart again, at today's prices:")
    assert world.state.carts["cart-1"]["ITEM-B"] == "3"
    assert list(world.state.orders) == ["order-9"]  # remontar não faz pedido


def test_yes_without_the_offer_repeats_nothing():
    steps = (YES,)
    turn_engine, world = engine(steps=steps, world=_world("payment_expired"))
    result = turn_engine.turn(CTX, YES.message)
    assert result.commands == () and "ITEM-B" not in world.state.carts["cart-1"]


def test_the_offer_lasts_one_turn():
    steps = (AGAIN, REPEAT, YES)
    turn_engine, world = engine(steps=steps, world=_world("payment_expired"))
    _asked, repeated, yes = (r.result for r in run_journey(turn_engine, CTX, list(steps)))
    assert [c.action for c in repeated.commands] == ["repeat_order"]
    assert yes.commands == ()  # o "sim" depois de outra fala não remonta de novo


def test_repeat_without_an_expired_order_is_refused_by_the_domain():
    turn_engine, world = engine(steps=(REPEAT,), world=_world("awaiting_payment"))
    result = turn_engine.turn(CTX, REPEAT.message)
    assert [r.status for r in result.receipts] == ["failure"] and "ITEM-B" not in world.state.carts["cart-1"]


def _without_cases(turn_engine):
    """A casa sem abrir caso (como a Nice): a reclamação, sozinha, é a limitação com a oferta da equipe."""
    actions = {move: rule for move, rule in turn_engine.profile.actions.items() if move != "open_case"}
    turn_engine.profile = dataclasses.replace(turn_engine.profile, actions=actions)
    return turn_engine


def test_a_payment_complaint_the_new_payment_settles_gets_no_team_offer():
    said = _step("pix-failed", {"act": "pay_again"}, {"act": "complain"})
    turn_engine, world = engine(steps=(said,), world=_world())
    result = _without_cases(turn_engine).turn(CTX, said.message)
    assert result.reply.template_ids == ("repay_order.retried",)


def test_a_payment_complaint_the_domain_refuses_keeps_the_limitation():
    said = _step("pix-expired", {"act": "pay_again"}, {"act": "complain"})
    turn_engine, world = engine(steps=(said,), world=_world("payment_expired"))
    result = _without_cases(turn_engine).turn(CTX, said.message)
    assert result.reply.template_ids[0] == "repay_order.expired_cancelled"
    assert any(t.startswith("inform_limitation.") for t in result.reply.template_ids[1:]), result.reply.template_ids
