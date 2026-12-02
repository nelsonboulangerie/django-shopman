"""Qual item o cliente quis: o leitor devolve o trecho, a porta diz o que ele pode ser, o motor decide (O2).

A ordem do dono (30/11/2026), sem palavra nenhuma no meio do turno: um item só é ele; vários, o da conversa (na
sacola, perguntado ou oferecido); nenhum na conversa, o padrão da casa (linha de perfil); senão, pergunta-se
qual. A diferença dita ("mais uma", "troca por") vira o resultado pela sacola da mesma leitura.
"""

from __future__ import annotations

from conversational_commerce.engine import Engine, Ports
from conversational_commerce.engine.reference import HOUSE_DEFAULTS_LINE
from conversational_commerce.profile.test_profile import DECIDED_AT, TEST_LINES, build_test_profile
from conversational_commerce.testing.fakes import FakeWorld, Fault
from conversational_commerce.testing.fakes.synthetic_domain import SyntheticItem
from conversational_commerce.testing.journeys import j4
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import WITH_MODEL

CLASSIC, SEEDED, MINI = "LOAF-C", "LOAF-S", "LOAF-M"
LOAVES = (SyntheticItem(CLASSIC, "Long Loaf Classic", "unit", 700, on_hand="9", expected="0", planned="9"),
          SyntheticItem(SEEDED, "Long Loaf Seeded", "unit", 800, on_hand="9", expected="0", planned="9"),
          SyntheticItem(MINI, "Mini Long Loaf", "unit", 300, on_hand="9", expected="0", planned="9"))


def _line(line_id, value):
    return {"id": line_id, "setting": {"status": "set", "value": value}, "owner": "framework",
            "decided_at": DECIDED_AT, "state": "approved"}


def _world(cart=None):
    world = FakeWorld()
    world.state.items.update({item.ref: item for item in LOAVES})
    if cart is not None:
        world.state.carts["cart-1"] = dict(cart)
    return world


def _talk(world, *turns, defaults=None):
    """Cada turno: (texto, [atos]). O mesmo motor, a mesma conversa."""
    script = {f"text:{text}": {"acts": acts} for text, acts in turns}
    lines = tuple(_line(line_id, value) for line_id, value, _ in TEST_LINES)
    if defaults is not None:
        lines += (_line(HOUSE_DEFAULTS_LINE, defaults),)
    profile = build_test_profile(**WITH_MODEL, lines=lines)
    ports = Ports.from_world(world)
    ports.model = ScriptedModel(world.clock, script)
    turn_engine = Engine(ports, profile, subject_of=j4.subject)
    return [turn_engine.turn(j4.CTX, j4.message(f"ref-{n}", text)) for n, (text, _acts) in enumerate(turns, 1)]


def ask(mention):
    return {"act": "ask_item", "fields": {"mention": mention}}


def change(mention=None, **fields):
    return {"act": "change_quantity", "fields": {**({"mention": mention} if mention else {}), **fields}}


def test_a_mention_that_names_one_item_is_that_item():
    [result] = _talk(_world(), ("do you have seeded?", [ask("seeded")]))
    assert result.text == "Yes, Long Loaf Seeded is available today: XTS 8.00. How many would you like?"


def test_a_short_mention_with_no_context_and_no_house_default_asks_which():
    [result] = _talk(_world(), ("do you have loaf?", [ask("loaf")]))
    assert result.chosen_moves == ["ask_clarification"]
    assert result.text == "Did you mean Long Loaf Classic, Long Loaf Seeded or Mini Long Loaf?"


def test_a_short_mention_with_no_context_is_the_house_default():
    [result] = _talk(_world(), ("do you have loaf?", [ask("loaf")]), defaults={"loaf": CLASSIC})
    assert result.text == "Yes, Long Loaf Classic is available today: XTS 7.00. How many would you like?"


def test_the_variant_asked_before_wins_over_the_house_default():
    world = _world(cart={})
    _talk(world, ("seeded?", [ask("seeded")]), ("2 loaves then", [change("loaf", quantity="2")]),
          defaults={"loaf": CLASSIC})
    assert {ref: qty for ref, qty in world.state.carts["cart-1"].items() if qty != "0"} == {SEEDED: "2"}


def test_two_variants_in_the_conversation_ask_between_them_only():
    world = _world(cart={})
    *_, last = _talk(world, ("seeded?", [ask("seeded")]), ("and mini?", [ask("mini")]),
                     ("one loaf", [change("loaf", quantity="1")]), defaults={"loaf": CLASSIC})
    assert last.text == "Did you mean Long Loaf Seeded or Mini Long Loaf?"
    assert world.state.carts["cart-1"] == {}


