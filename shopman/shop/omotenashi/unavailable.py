"""Ao cliente, item que não se vende agora diz SEMPRE "não está disponível agora".

Regra do dono (02/12/2026, #3939): o motivo (esgotado, pausado pela casa, fora do
canal, fora da fornada) nunca chega ao cliente; o operador continua a vê-lo. A
regra mora aqui, num lugar só: o ``clean()`` da ``OmotenashiCopy`` a aplica ao
texto editado no Admin (#4217), e a trava
``shopman/storefront/tests/test_indisponivel_sem_motivo.py`` a aplica aos textos
do código.
"""

from __future__ import annotations

import re

#: O motivo que o cliente nunca lê.
REASONS = re.compile(r"esgot|acab(ou|aram)|pausad|fora de venda|à venda|fora da fornada|sem estoque", re.IGNORECASE)
#: A frase do dono, no selo ("Não disponível agora") e na frase ("não está(ão) disponível(is) agora").
PHRASE = re.compile(r"não (está |estão )?disponíve(l|is) agora", re.IGNORECASE)

#: As chaves da cópia que dizem ao cliente que um item não está disponível, e o
#: campo que a Loja mostra de cada uma (o selo, a folha da sacola, o checkout).
UNAVAILABLE_COPY_FIELDS = {
    "AVAILABILITY_UNAVAILABLE": "title",
    "KINTSUGI_SHORTAGE_GENERIC": "title",
    "CART_CHECKOUT_BLOCK_UNAVAILABLE": "message",
    # As frases da Conversa que dizem ao cliente que o item da casa não se vende
    # agora (#4229): a regra do dono vale para a copy editada no Admin como vale
    # para a Loja. São as cinco chaves da trava da Conversa
    # (``test_concierge_nao_disponivel_agora``), todas no campo ``message``.
    "CONCIERGE_ENGINE_ITEM_UNAVAILABLE": "message",
    "CONCIERGE_ENGINE_ITEM_NOT_FOR_SALE": "message",
    "CONCIERGE_NOT_FOR_SALE": "message",
    "CONCIERGE_ASKED_UNAVAILABLE": "message",
    "CONCIERGE_CART_UNAVAILABLE": "message",
}

#: Os títulos do selo e da folha: a frase do dono é o texto inteiro (#4237).
TITLE_COPY_KEYS = frozenset(key for key, field in UNAVAILABLE_COPY_FIELDS.items() if field == "title")

#: As chaves da Conversa: o nome do item vem antes da frase do dono, nada além.
ITEM_COPY_KEYS = frozenset(key for key in UNAVAILABLE_COPY_FIELDS if key.startswith("CONCIERGE_"))

#: A frase do dono sozinha no título; só maiúscula e pontuação variam (#4237).
PHRASE_ONLY = re.compile(
    r"[.!?,;:…\"'()\[\]-]*\s*não (?:está disponível|estão disponíveis|disponível) agora"
    r"\s*[.!?,;:…\"'()\[\]-]*\s*",
    re.IGNORECASE,
)

#: O nome do item na frente da frase da Conversa ("“{name}” não está...", "{item}: não está...").
ITEM_PREFIX = re.compile(r"^[\s\"'“”]*(?:\{item\}|\{name\})[\s\"'“”]*:?\s*")


def says_only_the_phrase(text: str) -> bool:
    """O texto diz a frase do dono e nenhum motivo."""
    return bool(PHRASE.search(text)) and not REASONS.search(text)


def is_only_the_phrase(text: str) -> bool:
    """O título é a frase do dono inteira, sem nada além (maiúscula e pontuação variam)."""
    return bool(PHRASE_ONLY.fullmatch(text))


def says_only_the_phrase_with_item(text: str) -> bool:
    """A mensagem da Conversa é o nome do item e a frase do dono, sem nada além.

    Reusa a validação do título (#4237): exige o nome do item, tira-o e confere
    que o resto é a frase inteira. Assim o motivo livre, fora da lista, também
    não passa (#4229), e a mensagem não fica sem dizer de que item se trata.
    """
    rest, replaced = ITEM_PREFIX.subn("", text, count=1)
    return replaced == 1 and is_only_the_phrase(rest.strip())
