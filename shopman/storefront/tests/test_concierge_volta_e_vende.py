# ruff: noqa: F401, F811
"""Depois que a equipe devolve a conversa, a Concierge volta a vender (DEV-2026-1779).

O episódio do motor ficava "esperando a equipe" para sempre: a volta reativava a conversa e não o episódio. Quem um dia
pediu para falar com alguém nunca mais conseguia comprar pela conversa: cada pedido ia de novo para a equipe.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from django.test import override_settings
from shopman.orderman.models import Order, Session

from shopman.shop.models import Conversation, ConversationalEpisode, Shop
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
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air

pytestmark = pytest.mark.django_db(transaction=True)

SETTINGS = {**CONCIERGE_SETTINGS, "human_return_enabled": True}
STATE = Conversation.State
DOWN = [{}]  # a IA fora do ar


class _AI:
    """A IA do roteiro: lê os atos dados, seja qual for a fala; como verificadora, sempre em dúvida (o pior caso)."""

    def __init__(self, acts):
        self.acts, self.messages = acts, self

    def create(self, **request):
        if self.acts is DOWN:
            raise ConnectionError("IA fora do ar")
        blank = {"span": "", "product": "", "qty": 0, "change": "", "day": "", "mode": "", "time": "", "payment": ""}
        verifying = "Leituras candidatas" in request["messages"][0]["content"]
        answer = {"choice": -1} if verifying else {"acts": [{**blank, **act} for act in self.acts]}
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=json.dumps(answer))])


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
                            lambda: real(client=_AI(DOWN if not acts else list(acts)), model="m", gate=lambda t: ""))
        count[0] += 1
        before = len(outbox.sent)
        with override_settings(SHOPMAN_CONCIERGE=SETTINGS):
            _receive(order_on_air, text, f"volta-{count[0]}")
            service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
        order_on_air.refresh_from_db()
        return outbox.sent[before] if len(outbox.sent) > before else ""

    return say


def _give_back(conversation):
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


ALLERGY = ("sou alérgico a castanha", _act("ask_allergen"))
BREAD = "pão francês"
QUESTIONS = ("o pão francês leva castanha?", "o pão francês tem castanha?", "quais os ingredientes do pão francês?",
             "posso comer o pão francês?", "tem contato com outros produtos na cozinha?", "é seguro pra mim?",
             "do que é feito o pão francês?", "vai leite?", "sou celíaco também", "quero 1 pão francês sem leite")
READINGS = {
    "produto": _act("ask_item", product=BREAD), "preço": _act("ask_price", product=BREAD), "não entendi": _act("unknown"),
    "loja": _act("ask_info", topic="cardápio"), "sugestão": _act("ask_recommendation"), "sim": _act("affirm"),
    "põe na sacola": _act("change_quantity", product=BREAD, qty=1, change="add"), "fecha": _act("place_order"),
    "horário": _act("ask_hours"), "alergia": _act("ask_allergen"), "sem IA": None,
}


@pytest.mark.parametrize("notice", ["", "Nossa cozinha usa glúten, leite, ovos e castanhas."], ids=["sem aviso", "aviso"])
@pytest.mark.parametrize("reading", READINGS.values(), ids=READINGS)
def test_the_allergy_is_not_forgotten_after_the_team(talk, order_on_air, reading, notice):
    """Ela compra, e a alergia segue valendo: toda pergunta de ingrediente, com qualquer leitura da IA, volta à equipe,
    também no meio do fechamento. A Nice não diz nada do produto, a sacola não muda e nada se registra."""
    talk(*(("quero falar com alguém, sou alérgico a castanha", _act("request_human")) if notice else ALLERGY))
    shop = Shop.load()
    shop.food_safety_notice = notice
    shop.save()
    _give_back(order_on_air)
    assert "2 × “Pão Francês”" in talk("quero 2 pão francês", BUY)
    wrong = {}
    for question in QUESTIONS:
        talk("pode fechar", _act("place_order"))
        said = talk(question, *([reading] if reading else []))
        cart = [int(item["qty"]) for item in Session.objects.get().items]
        if order_on_air.state != STATE.HANDOFF or "equipe" not in said or "Pão Francês" in said or cart != [2]:
            wrong[question] = (said, order_on_air.state, cart)
        else:
            _give_back(order_on_air)
    assert not wrong and not Order.objects.exists()


def test_the_conversation_the_team_still_has_stays_mute(talk, order_on_air):
    talk(*ALLERGY)
    assert order_on_air.state == STATE.HANDOFF
    assert talk("quero 2 pão francês", BUY) == "" and talk("o pão francês leva castanha?", _act("ask_item", product=BREAD)) == ""
    assert order_on_air.state == STATE.HANDOFF
