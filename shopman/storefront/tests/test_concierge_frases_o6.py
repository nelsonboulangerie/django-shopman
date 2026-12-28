# ruff: noqa: F401, F811
"""As frases da Nice para os moldes novos (O6), aprovadas pelo dono em 01/12 ("Aprovo todas").

O motor decide a parte ("tem", "tem mais tarde", "indisponível", "fora de venda", "qual deles"); a Nice só diz,
com a frase aprovada. Cada caso roda o motor da Nice no ensaio, com o leitor roteirizado, e confere a frase
inteira, letra por letra.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from conversational_commerce.contracts import Understanding
from conversational_commerce.ports import Consumption, TrustedContext

from shopman.storefront.concierge import turn_framework
from shopman.storefront.concierge.model_reader import NiceReader
from shopman.storefront.concierge.profile import ACTION_CLASSES
from shopman.storefront.tests.test_concierge_engine import (
    _create_inbound,
    _listed,
    conversation,
    customer,
    surface,
)
from shopman.storefront.tests.test_concierge_turn_framework import _channel

pytestmark = pytest.mark.django_db

UNREAD = {"status": "unavailable", "reason": "rule_reader"}


@pytest.fixture
def acts(monkeypatch):
    """O leitor da Nice com os atos do roteiro: cada teste diz o que o cliente perguntou."""
    script: list[dict] = []

    def interpret(self, ctx, request):
        understanding = Understanding(
            id="und-o6", tenant=ctx.tenant, environment=ctx.environment, trace_id="trace-o6",
            occurred_at="2026-12-01T15:00:00.000000Z", producer={"name": "roteiro", "version": "1"},
            event_id=request.event_id, acts=[{**act, "confidence": UNREAD} for act in script],
            signals={"friction": "unknown", "risk": "unknown"}, reader={"name": "roteiro", "version": "1"})
        return understanding, Consumption(model={"name": "roteiro", "version": "1"}, calls=1,
                                          cost={"status": "unavailable", "reason": "no_price"})

    monkeypatch.setattr(NiceReader, "interpret", interpret)
    return script


def _say(conversation, text):
    engine = turn_framework.build_engine(conversation, environment="shadow", channel=_channel(),
                                         classes=frozenset(ACTION_CLASSES))
    ctx = TrustedContext(tenant=engine.profile.tenant, environment="shadow", subject=engine.ports.clock.ctx.subject)
    inbound = [_create_inbound(conversation, text, f"o6-{conversation.pk}-{len(text)}")]
    return engine.turn(ctx, turn_framework._bubbles(conversation, inbound))


def _ask(*refs):
    return [{"act": "ask_item", "fields": {"item": ref}} for ref in refs]


def _sold_out(sku: str, name: str):
    """Esgotado de verdade: a casa recebeu e vendeu tudo. Sem ledger, o Stockman diz "não sei", nunca "acabou"."""
    from shopman.stockman import stock
    from shopman.stockman.models import Quant

    _listed(sku, name, stock="1")
    stock.issue(Decimal("1"), Quant.objects.get(sku=sku), reason="teste: vendeu tudo")


def test_a_single_item_on_sale_is_confirmed_with_the_quantity_question(conversation, acts):
    _listed("CPG", "Pain de Campagne")
    acts[:] = _ask("CPG")
    assert _say(conversation, "tem pain de campagne?").text == (
        "Tem, sim. “Pain de Campagne” R$ 12,00 cada. Quantas unidades você gostaria?")


def test_a_conversation_whose_cart_closed_still_reads_the_menu(conversation, acts):
    """Ao vivo, 02/12 22:02: a conversa do dono tinha uma sacola que já fechou (virou pedido). O turno mirava a sacola
    nova e a posse só aceitava a fechada: toda referência caiu em ``object_forbidden`` e saiu "não entendi"."""
    from shopman.shop.models import Conversation

    Conversation.objects.filter(pk=conversation.pk).update(session_key="SESS-QUE-JA-FECHOU")
    conversation.refresh_from_db()
    _listed("CPG", "Pain de Campagne")
    acts[:] = [{"act": "ask_item", "fields": {"mention": "pain de campagne"}}]

    result = _say(conversation, "tem pain de campagne?")

    assert not [item for item in result.fallbacks if item.startswith("reference_failed")], result.fallbacks
    assert result.text == "Tem, sim. “Pain de Campagne” R$ 12,00 cada. Quantas unidades você gostaria?"


def test_two_items_asked_together_are_said_each_without_the_question(conversation, acts):
    _listed("CPG", "Pain de Campagne")
    _listed("CRO", "Croissant")
    acts[:] = _ask("CPG", "CRO")
    assert _say(conversation, "tem campagne e croissant?").text == (
        "“Pain de Campagne” (R$ 12,00) está disponível hoje.\n\n“Croissant” (R$ 12,00) está disponível hoje.")


def test_sold_out_is_not_available_now_without_reason(conversation, acts):
    _sold_out("CPG", "Pain de Campagne")
    acts[:] = _ask("CPG")
    assert _say(conversation, "tem pain de campagne?").text == "“Pain de Campagne” não está disponível agora."


def test_a_house_item_off_sale_is_not_available_now(conversation, acts):
    """Dono, 02/12/2026: "para o cliente é SEMPRE 'não está disponível agora', não importa o motivo!"."""
    from shopman.offerman.models import Product

    Product.objects.filter(pk=_listed("CHA", "Chausson aux Pommes").pk).update(is_sellable=False)
    acts[:] = _ask("CHA")
    assert _say(conversation, "tem folhado de maçã?").text == "“Chausson aux Pommes” não está disponível agora."


def test_a_hidden_house_item_is_not_available_now_never_not_on_menu(conversation, acts):
    """Ao vivo, 02/12: o Chausson oculto no cadastro saía "não entendi"; é o item, e não está disponível agora."""
    from shopman.offerman.models import Product

    Product.objects.filter(pk=_listed("CN", "Chausson").pk).update(is_published=False)
    acts[:] = [{"act": "ask_item", "fields": {"mention": "chausson"}}]
    assert _say(conversation, "chausson!").text == "“Chausson” não está disponível agora."


def test_an_archived_item_is_not_on_the_menu(conversation, acts):
    from shopman.offerman.models import Product

    Product.objects.filter(pk=_listed("CN", "Chausson").pk).update(is_active=False)
    acts[:] = [{"act": "ask_item", "fields": {"mention": "chausson"}}]
    assert _say(conversation, "chausson!").text == "Não temos “chausson” no cardápio."


def test_what_the_house_lacks_offers_one_of_the_same_kind_with_the_price(conversation, acts):
    """O mesmo gesto, a mesma forma (par, 02/12): a alternativa ao que a casa não tem leva o preço, como a do
    indisponível. O qualificador que a casa não tem ("de amêndoas") não se joga fora."""
    from shopman.offerman.models import Product

    Product.objects.get(pk=_listed("CRO", "Croissant").pk).keywords.add("folhado")
    acts[:] = [{"act": "ask_item", "fields": {"mention": "croissant de amêndoas"}}]
    assert _say(conversation, "tem croissant de amêndoas?").text == (
        "Não temos “croissant de amêndoas” no cardápio. Temos “Croissant” (R$ 12,00). Quer?")


def test_a_mention_of_two_items_asks_which_one(conversation, acts):
    _listed("BTR", "Baguete Tradition")
    _listed("BGG", "Baguete de Gergelim")
    acts[:] = [{"act": "ask_item", "fields": {"mention": "baguete"}}]
    assert _say(conversation, "tem baguete?").text == "Qual deles: “Baguete Tradition” ou “Baguete de Gergelim”?"


@pytest.fixture
def alternative(monkeypatch):
    """A alternativa que o motor de substitutos da casa devolve ao item esgotado (a regra mora noutros testes)."""
    from shopman.shop.services import substitutes

    monkeypatch.setattr(substitutes, "find", lambda sku, **kwargs: [
        {"sku": "LEV", "name": "Pain au Levain", "price_q": 2000, "can_order": True}])


def test_sold_out_offers_one_alternative_of_the_same_function(conversation, acts, alternative):
    _sold_out("CPG", "Pain de Campagne")
    _listed("LEV", "Pain au Levain")
    acts[:] = _ask("CPG")
    assert _say(conversation, "tem pain de campagne?").text == (
        "“Pain de Campagne” não está disponível agora.\n\n"
        "Temos “Pain au Levain” (R$ 12,00). Quer?")


def test_a_hidden_item_offers_one_alternative_too(conversation, acts, alternative):
    from shopman.offerman.models import Product

    Product.objects.filter(pk=_listed("CPG", "Pain de Campagne").pk).update(is_published=False)
    _listed("LEV", "Pain au Levain")
    acts[:] = _ask("CPG")
    assert _say(conversation, "tem pain de campagne?").text == (
        "“Pain de Campagne” não está disponível agora.\n\n"
        "Temos “Pain au Levain” (R$ 12,00). Quer?")


def test_the_owner_s_line_in_the_live_state_asks_one_question_the_last(conversation, acts, alternative):
    """Ao vivo, 02/12, com o Chausson oculto: "Ainda tem pão champagne e folhado de maçã?". O indisponível e o "quis
    dizer?" na mesma mensagem: a alternativa também perguntaria, e a mensagem faz UMA pergunta, a última (#3907)."""
    from shopman.offerman.models import Product

    _listed("CPG", "Pain de Campagne")
    Product.objects.filter(pk=_listed("CN", "Chausson").pk).update(is_published=False)
    _listed("LEV", "Pain au Levain")
    acts[:] = [{"act": "ask_item", "fields": {"mention": "pão champagne"}},
               {"act": "ask_item", "fields": {"mention": "chausson"}}]
    assert _say(conversation, "Ainda tem pão champagne e chausson?").text == (
        "“Chausson” não está disponível agora.\n\nVocê quis dizer “Pain de Campagne”, confere?")


def test_an_alternative_that_comes_out_later_says_the_hour(conversation, acts, alternative, monkeypatch):
    from shopman.shop.conversational.commerce_read import ShopmanCommerceRead

    real = ShopmanCommerceRead._available_from
    monkeypatch.setattr(ShopmanCommerceRead, "_available_from", lambda self, ref, when, source: (
        self._known("15:00", source) if ref == "LEV" else real(self, ref, when, source)))
    _sold_out("CPG", "Pain de Campagne")
    _listed("LEV", "Pain au Levain")
    acts[:] = _ask("CPG")
    assert _say(conversation, "tem pain de campagne?").text == (
        "“Pain de Campagne” não está disponível agora.\n\n"
        "Temos “Pain au Levain” (R$ 12,00), disponível hoje a partir das 15h. Quer?")
