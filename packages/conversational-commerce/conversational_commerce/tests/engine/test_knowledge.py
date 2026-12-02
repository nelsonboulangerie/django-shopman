"""A pergunta frequente pelo molde (O5): a resposta cita o texto aprovado da casa, lido pela porta de conhecimento.

Cláusulas da v2 que isto prova: a pergunta frequente é movimento do catálogo (``inform``, C1); toda afirmação tem
lastro num fato com fonte (4.6); o molde é a base e o modelo não redige (4.6, 11.6); sem resposta aprovada, a casa
verifica com a equipe em vez de supor (J3); o horário sai só do relógio da casa, nunca de um texto guardado.
"""

from __future__ import annotations

from conversational_commerce.testing.fakes import FakeWorld, Fault
from conversational_commerce.testing.fakes.synthetic_domain import KNOWLEDGE
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import CTX, engine, message


def _ask(world, text: str, *acts: dict):
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, {f"text:{text}": {"acts": list(acts)}}))
    return turn_engine.turn(CTX, message("m1", text))


def _info(topic: str) -> dict:
    return {"act": "ask_info", "fields": {"topic": topic}}


def test_the_answer_is_the_approved_text_cited_from_the_knowledge_fact():
    world = FakeWorld()
    result = _ask(world, "how can i pay?", _info("payment"))
    assert result.chosen_moves == ["inform"]
    assert result.reply.template_ids == ("inform.faq",)
    assert result.text == KNOWLEDGE["payment_methods"]  # o texto da casa, letra por letra
    assert world.commerce_read.calls.count("knowledge") == 1


def test_a_topic_of_several_words_is_asked_as_said_and_keyed_without_spaces():
    world = FakeWorld()
    result = _ask(world, "do you take card and cash?", _info("card and cash"))
    assert result.text == KNOWLEDGE["payment_methods"]
    assert "knowledge.card_and_cash" in result.snapshot.facts  # a chave é identificador; a consulta, o assunto


def test_without_an_approved_answer_the_house_checks_with_the_team():
    world = FakeWorld()
    result = _ask(world, "is there parking?", _info("parking"))
    assert result.chosen_moves == ["verify_with_staff"]
    assert "parking" not in result.text  # nada inventado sobre o assunto: só a promessa de verificar


def test_a_failing_knowledge_source_is_a_limitation_never_a_guess():
    world = FakeWorld()
    world.faults.arm("knowledge", Fault.SOURCE_FAILED)
    result = _ask(world, "how can i pay?", _info("payment"))
    assert result.chosen_moves == ["inform_limitation"]
    assert KNOWLEDGE["payment_methods"] not in result.text


def test_a_question_without_the_topic_asks_what_it_is_about():
    world = FakeWorld()
    result = _ask(world, "a question", {"act": "ask_info", "fields": {}})
    assert "knowledge" not in world.commerce_read.calls
    assert result.chosen_moves == ["ask_clarification"]


def test_hours_come_only_from_the_house_clock_even_with_an_hours_text_in_the_knowledge():
    world = FakeWorld()
    result = _ask(world, "when are you open?", {"act": "ask_hours", "fields": {}})
    assert result.reply.template_ids[0].startswith("inform.hours")
    assert "knowledge" not in world.commerce_read.calls
    assert KNOWLEDGE["opening_hours"] not in result.text


def test_a_faq_and_an_hours_question_in_one_message_get_one_part_each():
    world = FakeWorld()
    result = _ask(world, "when are you open and how can i pay?", {"act": "ask_hours", "fields": {}},
                  _info("payment"))
    assert result.chosen_moves == ["inform", "inform"]
    assert result.reply.template_ids[1] == "inform.faq"
    assert result.text.endswith(KNOWLEDGE["payment_methods"])


def test_a_named_day_is_answered_with_the_hours_of_that_day_never_of_now():
    world = FakeWorld()
    # O relógio sintético começa numa segunda; o domingo seguinte não abre.
    result = _ask(world, "are you open on sunday?", {"act": "ask_hours", "fields": {"date": "2026-01-11"}})
    assert result.reply.template_ids == ("inform.hours_on_closed",)
    assert "hours" not in result.snapshot.facts  # o expediente de agora nem se lê
    assert "2026-01-11" in result.text and "We open" in result.text
    weekday = _ask(FakeWorld(), "open on wednesday?", {"act": "ask_hours", "fields": {"date": "2026-01-07"}})
    assert weekday.reply.template_ids == ("inform.hours_on",)
    assert "2026-01-07" in weekday.text
