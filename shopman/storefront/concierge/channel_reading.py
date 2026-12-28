"""A passagem entre a conversa e o site, lida pela regra local: só a queda quando a IA cai (OC-18).

Quem decide é o motor do framework, pelos atos ``ask_other_channel`` (ver ou seguir no site),
``ask_this_channel`` (seguir aqui, trazendo a sacola do site) e ``decline_other_channel`` (só recusa o
site). Estas palavras não decidem nada no meio do turno (regra 2 da reconstrução): são o leitor por regra,
a borda que a IA substitui quando está no ar, como as do pedido (``ports._cart_fields``).

- **O site** ("quero ver no site", "manda o link do cardápio"): pedido, nunca negação, problema no site
  ("o site não abre") nem acompanhamento de pedido ("cadê meu pedido do site?").
- **Aqui** ("traz a sacola pra cá", "prefiro pedir por aqui"): com a sacola nomeada, ou a fala que só diz o
  canal. "Traz 2 pães pra cá" é pedido de produto, não passagem.
- **Só recusar o site** ("não quero o site"): não traz nada; o motor diz onde a sacola está.
"""

from __future__ import annotations

import re

_NEGATION = re.compile(r"\b(nao|nem|sem|nunca)\b")
#: O site com problema é reclamação ou dúvida, não pedido de link.
_TROUBLE = re.compile(r"\b(erro|travou|travando|trava|caiu|bug|problema|fora do ar)\b")
#: Acompanhar pedido já feito: a consulta de pedido responde, com a página dele.
_TRACKING = re.compile(r"\b(acompanhar|acompanhamento|rastrear|cade|status)\b")
_SITE = re.compile(r"\bsite\b|\blink\b.*\b(cardapio|loja)\b|\b(cardapio|loja)\b.*\blink\b")
_SITE_ASK = re.compile(
    r"\b(ver|olhar|manda|mande|mandar|me manda|envia|envie|enviar|passa|passe|link|endereco|terminar|"
    r"finalizar|fechar|continuar|prefiro|quero|queria|abrir|acessar|comprar|pedir|qual|tem)\b"
)
_BRING_VERB = re.compile(r"\b(traz|traga|trazer|tras|traze|trazes|puxa|puxar)\b")
_BRING_OBJECT = re.compile(r"\b(sacola|carrinho|pra ca|para ca|aqui)\b")
#: A sacola nomeada: o campo ``cart`` do ``ask_this_channel`` ("traz a sacola", e não "prefiro pedir por aqui").
CART_WORDS = re.compile(r"\b(sacola|carrinho)\b")
_HERE_ASK = re.compile(
    r"\b(pedir|comprar|terminar|finalizar|fechar|continuar|fazer|seguir)\b.*"
    r"\b(por aqui|aqui mesmo|aqui na conversa|pelo whatsapp|pelo zap|por whatsapp|na conversa)\b"
)
#: As palavras de uma fala que só diz o canal ("não quero o site, prefiro pedir por aqui"):
#: fora delas, a fala pede mais alguma coisa, e os outros atos dela respondem.
_CHANNEL_ONLY_WORDS = frozenset({
    "nao", "quero", "queria", "o", "a", "os", "as", "site", "prefiro", "pelo", "pela", "por", "aqui", "mesmo",
    "eu", "vou", "melhor", "so", "pode", "ser", "no", "na", "de", "do", "da", "whatsapp", "zap", "conversa", "pedir",
    "comprar", "terminar", "finalizar", "fechar", "continuar", "fazer", "seguir", "e", "ok", "obrigado",
    "obrigada", "link", "nem", "precisa", "prefere", "gostaria", "acho", "fica", "ficar", "assim", "mais", "facil",
})
#: As palavras do fluxo de login no ManyChat (e a mensagem pronta da loja): não são desta porta.
_OTHER_DOORS = ("quero entrar no site", "#menu", "sacola que montei no site")


def _fold(text: str) -> str:
    from .house_rules import fold

    return fold(text)


def _other_door(folded: str) -> bool:
    return any(marker in folded for marker in _OTHER_DOORS)


def _negated(folded: str, match) -> bool:
    """A negação nas três palavras antes do verbo: "não traz a sacola", "não quero pedir por aqui"."""
    before = re.findall(r"[a-z]+", folded[: match.start()])[-3:]
    return any(_NEGATION.fullmatch(word) for word in before)


def asks_for_site(text: str) -> bool:
    """A cliente pede o site: ver no site, o link, terminar pelo site. Negação nunca é pedido."""
    folded = _fold(text)
    if not _SITE.search(folded) or _other_door(folded):
        return False
    if _NEGATION.search(folded) or _TROUBLE.search(folded) or _TRACKING.search(folded):
        return False
    return bool(_SITE_ASK.search(folded))


def asks_to_bring_here(text: str) -> bool:
    """A cliente quer pedir por aqui: "traz a sacola", "prefiro pedir por aqui". Negação nunca é pedido."""
    folded = _fold(text)
    if _other_door(folded):
        return False
    verb = _BRING_VERB.search(folded)
    if verb and _BRING_OBJECT.search(folded) and not _negated(folded, verb):
        return True
    here = _HERE_ASK.search(folded)
    return bool(here and not _negated(folded, here))


def only_about_the_channel(text: str) -> bool:
    """A fala só diz onde a cliente quer seguir ("prefiro pedir por aqui", "não quero o site")."""
    folded = _fold(text)
    words = re.findall(r"[a-z]+", folded)
    if not words or _other_door(folded) or any(word not in _CHANNEL_ONLY_WORDS for word in words):
        return False
    return bool(_HERE_ASK.search(folded) or (_NEGATION.search(folded) and "site" in words))


def names_the_cart(text: str) -> bool:
    """A fala nomeia a sacola ("traz a sacola"): o campo ``cart`` do ``ask_this_channel``."""
    return bool(CART_WORDS.search(_fold(text)))


#: A casa inteira, sem produto nenhum: "me manda o cardápio", "o que vocês têm?", "quais são as opções?".
_MENU = re.compile(
    r"\bcardapio\b|\bmenu\b|\bo que (?:mais )?(?:e que )?(?:(?:a )?(?:voces|vcs|vc|voce|padaria|casa|loja) )?"
    r"(?:tem|teria|vende|vendem|serve|servem|faz|fazem)\b|\btem o que\b|"
    r"\bquais (?:sao )?(?:as |os )?(?:opcoes|produtos|itens)\b|\bque produtos\b"
)


def asks_for_the_menu(text: str) -> bool:
    folded = _fold(text)
    return bool(_MENU.search(folded)) and not (_other_door(folded) or _TROUBLE.search(folded)
                                               or _NEGATION.search(folded))


def channel_acts(text: str) -> list[dict]:
    """Os atos da passagem que a fala traz, pela regra local: ``[{"act", "fields"}]``, vazio quando nenhum.

    Seguir aqui vem antes do site ("não quero o site, prefiro pedir por aqui" é seguir aqui). Com produto na
    fala ("traz 2 pães pra cá"), sem a sacola nomeada, a passagem não é lida: é pedido.
    """
    alone = only_about_the_channel(text)
    cart = names_the_cart(text)
    if asks_to_bring_here(text) and (cart or alone):
        return [{"act": "ask_this_channel", "fields": {"cart": True} if cart else {}}]
    if alone:
        return [{"act": "decline_other_channel", "fields": {}}]
    if asks_for_site(text):
        return [{"act": "ask_other_channel", "fields": {}}]
    return []
