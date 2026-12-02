"""A referência pela porta do Shopman e pelo motor: os casos da bateria de 30/11 (O2 da reconstrução).

A porta diz o que o trecho pode ser no catálogo e o que há na sacola; o motor decide qual
(``conversational_commerce.engine.reference``), na ordem do dono: um só é ele; vários, o da conversa; nenhum na
conversa, o padrão da casa (a linha ``reference.house_defaults``); senão, pergunta qual.
"""

from __future__ import annotations

import pytest
from conversational_commerce.engine.reference import resolve
from conversational_commerce.ports import PortError, TrustedContext
from shopman.offerman.models import Product
from shopman.orderman.models import Session

from shopman.shop.conversational import reference
from shopman.shop.conversational.commerce_read import ShopmanCommerceRead
from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db

CHANNEL = "whatsapp"
CTX = TrustedContext(tenant="nelson-boulangerie", environment="test", subject="conversation:1")


class Owns:
    def __init__(self, cart="sess-1"):
        self._cart = cart

    def cart(self, ctx):
        return self._cart if ctx.subject == CTX.subject else None

    def new_cart(self, ctx):
        return None

    def customer(self, ctx):
        return None

    def owns_order(self, ctx, ref):
        return False


def _product(sku, name, *, sellable=True, keywords=(), default_for=()):
    product = Product.objects.create(sku=sku, name=name, base_price_q=1000, is_published=True, is_sellable=sellable,
                                     metadata={reference.DEFAULT_FOR_KEY: list(default_for)} if default_for else {})
    for keyword in keywords:
        product.keywords.add(keyword)
    return product


@pytest.fixture
def house():
    Shop.objects.create(name="Nelson Boulangerie")
    Channel.objects.create(ref=CHANNEL, name="WhatsApp", config={})
    _product("TRADI", "Baguette de Tradition", keywords=("baguete",), default_for=("baguete",))
    _product("BGG", "Baguete Gergelim")
    _product("MIB", "Mini Baguete")
    _product("BRBB", "Brioche Burger Bun")
    _product("BRNT", "Brioche Nanterre", sellable=False)  # fora de venda: o cliente fala dele
    _product("CPG", "Pain de Campagne")
    _product("CPR", "Campagne Redondo", sellable=False)
    _product("CHA", "Chausson aux Pommes", keywords=("folhado", "folhado de maçã", "maçã"))
    Session.objects.create(session_key="sess-1", channel_ref=CHANNEL, items=[])


def _cart(lines):
    Session.objects.get(session_key="sess-1").update_items(lines)


def _port():
    return ShopmanCommerceRead(channel_ref=CHANNEL, ownership=Owns())


def _decide(mention, *, recent=(), cart=None):
    """O motor sobre a leitura da porta, com o padrão da casa que o perfil da Nice lê."""
    if cart is not None:
        _cart([{"sku": sku, "qty": qty, "unit_price_q": 1000} for sku, qty in cart.items()])
    found = _port().resolve_reference(CTX, mention, "sess-1")
    return resolve(found, recent, reference.house_defaults())


def test_baguete_alone_with_no_context_is_the_tradition(house):
    assert _decide("baguete").item == "TRADI"
    assert _decide("baguetes").item == "TRADI"  # o plural é a mesma palavra


def test_baguete_after_the_sesame_one_was_asked_is_the_sesame_one(house):
    assert _decide("baguetes", recent=("BGG",)).item == "BGG"


def test_baguete_with_two_variants_in_the_conversation_asks_between_them(house):
    assert _decide("baguete", recent=("BGG", "MIB")).options == ("BGG", "MIB")


def test_baguete_with_the_mini_in_the_cart_is_the_mini(house):
    assert _decide("baguete", cart={"MIB": 1}).item == "MIB"


def test_the_named_variant_wins_over_the_conversation(house):
    assert _decide("baguete de gergelim", recent=("MIB",)).item == "BGG"


def test_brioche_said_by_half_asks_which_brioche(house):
    """O Burger Bun não é "o brioche" só por ser o único à venda: a casa tem o Nanterre, e pergunta."""
    resolution = _decide("brioches")
    assert resolution.item is None and set(resolution.options) == {"BRBB", "BRNT"}


def test_campagne_in_the_singular_is_the_pain_de_campagne(house):
    assert _decide("campagne").item == "CPG"
    assert _decide("pão de campanha").item == "CPG"
    assert _decide("pain de campagne").item == "CPG"


def test_chausson_by_its_name_or_by_what_it_is(house):
    assert _decide("chausson").item == "CHA"
    assert _decide("folhado de maçã").item == "CHA"


def test_nothing_in_the_catalog_is_nothing(house):
    resolution = _decide("zepelim")
    assert resolution.item is None and resolution.options == ()


def test_the_cart_is_read_with_the_mention_and_without_it(house):
    _cart([{"sku": "MIB", "qty": 2, "unit_price_q": 300}, {"sku": "__DELIVERY_FEE__", "qty": 1}])
    bare = _port().resolve_reference(CTX, "", "sess-1")
    assert bare.mention is None and bare.candidates == ()
    assert [(line.ref, line.quantity) for line in bare.cart] == [("MIB", "2")]


def test_another_subjects_cart_is_refused(house):
    other = TrustedContext(tenant=CTX.tenant, environment="test", subject="conversation:2")
    with pytest.raises(PortError) as refused:
        _port().resolve_reference(other, "baguete", "sess-1")
    assert refused.value.code.value == "object_forbidden"


