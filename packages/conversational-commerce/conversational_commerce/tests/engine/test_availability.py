"""'Tem X?': o motor responde a disponibilidade pela promessa de hoje, sem motivo.

Cláusulas da v2 que isto prova: a consulta é movimento do catálogo (C1), a frase sai do fato que a decidiu
(4.6) e "não sei" nunca vira "indisponível" (C6). A alternativa ao indisponível é do ``recommend`` (D-043,
``test_substitute.py``); aqui os itens de outra função não têm alternativa.
"""

from __future__ import annotations

import dataclasses

from conversational_commerce.testing.fakes import FakeWorld, Fault
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import CTX, engine, message


def _ask(world, text: str, *items: str):
    script = {f"text:{text}": {"acts": [{"act": "ask_item", "fields": {"item": ref}} for ref in items]}}
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, script))
    return turn_engine.turn(CTX, message("m1", text))


def _set(world, ref: str, **changes) -> None:
    world.state.items[ref] = dataclasses.replace(world.state.items[ref], **changes)


def test_available_item_says_name_and_price():
    world = FakeWorld()
    result = _ask(world, "do you have a?", "ITEM-A")
    assert result.chosen_moves == ["inform"]
    assert result.reply.template_ids == ("inform.item_available",)
    assert result.text == "Item A is available today: XTS 4.50."


def test_sold_out_item_is_unavailable_without_reason():
    world = FakeWorld()
    _set(world, "ITEM-C", on_hand="0", expected="0")
    result = _ask(world, "do you have c?", "ITEM-C")
    assert result.chosen_moves == ["inform"]  # nada da mesma função à venda: só "indisponível"
    assert result.text == "Item C (by weight) isn't available right now."


def test_item_out_of_the_menu_is_not_for_sale_and_promise_is_not_read():
    world = FakeWorld()
    _set(world, "ITEM-A", sellable=False)
    _set(world, "ITEM-B", sellable=False)  # a alternativa também fora: a promessa de ninguém se lê
    result = _ask(world, "do you have a?", "ITEM-A")
    assert result.text == "Item A isn't available right now."
    assert "read_item" in world.commerce_read.calls and "promise" not in world.commerce_read.calls


def test_unknown_promise_never_becomes_unavailable():
    world = FakeWorld()
    world.faults.arm("promise", Fault.SOURCE_FAILED)
    result = _ask(world, "do you have a?", "ITEM-A")
    # Sem a leitura, a casa não afirma nada sobre o item: abstém-se pelo caminho da equipe.
    assert result.chosen_moves == ["inform_limitation"]
    assert "unavailable" not in result.text and "available" not in result.text


def test_two_items_in_one_message_get_one_part_each():
    world = FakeWorld()
    _set(world, "ITEM-B", on_hand="0", expected="0")
    result = _ask(world, "do you have a and b?", "ITEM-A", "ITEM-B")
    assert result.text == "Item A is available today: XTS 4.50.\n\nItem B isn't available right now."


def test_the_same_item_asked_twice_is_said_once():
    world = FakeWorld()
    _set(world, "ITEM-C", on_hand="0", expected="0")
    result = _ask(world, "c? do you still have c?", "ITEM-C", "ITEM-C")
    assert result.text == "Item C (by weight) isn't available right now."


def test_item_that_comes_out_later_today_says_from_what_hour():
    """Estoque zero agora e a fornada às 15h: "a partir das 15h", nunca "disponível hoje" (#3792)."""
    world = FakeWorld()
    result = _ask(world, "do you have b?", "ITEM-B")
    assert result.reply.template_ids == ("inform.item_available_from",)
    assert result.text == "Item B is available today from 15:00: XTS 12.00."


def test_item_in_hand_is_available_without_hour():
    world = FakeWorld()
    _set(world, "ITEM-B", on_hand="3")
    result = _ask(world, "do you have b?", "ITEM-B")
    assert result.reply.template_ids == ("inform.item_available",)


def test_expected_without_known_hour_never_says_available():
    """A porta que não sabe a hora do esperado: sem pronto em mãos, o motor não afirma "disponível"."""
    world = FakeWorld()
    _set(world, "ITEM-B", ready_at=None)
    result = _ask(world, "do you have b?", "ITEM-B")
    assert result.chosen_moves == ["verify_with_staff"]  # a abstenção nobre: a equipe confere
    assert "available" not in result.text
