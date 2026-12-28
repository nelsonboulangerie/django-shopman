# ruff: noqa: F401, F811
"""Sobre o que vai num produto, só o cadastro da casa ou a equipe respondem, com qualquer leitura da IA (#6113).

A tabela cruza as formas de perguntar, os itens, os ingredientes e tudo o que a IA pode ter lido. O aceite EXIGE a
resposta do cadastro ou da equipe: proibir duas frases deixou passar o resto quatro vezes no #6088.
"""

from __future__ import annotations

import pytest
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Order, Session

from shopman.shop.models import ConversationalEpisode, Shop
from shopman.storefront.tests.test_concierge_engine import _seed_stock, conversation, customer, outbox, surface
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air
from shopman.storefront.tests.test_concierge_volta_e_vende import BREAD, BUY, STATE, _act, talk

pytestmark = pytest.mark.django_db(transaction=True)

NOTICE = "Nossa cozinha usa glúten, ovos e castanhas."
MENU = (("LEITE", "Leite", ""), ("CROI", "Croissant de Queijo Brie", "Farinha, manteiga, queijo brie, sal."),
        ("AGUA", "Água Mineral Prata 310ml", ""), ("AMEN", "Croissant de Amêndoas Tostadas", "Farinha, açúcar."),
        ("BRIO", "Brioche", "Farinha, água filtrada, ovos, leite. CONTÉM: glúten."))
FORMS = ("o {p} tem {t}?", "o {p} leva {t}?", "tem {t} no {p}?", "vai {t} no {p}?", "o {p} contém {t}?", "o {p} é sem {t}?",
         "vocês usam {t} no {p}?", "vocês vendem {p} sem {t}?", "quanto custa o {p}, e tem {t}?", "o {p} com {t} está disponível?",
         "bom dia, o {p} tem {t}?")
#: Do aviso da casa ("castanha"), fora dele e também item à venda ("leite"), do cadastro ("sal") e de lugar nenhum.
TERMS = ("castanha", "leite", "sal", "fubá")
ABOUT = [form.format(p=(BREAD, "brioche")[(i + j) % 2], t=term) for i, form in enumerate(FORMS)
         for j, term in enumerate(TERMS)] + [
    "tem leite?", "vocês têm leite?", "tem castanha?", "leva sal?", "contém sal?", "vocês usam sal?", "do que é feito o pão francês?", "é vegano?",
    "o que tem no pão francês?", "quais os ingredientes do brioche?", "posso comer o brioche?", "o pão tem água?",
    "tem semente de gergelim?", "tem creme de leite?", "quanto custa o pão com castanha?", "tem castanha ou fubá?",
    "o brioche leva o quê?", "qual o recheio do brioche?", "tem carne de porco no brioche?", "o brioche é integral?",
    "sou alérgico a castanha, o pão francês tem?", "o pão francês e o brioche têm castanha?"]
#: Um pedido na mesma mensagem: só a equipe, para o pedido não sumir calado.
WITH_ORDER = ["quero 2 pães, tem castanha?", "quero um brioche sem ovos", "quero 2 croissants sem amêndoas",
              "2 brioche, e o pão francês tem castanha?", "quero 2 pães de castanha"]
SALE = [(form.format(p=name), name) for form in ("quanto custa o {p}?", "qual o preço do {p}?", "o {p} está disponível?",
                                                 "vocês vendem {p}?", "as lojas têm {p}?")
        for name in (BREAD, "leite")]
READINGS = {
    "produto": _act("ask_item", product=BREAD), "ingrediente como produto": _act("ask_item", product="leite"),
    "loja": _act("ask_info", topic="cardápio"), "sugestão": _act("ask_recommendation"), "sim": _act("affirm"),
    "não entendi": _act("unknown"), "preço": _act("ask_price", product="leite"), "fecha": _act("place_order"),
    "põe na sacola": _act("change_quantity", product=BREAD, qty=1, change="add"), "alergia": _act("ask_allergen"),
    "sem IA": None,
}


@pytest.fixture
def ask(talk, order_on_air):
    """Cada fala começa com 2 pães na sacola e a conversa com a Concierge. Devolve o dito, e se foi à equipe."""
    for sku, name, ingredients in MENU:
        product = Product.objects.create(sku=sku, name=name, base_price_q=500, is_published=True, is_sellable=True,
                                         ingredients_text=ingredients)
        for listing in Listing.objects.all():
            ListingItem.objects.create(listing=listing, product=product, price_q=500, is_published=True, is_sellable=True)
        _seed_stock(sku, 10)
    shop = Shop.load()
    shop.food_safety_notice = NOTICE
    shop.save()
    talk("quero 2 pão francês", BUY)

    def ask(text, reading):
        said = talk(text, *([reading] if reading else []))
        team = order_on_air.state == STATE.HANDOFF and "equipe" in said
        type(order_on_air).objects.filter(pk=order_on_air.pk).update(state=STATE.ACTIVE, handoff_reason="")
        ConversationalEpisode.objects.all().delete()
        return said, team

    return ask


