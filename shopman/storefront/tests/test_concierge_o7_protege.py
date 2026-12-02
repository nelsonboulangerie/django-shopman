# ruff: noqa: F401, F811
"""Alergia (R3), identidade (R8) e outra mesa pelo motor da Nice, sem o caminho antigo (pré-requisito do O7).

"Não regrida!!!" (DEV-2026-113): o que o caminho antigo respondia, o motor responde igual, com as frases que o
dono já aprovou. A alergia diz o aviso da casa e a oferta da equipe, letra por letra como o caminho antigo dizia;
o que o aviso não cobre vai a uma pessoa. "Você é robô?" diz a assistente virtual da casa. Vaga, parceria e
fornecedor vão à outra mesa; a encomenda especial, à equipe.
"""

from __future__ import annotations

import pytest
from conversational_commerce.contracts import Understanding
from conversational_commerce.ports import Consumption, TrustedContext

from shopman.shop.models import Shop
from shopman.storefront.concierge import turn_framework
from shopman.storefront.concierge.model_reader import NiceReader
from shopman.storefront.concierge.profile import ACTION_CLASSES
from shopman.storefront.concierge.service import copy_message
from shopman.storefront.concierge.triage import OTHER_DESK, TEAM
from shopman.storefront.tests.test_concierge_engine import (
    _create_inbound,
    _listed,
    conversation,
    customer,
    surface,
)
from shopman.storefront.tests.test_concierge_turn_framework import _channel

pytestmark = pytest.mark.django_db

UNREAD = {"status": "unavailable", "reason": "rule_reader"}
NOTICE = "Nossos produtos são feitos em cozinha compartilhada: podem conter glúten e traços de leite, ovos e castanhas."


@pytest.fixture
def acts(monkeypatch):
    """O leitor da Nice com os atos do roteiro: cada teste diz o que o cliente perguntou."""
    script: list[dict] = []

    def interpret(self, ctx, request):
        understanding = Understanding(
            id="und-o7", tenant=ctx.tenant, environment=ctx.environment, trace_id="trace-o7",
            occurred_at="2026-12-02T15:00:00.000000Z", producer={"name": "roteiro", "version": "1"},
            event_id=request.event_id, acts=[{**act, "confidence": UNREAD} for act in script],
            signals={"friction": "unknown", "risk": "unknown"}, reader={"name": "roteiro", "version": "1"})
        return understanding, Consumption(model={"name": "roteiro", "version": "1"}, calls=1,
                                          cost={"status": "unavailable", "reason": "no_price"})

    monkeypatch.setattr(NiceReader, "interpret", interpret)
    return script


@pytest.fixture
def notice(surface):
    house = Shop.objects.get()
    house.food_safety_notice = NOTICE
    house.save()  # o ``save`` esvazia o cache da ``Shop.load``
    return NOTICE


def _say(conversation, text):
    engine = turn_framework.build_engine(conversation, environment="shadow", channel=_channel(),
                                         classes=frozenset(ACTION_CLASSES))
    ctx = TrustedContext(tenant=engine.profile.tenant, environment="shadow", subject=engine.ports.clock.ctx.subject)
    inbound = [_create_inbound(conversation, text, f"o7-{conversation.pk}-{len(text)}")]
    return engine, engine.turn(ctx, turn_framework._bubbles(conversation, inbound))


def test_are_you_a_robot_is_answered_with_the_approved_identity_phrase(conversation, acts):
    acts[:] = [{"act": "ask_identity", "fields": {}}]
    _engine, result = _say(conversation, "você é robô?")
    assert result.chosen_moves == ["inform"]
    assert result.text == copy_message("CONCIERGE_IDENTITY").strip().replace("{shop_name}", Shop.load().name)


def test_an_allergy_question_says_the_house_notice_and_the_team_offer_as_today(conversation, acts, notice):
    acts[:] = [{"act": "ask_allergen", "fields": {"concern": "castanha"}}]
    _engine, result = _say(conversation, "vocês usam castanha?")
    assert result.chosen_moves == ["inform"]
    assert result.text.startswith(NOTICE) and copy_message("CONCIERGE_ALLERGY_TEAM_OFFER").strip() in result.text


def test_an_allergy_question_about_a_product_lists_what_it_declares_as_today(conversation, acts, notice):
    from shopman.shop.services import attributes

    product = _listed("CRO", "Croissant")
    attributes.set(product, "alergenos", ["glúten", "leite", "ovos"], source="recipe", save=False)
    product.save(update_fields=["metadata"])
    acts[:] = [{"act": "ask_allergen", "fields": {"item": "CRO", "concern": "leite"}}]
    _engine, result = _say(conversation, "o croissant tem leite?")
    assert result.reply.template_ids == ("inform.safety_declared",)
    assert result.text.startswith("Croissant, alérgenos declarados: glúten, leite e ovos.")


