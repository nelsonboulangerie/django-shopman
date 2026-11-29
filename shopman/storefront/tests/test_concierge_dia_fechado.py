"""A Nice não combina entrega nem retirada em dia de loja fechada, com o calendário de verdade.

Medido no ensaio de 28/11: no mundo de memória do roteiro, a entrega do cartão 2 saiu para um
domingo, e a casa não abre aos domingos. Ao vivo, quem decide é o sítio da Concierge, pela régua
de encomenda do checkout (``preorder_date_errors`` → ``preorder_dates.date_refusal`` →
``business_calendar.is_open_on``). O teste do sítio que já existia simula essa régua; este a roda
inteira, com a ``Shop`` sem expediente no domingo e a segunda como controle.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from conversational_commerce.contracts.errors import ErrorCode
from conversational_commerce.ports import TrustedContext
from django.utils import timezone
from shopman.orderman.models import Session

from shopman.shop.models import Channel, Conversation, Shop
from shopman.storefront.concierge.effect_site import ConciergeEffectSite
from shopman.storefront.concierge.tools import ToolContext

pytestmark = pytest.mark.django_db

CHANNEL = "whatsapp"
CTX = TrustedContext(tenant="t", environment="test", subject="conversation:1")
OPEN_MONDAY_TO_SATURDAY = {day: {"open": "09:00", "close": "18:00"}
                           for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")}


def _next(weekday: int):
    """O próximo dia da semana pedido, a partir de amanhã (segunda = 0, domingo = 6)."""
    day = timezone.localdate() + timedelta(days=1)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return day


def _open_day():
    """Um dia de expediente a partir de amanhã: o controle de que a recusa vem do domingo."""
    day = timezone.localdate() + timedelta(days=1)
    return day if day.weekday() != 6 else day + timedelta(days=1)


def command(**parameters):
    return SimpleNamespace(action="set_fulfillment", targets=("sess-1",), parameters=parameters,
                           episode_id="ep-site", expected_ownership_epoch=0)


@pytest.fixture
def site(monkeypatch):
    from shopman.storefront.tests.test_concierge_effect_site import _episode_store

    _episode_store()
    Shop.objects.create(name="Calendário", timezone="America/Sao_Paulo", opening_hours=OPEN_MONDAY_TO_SATURDAY)
    Channel.objects.create(ref=CHANNEL, name="WhatsApp", config={"payment": {"method": ["pix", "card"]}})
    conversation = Conversation.objects.create(pk=1, session_key="sess-1", channel_ref=CHANNEL, turn_fence=3)
    Session.objects.create(session_key="sess-1", channel_ref=CHANNEL, data={})
    monkeypatch.setattr("shopman.storefront.concierge.order_closing._fulfillment_types",
                        lambda channel_ref: ["pickup", "delivery"])
    monkeypatch.setattr("shopman.storefront.concierge.effect_authority.lock_turn_authority",
                        lambda conv, *, channel_ref=None: Conversation.objects.get(pk=conv.pk))
    return ConciergeEffectSite(ToolContext(conversation=conversation, channel_ref=CHANNEL))


def _saved():
    return dict(Session.objects.get(session_key="sess-1").data or {})


def test_delivery_on_a_sunday_is_refused_and_nothing_is_saved(site):
    done = site.apply(CTX, command(date=_next(6).isoformat(), mode="delivery"))

    assert (done.applied, done.refusal) == (False, ErrorCode.FULFILLMENT_UNAVAILABLE.value)
    assert "delivery_date" not in _saved()


def test_a_sunday_said_alone_is_refused_too(site):
    done = site.apply(CTX, command(date=_next(6).isoformat()))

    assert (done.applied, done.refusal) == (False, ErrorCode.FULFILLMENT_UNAVAILABLE.value)
    assert "delivery_date" not in _saved()


def test_a_sunday_after_delivery_was_agreed_is_refused(site):
    # O cartão 2: primeiro "com entrega", depois "amanhã" (que caiu num domingo).
    assert site.apply(CTX, command(mode="delivery")).applied
    done = site.apply(CTX, command(date=_next(6).isoformat()))

    assert (done.applied, done.refusal) == (False, ErrorCode.FULFILLMENT_UNAVAILABLE.value)
    assert "delivery_date" not in _saved()


def test_an_open_day_is_accepted_the_same_way(site):
    day = _open_day().isoformat()
    done = site.apply(CTX, command(date=day, mode="delivery"))

    assert done.applied and dict(done.domain_refs)["date"] == day
    assert _saved()["delivery_date"] == day