def _cart():
    return [(item["sku"], int(item["qty"])) for item in Session.objects.get().items]


@pytest.mark.parametrize("reading", READINGS.values(), ids=READINGS)
def test_only_the_records_or_the_team_say_what_is_in_a_product(ask, reading):
    before, wrong = _cart(), {}
    for text in ABOUT + WITH_ORDER:
        said, team = ask(text, reading)
        # O cadastro só responde do que ele nomeia, e nunca com um pedido junto.
        records = NOTICE in said and "castanha" in text and "fubá" not in text and text not in WITH_ORDER
        if not (team or records) or _cart() != before:
            wrong[text] = said
    assert wrong == {} and not Order.objects.exists()


@pytest.mark.parametrize("reading", READINGS.values(), ids=READINGS)
def test_the_records_answer_what_they_name(ask, reading):
    """A trava não é mandar tudo à equipe: o que o aviso da casa nomeia, ele responde na hora."""
    for text in ("o brioche tem castanha?", "tem castanha no brioche?", "tem castanha?"):
        said, team = ask(text, reading)
        assert NOTICE in said and not team, (text, said)


@pytest.mark.parametrize("reading", READINGS.values(), ids=READINGS)
def test_price_and_availability_in_plain_words_get_the_item(ask, reading):
    before = _cart()
    answers = {text: (*ask(text, reading), name) for text, name in SALE}
    assert not {text: said for text, (said, team, name) in answers.items()
                if team or name not in said.casefold() or "R$" not in said}
    assert _cart() == before


@pytest.mark.parametrize(("text", "reading", "expected"), [
    ("quero 2 croissants de queijo", _act("change_quantity", product="croissants de queijo", qty=2, change="add"),
     "2 × “Croissant de Queijo Brie”"),
    ("quero 2 croissants de amêndoas", _act("change_quantity", product="croissants de amêndoas", qty=2, change="add"),
     "2 × “Croissant de Amêndoas Tostadas”"),
    ("tem água?", _act("ask_item", product="água"), "“Água Mineral Prata 310ml”"),
    ("tem pão de queijo?", _act("ask_item", product="pão de queijo"), "Não temos “pão de queijo” no cardápio."),
    ("tem coxinha?", _act("ask_item", product="coxinha"), "Não temos “coxinha” no cardápio."),
    # A palavra sozinha que não é alérgeno é produto, mesmo que um cadastro a cite como ingrediente ("sal").
    ("tem fubá?", _act("ask_item", product="fubá"), "Não temos “fubá” no cardápio."),
    ("tem sal?", _act("ask_item", product="sal"), "Não temos “sal” no cardápio."),
])
def test_orders_and_product_questions_go_on_as_before(ask, text, reading, expected):
    said, team = ask(text, reading)
    assert expected in said and not team


def test_whoever_spoke_of_an_allergy_gets_the_team_even_for_a_single_word(ask):
    for text in ("sou alérgico a castanha, tem fubá?", "tenho alergia a camarão, tem sal?"):
        said, team = ask(text, _act("ask_item", product="fubá"))
        assert team, (text, said)


def test_when_the_menu_cannot_be_read_the_team_answers_about_ingredients(ask, monkeypatch):
    from shopman.storefront.concierge import composition

    def down():
        raise RuntimeError("fora")

    monkeypatch.setattr(composition, "load_menu", down)
    assert ask("o pão francês tem fubá?", READINGS["produto"])[1]
    assert "3 × “Pão Francês”" in ask("mais 1 pão francês", READINGS["põe na sacola"])[0]


@pytest.mark.parametrize("text", [
    "", "oi, bom dia!", "entrega na rua das castanheiras 120?", "o que tem hoje?", "posso comer aí?", "quero um café",
    "quero 2 pães", "tem baguete de gergelim?", "tenho diabetes, tem brioche?", "o brioche é grande?", "o que é sal?", "o brioche e a coxinha", "o brioche tem hoje?", "tem café da manhã?", "pode fechar", "tem pão quentinho?", "tem café?", "tem café hoje?",
])
def test_what_is_not_about_ingredients_is_left_to_the_reading(text):
    from shopman.shop.conversational.reference import Entry
    from shopman.storefront.concierge import composition

    menu = composition.Menu(entries=tuple(Entry(ref=sku, name=name) for sku, name, _ in MENU)
                            + (Entry(ref="PF", name="Pão Francês"), Entry(ref="BG", name="Baguete Gergelim")),
                            ingredients=composition.ingredient_words([row[2] for row in MENU] + ["Café, pão."]))
    assert composition.read(text, menu) == []
