"""Conversa com a equipe sem resposta: aviso no bolso do dono e prazo máximo (#3583).

Decisão do dono (24/11/2026, reafirmada em 30/11): "X 10 min · Y 2 h (no horário da loja)".

- o cliente escreveu e ninguém da equipe pegou o cartão em 10 min: o dono recebe o aviso
  pessoal crítico (Web Push), uma vez por espera; o Visto antes disso cala o aviso;
- 2 h sem atividade da equipe: a conversa volta sozinha à Concierge pela devolução do Admin,
  com o porquê na nota, o cartão e o aviso pessoal fecham;
- o Visto é atividade da equipe e reinicia o prazo; com a casa fechada nada corre;
- os dois prazos são do canal (Admin), 10 e 120 de padrão.

O calendário é dado à varredura: a casa aberta e o prazo contado em minutos corridos (o
cálculo de loja aberta é do ``business_calendar`` e tem os testes dele).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.shop.config import ChannelConfig
from shopman.shop.models import Conversation, ConversationMessage, NotificationLifecycle, UserNotification
from shopman.shop.services.concierge_handoff_alerts import CONCIERGE_HANDOFF_WAITING
from shopman.storefront.concierge import handoff_deadlines, service
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_handoff_card import _cards, _to_team

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.usefixtures("house_open"),
]

WITH_RETURN = override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})


@pytest.fixture
def house_open(monkeypatch):
    state = {"open": True}
    monkeypatch.setattr(handoff_deadlines, "_house_open", lambda now: state["open"])
    monkeypatch.setattr(handoff_deadlines, "_due", lambda minutes, *, start: start + timedelta(minutes=minutes))
    return state


@pytest.fixture
def owner(db):
    return get_user_model().objects.create_superuser("dono-handoff", password="x")


@pytest.fixture
def attendant(db):
    return get_user_model().objects.create_user("atende-handoff", password="x", is_staff=True)


def _with_team(conversation):  # noqa: F811
    assert _to_team(conversation, "quero falar com um atendente", "t1").handoff
    conversation.refresh_from_db()
    return conversation


def _customer_writes(conversation, text="oi? alguém?", event_id="w1"):  # noqa: F811
    _receive(conversation, text, event_id)
    return ConversationMessage.objects.filter(conversation=conversation, kind="inbound").latest("pk")


def _pushes():
    return UserNotification.objects.filter(source_condition=CONCIERGE_HANDOFF_WAITING)


def _see_card(at):
    card = _cards().get(resolved_at__isnull=True)
    OperatorAlert.objects.filter(pk=card.pk).update(acknowledged=True, acknowledged_at=at, acknowledged_by="carol")


@WITH_RETURN
def test_ten_minutes_without_anyone_the_owner_gets_one_push(conversation, outbox, owner, attendant):  # noqa: F811
    _with_team(conversation)
    waiting = _customer_writes(conversation)

    assert handoff_deadlines.sweep(now=waiting.created_at + timedelta(minutes=9))["escalated"] == 0
    assert not _pushes().exists()

    assert handoff_deadlines.sweep(now=waiting.created_at + timedelta(minutes=10))["escalated"] == 1
    assert handoff_deadlines.sweep(now=waiting.created_at + timedelta(minutes=15))["escalated"] == 0

    [push] = _pushes()
    assert push.user == owner, "o aviso sobe ao dono; a equipe já tem o cartão no sino"
    assert push.severity == "critical" and push.category == "order"
    assert push.source_version == waiting.pk
    assert push.title == "WhatsApp: Ana espera a equipe há 10 min"
    assert "—" not in push.title + push.message
    assert push.action_url == "/"
    conversation.refresh_from_db()
    assert conversation.state == Conversation.State.HANDOFF, "o aviso não mexe na conversa"
    assert _cards().filter(resolved_at__isnull=True).count() == 1


@WITH_RETURN
def test_the_seen_card_is_team_activity_and_silences_the_push(conversation, outbox, owner):  # noqa: F811
    _with_team(conversation)
    waiting = _customer_writes(conversation)
    _see_card(waiting.created_at + timedelta(minutes=3))

    assert handoff_deadlines.sweep(now=waiting.created_at + timedelta(minutes=30))["escalated"] == 0
    assert not _pushes().exists()


@WITH_RETURN
def test_a_new_wait_after_the_seen_card_gets_its_own_push(conversation, outbox, owner):  # noqa: F811
    _with_team(conversation)
    first = _customer_writes(conversation)
    handoff_deadlines.sweep(now=first.created_at + timedelta(minutes=10))
    _see_card(timezone.now())
    second = _customer_writes(conversation, "e aí?", "w2")

    handoff_deadlines.sweep(now=second.created_at + timedelta(minutes=10))

    assert sorted(_pushes().values_list("source_version", flat=True)) == [first.pk, second.pk]
    assert _pushes().get(source_version=first.pk).lifecycle == NotificationLifecycle.RESOLVED
    assert _pushes().get(source_version=second.pk).lifecycle == NotificationLifecycle.UNSEEN


@WITH_RETURN
def test_the_seen_card_counts_even_after_the_customer_reopens_it(conversation, outbox):  # noqa: F811
    _with_team(conversation)
    handoff_at = Conversation.objects.get(pk=conversation.pk).handoff_at
    seen = handoff_at + timedelta(minutes=60)
    _see_card(seen)
    _customer_writes(conversation, "obrigado, vou passar aí", "w3")
    assert _cards().get(resolved_at__isnull=True).acknowledged is False, "a mensagem nova reabre o cartão"

    assert handoff_deadlines.sweep(now=handoff_at + timedelta(minutes=150))["returned"] == 0
    assert handoff_deadlines.sweep(now=seen + timedelta(minutes=120))["returned"] == 1


@WITH_RETURN
def test_two_hours_without_team_activity_go_back_to_the_concierge(conversation, outbox, owner):  # noqa: F811
    _with_team(conversation)
    waiting = _customer_writes(conversation)
    handoff_deadlines.sweep(now=waiting.created_at + timedelta(minutes=10))
    handoff_at = Conversation.objects.get(pk=conversation.pk).handoff_at
    outbox_flags = list(outbox.flags)

    assert handoff_deadlines.sweep(now=handoff_at + timedelta(minutes=119))["returned"] == 0
    counts = handoff_deadlines.sweep(now=handoff_at + timedelta(minutes=120))

    assert counts["returned"] == 1
    conversation.refresh_from_db()
    assert conversation.state == Conversation.State.ACTIVE and conversation.handoff_at is None
    assert outbox.flags[len(outbox_flags):] == [False], "zera concierge_handoff no provedor, como o Admin"
    note = conversation.messages.filter(kind=ConversationMessage.Kind.NOTE).latest("pk")
    assert note.text == "Voltou para o concierge: 2 h sem atividade da equipe."
    assert note.envelope["kind"] == service.RETURN_NOTE and note.envelope["reason"] == "team_inactive"
    assert waiting.pk in note.envelope["revoked_inbound_ids"], "a mesma devolução do Admin: nada é reexecutado"
    assert _cards().filter(resolved_at__isnull=True).count() == 0
    assert _pushes().get().lifecycle == NotificationLifecycle.RESOLVED


@WITH_RETURN
def test_the_seen_card_restarts_the_two_hours(conversation, outbox):  # noqa: F811
    _with_team(conversation)
    handoff_at = Conversation.objects.get(pk=conversation.pk).handoff_at
    seen = handoff_at + timedelta(minutes=60)
    _see_card(seen)

    assert handoff_deadlines.sweep(now=handoff_at + timedelta(minutes=150))["returned"] == 0
    assert handoff_deadlines.sweep(now=seen + timedelta(minutes=120))["returned"] == 1


@WITH_RETURN
def test_with_the_house_closed_nothing_runs(conversation, outbox, owner, house_open):  # noqa: F811
    _with_team(conversation)
    waiting = _customer_writes(conversation)
    house_open["open"] = False

    counts = handoff_deadlines.sweep(now=waiting.created_at + timedelta(hours=5))

    assert counts["house_closed"] == 1 and counts["returned"] == 0 and counts["escalated"] == 0
    assert Conversation.objects.get(pk=conversation.pk).state == Conversation.State.HANDOFF
    assert not _pushes().exists()


@WITH_RETURN
def test_without_the_provider_acceptance_it_stays_with_the_team(conversation, outbox, owner, monkeypatch):  # noqa: F811
    from shopman.storefront.concierge.contracts import HandoffOutcome

    _with_team(conversation)
    waiting = _customer_writes(conversation)
    monkeypatch.setattr(
        "shopman.storefront.concierge.transport.handoff_for",
        lambda binding, on: HandoffOutcome("unknown", "timeout", ""),
    )

    counts = handoff_deadlines.sweep(now=waiting.created_at + timedelta(minutes=130))

    assert counts["return_refused"] == 1 and counts["escalated"] == 1, "o aviso ao dono continua valendo"
    assert Conversation.objects.get(pk=conversation.pk).state == Conversation.State.HANDOFF


@WITH_RETURN
def test_the_push_closes_when_the_team_takes_the_card(conversation, outbox, owner):  # noqa: F811
    from shopman.shop.services.user_notifications import reconcile_user_notifications

    _with_team(conversation)
    waiting = _customer_writes(conversation)
    handoff_deadlines.sweep(now=waiting.created_at + timedelta(minutes=10))
    _see_card(timezone.now() + timedelta(seconds=1))

    assert reconcile_user_notifications(user=owner) == 1
    assert _pushes().get().lifecycle == NotificationLifecycle.RESOLVED


@WITH_RETURN
def test_the_worker_command_runs_the_sweep(conversation, outbox, capsys):  # noqa: F811
    call_command("concierge_handoff_sweep")

    assert '"with_team": 0' in capsys.readouterr().out


def test_the_two_deadlines_are_the_channel_config_with_the_owner_defaults():
    confirmation = ChannelConfig.defaults()["confirmation"]
    assert confirmation["concierge_handoff_escalate_minutes"] == 10
    assert confirmation["concierge_handoff_return_minutes"] == 120

    for escalate, give_back in ((0, 120), (120, 120), (30, 10)):
        config = ChannelConfig.from_dict(
            {"confirmation": {"concierge_handoff_escalate_minutes": escalate, "concierge_handoff_return_minutes": give_back}}
        )
        with pytest.raises(ValueError):
            config.validate()


def test_the_return_note_says_the_deadline():
    assert handoff_deadlines.return_note(120) == "Voltou para o concierge: 2 h sem atividade da equipe."
    assert handoff_deadlines.return_note(90) == "Voltou para o concierge: 1 h 30 min sem atividade da equipe."
    assert handoff_deadlines.return_note(45) == "Voltou para o concierge: 45 min sem atividade da equipe."


@WITH_RETURN
def test_notify_waiting_reaches_only_the_active_owners(conversation, outbox, owner, attendant):  # noqa: F811
    from shopman.shop.services import concierge_handoff_alerts

    get_user_model().objects.create_superuser("dono-inativo", password="x", is_active=False)
    waiting = _customer_writes(conversation)

    created = concierge_handoff_alerts.notify_waiting(
        conversation, waiting_message_pk=waiting.pk, minutes=10, since=waiting.created_at
    )

    assert created == 1
    assert list(_pushes().values_list("user__username", flat=True)) == ["dono-handoff"]
    assert concierge_handoff_alerts.already_sent(conversation.pk, waiting_message_pk=waiting.pk)
