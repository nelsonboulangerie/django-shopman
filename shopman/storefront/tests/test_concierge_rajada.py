# ruff: noqa: F401, F811
"""A rajada é um evento (O3): as bolhas que chegam juntas são UMA fala no RECEBER do motor.

O replay de 30/11/2026 (m2117): "Boa tarde / Tudo bem? / Ainda tem pão champagne e folhado de maçã?". Com o
``len(inbound) != 1`` do ``service.py``, toda rajada ia ao caminho antigo sem o motor nem olhar. Agora as três
bolhas vão juntas ao motor, que lê a fala inteira uma vez e decide sobre ela. A frase da Nice para cada parte é
do O6; aqui se prova a entrada.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from conversational_commerce.contracts import Understanding
from conversational_commerce.ports import Consumption, TrustedContext

from shopman.shop.models import ConversationMessage
from shopman.storefront.concierge import service, turn_framework
from shopman.storefront.concierge.model_reader import NiceReader
from shopman.storefront.concierge.ports import resolve_text
from shopman.storefront.concierge.profile import ACTION_CLASSES
from shopman.storefront.tests.test_concierge_engine import (
    _binding,
    _create_inbound,
    _listed,
    conversation,
    customer,
    surface,
)
from shopman.storefront.tests.test_concierge_turn_framework import _channel

pytestmark = pytest.mark.django_db

BUBBLES = ("Boa tarde", "Tudo bem?", "Ainda tem pão champagne e folhado de maçã?")
UNREAD = {"status": "unavailable", "reason": "rule_reader"}


def _rajada(conversation):
    return [_create_inbound(conversation, text, f"m2117-{index}") for index, text in enumerate(BUBBLES)]


@pytest.fixture
def reader(monkeypatch):
    """O leitor da Nice com a leitura do replay; anota o texto que cada chamada recebeu."""
    read: list[str] = []

    def interpret(self, ctx, request):
        read.append(resolve_text(request.content_ref))
        acts = [{"act": "greet", "fields": {}, "confidence": UNREAD},
                *({"act": "ask_item", "fields": {"item": sku}, "confidence": UNREAD} for sku in ("CPG", "CRO"))]
        understanding = Understanding(
            id=f"und-{len(read)}", tenant=ctx.tenant, environment=ctx.environment, trace_id="trace-m2117",
            occurred_at="2026-11-30T15:00:00.000000Z", producer={"name": "roteiro", "version": "1"},
            event_id=request.event_id, acts=acts, signals={"friction": "unknown", "risk": "unknown"},
            reader={"name": "roteiro", "version": "1"})
        return understanding, Consumption(model={"name": "roteiro", "version": "1"}, calls=1,
                                          cost={"status": "unavailable", "reason": "no_price"})

    monkeypatch.setattr(NiceReader, "interpret", interpret)
    return read


def test_the_burst_of_30_11_is_one_utterance_read_and_decided_once_by_the_engine(conversation, reader):
    _listed("CPG", "Pain de Campagne")
    _listed("CRO", "Croissant")
    engine = turn_framework.build_engine(conversation, environment="shadow", channel=_channel(),
                                         classes=frozenset(ACTION_CLASSES))
    ctx = TrustedContext(tenant=engine.profile.tenant, environment="shadow", subject=engine.ports.clock.ctx.subject)

    result = engine.turn(ctx, turn_framework._bubbles(conversation, _rajada(conversation)))

    assert reader == ["\n".join(BUBBLES)]  # a fala inteira, uma vez
    assert resolve_text(result.event.content_ref) == "\n".join(BUBBLES)
    assert result.chosen_moves[0] == "acknowledge" and "inform" in result.chosen_moves
    assert len(result.decisions) == 1  # uma decisão para a rajada, nunca uma por bolha


def test_the_service_hands_the_whole_burst_to_the_engine(conversation, monkeypatch):
    handed = []

    def run(conv, inbound, *, interrupted=None, channel=None):
        handed.append([message.text for message in inbound])
        return SimpleNamespace(text="Boa tarde!")

    monkeypatch.setattr(turn_framework, "run", run)
    messages = _rajada(conversation)

    result = service.run_turn(conversation.pk, _binding(conversation).pk)

    assert handed == [list(BUBBLES)]  # o turno do motor recebe as três, juntas, uma vez
    assert result.replies == ["Boa tarde!"]
    consumed = ConversationMessage.objects.filter(pk__in=[m.pk for m in messages], consumed_by__isnull=False)
    assert consumed.count() == len(BUBBLES)


def test_a_repeat_without_message_id_counts_once_in_the_burst(conversation):
    """ADR-050: sem identificador de mensagem, o reenvio técnico não se distingue da frase repetida."""
    first, again = (_create_inbound(conversation, "mais 2", f"rep-{n}") for n in range(2))
    conversation._limited_event_assurance = True
    assert [raw["message_ref"] for raw in turn_framework._bubbles(conversation, [first, again])] == [first.pk]
    conversation._limited_event_assurance = False
    assert len(turn_framework._bubbles(conversation, [first, again])) == 2
