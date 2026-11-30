# ruff: noqa: F401, F811
"""O que a bateria paga no ar mostrou em 30/11/2026 e o conserto de cada um.

- "quero 2 brioches" pôs na sacola o Brioche Burger Bun, o único "brioche" do canal; a casa tem o
  Brioche Nanterre e o Brioche Chocolat fora de venda, e o cliente fala deles. Com o nome pela metade
  e outro produto da casa que também o leva, a leitura não escolhe sozinha.
- Um timeout isolado do provedor (8,9 s) derrubou a rodada inteira e pulou os cartões. O leitor ganha
  uma tentativa a mais, e o tempo esgotado conta como queda para a regra local, que é o que acontece no ar.

A parte que sumia da pergunta ("pão champagne e folhado de maçã") está nos cartões de escrita
(``test_concierge_cartoes_escrita.py``), com o produto lido pela metade.
"""

from __future__ import annotations

import pytest
from shopman.offerman.models import Product

from shopman.storefront.concierge import eval_battery, model_reader
from shopman.storefront.concierge.intents import Act, read_cart_item
from shopman.storefront.concierge.tools import ToolContext
from shopman.storefront.management.commands.concierge_eval import Command, is_timeout
from shopman.storefront.tests.test_concierge_engine import _listed, conversation, customer, surface

pytestmark = pytest.mark.django_db


def _read(conversation, said: str, product: str):
    def context(query: str) -> ToolContext:
        return ToolContext(conversation=conversation, channel_ref=conversation.channel_ref, customer_text=query)

    with eval_battery.leitura_do_cardapio():
        found = read_cart_item(Act("order", span=said, product=product, qty=2), conversation=conversation,
                               context=context)
    return [item.get("sku") for item in found.items] if found is not None else None


def test_brioche_is_not_the_burger_bun_when_the_house_has_other_brioches(conversation):
    _listed("BRBB", "Brioche Burger Bun", stock="10")
    Product.objects.create(sku="BRNT", name="Brioche Nanterre", base_price_q=1800, is_published=False,
                           is_sellable=False)
    assert _read(conversation, "quero 2 brioches pra amanhã", "brioches") is None


def test_with_no_other_brioche_in_the_house_the_bun_is_still_found(conversation):
    """O controle: sem outro produto que leve o nome, o nome pela metade acha o único que há."""
    _listed("BRBB", "Brioche Burger Bun", stock="10")
    assert _read(conversation, "quero 2 brioches pra amanhã", "brioches") == ["BRBB"]


def test_the_same_product_in_another_pack_is_not_another_product(conversation):
    _listed("BRBB", "Brioche Burger Bun", stock="10")
    Product.objects.create(sku="BRBB2", name="Brioche Burger Bun (pc. 2un.)", base_price_q=2200,
                           is_published=False, is_sellable=False)
    assert _read(conversation, "quero 2 brioche burger", "brioche burger") == ["BRBB"]


def test_the_full_name_still_wins_over_the_other_products(conversation):
    _listed("BRNT", "Brioche Nanterre", stock="10")
    _listed("BRBB", "Brioche Burger Bun", stock="10")
    assert _read(conversation, "quero 2 brioche nanterre", "brioche nanterre") == ["BRNT"]


def test_a_name_said_in_full_is_still_that_product_with_variants_around(conversation):
    """Roteiro do dono: "e 1 pão de campanha" é o Pain de Campagne, mesmo com outros Campagne na casa."""
    _listed("CPG", "Pain de Campagne", stock="10")
    Product.objects.create(sku="CPR", name="Campagne Redondo", base_price_q=1800, is_published=False,
                           is_sellable=False)
    assert _read(conversation, "e 1 pain de campagne", "pain de campagne") == ["CPG"]
    assert _read(conversation, "quero 1 campagne", "campagne") == ["CPG"]


