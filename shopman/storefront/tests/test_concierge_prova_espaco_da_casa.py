# ruff: noqa: F401, F811
"""Prova (28/12): até onde a casa leva a quantidade (#6118) e o motivo da recusa (#6119) sem mexer no pacote."""

from __future__ import annotations

import dataclasses

import pytest
from conversational_commerce.contracts import Known
from conversational_commerce.engine.moves import templates
from conversational_commerce.reply import SlotSpec, Template
from conversational_commerce.reply.compose import PartSpec, render_part
from conversational_commerce.reply.evidence import Evidence

from shopman.storefront.concierge import turn_framework
from shopman.storefront.concierge.profile import ACTION_CLASSES
from shopman.storefront.tests.test_concierge_engine import conversation, customer, surface
from shopman.storefront.tests.test_concierge_turn_framework import _channel

pytestmark = pytest.mark.django_db
ASK = "inform.item_available_ask"
TEAM = "inform_limitation.offer_team"


def _say(template_id, **offer):
    price = {"price_minor": 90, "currency": "BRL"}
    value = {"name": "Pão Francês", **price, "stock": "available", **({"offer": {**price, **offer}} if offer else {})}
    fact = Known(value=value, source="t", observed_at="2026-12-28T12:00:00.000000Z")
    evidence = Evidence(facts={"i": fact}, now="2026-12-28T12:00:00.000000Z", fact_facets={"i": "promisable"})
    template = turn_framework.nice_templates()[template_id]
    part = render_part(PartSpec("inform", template_id, dict.fromkeys(template.slots, ("fact", "i"))), template,
                       evidence, turn_framework.nice_formatters())
    return part.text


@pytest.mark.parametrize(("left", "said"), [
    (24, "Tem, sim. “Pão Francês” R$ 0,90 cada. Tenho 24 disponíveis. Quantas unidades você gostaria?"),
    (1, "Tem, sim. “Pão Francês” R$ 0,90 cada. Tenho 1 disponível. Quantas unidades você gostaria?"),
    (None, "Tem, sim. “Pão Francês” R$ 0,90 cada. Quantas unidades você gostaria?"),
])
def test_quantity_the_composer_alone_would_say_it(left, said):
    assert _say(ASK, left=left) == said
    assert _say("inform.item_available", left=left) == "“Pão Francês” (R$ 0,90) está disponível hoje."


@pytest.fixture
def engine_with(conversation, monkeypatch):
    """O motor da Nice, com ESTES moldes da casa e nenhum outro."""
    def build(*house):
        monkeypatch.setattr(turn_framework, "nice_templates", lambda: {t.template_id: t for t in house})
        return turn_framework.build_engine(conversation, environment="shadow", channel=_channel(),
                                           classes=frozenset(ACTION_CLASSES))
    return build


def test_quantity_the_engine_refuses_the_house_field(engine_with):
    house = turn_framework.nice_templates()[ASK]
    engine_with(dataclasses.replace(house, slots=dict(templates()[ASK].slots)))  # com o campo do pacote, aceita
    with pytest.raises(TypeError, match="os espaços .nome, lastro e faceta. são os do pacote"):
        engine_with(house)


def test_refusal_the_engine_refuses_a_reason_slot_in_the_house_phrase(engine_with):
    said = Template(TEAM, "casa", "inform_limitation", "{reason}", {"reason": SlotSpec(("fact",), "reason")})
    with pytest.raises(TypeError, match="os espaços .nome, lastro e faceta. são os do pacote"):
        engine_with(said)
    # E, mesmo sem essa trava, o movimento não liga lastro nenhum a esta frase (inform_limitation.py, fim do reply).
    evidence = Evidence(facts={}, now="2026-12-28T12:00:00.000000Z")
    with pytest.raises(ValueError, match="espaço sem lastro no molde"):
        render_part(PartSpec("inform_limitation", TEAM), said, evidence, turn_framework.nice_formatters())
