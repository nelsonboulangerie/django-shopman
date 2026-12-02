"""A régua da Concierge (OBS0310-K): custo e tempo por resposta.

Fatia 1 do ``docs/plans/completed/CONCIERGE-ARQUITETURA-ALVO.md``. O cliente não vê nada
mudar; o turno grava em ``ConversationMessage.usage`` do primeiro bloco da
resposta quem respondeu, os tokens por (etapa, modelo) com a escrita de cache, o
custo estimado e o tempo de ponta a ponta e por etapa.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from shopman.shop.models import ConversationMessage
from shopman.shop.services.ai_pricing import usage_cost
from shopman.storefront.concierge import metrics, service
from shopman.storefront.concierge.turn_outcome import TurnOutcome
from shopman.storefront.tests import test_concierge_engine as engine
from shopman.storefront.tests.support.concierge_turn import stub_turn
from shopman.storefront.tests.test_concierge_engine import _binding, _receive

surface = engine.surface
customer = engine.customer
conversation = engine.conversation
outbox = engine.outbox

pytestmark = pytest.mark.django_db


def _first_reply(conversation) -> ConversationMessage:
    return ConversationMessage.objects.filter(conversation=conversation, kind="reply").order_by("id").first()


# ── Preço ────────────────────────────────────────────────────────────


def test_cost_counts_cache_read_at_a_tenth_and_cache_write_at_one_and_a_quarter():
    cost = usage_cost(
        "claude-sonnet-5",
        {
            "input_tokens": 1_000_000,
            "output_tokens": 100_000,
            "cache_read_input_tokens": 1_000_000,
            "cache_creation_input_tokens": 1_000_000,
        },
    )
    assert cost == pytest.approx(2.00 + 1.00 + 0.20 + 2.50)


def test_unknown_model_has_unknown_cost_not_zero():
    assert usage_cost("modelo-inventado", {"input_tokens": 10}) is None


# ── O turno grava a régua ────────────────────────────────────────────


def test_only_the_first_block_carries_the_turn(conversation, outbox, monkeypatch):
    _receive(conversation, "tem pão francês?", "m2")
    stub_turn(monkeypatch, lambda **kwargs: TurnOutcome(reply_text="Temos sim.", extra_replies=["Bloco à parte."]))
    service.run_turn(conversation.pk, _binding(conversation).pk)
    replies = list(ConversationMessage.objects.filter(conversation=conversation, kind="reply").order_by("id"))
    assert len(replies) == 2
    assert replies[0].usage["version"] == 1
    assert all(reply.usage == {} for reply in replies[1:])


def test_media_turn_is_recorded_as_media(conversation, outbox, monkeypatch):
    monkeypatch.setattr(service, "copy_message", lambda key: f"[{key}]")
    _receive(conversation, "opaque-provider-reference", "m5", message_type="image")
    service.run_turn(conversation.pk, _binding(conversation).pk)
    reply = _first_reply(conversation)
    assert reply is not None and reply.usage["layer"] == "media"


def test_jev_triage_is_metered_by_input_tokens(settings):
    meter = metrics.TurnMeter()

    class Contender:
        model = "jev-1"

        def scores(self, sample, categories):
            return SimpleNamespace(intents={}, input_tokens=500, output_tokens=0)

    meter.wrap_jev(Contender()).scores(None, [])
    usage = meter.as_usage()
    [call] = usage["calls"]
    assert call["provider"] == "typesafe" and call["input_tokens"] == 500
    assert usage["cost_usd"] == pytest.approx(500 * 0.042 / 1_000_000, abs=1e-6)
    assert "jev" in usage["latency_ms"]
