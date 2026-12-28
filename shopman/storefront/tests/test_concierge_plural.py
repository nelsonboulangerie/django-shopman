"""O produto dito no plural é o mesmo produto ("2 pães franceses", "folhados integrais") (DEV-2026-1759).

A leitura tirava só o "s" do fim: "pães" virava "pae" e "franceses" virava "francese", nenhum dos dois no cardápio. O
cliente ouvia "Não temos “pães franceses” no cardápio." de um item que a casa tem.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.orderman.models import Session

from shopman.shop.conversational import reference
from shopman.shop.conversational.reference import Entry
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_mudanca_no_pedido import order_class_on  # noqa: F401 (fixture)

CATALOG = [Entry("FRANCES", "Pão Francês"), Entry("CAMPAGNE", "Pain de Campagne"), Entry("INTEGRAL", "Folhado Integral"),
           Entry("PASTEL", "Pastel de Nata"), Entry("LIMAO", "Tortinha de Limão"), Entry("NOZ", "Biscoito de Noz"),
           Entry("CHOC", "Pain au Chocolat"), Entry("BRIOCHE", "Brioche"), Entry("MELON", "Melon Pan"),
           Entry("SABOR", "Geleia de Flor"), Entry("CROISSANT", "Croissant"), Entry("CHAI", "Soft Chai Cítrico"),
           Entry("CHA", "Chá"), Entry("MEL", "Mel da Casa"), Entry("SAL", "Sal da Casa")]


@pytest.mark.parametrize(("said", "ref"), [
    ("pães franceses", "FRANCES"), ("pão francês", "FRANCES"), ("paes franceses", "FRANCES"),
    ("pães de campanha", "CAMPAGNE"), ("pains de campagne", "CAMPAGNE"), ("folhados integrais", "INTEGRAL"),
    ("pastéis de nata", "PASTEL"), ("tortinhas de limões", "LIMAO"), ("biscoitos de nozes", "NOZ"),
    ("pães au chocolat", "CHOC"), ("pains au chocolat", "CHOC"), ("brioches", "BRIOCHE"), ("melon pans", "MELON"),
    ("geleias de flores", "SABOR"), ("croissants", "CROISSANT"), ("chai", "CHAI"), ("chais", "CHAI"), ("chás", "CHA"), ("méis", "MEL"), ("sais", "SAL"),
])
def test_the_plural_names_the_same_item(said, ref):
    assert reference.candidates(said, CATALOG) == (ref,)


def test_breads_in_the_plural_are_every_bread():
    """"3 pães" num cardápio com vários: a conversa pergunta qual, e não diz que não tem."""
    assert set(reference.candidates("pães", CATALOG)) == {"FRANCES", "CAMPAGNE", "CHOC"}


@pytest.mark.parametrize("word", [
    "chai", "açaí", "pai", "lei", "boi", "mãe", "herói", "doce", "torre", "flor", "café", "maionese", "croissant",
    "pão", "limão", "mel", "sal", "anel", "real", "pastel", "integral", "francês", "holandês", "noz", "arroz", "brioche", "aloe",
])
def test_no_plural_is_lost_from_its_singular(word):
    """O singular e os plurais que se dizem dele se ouvem iguais, inclusive o plural regular ("chai", "chais")."""
    plain = reference.fold(word)
    plurals = {plain + "s"}
    for singular, plural in (("ao", "oes"), ("ao", "aes"), ("al", "ais"), ("el", "eis"), ("es", "eses"), ("z", "zes"),
                             ("r", "res")):
        if plain.endswith(singular):
            plurals.add(plain[:-len(singular)] + plural)
    if plain.endswith("es") or plain.endswith("z"):
        plurals.discard(plain + "s")
    assert {reference.heard(said) for said in plurals} == {reference.heard(plain)}


def test_the_public_search_hears_the_same_way():
    from shopman.storefront.concierge import tools

    for word in ("paes", "franceses", "integrais", "chais", "baguette", "pain"):
        assert tools.heard(word) == reference.heard(word)


def test_the_singular_and_the_plural_do_not_collide_with_another_word():
    """"Mais", "seis", "dois" e "três" não viram outra palavra do cardápio."""
    catalog = [Entry("MEL", "Pão de Mel"), Entry("SEL", "Caramelo Fleur de Sel"), Entry("SAL", "Sal da Casa"),
               Entry("SOL", "Girassol")]
    for word in ("mais", "seis", "dois", "três", "anis", "ananás"):
        assert reference.candidates(word, catalog) == ()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("said", ["pães franceses", "pão francês"])
def test_two_breads_go_to_the_cart_in_the_plural(conversation, outbox, order_class_on, said):  # noqa: F811
    order_class_on["acts"] = [{"act": "change_quantity", "span": said, "product": said, "qty": 2, "change": "add",
                               "day": "", "mode": "", "time": "", "payment": ""}]
    with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
        _receive(conversation, f"quero 2 {said}", "plural-1")
        service.run_turn(conversation.pk, _binding(conversation).pk)
    assert "2 × “Pão Francês”" in outbox.sent[-1]
    assert [line["qty"] for line in Session.objects.get().items] == [2]
