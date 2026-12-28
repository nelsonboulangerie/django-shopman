# ruff: noqa: F401, F811
"""Depois que a equipe devolve a conversa, a Concierge volta a vender (DEV-2026-1779).

O episódio do motor ficava "esperando a equipe" para sempre: a volta reativava a conversa e não o episódio. Quem um dia
pediu para falar com alguém nunca mais conseguia comprar pela conversa: cada pedido ia de novo para a equipe.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.orderman.models import Order, Session

from shopman.shop.models import Conversation, ConversationalCommitment, ConversationalEpisode, Shop
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_troca_no_turno import _ScriptedAI, order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

SETTINGS = {**CONCIERGE_SETTINGS, "human_return_enabled": True}
STATE = Conversation.State


def _act(act, **fields):
    return {"act": act, **fields}


BUY = _act("change_quantity", product="pão francês", qty=2, change="add")


@pytest.fixture
def talk(order_on_air, outbox, monkeypatch):
    from shopman.storefront.concierge import model_reader, profile

    shop = Shop.load()
    for field in profile.SWITCH_FIELD.values():
        setattr(shop, field, True)
    shop.save()
    real = type(model_reader.NiceReader())
    count = [0]

    def say(text, *acts):
        monkeypatch.setattr(model_reader, "NiceReader",
                            lambda: real(client=_ScriptedAI({text: list(acts)}), model="m", gate=lambda t: ""))
        count[0] += 1
        before = len(outbox.sent)
        with override_settings(SHOPMAN_CONCIERGE=SETTINGS):
            _receive(order_on_air, text, f"volta-{count[0]}")
            service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
        order_on_air.refresh_from_db()
        return outbox.sent[before] if len(outbox.sent) > before else ""

    return say


def _give_back(conversation):
    assert conversation.state == STATE.HANDOFF
    with override_settings(SHOPMAN_CONCIERGE=SETTINGS):
        assert service.return_to_concierge(conversation)
    conversation.refresh_from_db()
    assert conversation.state == STATE.ACTIVE


@pytest.mark.parametrize("reason", [
    ("quero falar com alguém", _act("request_human")),
    ("o pão francês tem glúten?", _act("ask_allergen", concern="glúten", product="pão francês")),
], ids=["pediu pessoa", "alergia"])
def test_after_the_team_the_customer_buys_again(talk, order_on_air, reason):
    talk(*reason)
    _give_back(order_on_air)
    assert "2 × “Pão Francês”" in talk("quero 2 pão francês", BUY)
    for step in (("pode fechar", _act("place_order")), ("quarta", _act("choose_fulfillment", day="wednesday")),
                 ("vou buscar", _act("choose_fulfillment", mode="pickup")),
                 ("às 15h", _act("choose_fulfillment", time="15:00")), ("pix", _act("choose_payment", payment="pix")),
                 ("sim", _act("affirm"))):
        talk(*step)
    assert Order.objects.count() == 1 and order_on_air.state == STATE.ACTIVE


def test_it_works_every_time_the_team_gives_it_back(talk, order_on_air):
    for _ in range(3):
        talk("quero falar com alguém", _act("request_human"))
        _give_back(order_on_air)
    assert "2 × “Pão Francês”" in talk("quero 2 pão francês", BUY)


def test_the_yes_after_the_return_does_not_answer_the_old_question(talk, order_on_air):
    """O "Posso registrar?" de antes da equipe não vale mais (C08): a casa disse coisas que o sistema não viu."""
    talk("quero 2 pão francês", BUY)
    for step in (("pode fechar", _act("place_order")), ("quarta", _act("choose_fulfillment", day="wednesday")),
                 ("vou buscar", _act("choose_fulfillment", mode="pickup")),
                 ("às 15h", _act("choose_fulfillment", time="15:00")), ("pix", _act("choose_payment", payment="pix"))):
        assert talk(*step)
    talk("quero falar com alguém", _act("request_human"))
    _give_back(order_on_air)
    talk("sim", _act("affirm"))
    assert not Order.objects.exists()


def test_with_the_team_the_episode_stays_with_the_team(talk, order_on_air):
    from shopman.storefront.concierge.turn_framework import build_engine

    talk("quero falar com alguém", _act("request_human"))
    build_engine(order_on_air)
    assert ConversationalEpisode.objects.get().state == "awaiting_handoff"
    _give_back(order_on_air)
    build_engine(order_on_air)
    episode = ConversationalEpisode.objects.get()
    assert episode.state == "active" and episode.document["ownership"]["owner"] == "automation"
    assert [row.commitment["state"] for row in ConversationalCommitment.objects.all()] == ["fulfilled"]


def test_the_promise_to_the_team_is_over(talk, order_on_air, outbox, monkeypatch):
    """O prazo de "alguém da equipe te responde" acaba na volta: ninguém avisa demora de quem já foi atendido."""
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.conversational.clock import ShopmanClock
    from shopman.shop.conversational.store import instant
    from shopman.storefront.concierge import turn_framework

    talk("quero falar com alguém", _act("request_human"))
    _give_back(order_on_air)
    before, later = len(outbox.sent), timezone.now() + timedelta(minutes=30)
    monkeypatch.setattr(ShopmanClock, "now", lambda self: instant(later))
    monkeypatch.setattr(timezone, "now", lambda: later)
    with override_settings(SHOPMAN_CONCIERGE=SETTINGS):
        assert turn_framework.tick()["notices"] == 0
    assert outbox.sent[before:] == []
