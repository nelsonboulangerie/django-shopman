"""Pedir uma pessoa, e o cartão de quando a Concierge não termina de responder."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Directive

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import business_calendar
from shopman.storefront.concierge import service
from shopman.storefront.conversation import person, shell
from shopman.storefront.tests.conversation._phone import ask, say
from shopman.storefront.tests.conversation.test_attending import items

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


def cards(kind):
    return OperatorAlert.objects.filter(type=kind, resolved_at__isnull=True)


def test_who_asks_for_a_person_is_told_and_then_the_team_has_the_talk(phone):
    heard = phone.says("quero falar com alguém", ask("person"), say())
    assert heard == person.CALLED        # nem a sacola, nem a pergunta da casa: quem segue agora é a equipe
    assert phone.talk.state == "handoff" and phone.fields and "quero falar com alguém" in cards("concierge_handoff").get().message
    assert phone.replies[-1].transport_state == "accepted"
    phone.writes("oi?")
    phone.works()
    assert len(phone.mind.read) == 2 and phone.heard == [person.CALLED]


def test_what_was_asked_together_is_answered_and_done(phone):
    both = {"calls": ask("put", sku="PAO", total_in_cart=3)["calls"] + ask("person")["calls"]}
    heard = phone.says("mais um pão, e me chama alguém", both, say("Obrigada por avisar!"))
    assert items(phone)["PAO"] == 3 and phone.talk.state == "handoff"
    assert "3 × Pão de campanha" in heard and person.CALLED in heard and "Obrigada por avisar!" in heard


def test_if_the_rest_is_refused_nobody_is_called(phone):
    both = {"calls": ask("put", sku="PAO", total_in_cart=99)["calls"] + ask("person")["calls"]}
    heard = phone.says("99 pães, e me chama alguém", both, say("Quer menos?"))
    assert phone.talk.state == "active" and person.CALLED not in heard and not cards("concierge_handoff").exists()


@pytest.mark.parametrize("opens, when", [(timedelta(days=1), "amanhã às 9h"), (None, "assim que a casa abrir")])
def test_with_the_house_closed_it_says_when_the_team_answers(phone, monkeypatch, opens, when):
    nine = timezone.make_aware(datetime.combine(timezone.localdate(), datetime.min.time())) + timedelta(hours=9)
    closed = business_calendar.BusinessCalendarState(False, None, None, "", next_open_at=opens and nine + opens)
    monkeypatch.setattr(business_calendar, "current_business_state", lambda **_: closed)
    assert when in phone.says("quero falar com alguém", ask("person"), say()) and phone.talk.state == "handoff"


@pytest.mark.parametrize("falls", ["mark_handoff", "_execute_handoff"])
def test_a_fall_after_the_promise_does_not_leave_the_person_without_the_team(phone, monkeypatch, falls):
    right = getattr(service, falls)

    def dies(*_args, **_options):
        raise SystemExit
    monkeypatch.setattr(service, falls, dies)
    with pytest.raises(SystemExit):
        phone.says("quero falar com alguém", ask("person"), say())
    monkeypatch.setattr(service, falls, right)
    service.recover_pending()
    service.recover_pending()
    assert phone.talk.state == "handoff" and phone.heard == [person.CALLED] and cards("concierge_handoff").count() == 1


def test_the_promise_that_did_not_go_out_is_kept_before_the_next_answer(phone, monkeypatch):
    hand_over = person.hand_over
    monkeypatch.setattr(person, "hand_over", lambda *args: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        phone.says("quero falar com alguém", ask("person"), say("Claro."))
    monkeypatch.setattr(person, "hand_over", hand_over)
    Directive.objects.all().delete()
    phone.says("oi?")
    assert phone.talk.state == "handoff" and [person.CALLED in one for one in phone.heard] == [True]
    assert not phone.mind.steps and len(cards("concierge_handoff")) == 1


def test_what_did_not_end_opens_one_card_and_the_concierge_stays(phone):
    for _ in range(2):
        assert shell.FAILED in phone.says("tem pão?", *[RuntimeError()] * 6)
    card = cards("concierge_effect_unconfirmed").get()
    assert "tem pão?" in card.message and phone.talk.state == "active"
    assert "Temos" in phone.says("e agora?", say("Temos."))


def test_the_failure_card_opens_the_talk(phone):
    from shopman.backstage.projections.alerts import _home_for

    phone.says("tem pão?", *[RuntimeError()] * 6)
    app, path, label = _home_for(cards("concierge_effect_unconfirmed").get(), target_date="")
    assert app == "admin" and str(phone.talk.pk) in path and label == "Abrir conversa"
