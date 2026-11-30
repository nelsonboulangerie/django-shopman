# ruff: noqa: F401, F811
"""O produto da casa que existe mas não está à venda: "não está à venda no momento", nunca "não encontrei".

Replay pago no ar (30/11/2026, m2117): "Ainda tem pão champagne e folhado de maçã?" respondeu "Não encontrei
“folhado de maçã” no cardápio". O folhado de maçã é o Chausson (palavras-chave "folhado" e "maçã"), que a
casa despublicou: a leitura no console mostrou ``('CN', 'Chausson', 'NAO publicado', 'vendavel')``. Negar o
que a casa faz é pior que omitir (coordenação). "Não encontrei" fica só para o que a casa não tem.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from shopman.offerman.models import Product

from shopman.storefront.concierge import intents, service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _listed,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)

pytestmark = pytest.mark.django_db

ASK = "product_question"


@pytest.fixture
def house(surface):
    for sku, name in (("CPG", "Pain de Campagne"), ("CPR", "Campagne Redondo"), ("FFGO", "Folhado de Frango"),
                      ("CRO", "Croissant")):
        _listed(sku, name, stock="10")
    chausson = Product.objects.create(sku="CN", name="Chausson", base_price_q=1400, is_published=False,
                                      is_sellable=True)
    chausson.keywords.add("chausson", "folhado", "frances", "maca")


def _ask(conversation, outbox, monkeypatch, said: str, reading: list[tuple[str, str, str]]) -> str:
    from shopman.shop.tests.ai_support import configure_ai

    configure_ai("isolated-fixture", model="claude-sonnet-5")
    acts = [intents.Act(act, span=span, product=product, qty=0) for act, span, product in reading]
    monkeypatch.setattr(intents, "read_with_model", lambda text, **kwargs: (acts, 0.0, ""))
    monkeypatch.setattr(intents, "gate", lambda text, **kwargs: intents.GateDecision(False, "jev_unsure"))
    _receive(conversation, said, f"fora-{abs(hash(said))}")
    service.run_turn(conversation.pk, _binding(conversation).pk)
    return "\n\n".join(outbox.sent)


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_an_unpublished_house_product_is_not_for_sale_now(conversation, outbox, house, monkeypatch):
    reply = _ask(conversation, outbox, monkeypatch, "tem folhado de maçã?", [(ASK, "tem folhado de maçã?", "folhado de maçã")])
    assert "“Chausson” (folhado de maçã) não está à venda no momento." in reply, reply
    assert "Não encontrei" not in reply, reply


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_the_m2117_message_answers_both_without_denying_the_chausson(conversation, outbox, house, monkeypatch):
    said = "Boa tarde Tudo bem? Ainda tem pão champagne e folhado de maçã?"
    reply = _ask(conversation, outbox, monkeypatch, said, [
        ("greet", "Boa tarde Tudo bem?", ""), (ASK, "Ainda tem pão champagne e folhado de maçã?", "pão champagne"),
    ])
    assert "Pain de Campagne" in reply and "Campagne Redondo" not in reply, reply
    assert "não está à venda no momento" in reply and "Chausson" in reply, reply
    assert "Não encontrei" not in reply, reply


@override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS)
def test_what_the_house_does_not_have_is_still_not_found(conversation, outbox, house, monkeypatch):
    reply = _ask(conversation, outbox, monkeypatch, "tem bolo de cenoura?",
                 [(ASK, "tem bolo de cenoura?", "bolo de cenoura")])
    assert "não está à venda no momento" not in reply, reply
    assert "bolo de cenoura" in reply and ("Não encontrei" in reply or "não tenho essa informação" in reply), reply


def test_a_product_on_the_menu_is_never_called_off_sale(house):
    """O que está no cardápio do canal (à venda ou esgotado) a busca acha e diz "Indisponível"; não é daqui."""
    assert intents._off_sale_named("croissant", channel_ref="whatsapp") is None
    assert intents._off_sale_named("folhado de maçã", channel_ref="whatsapp") == {"sku": "CN", "name": "Chausson"}