def test_the_variant_in_the_cart_is_the_one_added_to():
    world = _world(cart={MINI: "1"})
    _talk(world, ("one more loaf", [change("loaf", quantity="1", change="add")]), defaults={"loaf": CLASSIC})
    assert world.state.carts["cart-1"] == {MINI: "2"}


def test_a_named_variant_wins_over_the_conversation():
    world = _world(cart={MINI: "1"})
    _talk(world, ("a seeded one", [change("long loaf seeded", quantity="1")]))
    assert world.state.carts["cart-1"] == {MINI: "1", SEEDED: "1"}


def test_a_mention_that_is_nothing_in_the_catalog_says_the_house_does_not_have_it():
    """Não é dúvida de leitura: a porta leu e o catálogo não tem (teste ao vivo de 02/12, "folhado de maçã")."""
    [result] = _talk(_world(), ("do you have zeppelins?", [ask("zeppelins")]))
    assert result.reply.template_ids == ("inform_limitation.not_on_menu",)
    assert result.reply.text == "We don't have zeppelins on our menu."


def test_the_item_found_is_answered_and_the_one_not_found_is_said_apart():
    [result] = _talk(_world(), ("mini long loaf and zeppelins?", [ask("mini long loaf"), ask("zeppelins")]))
    assert "inform_limitation.not_on_menu" in result.reply.template_ids
    assert "ask_clarification.more" not in result.reply.template_ids


def test_a_mention_spelled_almost_like_an_item_asks_if_it_is_that_one_and_yes_answers_it():
    """Ao vivo, 02/12: "pão champagne" é o Pain de Campagne; pergunta-se, nunca se troca sozinho (dono)."""
    world = _world()
    world.state.suggestions["loaf clasic"] = ("spelling", CLASSIC)
    asked, answered = _talk(world, ("loaf clasic?", [ask("loaf clasic")]), ("yes", [{"act": "affirm", "fields": {}}]))
    assert asked.reply.template_ids == ("ask_clarification.did_you_mean",)
    assert asked.reply.text == "Did you mean Long Loaf Classic?"
    assert "Long Loaf Classic" in answered.reply.text
    assert not any(t.startswith("ask_clarification") for t in answered.reply.template_ids)


def test_two_mentions_and_one_in_doubt_make_one_question_the_last():
    """Ao vivo, 02/12: "pão champagne e folhado de maçã" saía com "quis dizer?" e "quantas unidades?" juntos. A
    mensagem faz UMA pergunta, a última (#3907): o item achado é dito, e a dúvida pergunta."""
    world = _world()
    world.state.suggestions["loaf clasic"] = ("spelling", CLASSIC)
    [result] = _talk(world, ("loaf clasic and seeded?", [ask("loaf clasic"), ask("seeded")]))
    assert result.reply.text.count("?") == 1
    assert result.reply.text.endswith("Did you mean Long Loaf Classic?")
    assert "inform.item_available_ask" not in result.reply.template_ids


def test_a_mention_the_house_does_not_have_offers_one_of_the_same_kind():
    """"folhado de banana" → "Não temos. Temos o Chausson. Quer?" (dono, 02/12: UMA alternativa da mesma função)."""
    world = _world()
    world.state.suggestions["banana loaf"] = ("alternative", SEEDED)
    [result] = _talk(world, ("banana loaf?", [ask("banana loaf")]))
    assert result.reply.template_ids == ("ask_clarification.not_on_menu_offer",)
    assert result.reply.text == "We don't have banana loaf on our menu. We have Long Loaf Seeded (XTS 8.00). Would you like it?"


def test_one_more_without_a_name_is_the_only_item_in_the_cart():
    world = _world()  # cart-1 tem 2 × ITEM-A
    _talk(world, ("one more", [change(quantity="1", change="add")]))
    assert world.state.carts["cart-1"] == {"ITEM-A": "3"}


def test_a_swap_puts_the_new_item_in_the_quantity_the_old_one_had():
    world = _world()
    _talk(world, ("swap it for seeded", [change(change="remove_all"), change("seeded", change="swap")]))
    assert {ref: qty for ref, qty in world.state.carts["cart-1"].items() if qty != "0"} == {SEEDED: "2"}


def test_without_the_port_the_mention_has_no_item_and_the_difference_stays_relative():
    world = _world()
    world.faults.arm("resolve_reference", Fault.SOURCE_FAILED)
    [result] = _talk(world, ("one more seeded", [change("seeded", quantity="1", change="add")]))
    assert "change_cart" not in result.chosen_moves
    assert world.state.carts["cart-1"] == {"ITEM-A": "2"}
    assert "reference_failed:provider_unavailable" in result.fallbacks