def test_a_product_without_a_list_is_never_said_to_be_free_of_allergens(conversation, acts, notice):
    _listed("BAG", "Baguete")
    acts[:] = [{"act": "ask_allergen", "fields": {"item": "BAG", "concern": "ovos"}}]
    _engine, result = _say(conversation, "a baguete tem ovos?")
    assert result.reply.template_ids == ("inform.safety_undeclared",)
    assert result.text.startswith("Baguete: ainda não há lista de alérgenos cadastrada")
    assert NOTICE in result.text


@pytest.mark.parametrize("concern", ["soja", "vegano"])
def test_what_the_notice_does_not_cover_goes_to_a_person(conversation, acts, notice, concern):
    acts[:] = [{"act": "ask_allergen", "fields": {"concern": concern}}]
    engine, result = _say(conversation, f"tem {concern}?")
    assert result.chosen_moves == ["handoff"]
    assert NOTICE not in result.text  # o aviso que não fala disso não responde por ele


def test_a_house_without_a_notice_sends_the_allergy_to_a_person(conversation, acts):
    acts[:] = [{"act": "ask_allergen", "fields": {"concern": "glúten"}}]
    _engine, result = _say(conversation, "tem glúten?")
    assert result.chosen_moves == ["handoff"]


@pytest.mark.parametrize(("desk", "destination"), [("job", OTHER_DESK), ("partnership", OTHER_DESK),
                                                   ("supplier", OTHER_DESK), ("special_order", TEAM)])
def test_another_desk_goes_to_the_team_and_its_card_to_the_right_place(conversation, acts, desk, destination):
    acts[:] = [{"act": "business_inquiry", "fields": {"desk": desk}}]
    _engine, result = _say(conversation, "posso mandar uma proposta?")
    assert result.chosen_moves == ["handoff"]
    assert turn_framework.handoff_triage(f"desk_{desk}").destination == destination


def test_only_a_desk_reason_or_a_person_asked_changes_the_card():
    """Outra mesa leva o cartão ao lugar certo; o pedido de pessoa dá o título dele (O7); o resto, o cartão comum."""
    for reason in ("risk", "rule", "", None):
        assert turn_framework.handoff_triage(reason) is None
    asked = turn_framework.handoff_triage("customer_request")
    assert (asked.intent, asked.destination) == ("human", "team")


def test_the_allergy_and_identity_templates_are_the_approved_phrases(surface):
    found = turn_framework.nice_templates()
    offer = copy_message("CONCIERGE_ALLERGY_TEAM_OFFER").strip()
    assert found["inform.safety"].text == "{notice}\n\n" + offer
    assert found["inform.identity"].text == copy_message("CONCIERGE_IDENTITY").strip()
    declared = copy_message("CONCIERGE_ALLERGY_PRODUCT_DECLARED").strip()
    assert found["inform.safety_declared"].text == (
        declared.replace("{product}", "{item_name}").replace("{allergens}", "{item_allergens}")
        + "\n\n{notice}\n\n" + offer)


def test_the_reader_keeps_only_a_concern_the_customer_said_and_a_known_desk():
    import json

    from shopman.storefront.concierge.model_reader import ALLERGEN_ACT, INQUIRY_ACT, parse

    blank = {"span": "", "product": "", "qty": 0, "change": "", "day": "", "mode": "", "time": "", "payment": "",
             "topic": "", "concern": "", "desk": ""}
    raw = json.dumps({"acts": [
        {**blank, "act": ALLERGEN_ACT, "product": "croissant", "concern": "castanha"},
        {**blank, "act": ALLERGEN_ACT, "concern": "amendoim"},  # a IA acrescentou: o cliente não disse
        {**blank, "act": INQUIRY_ACT, "desk": "job"},
        {**blank, "act": INQUIRY_ACT, "desk": "marketing"},  # mesa que a casa não tem
        {**blank, "act": "ask_item", "concern": "castanha", "desk": "job"},  # campo de outro ato não vale
    ]})
    allowed = (ALLERGEN_ACT, INQUIRY_ACT, "ask_item")
    readings = parse(raw, "o croissant tem castanha? e vaga, tem?", allowed)
    assert [(r.act, r.product, r.concern, r.desk) for r in readings] == [
        (ALLERGEN_ACT, "croissant", "castanha", ""), (ALLERGEN_ACT, "", "", ""), (INQUIRY_ACT, "", "", "job"),
        (INQUIRY_ACT, "", "", ""), ("ask_item", "", "", "")]
