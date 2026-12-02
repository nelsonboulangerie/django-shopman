"""Identidade, alergia e outra mesa pelo motor (pré-requisito do corte O7).

Cláusulas que isto prova: a automação diz que é a automação da casa, pelo nome dela, e nunca que é pessoa (v2 2.5,
AI Act art. 50); a pergunta de alergia é respondida com o aviso da casa, citado, e a oferta da equipe, sem afirmar
ausência de alérgeno; o que o aviso não cobre, ou a casa sem aviso, vai a uma pessoa, nunca a um palpite (J3, J5); o
assunto de outra mesa (vaga, parceria, fornecedor, encomenda especial) vai à equipe com o motivo da mesa, que o canal
leva ao lugar certo, e a resposta nunca afirma aceite (K20).
"""

from __future__ import annotations

from conversational_commerce.testing.fakes import FakeWorld, Fault
from conversational_commerce.testing.fakes.synthetic_domain import POLICIES, SAFETY_NOTICE
from conversational_commerce.testing.journeys.runner import ScriptedModel

from .helpers import CTX, engine, message


def _ask(world, text: str, *acts: dict):
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, {f"text:{text}": {"acts": list(acts)}}))
    return turn_engine.turn(CTX, message("m1", text))


def _allergen(concern: str | None = None, mention: str | None = None) -> dict:
    fields = {key: value for key, value in (("concern", concern), ("mention", mention)) if value}
    return {"act": "ask_allergen", "fields": fields}


def test_who_am_i_talking_to_is_answered_as_the_house_assistant_by_name():
    world = FakeWorld()
    result = _ask(world, "am i talking to a bot?", {"act": "ask_identity", "fields": {}})
    assert result.chosen_moves == ["inform"]
    assert result.reply.template_ids == ("inform.identity",)
    assert POLICIES["identity"]["shop_name"] in result.text
    assert "virtual assistant" in result.text


def test_an_identity_policy_the_port_does_not_have_never_becomes_a_phrase():
    world = FakeWorld()
    world.faults.arm("read_policy", Fault.SOURCE_FAILED)
    result = _ask(world, "who are you?", {"act": "ask_identity", "fields": {}})
    assert "inform" not in result.chosen_moves
    assert "virtual assistant" not in result.text


def test_an_allergy_question_cites_the_house_notice_and_offers_the_team():
    world = FakeWorld()
    result = _ask(world, "do you have nuts?", _allergen("nuts"))
    assert result.chosen_moves == ["inform"]
    assert result.reply.template_ids == ("inform.safety",)
    assert SAFETY_NOTICE in result.text  # o aviso da casa, letra por letra
    assert '"yes"' in result.text


def test_an_allergy_question_about_an_item_says_what_it_declares_before_the_notice():
    world = FakeWorld()
    result = _ask(world, "does item a have milk?", _allergen("milk", "Item A"))
    assert result.reply.template_ids == ("inform.safety_declared",)
    assert result.text.startswith("Item A, declared allergens: wheat, milk.")
    assert SAFETY_NOTICE in result.text


def test_an_item_without_a_list_is_never_said_to_be_free_of_allergens():
    world = FakeWorld()
    result = _ask(world, "does item b have eggs?", _allergen("eggs", "Item B"))
    assert result.reply.template_ids == ("inform.safety_undeclared",)
    assert "no allergen list on file" in result.text
    assert SAFETY_NOTICE in result.text


def test_a_concern_the_notice_does_not_cover_goes_to_a_person_with_the_risk_reason():
    world = FakeWorld()
    result = _ask(world, "do you use soy?", _allergen("soy"))
    assert result.chosen_moves == ["handoff"]
    assert SAFETY_NOTICE not in result.text  # o aviso que não fala de soja não responde por ela
    assert [request.reason for request in world.channel.handoffs] == ["risk"]


def test_a_house_without_a_notice_sends_the_allergy_to_a_person():
    world = FakeWorld()
    world.state.safety_notice = ""
    result = _ask(world, "any allergens?", _allergen())
    assert result.chosen_moves == ["handoff"]
    assert "verify_with_staff" not in result.chosen_moves


def test_a_failing_safety_source_goes_to_a_person_never_to_a_guess():
    world = FakeWorld()
    world.faults.arm("safety", Fault.SOURCE_FAILED)
    result = _ask(world, "do you have nuts?", _allergen("nuts"))
    assert result.chosen_moves == ["handoff"]
    assert SAFETY_NOTICE not in result.text


def test_another_desk_goes_to_the_team_with_the_desk_as_the_reason():
    world = FakeWorld()
    result = _ask(world, "can i send you my resume?", {"act": "business_inquiry", "fields": {"desk": "job"}})
    assert result.chosen_moves == ["handoff"]
    assert [request.reason for request in world.channel.handoffs] == ["desk_job"]
    assert "accepted" not in result.text.lower()  # pedir não é aceitar (K20)


def test_an_inquiry_without_the_desk_still_goes_to_the_team():
    world = FakeWorld()
    result = _ask(world, "a business question", {"act": "business_inquiry", "fields": {}})
    assert result.chosen_moves == ["handoff"]
    assert [request.reason for request in world.channel.handoffs] == ["rule"]


def test_an_allergy_and_an_identity_question_in_one_message_get_one_part_each():
    world = FakeWorld()
    result = _ask(world, "who are you, and do you have nuts?", {"act": "ask_identity", "fields": {}},
                  _allergen("nuts"))
    assert result.chosen_moves == ["inform", "inform"]
    assert result.reply.template_ids == ("inform.identity", "inform.safety")


def _talk(world, *turns):
    """Vários turnos no mesmo motor: cada um é ``(texto, ato...)``."""
    script = {f"text:{text}": {"acts": list(acts)} for text, *acts in turns}
    turn_engine, _ = engine(world=world, model=ScriptedModel(world.clock, script))
    return [turn_engine.turn(CTX, message(f"m{n}", text)) for n, (text, *_acts) in enumerate(turns, 1)]


def test_yes_after_the_allergy_notice_calls_the_team():
    world = FakeWorld()
    notice, answer = _talk(world, ("do you have nuts?", _allergen("nuts")),
                           ("yes", {"act": "affirm", "fields": {}}))
    assert notice.reply.template_ids == ("inform.safety",)
    assert answer.chosen_moves == ["handoff"]
    assert [request.reason for request in world.channel.handoffs] == ["customer_request"]


def test_no_after_the_allergy_notice_is_an_answer_and_calls_no_one():
    world = FakeWorld()
    _, answer = _talk(world, ("do you have nuts?", _allergen("nuts")), ("no", {"act": "deny", "fields": {}}))
    assert answer.chosen_moves == ["acknowledge"]
    assert world.channel.handoffs == []
