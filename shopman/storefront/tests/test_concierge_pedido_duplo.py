# ruff: noqa: F401, F811
"""A pergunta real do dono no teste ao vivo (24/11/2026), que saiu "gravíssima".

"Boa tarde / Tudo bem? / Ainda tem pão champagne e folhado de maçã?" chegou pela varredura (o deploy das
20h10Z a perdeu) e a Nice respondeu, 1h30 depois, sem dizer que a resposta estava atrasada. A resposta
que vem pela varredura começa pedindo desculpa, numa frase (``service.LATE_SOURCE``).

A leitura das duas coisas pedidas era do turno antigo e saiu com ele (O7, D-045): o motor tem os testes dele.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from shopman.shop.models import ConversationBinding, Shop
from shopman.storefront.concierge import inbound_sweep, service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    PROVIDER,
    _binding,
    _create_inbound,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)

pytestmark = pytest.mark.django_db

THANKS = "obrigada!"


@pytest.fixture
def nice_on():
    """As três classes da Nice ligadas na loja, como no ar: o motor responde."""
    shop = Shop.load()
    shop.conversational_live_inform = shop.conversational_live_handoff = shop.conversational_live_order = True
    shop.save()


def _recovered_by_the_sweep(conversation, monkeypatch, text):
    binding = _binding(conversation)
    ConversationBinding.objects.filter(pk=binding.pk).update(last_inbound_at=timezone.now() - timedelta(minutes=90))
    monkeypatch.setattr(inbound_sweep, "PROVIDER", PROVIDER)
    monkeypatch.setattr(inbound_sweep, "_subscriber_info", lambda subject: {
        "last_input_text": text, "last_interaction": "2024-06-11T08:12:12-03:00", "whatsapp_interaction": None})
    _create_inbound(conversation, "obrigado", "antes")
    assert inbound_sweep.sweep()["reingested"] == 0, "a fala pode estar a caminho pelo webhook"
    assert inbound_sweep.sweep()["reingested"] == 1
    return binding


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_an_answer_to_a_message_recovered_by_the_sweep_opens_with_an_apology(conversation, outbox, nice_on,
                                                                              monkeypatch):
    binding = _recovered_by_the_sweep(conversation, monkeypatch, THANKS)

    service.run_turn(conversation.pk, binding.pk)

    assert outbox.sent and outbox.sent[0].startswith("Desculpe a demora para responder."), outbox.sent


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_a_message_that_came_on_time_has_no_apology(conversation, outbox, nice_on):
    _receive(conversation, THANKS, "dono-3")
    service.run_turn(conversation.pk, _binding(conversation).pk)
    assert outbox.sent and "Desculpe a demora" not in "\n\n".join(outbox.sent), outbox.sent
