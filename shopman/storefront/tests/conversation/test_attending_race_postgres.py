"""O turno e o resto da casa ao mesmo tempo, em duas conexões. O SQLite não tem trava de linha: isto só se prova no Postgres.

O que acontece "enquanto isso" roda noutra conexão, e o turno espera por ele: se a conversa estivesse trancada enquanto a IA pensa
ou enquanto a mensagem viaja, o outro lado não andaria e o prazo estouraria.
"""

from __future__ import annotations

from datetime import timedelta
from threading import Barrier

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from shopman.orderman.models import Directive, Session

from shopman.shop.attribute_defaults import ensure_definitions
from shopman.shop.models import Conversation, ConversationMessage, OutboundAttempt
from shopman.storefront.concierge import inbound_sweep, service
from shopman.storefront.conversation import switch
from shopman.storefront.conversation.shelf import ShopShelf
from shopman.storefront.tests.conversation._phone import ask, say
from shopman.storefront.tests.conversation.test_acting_race_postgres import _at_once
from shopman.storefront.tests.conversation.test_attending import items

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("service_hours_clock"),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Exige duas conexões independentes no PostgreSQL"),
]
MORE, CODE = ask("put", sku="PAO", total_in_cart=3), "COPIE" * 12        # sem dígito, que a IA não pode inventar


@pytest.fixture(autouse=True)
def _the_attributes_of_the_house(db):
    ensure_definitions()


def meanwhile(work, then=None):
    """Um passo da IA (ou da rede) durante o qual ``work`` acontece noutra conexão, inteiro."""
    def and_never_waits_forever():
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '15s'")        # quem segura a trava está esperando por este lado
        work()

    def step(*_):
        _at_once(and_never_waits_forever)
        return then
    return step


def team_takes(phone):
    talk = phone.talk
    return lambda: service.mark_handoff(talk, talk.transport_bindings.get(), "a equipe assumiu")


# ── 1. fala nova durante a IA ────────────────────────────────────────────────


def test_a_message_during_the_mind_redoes_the_turn_and_changes_the_cart_once(phone):
    assert phone.says("quero mais um pão", MORE, meanwhile(lambda: phone.writes("e tem bolo?"), say("Só o pão."))) == ""
    phone.mind.will(say("Pão, e bolo também."))
    phone.works()
    assert len(phone.heard) == 1 and "Pão, e bolo também." in phone.heard[0]
    assert items(phone)["PAO"] == 3 and len(phone.talk.flags["receipts"]) == 1


def test_a_message_at_the_very_moment_of_saving_is_never_lost(phone, monkeypatch):
    """Ou a resposta saiu e a fala nova tem outra, ou nada saiu e as duas têm uma só."""
    save, together = ShopShelf.save, Barrier(2)

    def at_the_same_time(*args):
        if not together.broken and not phone.heard:
            together.wait(20)
        return save(*args)
    monkeypatch.setattr(ShopShelf, "save", at_the_same_time)
    phone.mind.will(say("Oi!"), say("Tem, sim."), say("Tem, sim."))
    phone.writes("oi")

    def another():
        together.wait(20)
        together.abort()
        phone.writes("tem bolo?")
    _at_once(phone.works, another)
    phone.works()
    assert not ConversationMessage.objects.filter(kind="inbound", consumed_by__isnull=True).exists()
    assert "Tem, sim." in phone.heard[-1] and len(phone.heard) in (1, 2)


# ── 2. fala nova entre gravar e enviar ───────────────────────────────────────


def test_a_message_while_the_reply_travels_does_not_answer_its_question(phone):
    binding = phone.talk.transport_bindings.get()
    phone.outcomes.append(meanwhile(lambda: phone.writes("sim")))
    phone.mind.will(say("Oi!"))
    phone.writes("oi")
    service.run_turn(phone.talk.pk, binding.pk)
    last = phone.replies[-1]
    assert len(phone.heard) == 1 and last.transport_state == "accepted"
    ConversationMessage.objects.filter(pk=last.pk).update(envelope={**last.envelope, "ask": "order:1"})
    assert ShopShelf(phone.talk, binding, service.unanswered_inbound(phone.talk, binding)).load(phone.talk.pk).armed == ""


# ── 3. queda ─────────────────────────────────────────────────────────────────