def test_two_products_marked_with_the_same_short_name_cancel_each_other(house):
    Product.objects.filter(sku="BGG").update(metadata={reference.DEFAULT_FOR_KEY: ["baguete"]})
    assert "baget" not in reference.house_defaults()
    assert set(_decide("baguete").options) == {"TRADI", "BGG", "MIB"}


def _suggest(mention):
    found = _port().resolve_reference(CTX, mention, "sess-1")
    return found.candidates, found.suggestion_kind, found.suggestion


def test_asked_by_the_description_is_the_item(house):
    """Pedido pela descrição É o item (dono, 02/12): sem palavra-chave, a descrição do cadastro diz."""
    croissant = _product("CRO", "Croissant")
    croissant.short_description = "Folhado amanteigado, massa laminada"
    croissant.save()
    assert _decide("folhado amanteigado").item == "CRO"


def test_almost_the_name_suggests_it_by_spelling(house):
    """Ao vivo, 02/12: "pão champagne" → "Você quis dizer Pain de Campagne?"."""
    assert _suggest("pão champagne") == ((), "spelling", "CPG")
    assert _suggest("champagne") == ((), "spelling", "CPG")


def test_what_the_house_does_not_have_suggests_one_of_the_same_kind(house):
    """"folhado de banana" → o folhado da casa (dono, 02/12: UMA alternativa da mesma função)."""
    assert _suggest("folhado de banana") == ((), "alternative", "CHA")


def test_nothing_alike_suggests_nothing(house):
    assert _suggest("zepelim") == ((), None, None)
    assert _suggest("pão de banana") == ((), None, None)  # "pão" é gênero, não espécie


def test_a_hidden_house_item_is_still_the_item(house):
    """Ao vivo, 02/12: o Chausson oculto no cadastro não era achado; é o item, e não está disponível agora."""
    Product.objects.filter(sku="CHA").update(is_published=False)
    assert _decide("chausson").item == "CHA"
    assert _decide("folhado de maçã").item == "CHA"
    assert _port().read_item(CTX, "CHA").value["sellable"] is False


def test_an_archived_item_is_not_the_house_s(house):
    Product.objects.filter(sku="CHA").update(is_active=False)
    assert _decide("chausson").item is None


def test_the_alternative_offered_is_only_one_on_sale_now(house):
    """O oculto ou pausado é o item quando o cliente fala dele, mas nunca é a alternativa oferecida."""
    Product.objects.filter(sku="CHA").update(is_published=False)
    assert _suggest("folhado de banana") == ((), None, None)


def test_a_letter_in_the_name_beats_a_keyword_of_another_item(house):
    """Bateria fora da amostra, 02/12: "crosant" está a uma letra de "croissant" (nome) e de "crocante" (palavra-
    chave de outro pão); o nome vale antes, e é "quis dizer?" pelo Croissant."""
    _product("CRO", "Croissant", keywords=("folhado",))
    _product("RUST", "Baguete Rústica", keywords=("crocante",))
    assert _suggest("crosant") == ((), "spelling", "CRO")


def test_two_names_one_letter_away_are_not_guessed(house):
    """A uma letra de dois NOMES ("Croissant" e "Pão Crocante"), não se adivinha: a casa diz que não tem."""
    _product("CRO", "Croissant")
    _product("PAO-CROC", "Pão Crocante")
    assert _suggest("crosant") == ((), None, None)


def test_a_word_split_in_two_is_the_name(house):
    _product("MELON", "Melonpan")
    assert _suggest("melon pan") == ((), "spelling", "MELON")


def test_a_misspelled_word_of_several_items_follows_the_right_word(house):
    """"bagete" é "baguete": o mesmo caminho da palavra certa (o padrão da casa, ou "qual deles?")."""
    found = _port().resolve_reference(CTX, "bagete", "sess-1")
    assert found.candidates == _port().resolve_reference(CTX, "baguete", "sess-1").candidates
    assert found.key == reference.mention_key("baguete")
    assert _decide("bagete").item == "TRADI"  # o padrão da casa para "baguete"


@pytest.mark.parametrize("mention", ["pão de queijo", "pão de banana", "bolo de cenoura", "torta de limão"])
def test_no_good_alternative_offers_none(house, mention):
    """A espécie é a primeira palavra dita; genérica ("pão") ou que a casa não tem ("bolo", "torta"): nenhuma."""
    _product("CAM", "Camembert", keywords=("queijo",))
    _product("BAN", "Banana Split", keywords=("banana",))
    assert _suggest(mention) == ((), None, None)


def test_a_size_word_is_not_the_kind(house):
    """Sem "Croissant Mini" na casa, "mini" só não escolhe a espécie da alternativa: é o Croissant."""
    _product("CRO", "Croissant", keywords=("folhado",))
    assert _suggest("mini croissant") == ((), "alternative", "CRO")


def test_the_size_said_decides_the_item(house):
    """Par, 02/12: no ar há "Croissant Mini" (oculto); "mini croissant" é ELE, nunca o Croissant."""
    _product("CRO", "Croissant", keywords=("folhado",))
    _product("CRP", "Croissant Mini", keywords=("croissant", "mini", "folhado"))
    Product.objects.filter(sku="CRP").update(is_published=False)
    assert _decide("mini croissant").item == "CRP"
    assert _decide("croissant mini").item == "CRP"
    assert _decide("croissant").item == "CRO"


def test_a_qualifier_the_house_lacks_is_not_dropped(house):
    """"croissant de amêndoas" não é o Croissant: a casa não tem, e o Croissant é só a alternativa."""
    _product("CRO", "Croissant", keywords=("folhado",))
    assert _suggest("croissant de amêndoas") == ((), "alternative", "CRO")
    assert _suggest("croissant integral") == ((), "alternative", "CRO")
