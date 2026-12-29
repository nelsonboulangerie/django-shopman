# ruff: noqa: F401, F811
"""O webhook mudo de um contato vira aviso (#3958).

De 02/12 a 03/12/2026 o número do dono não chegava ao webhook: só a varredura trazia as falas dele, com atraso
e só a última de cada vez, e ninguém ficou sabendo.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from shopman.shop.models import Conversation, ConversationBinding
from shopman.storefront.concierge import inbound_sweep
from shopman.storefront.tests.test_concierge_engine import (
    _binding,
    _create_inbound,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_inbound_sweep import manychat

pytestmark = pytest.mark.django_db


def _open():
    from shopman.backstage.models import OperatorAlert

    return list(OperatorAlert.objects.filter(type="webhook_failed", resolved_at__isnull=True)
                .values_list("message", flat=True))


def _lost(manychat, text, minutes_ago):
    """O ManyChat recebeu e o webhook não: a primeira rodada anota, a segunda reingere."""
    written = timezone.now() - timedelta(minutes=minutes_ago)
    manychat["info"] = {"last_input_text": text, "last_interaction": written.isoformat()}
    inbound_sweep.sweep()
    assert inbound_sweep.sweep()["reingested"] == 1


def _swept(manychat):
    """Duas falas seguidas que só entraram pela varredura, a segunda logo depois de a primeira ser trazida."""
    _lost(manychat, "oi, tem croissant?", 9)
    _lost(manychat, "e baguete?", 0)


def test_the_second_message_only_the_sweep_brought_warns_once(conversation, manychat):
    _swept(manychat)
    inbound_sweep.sweep()

    messages = _open()
    assert len(messages) == 1
    message = messages[0]
    assert "não chegaram direto à Concierge" in message and f"Conversa {conversation.pk}." in message
    assert "\u2014" not in message


@pytest.mark.parametrize("state", ["active", "handoff", "closed"])
def test_the_warning_closes_when_the_contact_arrives_directly(conversation, manychat, state):
    _swept(manychat)
    assert len(_open()) == 1
    _create_inbound(conversation, "voltei", "direta-1")
    Conversation.objects.filter(pk=conversation.pk).update(state=state)
    inbound_sweep.sweep()

    assert _open() == []


def test_another_contact_arriving_does_not_close_it(conversation, manychat):
    """Outro contato fala pelo webhook, e o provedor inteiro conta como entregando: este segue mudo."""
    from shopman.shop.services.observability import record_webhook_success

    _swept(manychat)
    binding = _binding(conversation)
    other = Conversation.objects.create(phone="+5543999990009", customer_name="Bia", channel_ref=conversation.channel_ref)
    ConversationBinding.objects.create(
        conversation=other, provider=binding.provider, account=binding.account, subject="outro-contato",
        transport_channel=binding.transport_channel, connection_key=binding.connection_key, status=binding.status)
    _create_inbound(other, "oi", "direta-bia")
    record_webhook_success("concierge")
    inbound_sweep.sweep()

    assert len(_open()) == 1


def test_one_lost_message_is_not_a_mute_webhook(conversation, manychat):
    _create_inbound(conversation, "bom dia", "direta-1")
    _lost(manychat, "oi, tem croissant?", 3)

    assert _open() == []


def test_whatsapp_without_the_provider_time_warns_too(conversation, manychat):
    """O caso do dono: no WhatsApp o ManyChat não manda a hora da fala, e a varredura compara o texto."""
    from shopman.storefront.tests.test_concierge_inbound_sweep import WHATSAPP_INFO, _ours

    _ours(conversation, "bom dia", minutes_ago=30)
    for index, text in enumerate(("tem pão champagne?", "e folhado de maçã?")):
        manychat["info"] = {**WHATSAPP_INFO, "last_input_text": text}
        inbound_sweep.sweep()
        assert inbound_sweep.sweep()["reingested"] == 1
        assert len(_open()) == index


def test_whatsapp_with_the_provider_time_warns_too(conversation, manychat):
    """Com a hora do WhatsApp, a segunda fala é trazida mesmo escrita antes da rodada que trouxe a primeira."""
    from datetime import timedelta

    from django.utils import timezone

    from shopman.storefront.tests.test_concierge_inbound_sweep import WHATSAPP_INFO

    for text, minutes in (("tem pão champagne?", 9), ("e folhado de maçã?", 0)):
        written = (timezone.now() - timedelta(minutes=minutes)).isoformat()
        manychat["info"] = {**WHATSAPP_INFO, "last_input_text": text, "whatsapp_interaction": written}
        inbound_sweep.sweep()
        assert inbound_sweep.sweep()["reingested"] == 1
    assert len(_open()) == 1
