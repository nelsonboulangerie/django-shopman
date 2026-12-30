"""Trocar de Concierge é começar outra conversa: a marca nasce com ela, e nada do que era de uma passa à outra."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Session

from shopman.shop.models import Conversation
from shopman.storefront.concierge import conversation_eval, inbound_sweep, service
from shopman.storefront.conversation import minds, shell, switch
from shopman.storefront.tests.conversation._phone import CARD, CONNECTION, CPF, say
from shopman.storefront.tests.conversation.test_entering import on_the_note

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


@pytest.fixture
def desk(phone):
    """O Admin, com quem pode mudar a conversa."""
    client = Client()
    client.force_login(User.objects.create_superuser("dona", "dona@teste.com", "x"))

    def does(action):
        page = client.post(reverse("admin:shop_conversation_changelist"), {"action": action, "_selected_action": [phone.talk.pk]}, follow=True)
        return " ".join(str(message) for message in page.context["messages"])
    return does


def test_there_and_back_each_time_a_new_talk(phone, desk):
    first = phone.talk
    phone.says("oi", say("Oi!"))
    assert "1 conversa" in desk("attend_with_old")
    second = phone.talk
    assert second.pk != first.pk and not service.is_kernel(second) and service.ENGINE_FLAG not in second.flags and second.session_key == ""
    assert "1 conversa" in desk("attend_with_new")
    third = phone.talk
    assert service.is_kernel(third) and third.pk != second.pk
    first.refresh_from_db()
    assert first.state == "closed" and service.is_kernel(first) and first.session_key
    assert Session.objects.filter(session_key=first.session_key, state="open").exists()
    assert phone.says("oi de novo", say("Olá!")).startswith("Olá!")


@pytest.mark.parametrize("to, engine", [("attend_with_old", "antiga"), ("attend_with_new", "nova")])
def test_what_had_no_answer_is_answered_on_the_other_side(phone, desk, monkeypatch, to, engine):
    monkeypatch.setattr(service, "_framework_turn", lambda *args: None)
    if engine == "nova":
        desk("attend_with_old")
    phone.writes("tem bolo?")
    before = phone.talk
    desk(to)
    phone.mind.will(say("Tem, sim."))
    phone.works()
    assert not before.messages.filter(kind="inbound", consumed_by__isnull=True).exists()
    assert phone.talk.messages.filter(kind="inbound", consumed_by__isnull=False).values_list("text", flat=True).get() == "tem bolo?"
    assert phone.heard[-1].startswith("Tem, sim.") if engine == "nova" else phone.heard == [service.copy_message("CONCIERGE_HANDOFF_ACK")]


def test_it_refuses_who_is_with_the_team_who_is_not_on_the_list_and_who_is_already_there(phone, desk, settings):
    was = phone.talk
    assert "já é" in desk("attend_with_new")
    Conversation.objects.filter(pk=was.pk).update(state="handoff")
    assert "equipe" in desk("attend_with_old")
    Conversation.objects.filter(pk=was.pk).update(state="active")
    settings.SHOPMAN_CONCIERGE["connections"]["manychat-whatsapp-primary"]["options"]["allowed_subjects"] = []
    assert "lista" in desk("attend_with_old")
    assert phone.talk == was and Conversation.objects.count() == 1


def test_the_new_one_is_not_turned_on_while_something_is_missing(phone, desk, monkeypatch):
    desk("attend_with_old")
    was = phone.talk

    def missing(*_args):
        raise minds.NotReady("sem conexão de IA")
    monkeypatch.setattr(minds, "think", missing)
    assert "sem conexão de IA" in desk("attend_with_new") and phone.talk == was


def test_it_waits_for_what_is_being_answered_or_was_not_sent(phone, desk):
    phone.says("oi", say("Oi!"))
    was, later = phone.talk, timezone.now() + timedelta(seconds=60)
    Conversation.objects.filter(pk=was.pk).update(claim_until=later)
    assert "um minuto" in desk("attend_with_old")
    Conversation.objects.filter(pk=was.pk).update(claim_until=None)
    for state in ("prepared", "executing"):
        phone.replies[-1].__class__.objects.filter(pk=phone.replies[-1].pk).update(transport_state=state)
        assert "um minuto" in desk("attend_with_old")
    assert phone.talk == was


@pytest.mark.parametrize("said, secret, read", [(f"meu cpf é {CPF}", CPF, "[CPF informado]"), (f"passa no {CARD}", CARD, shell.CARD_HIDDEN)])
def test_what_goes_from_the_old_to_the_new_enters_by_the_same_door(phone, desk, said, secret, read):
    desk("attend_with_old")
    phone.writes(said)
    desk("attend_with_new")
    phone.mind.will(say("Certo."))
    phone.works()
    kept = phone.talk.messages.filter(kind="inbound").get()
    assert read in phone.mind.read[0] and secret not in "".join(phone.mind.read) + str([kept.text, kept.content, kept.envelope])
    assert on_the_note(phone) == ("39053344705" if secret == CPF else None)


def test_the_same_event_repeated_after_the_switch_is_not_answered_again(phone, desk, settings):
    settings.SHOPMAN_CONCIERGE["connections"][CONNECTION]["options"]["stable_event_identity_verified"] = True
    phone.says("oi", say("Oi!"), event_id="e1", provider_timestamp="2020-01-01 10:00:00")
    assert phone.replies and desk("attend_with_old") and desk("attend_with_new")
    phone.writes("oi", event_id="e1", provider_timestamp="2020-01-01 10:00:00")
    assert not phone.talk.messages.exists()


def test_a_message_that_was_entering_during_the_switch_goes_to_the_new_talk(phone, monkeypatch):
    found, was = service._get_or_create_binding, phone.talk

    def and_then_it_switches(event):
        binding = found(event)
        if binding.conversation_id == was.pk:
            switch.start_over(was, kernel=False)
        return binding
    monkeypatch.setattr(service, "_get_or_create_binding", and_then_it_switches)
    phone.writes("tem bolo?")
    assert phone.talk != was and phone.talk.messages.get().text == "tem bolo?" and not was.messages.exists()


def test_the_replay_of_the_old_engine_leaves_this_talk_as_it_was(phone):
    """O replay zera as marcas da conversa numa transação que se desfaz."""
    phone.says("oi", say("Oi!"))
    was, heard = phone.talk.flags, list(phone.heard)
    _turns, info = conversation_eval.replay_turns(channel_ref="web", conversation_id=phone.talk.pk)
    assert info["turns"] == 1 and phone.talk.flags == was and phone.heard == heard


@pytest.mark.parametrize("hour", [lambda now: {"whatsapp_phone": "55"}, lambda now: {"last_interaction": now.isoformat()}])
def test_the_sweep_does_not_bring_what_was_said_before_the_switch(phone, desk, monkeypatch, hour):
    phone.says("oi", say("Oi!"))
    info = {**hour(timezone.now()), "last_input_text": "oi"}    # lida aqui dentro: o relógio da prova não é o da parede
    desk("attend_with_old")
    monkeypatch.setattr(inbound_sweep, "_subscriber_info", lambda _subject: info)
    for _ in range(3):
        assert inbound_sweep.sweep()["reingested"] == 0
