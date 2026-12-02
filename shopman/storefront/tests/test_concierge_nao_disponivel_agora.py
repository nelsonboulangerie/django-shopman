"""A trava da regra do dono, 02/12/2026: "para o cliente é SEMPRE 'não está disponível agora', não importa o motivo!
Já tinha solicitado isso, mas se perdeu...".

O item da casa que não se vende agora (não cabe hoje, esgotado, pausado, oculto, fora do canal) tem UMA frase ao
cliente, sem motivo e sem preço. "Não temos “X” no cardápio." fica só para o que a casa não tem. Esta trava lê a
copy inteira da Concierge e a regra R2: frase nova com motivo, ou com "indisponível", reprova aqui.
"""

from __future__ import annotations

import re

import pytest

from shopman.shop.omotenashi.copy import OMOTENASHI_DEFAULTS
from shopman.storefront.concierge import house_rules
from shopman.storefront.concierge.house_rules import ReplyContext, fold

THE_PHRASE = "não está disponível agora"
#: O motivo, ou a palavra que a regra trocou: nenhuma frase da Concierge ao cliente diz isso de um produto.
REASONS = re.compile(r"indisponive|esgotad|sem estoque|fora de estoque|a venda|pausad|acab(?:ou|aram)(?! de)")
#: As frases da Concierge que dizem que o item da casa não está disponível (a do motor e as da conversa).
UNAVAILABLE_KEYS = ("CONCIERGE_ENGINE_ITEM_UNAVAILABLE", "CONCIERGE_ENGINE_ITEM_NOT_FOR_SALE",
                    "CONCIERGE_NOT_FOR_SALE", "CONCIERGE_ASKED_UNAVAILABLE", "CONCIERGE_CART_UNAVAILABLE")


def _messages(key):
    return [entry.message for audiences in OMOTENASHI_DEFAULTS[key].values() for entry in audiences.values()]


@pytest.mark.parametrize("key", UNAVAILABLE_KEYS)
def test_every_unavailable_phrase_is_the_one_phrase_without_reason_or_price(key):
    for message in _messages(key):
        assert THE_PHRASE in message
        assert "{price}" not in message


def test_no_concierge_phrase_says_a_reason_for_an_item():
    """O atendimento pausado fala do atendimento, não do produto, e o prazo que acabou é estado do pedido."""
    allowed = ("atendimento automatico esta pausado", "o prazo para pagar acabou")
    found = {key: message for key, moments in OMOTENASHI_DEFAULTS.items() if key.startswith("CONCIERGE_")
             for audiences in moments.values() for entry in audiences.values()
             if (message := fold(entry.message or "")) and REASONS.search(message)
             and not any(text in message for text in allowed)}
    assert found == {}


@pytest.mark.django_db
@pytest.mark.parametrize(("said", "repaired"), [
    ("O croissant está esgotado.", "O croissant não está disponível agora."),
    ("O croissant está indisponível hoje.", "O croissant não está disponível agora."),
    ("O chausson não está à venda no momento.", "O chausson não está disponível agora."),
    ("Os pães de queijo acabaram.", "Os pães de queijo não estão disponíveis agora."),
    ("Croissant: Indisponível.", "Croissant: não está disponível agora."),
    ("Brioche: sem estoque hoje.", "Brioche: não está disponível agora."),
])
def test_the_house_rule_repairs_any_reason_to_the_one_phrase(said, repaired):
    rule = house_rules.RULES_BY_ID["R2"]
    ctx = ReplyContext(origin=house_rules.MODEL)
    assert rule.output_check(said, ctx)
    assert rule.repair(said, ctx) == repaired
    assert not rule.output_check(repaired, ctx)
