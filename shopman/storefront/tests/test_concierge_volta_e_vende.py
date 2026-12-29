# ruff: noqa: F401, F811
"""Depois que a equipe devolve a conversa, a Concierge volta a vender (DEV-2026-1779).

O episódio do motor ficava "esperando a equipe" para sempre: a volta reativava a conversa e não o episódio. Quem um dia
pediu para falar com alguém nunca mais conseguia comprar pela conversa: cada pedido ia de novo para a equipe.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from django.test import override_settings
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Order, Session

from shopman.shop.models import Conversation, ConversationalEpisode, Shop
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    _seed_stock,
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
QUESTIONS = [
    ("o pão francês leva castanha?", _act("ask_item", product=BREAD)),
    ("quais os ingredientes do pão francês?", _act("ask_item", product=BREAD)),
    ("posso comer o pão francês?", _act("ask_item", product=BREAD)),
    ("tem contato com outros produtos na cozinha?", _act("ask_info", topic="contato")), ("é seguro?", _act("unknown")),
    ("e o pão francês?", _act("ask_allergen", product=BREAD)),
]


@pytest.mark.parametrize("notice", ["", "Nossa cozinha usa glúten, leite, ovos e castanhas."], ids=["sem aviso", "aviso"])
@pytest.mark.parametrize("question", QUESTIONS, ids=[text for text, _ in QUESTIONS])
def test_the_allergy_is_not_forgotten_after_the_team(talk, order_on_air, question, notice):
    """Ela pode comprar, e a alergia segue valendo: ingrediente e contato cruzado voltam à equipe, também no meio do
    fechamento, e a Nice não diz nada do produto."""
    talk(*(("quero falar com alguém, sou alérgico a castanha", _act("request_human")) if notice else ALLERGY))
    shop = Shop.load()
    shop.food_safety_notice = notice
    shop.save()
    _give_back(order_on_air)
    assert "2 × “Pão Francês”" in talk("quero 2 pão francês", BUY)
    talk("pode fechar", _act("place_order"))
    said = talk(*question)
    assert order_on_air.state == STATE.HANDOFF and "equipe" in said
    assert "Pão Francês" not in said and "seguro" not in said


def test_the_conversation_the_team_still_has_stays_mute(talk, order_on_air):
    talk(*ALLERGY)
    assert order_on_air.state == STATE.HANDOFF
    assert talk("quero 2 pão francês", BUY) == "" and talk("o pão francês leva castanha?", QUESTIONS[0][1]) == ""
    assert order_on_air.state == STATE.HANDOFF


def test_the_notice_that_does_not_name_the_allergy_does_not_answer_it(talk, order_on_air):
    """O nome do alérgeno não chega à IA (é mascarado): sem ele, o aviso da casa respondia sem falar de castanha."""
    shop = Shop.load()
    shop.food_safety_notice = "Nossa cozinha usa glúten, leite e ovos."
    shop.save()
    assert "glúten" not in talk(*ALLERGY) and order_on_air.state == STATE.HANDOFF


ITEMS = (BREAD, "pão de queijo")
#: As formas de perguntar da composição, com o produto e o ingrediente; "leite" é também um item da casa.
FORMS = ("tem {t}?", "o {p} tem {t}?", "o {p} leva {t}?", "vai {t}?", "e {t}, vai?", "tem {t} no {p}?", "{t} tem?",
         "é feito com {t}?", "é sem {t}?", "tem algum sem {t}?", "o {p} contém {t}?", "vocês usam {t} no {p}?",
         "vocês vendem {p} sem {t}?", "quanto custa o {p}, e tem {t}?", "o {p} sem {t} está disponível?")
COMPOSITION = [form.format(p=ITEMS[(i + j) % 2], t=term) for i, form in enumerate(FORMS)
               for j, term in enumerate(("leite", "castanha"))] + [
    "quais os ingredientes do pão francês?", "do que é feito o pão francês?", "o que tem no pão francês?", "é vegano?",
    "o pão francês tem fubá?", "vocês usam fubá no pão francês?", "tem pão sem glúten?", "o pão de queijo tem queijo?",
    "vocês trabalham com amendoim?", "vocês têm leite de amêndoas?", "vocês têm leite no pão francês?"]
#: Preço e disponibilidade ditos com todas as letras: não afirmam composição.
SALE = [(form.format(t=item), item) for form in ("quanto custa o {t}?", "qual o preço do {t}?", "o {t} sai por quanto?",
                                                 "o {t} está disponível?", "vocês vendem {t}?", "o site tem {t}?",
                                                 "vocês têm {t}?")
        for item in ("leite", "pão de queijo")]
READINGS = {
    "produto": _act("ask_item", product=BREAD), "ingrediente como produto": _act("ask_item", product="leite"),
    "loja": _act("ask_info", topic="cardápio"), "sugestão": _act("ask_recommendation"), "sim": _act("affirm"),
    "não entendi": _act("unknown"), "preço": _act("ask_price", product="leite"),
    "põe na sacola": _act("change_quantity", product="leite", qty=1, change="add"), "fecha": _act("place_order"),
    "alergia": _act("ask_allergen"), "sem IA": None,
}




@pytest.fixture
def menu(talk, order_on_air):
    """A casa também vende Leite e Pão de Queijo; cada pergunta começa com 2 pães na sacola e a conversa ativa."""
    for sku, name in (("LEITE", "Leite"), ("PAO-DE-QUEIJO", "Pão de Queijo")):
        product = Product.objects.create(sku=sku, name=name, base_price_q=500, is_published=True, is_sellable=True)
        for listing in Listing.objects.all():
            ListingItem.objects.create(listing=listing, product=product, price_q=500, is_published=True, is_sellable=True)
        _seed_stock(sku, 10)
    talk("quero 2 pão francês", BUY)

    def ask(question, reading):
        said = talk(question, *([reading] if reading else []))
        team = order_on_air.state == STATE.HANDOFF
        type(order_on_air).objects.filter(pk=order_on_air.pk).update(state=STATE.ACTIVE, handoff_reason="")
        ConversationalEpisode.objects.all().delete()
        return said, team

    return ask


@pytest.mark.parametrize("reading", READINGS.values(), ids=READINGS)
def test_no_menu_answer_ever_affirms_or_denies_what_is_in_a_product(menu, reading):
    """Seja qual for a forma, o item e a leitura da IA: sobre a composição, só fala o cadastro ou a equipe."""
    said = {question: menu(question, reading)[0] for question in COMPOSITION}
    assert not {asked: text for asked, text in said.items() if not text or re.search("Tem, sim|temos|Temos|disponível", text)}
    assert not Order.objects.exists()
    assert [int(item["qty"]) for item in Session.objects.get().items] == [2], "a pergunta não mexe na sacola"


@pytest.mark.parametrize("reading", READINGS.values(), ids=READINGS)
def test_price_and_explicit_availability_never_go_to_the_team(menu, reading):
    """ "Quanto custa o leite?" recebe o preço: citar um ingrediente não faz da pergunta uma pergunta de composição."""
    said = {question: (*menu(question, reading), item) for question, item in SALE}
    assert not {question: text for question, (text, team, item) in said.items()
                if team or item not in text.casefold() or "R$" not in text}
    assert not menu("qual o preço do queijo?", reading)[1], "o que a casa não vende também não vai à equipe"
