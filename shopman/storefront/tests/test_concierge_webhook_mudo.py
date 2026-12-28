# ruff: noqa: F401, F811
"""O webhook mudo de um contato vira aviso (#3958).

De 02/12 a 03/12/2026 o número do dono não chegava ao webhook: só a varredura trazia as falas dele, com atraso
e só a última de cada vez, e ninguém ficou sabendo.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from shopman.storefront.concierge import inbound_sweep
from shopman.storefront.tests.test_concierge_engine import _create_inbound, conversation, customer, outbox, surface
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


def _swept(conversation, manychat):
    """Duas falas seguidas que só entraram pela varredura."""
    from shopman.shop.models import ConversationBinding

    _lost(manychat, "oi, tem croissant?", 9)
    ConversationBinding.objects.filter(conversation=conversation).update(
        last_inbound_at=timezone.now() - timedelta(minutes=8))
    _lost(manychat, "e baguete?", 3)


def test_the_second_message_only_the_sweep_brought_warns_once(conversation, manychat):
    _swept(conversation, manychat)
    inbound_sweep.sweep()

    messages = _open()
    assert len(messages) == 1
    message = messages[0]
    assert "não chegaram direto à Concierge" in message and f"Conversa {conversation.pk}." in message
    assert "\u2014" not in message


def test_the_warning_closes_when_the_contact_arrives_directly(conversation, manychat):
    _swept(conversation, manychat)
    assert len(_open()) == 1
    _create_inbound(conversation, "voltei", "direta-1")
    inbound_sweep.sweep()

    assert _open() == []


def test_another_contact_arriving_does_not_close_it(conversation, manychat):
    from shopman.shop.services.observability import record_webhook_success

    _swept(conversation, manychat)
    record_webhook_success("concierge")
    inbound_sweep.sweep()

    assert len(_open()) == 1


def test_one_lost_message_is_not_a_mute_webhook(conversation, manychat):
    _create_inbound(conversation, "bom dia", "direta-1")
    _lost(manychat, "oi, tem croissant?", 3)

    assert _open() == []
