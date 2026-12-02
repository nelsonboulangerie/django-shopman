"""O cumprimento não é agradecimento, e o "sim" à oferta da equipe chama a equipe (O7, D-045).

Sem o caminho antigo para responder no lugar, o motor não pode dizer o que não é: "oi" respondido com
"obrigado" é falso, e "Quer que eu chame alguém da equipe?" seguido de "sim" que não chama ninguém promete o que
o turno não faz. A oferta fica no ar um turno só.
"""

from __future__ import annotations

from conversational_commerce.engine import Engine, Ports
from conversational_commerce.profile.test_profile import build_test_profile
from conversational_commerce.testing.fakes import FakeWorld
from conversational_commerce.testing.journeys import j4
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import WITH_MODEL

SCRIPT = {
    "text:hi": {"acts": [{"act": "greet", "fields": {}}]},
    "text:thanks": {"acts": [{"act": "thank", "fields": {}}]},
    "text:cancel it": {"acts": [{"act": "cancel_order", "fields": {}}]},
    "text:yes": {"acts": [{"act": "affirm", "fields": {}}]},
    "text:no": {"acts": [{"act": "deny", "fields": {}}]},
    "text:hours?": {"acts": [{"act": "ask_hours", "fields": {}}]},
    "text:hmm": {"acts": [{"act": "unknown", "fields": {}}]},
}


def _engine(world):
    ports = Ports.from_world(world)
    ports.model = ScriptedModel(world.clock, SCRIPT)
    return Engine(ports, build_test_profile(**WITH_MODEL), subject_of=j4.subject)


def _talk(*texts):
    turn_engine = _engine(FakeWorld())
    return [turn_engine.turn(j4.CTX, j4.message(f"m{n}", text)) for n, text in enumerate(texts, 1)]


def test_a_greeting_is_answered_with_a_greeting_not_thanks():
    [result] = _talk("hi")
    assert result.reply.template_ids == ("acknowledge.greeting",)
    assert result.text == "Hello! How can I help you?"


def test_thanks_is_still_thanks():
    [result] = _talk("thanks")
    assert result.reply.template_ids == ("acknowledge.thanks",)


def test_yes_to_the_team_offer_calls_the_team():
    offer, answer = _talk("cancel it", "yes")
    assert offer.reply.template_ids == ("inform_limitation.offer_team",)
    assert answer.chosen_moves == ["handoff"]


def test_no_to_the_team_offer_is_an_answer_and_calls_no_one():
    _, answer = _talk("cancel it", "no")
    assert answer.chosen_moves == ["acknowledge"]
    assert answer.reply.template_ids == ("acknowledge.got_it",)


def test_the_offer_lasts_one_turn_only():
    *_, late = _talk("cancel it", "hours?", "yes")
    assert late.chosen_moves != ["handoff"]


def test_yes_to_the_team_offer_after_an_earlier_question_still_calls_the_team():
    """Ao vivo, 02/12: "não entendi" (pergunta no ar), a oferta da equipe, e o "quero" respondia à pergunta velha
    ("Combinado") sem chamar ninguém. A pergunta no ar é a ÚLTIMA feita."""
    asked, offer, answer = _talk("hmm", "cancel it", "yes")
    assert asked.reply.template_ids == ("ask_clarification.more",)
    assert offer.reply.template_ids == ("inform_limitation.offer_team",)
    assert answer.chosen_moves == ["handoff"]
