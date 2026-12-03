"""Ao cliente, item que não se vende agora diz SEMPRE "não está disponível agora".

Regra do dono, 02/12/2026, repetida porque se perdeu: na Concierge, na loja e no
iFood, o motivo (esgotado, pausado pela casa, fora do canal, fora da fornada) nunca
chega ao cliente. O operador continua vendo o motivo; a casa só não o conta. A
exceção que fica é a promessa com hora ("Disponível a partir das 15h"), que diz
QUANDO, não POR QUÊ. A Concierge tem trava própria
(``test_concierge_nao_disponivel_agora``); esta é a da loja e do iFood.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from shopman.shop.omotenashi import resolve_copy
from shopman.shop.services.cancel_reasons import OPERATOR_CANCEL_REASONS, cancel_reason
from shopman.storefront.api.availability import _badge_for
from shopman.storefront.api.surface import _skipped_reorder_items, _stock_reason

#: O motivo que o cliente nunca lê.
REASONS = re.compile(r"esgot|acab(ou|aram)|pausad|fora de venda|à venda|fora da fornada|sem estoque", re.IGNORECASE)
#: A frase do dono, no selo ("Não disponível agora") e na frase ("não está(ão) disponível(is) agora").
PHRASE = re.compile(r"não (está |estão )?disponíve(l|is) agora", re.IGNORECASE)


def _says_only_the_phrase(text: str) -> None:
    assert PHRASE.search(text), text
    assert not REASONS.search(text), text


def test_selo_da_disponibilidade_diz_a_frase_do_dono():
    assert _badge_for({"ok": False}) == ("Não disponível agora", "badge-unavailable")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "key,field",
    [
        ("AVAILABILITY_UNAVAILABLE", "title"),
        ("KINTSUGI_SHORTAGE_GENERIC", "title"),
        ("CART_CHECKOUT_BLOCK_UNAVAILABLE", "message"),
    ],
)
def test_frases_do_registro_nao_dizem_o_motivo(key, field):
    text = getattr(resolve_copy(key, moment="*", audience="*"), field)
    _says_only_the_phrase(text)


def test_recusa_da_sacola_sem_saldo_nao_diz_o_motivo():
    _says_only_the_phrase(_stock_reason(SimpleNamespace(is_planned=False, available_qty=0)))


def test_recompra_que_deixou_item_de_fora_nao_diz_o_motivo():
    (item,) = _skipped_reorder_items(["Croissant"])
    _says_only_the_phrase(item["reason"])


def test_cancelamento_por_falta_nao_conta_que_acabou():
    """O texto ao cliente sai na loja, no WhatsApp e no ``reason`` que vai ao iFood."""
    reason = cancel_reason("out_of_stock")
    assert reason is not None
    _says_only_the_phrase(reason.customer_text)
    # O operador continua vendo o motivo: o rótulo dele é outra coisa.
    assert reason.label == "Acabou um item"


def test_nenhum_texto_de_cancelamento_ao_cliente_diz_que_algo_acabou():
    for reason in OPERATOR_CANCEL_REASONS:
        assert not REASONS.search(reason.customer_text), (reason.key, reason.customer_text)
