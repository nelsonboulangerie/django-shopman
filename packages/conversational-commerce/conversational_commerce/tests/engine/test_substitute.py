""""Tem X?" com X indisponível oferece UMA alternativa relevante (D-043, O8).

Relevante é da mesma função (a porta diz, pela regra da casa); a oferta é o ``recommend``, sob a restrição de
conselheiro: uma iniciativa não pedida por conversa, recusa respeitada. Sem alternativa relevante à venda, só
"indisponível".
"""

from __future__ import annotations

import dataclasses

from conversational_commerce.testing.fakes import FakeWorld, Fault
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import CTX, engine, message

ASK = {f"text:{ref}?": {"acts": [{"act": "ask_item", "fields": {"item": ref}}]} for ref in ("ITEM-A", "ITEM-C")}


def _turns(world, *texts):
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, ASK))
    return [turn_engine.turn(CTX, message(f"m{i}", text)) for i, text in enumerate(texts, start=1)]


def _set(world, ref: str, **changes) -> None:
    world.state.items[ref] = dataclasses.replace(world.state.items[ref], **changes)


def test_unavailable_item_offers_one_alternative_of_the_same_function():
    world = FakeWorld()
    _set(world, "ITEM-A", on_hand="0", expected="0")
    (result,) = _turns(world, "ITEM-A?")
    assert result.chosen_moves == ["inform", "recommend"]
    assert result.text == ("Item A isn't available right now.\n\n"
                           "Instead, I can offer Item B, available today from 15:00: XTS 12.00.")


def test_an_item_not_for_sale_now_offers_the_alternative_too():
    """Dono, 02/12/2026: o motivo não muda nada para o cliente; nem a frase, nem a oferta de UMA alternativa."""
    world = FakeWorld()
    _set(world, "ITEM-A", sellable=False)
    (result,) = _turns(world, "ITEM-A?")
    assert result.chosen_moves == ["inform", "recommend"]
    assert result.text == ("Item A isn't available right now.\n\n"
                           "Instead, I can offer Item B, available today from 15:00: XTS 12.00.")


def test_without_a_relevant_alternative_it_is_only_unavailable():
    """Item C é de outra função: não é alternativa ao Item A, e nada se oferece."""
    world = FakeWorld()
    _set(world, "ITEM-A", on_hand="0", expected="0")
    _set(world, "ITEM-B", on_hand="0", expected="0")
    (result,) = _turns(world, "ITEM-A?")
    assert result.chosen_moves == ["inform"]
    assert result.text == "Item A isn't available right now."


def test_one_unsolicited_offer_per_conversation():
    world = FakeWorld()
    _set(world, "ITEM-A", on_hand="0", expected="0")
    first, second = _turns(world, "ITEM-A?", "ITEM-A?")
    assert "recommend" in first.chosen_moves
    assert second.chosen_moves == ["inform"]  # o limite do episódio já foi usado


def test_the_customer_refusal_is_respected():
    world = FakeWorld()
    _set(world, "ITEM-A", on_hand="0", expected="0")
    script = {**ASK, "text:no suggestions": {"acts": [{"act": "decline_offers", "fields": {}}]}}
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, script))
    turn_engine.turn(CTX, message("m1", "no suggestions"))
    result = turn_engine.turn(CTX, message("m2", "ITEM-A?"))
    assert result.chosen_moves == ["inform"]


def test_the_item_asked_in_the_same_message_is_never_the_alternative():
    """"Tem A e B?" com B indisponível: A já está na resposta, não volta como sugestão."""
    world = FakeWorld()
    _set(world, "ITEM-B", on_hand="0", expected="0")
    script = {"text:a and b?": {"acts": [{"act": "ask_item", "fields": {"item": "ITEM-A"}},
                                         {"act": "ask_item", "fields": {"item": "ITEM-B"}}]}}
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, script))
    result = turn_engine.turn(CTX, message("m1", "a and b?"))
    assert result.chosen_moves == ["inform", "inform"]


def test_a_failing_substitutes_source_leaves_only_unavailable():
    world = FakeWorld()
    _set(world, "ITEM-A", on_hand="0", expected="0")
    world.faults.arm("substitutes", Fault.SOURCE_FAILED)
    (result,) = _turns(world, "ITEM-A?")
    assert result.chosen_moves == ["inform"]