@pytest.mark.parametrize(("erro", "esperado"), [
    ("cont-o-do-trabalho #2: APITimeoutError: Request timed out.", True),
    ("caso #1: ReadTimeout: timed out", True),
    ("caso #1: PermissionDeniedError: Error code: 403", False),
    ("caso #1: RateLimitError: limite", False),
])
def test_only_the_provider_timeout_is_a_fallback(erro, esperado):
    assert is_timeout(erro) is esperado


def test_a_timeout_does_not_void_the_score_but_a_refusal_does():
    base = {"interrompido": "", "chamadas": 1}
    assert Command._problemas({**base, "erros": ["a #1: APITimeoutError: Request timed out."]}) == []
    problems = Command._problemas({**base, "erros": ["a #1: APITimeoutError: x", "b #1: PermissionDeniedError: y"]})
    assert problems == ["a IA recusou 1 falas; a primeira: b #1: PermissionDeniedError: y"]


def test_the_reader_tries_once_more(monkeypatch):
    from shopman.shop import ai

    seen = {}

    def fake(purpose, **kwargs):
        seen.update(kwargs, purpose=purpose)
        return object(), "modelo"

    monkeypatch.setattr(ai, "anthropic_client", fake)
    model_reader.build_client()
    assert seen == {"purpose": "intents", "timeout": model_reader.READ_TIMEOUT_S, "max_retries": 1}


# ── "baguete" sozinha é a Tradition (dono, 30/11/2026: "Sim, Tradition") ─────────────────


@pytest.fixture
def baguettes(conversation):
    tradition = _listed("TRADI", "Baguette de Tradition", stock="10")
    tradition.metadata = {"concierge_default_for": ["baguete"]}
    tradition.save(update_fields=["metadata"])
    tradition.keywords.add("baguete")
    _listed("BGG", "Baguete Gergelim", stock="10")
    _listed("MIB", "Mini Baguete", stock="10")
    return conversation


@pytest.mark.parametrize(("said", "product"), [
    ("quero uma baguete", "baguete"), ("me separa 2 baguetes", "baguetes"), ("quero 3 baguete", "baguete"),
])
def test_a_bare_baguete_is_the_tradition(baguettes, said, product):
    assert _read(baguettes, said, product) == ["TRADI"]


@pytest.mark.parametrize(("said", "product", "sku"), [
    ("quero uma baguete de gergelim", "baguete de gergelim", "BGG"),
    ("quero 2 mini baguetes", "mini baguetes", "MIB"),
])
def test_a_named_baguete_is_what_the_customer_said(baguettes, said, product, sku):
    assert _read(baguettes, said, product) == [sku]


def test_without_the_house_mark_a_bare_baguete_is_still_a_question(conversation):
    """O controle: sem a marca do catálogo, nenhuma baguete é escolhida sozinha."""
    _listed("TRADI", "Baguette de Tradition", stock="10")
    _listed("BGG", "Baguete Gergelim", stock="10")
    _listed("MIB", "Mini Baguete", stock="10")
    assert len(_read(conversation, "quero uma baguete", "baguete") or []) != 1


def test_the_keywords_command_writes_the_house_short_name(conversation, tmp_path):
    import json
    from io import StringIO

    from django.core.management import call_command

    _listed("TRADI", "Baguette de Tradition", stock="10")
    proposal = tmp_path / "proposta.json"
    proposal.write_text(json.dumps({"products": {"TRADI": {"default_for": ["baguete"]}}}), encoding="utf-8")
    call_command("concierge_keywords", "--proposal", str(proposal), stdout=StringIO())
    assert "concierge_default_for" not in (Product.objects.get(sku="TRADI").metadata or {})  # sem --write, só mostra
    out = StringIO()
    call_command("concierge_keywords", "--proposal", str(proposal), "--write", stdout=out)
    assert Product.objects.get(sku="TRADI").metadata["concierge_default_for"] == ["baguete"]
    assert "sozinho: baguete" in out.getvalue()
