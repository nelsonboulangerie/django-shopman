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


DOWN = [{}]


class _AI:
    """A IA do roteiro: lê os atos dados, seja qual for a fala (a alergia chega a ela mascarada); como verificadora,
    sempre em dúvida, que é o pior caso."""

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


ALLERGY = ("sou alérgico a castanha", _act("ask_allergen"))
BREAD = "pão francês"
QUESTIONS = [
    ("o pão francês leva castanha?", _act("ask_item", product=BREAD)),
    ("quais os ingredientes do pão francês?", _act("ask_item", product=BREAD)),
    ("posso comer o pão francês?", _act("ask_item", product=BREAD)),
    ("tem contato com outros produtos na cozinha?", _act("ask_info", topic="contato")),
    ("é seguro pra mim?", _act("unknown")),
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


def test_with_the_ai_down_the_product_question_about_an_allergen_goes_to_the_team(talk, order_on_air):
    """Ouvia "Não temos “pao frances castanha” no cardápio", que soa como "não tem castanha"."""
    said = talk("o pão francês tem castanha?")
    assert order_on_air.state == STATE.HANDOFF and "Não temos" not in said


def test_asking_whether_the_house_sells_it_is_not_an_allergy(talk):
    from shopman.storefront.concierge import handoff

    about_allergy = getattr(handoff, "about_allergy", None)
    assert about_allergy, "a casa não separa a pergunta de alergia da pergunta de venda"
    assert about_allergy("O pão francês tem castanha?") and about_allergy("sou celíaco")
    assert not any(about_allergy(text) for text in ("vocês têm leite?", "tem pão de leite?", "quero 2 folhados"))


INGREDIENT_QUESTIONS = [
    "tem glúten?", "vai leite?", "é vegano?", "contém amendoim?", "o pão francês leva castanha?", "tem leite no pão francês?",
    "é feito com ovo?", "é sem lactose?", "tem algum sem ovo?", "pode conter soja?", "tem traços de nozes?",
    "é livre de leite?", "usa manteiga?", "a massa é com trigo?", "é vegetariano?", "não tem leite?", "leva açúcar?",
    "e gergelim, tem gergelim?", "tem derivado de leite?", "tem farinha de trigo nele?", "é zero lactose?",
    "quais os ingredientes do pão francês?", "do que é feito o pão francês?", "o que tem no pão francês?",
    "tem sal no pão francês?", "tem canela no pão francês?", "o pão francês tem fubá?", "tem contatos cruzados?",
    "o que tem no meu pão?", "o que tem na minha baguete?", "e leite, vai?", "feito com o que?", "o que leva o pão francês?",
    "vocês trabalham com amendoim?", "a baguete é de trigo?", "tem pão que não leve leite?", "tem semente de gergelim?",
]
READINGS = {
    "produto": _act("ask_item", product=BREAD), "ingrediente como produto": _act("ask_item", product="leite"),
    "loja": _act("ask_info", topic="cardápio"), "sugestão": _act("ask_recommendation"), "sim": _act("affirm"),
    "não entendi": _act("unknown"), "preço": _act("ask_price", product="leite"),
    "põe na sacola": _act("change_quantity", product="leite", qty=1, change="add"), "fecha": _act("place_order"),
    "alergia": _act("ask_allergen"), "sem IA": None,
}


@pytest.mark.parametrize("reading", READINGS.values(), ids=READINGS)
def test_every_ingredient_question_is_answered_by_the_record_or_the_team(talk, order_on_air, reading):
    """Seja qual for a forma de perguntar e a leitura da IA: nunca "Tem, sim" nem "Não temos" vindo do cardápio."""
    talk("quero 2 pão francês", BUY)
    wrong = {}
    for question in INGREDIENT_QUESTIONS:
        said = talk(question, *([reading] if reading else []))
        if order_on_air.state != STATE.HANDOFF or "equipe" not in said or "Tem, sim" in said or "Não temos" in said:
            wrong[question] = said
        type(order_on_air).objects.filter(pk=order_on_air.pk).update(state=STATE.ACTIVE, handoff_reason="")
        ConversationalEpisode.objects.all().delete()
    assert not wrong and not Order.objects.exists()
    assert [int(item["qty"]) for item in Session.objects.get().items] == [2], "a pergunta não mexe na sacola"


def test_what_the_house_sells_and_how_it_is_ordered_is_not_an_ingredient_question():
    from shopman.storefront.presentation import allergen_language

    asks_ingredient = getattr(allergen_language, "asks_ingredient", None)
    assert asks_ingredient, "a casa não separa a pergunta de ingrediente da pergunta de venda"
    for text in ("vocês têm leite?", "tem pão de leite?", "tem ovos de páscoa?", "quero 2 folhados", "tem pão de queijo?",
                 "quero um café com leite", "tem croissant?", "vai abrir amanhã?", "leva 2 pães", "tem bolo de amendoim?",
                 "tem croissant de amêndoas?", "quero um café sem leite", "aqui tem leite?", "a padaria tem leite?",
                 "o que tem no cardápio?", "tem pão francês na loja?", "a baguete tem desconto?", "tem pão na chapa?",
                 "o croissant tem hoje?", "tem folhado no sábado?", "quero 2 pães na sacola", "o que vocês têm hoje?",
                 "possui estacionamento?", "o pedido inclui entrega?", "tem pão no freezer?", "a vitrine tem bolo?",
                 "o que tem no café da manhã?", "o que tem no almoço?", "o cardápio tem leite?", "as padarias têm leite?",
                 "tem mesa na rua?", "tem entrega no meu bairro?", "tem leite quente?", "tem pão com queijo?"):
        assert not asks_ingredient(text), text