def test_two_that_recover_at_once_send_what_was_written_once(phone, monkeypatch):
    send = service._dispatch_reply
    monkeypatch.setattr(service, "_dispatch_reply", lambda *args: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        phone.says("quero mais um pão", MORE, say("Que bom!"))
    monkeypatch.setattr(service, "_dispatch_reply", send)
    _at_once(service.recover_pending, service.recover_pending, phone.works)
    assert len(phone.heard) == 1 and "Que bom!" in phone.heard[0]
    assert items(phone)["PAO"] == 3 and len(phone.talk.flags["receipts"]) == 1


def test_who_dies_while_sending_is_never_sent_again(phone):
    phone.outcomes.append(SystemExit("caiu"))
    with pytest.raises(SystemExit):
        phone.says("oi", say("Oi!"))
    long_ago = timezone.now() - timedelta(minutes=5)
    Conversation.objects.update(claim_until=long_ago)
    Directive.objects.update(started_at=long_ago)
    _at_once(service.recover_pending, service.recover_pending)
    phone.works()
    assert phone.heard == [] and [one.state for one in OutboundAttempt.objects.all()] == ["unknown"]
    assert phone.says("chegou nada", say("Oi de novo!")).startswith("Oi de novo!")
    assert "[esta mensagem pode não ter chegado inteira]" in phone.mind.read[-2]


# ── 4. a equipe assume ───────────────────────────────────────────────────────


def test_the_team_that_takes_the_talk_during_the_mind_is_alone_in_it(phone):
    phone.says("quero mais um pão", meanwhile(team_takes(phone), MORE), say("Pronto!"))
    assert phone.talk.state == "handoff" and not any("Pronto!" in one.text for one in phone.replies)
    assert items(phone)["PAO"] == 2        # o pedido da IA chegou depois da equipe: nada muda


def test_the_team_that_takes_the_talk_between_two_parts_stops_the_rest(phone):
    phone.outcomes.append(meanwhile(team_takes(phone)))
    phone.says("oi", say("Antes.", CODE, "Depois."))
    assert "Antes." in phone.heard[0] and CODE not in phone.heard and not any("Depois." in one for one in phone.heard)
    assert [one.transport_state for one in phone.replies if one.envelope["purpose"] == "reply"] == ["accepted", "not_applied", "not_applied"]


# ── 5. a troca de Concierge ──────────────────────────────────────────────────


def test_the_switch_during_the_mind_waits_for_the_turn(phone):
    was = phone.talk

    def tries():
        with pytest.raises(switch.CannotSwitch, match="um minuto"):
            switch.start_over(was, kernel=False)
    assert "Pronto." in phone.says("quero mais um pão", meanwhile(tries, MORE), say("Pronto."))
    assert phone.talk == was and switch.start_over(was, kernel=False) != was


def test_a_turn_that_outlived_its_time_has_no_voice_after_the_switch(phone, monkeypatch):
    monkeypatch.setattr(service, "_framework_turn", lambda *args: None)
    was = phone.talk

    def time_is_up_and_it_switches():
        Conversation.objects.update(claim_until=timezone.now() - timedelta(seconds=1))
        switch.start_over(was, kernel=False)
    phone.mind.will(meanwhile(time_is_up_and_it_switches, MORE), say("Da nova."), say("Da nova."))
    phone.writes("quero mais um pão")
    phone.works()
    phone.works()
    was.refresh_from_db()
    assert was.state == "closed" and not was.messages.filter(kind="reply").exists() and "receipts" not in was.flags
    assert {line["sku"]: int(line["qty"]) for line in Session.objects.get(session_key=was.session_key).items}["PAO"] == 2
    assert phone.heard == [service.copy_message("CONCIERGE_HANDOFF_ACK")] and not service.is_kernel(phone.talk)


# ── 6. os relógios da casa ───────────────────────────────────────────────────


def test_the_clocks_of_the_house_around_a_turn_wake_nobody_and_erase_nothing(phone, monkeypatch):
    monkeypatch.setattr(service, "_framework_turn", lambda *args: pytest.fail("o motor antigo atendeu"))
    monkeypatch.setattr(inbound_sweep, "_subscriber_info", lambda _subject: {"whatsapp_phone": "55", "last_input_text": "sou alérgica a ovos"})
    talk = phone.talk
    clocks = (service.recover_pending, inbound_sweep.sweep, lambda: call_command("concierge_engine_tick"),
              lambda: inbound_sweep._mark(talk, checked_at="agora"))
    allergy = ask("allergy", about="ovos", whose="", words="")
    phone.mind.will(meanwhile(lambda: _at_once(*clocks), MORE), meanwhile(lambda: _at_once(*clocks), allergy), say("Anotado."))
    phone.writes("sou alérgica a ovos")
    _at_once(phone.works, *clocks)
    phone.works()
    flags = phone.talk.flags
    assert len(phone.heard) == 1 and "Anotado." in phone.heard[0] and items(phone)["PAO"] == 3
    assert [one["about"] for one in flags["avoids"]] == ["ovos"] and len(flags["receipts"]) == 2
    assert flags["inbound_sweep"]["checked_at"] and phone.talk.messages.filter(kind="inbound").count() == 1
