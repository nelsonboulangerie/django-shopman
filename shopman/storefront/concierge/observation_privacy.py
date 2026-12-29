"""Redação local e determinística antes de persistir captura passiva."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass

from shopman.shop.telemetry_redaction import REDACTED, redact_text


@dataclass(frozen=True)
class RedactedObservation:
    text: str
    categories: tuple[str, ...]


#: O que o dono lê no lugar do contato. O boundary de telemetria (logs, Sentry) segue com
#: ``[email]`` e ``[phone]``; na fala de cliente que aparece em tela, tudo em português.
PHONE_PLACEHOLDER = "[telefone omitido]"
EMAIL_PLACEHOLDER = "[e-mail omitido]"
CARD_PLACEHOLDER = "[número identificador omitido]"

# O boundary canônico remove contatos e segredos comuns. Aqui ficam somente
# formas próprias de fala comercial que precisam ser omitidas do corpus.
_DOMAIN_PATTERNS = (
    (
        "cpf",
        re.compile(r"(?<!\d)\d{3}[.\s-]?\d{3}[.\s-]?\d{3}[-.\s]?\d{2}(?!\d)"),
        "[documento omitido]",
    ),
    (
        # Telefone com o DDD entre parênteses ("(11) 98765-4321", "+55 (43) 3025-1234"): o
        # boundary de telemetria começa no primeiro dígito e deixava o "(" para trás.
        "phone",
        re.compile(r"(?:\+?\d{2}\s*)?\(\s*\d{2}\s*\)\s*\d{4,5}[\s.-]?\d{4}(?!\d)"),
        PHONE_PLACEHOLDER,
    ),
    (
        "numeric_identifier",
        re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
        CARD_PLACEHOLDER,
    ),
    (
        "financial",
        re.compile(
            r"\b(?:pix|cart[aã]o|senha|password)\s*(?:é|e|:|=)?\s*[^,;.!?\n]+",
            re.IGNORECASE,
        ),
        "[dado financeiro ou segredo omitido]",
    ),
    (
        "address",
        re.compile(
            r"\b(?:rua|r\.|avenida|av\.|alameda|travessa|rodovia)\s+[^,;.!?\n]+(?:,\s*\d+[\w/-]*)?",
            re.IGNORECASE,
        ),
        "[endereço omitido]",
    ),
    (
        "order_reference",
        re.compile(r"\b(?:pedido|order)\s*(?:n[ºo°.]*)?\s*[:#-]?\s*[A-Z0-9-]{4,}\b", re.IGNORECASE),
        "[pedido omitido]",
    ),
    (
        "health",
        re.compile(
            r"\b(?:tenho|estou com|diagn[oó]stico de)\s+(?:diabetes|c[aâ]ncer|hiv|aids|depress[aã]o|ansiedade|doen[cç]a\s+[^,;.!?\n]+)",
            re.IGNORECASE,
        ),
        "[condição de saúde omitida]",
    ),
    (
        "health",
        re.compile(r"\b(?:al[eé]rgic[oa]s?|alergia)\s+(?:a|de)?\s*[^,;.!?\n]+", re.IGNORECASE),
        "[alergia: detalhe omitido]",
    ),
    (
        "sensitive_belief",
        re.compile(
            r"\b(?:minha religi[aã]o|sou (?:cat[oó]lic[oa]|evang[eé]lic[oa]|judeu|judia|mu[cç]ulman[oa])|meu voto|sou filiad[oa])\b[^,;.!?\n]*",
            re.IGNORECASE,
        ),
        "[dado sensível omitido]",
    ),
    (
        "minor",
        re.compile(r"\b(?:meu|minha)\s+(?:filh[oa]|crian[cç]a)\s+(?:de\s+)?\d{1,2}\s+anos\b", re.IGNORECASE),
        "[referência a menor omitida]",
    ),
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

# ── Cartão ────────────────────────────────────────────────────────────
#
# Começa num grupo de quatro ou mais dígitos com início de bandeira, soma de 13 a 19 dígitos em
# grupos inteiros e passa na conta do dígito verificador (Luhn). Entre os grupos vale qualquer
# sinal que não seja letra nem dígito, até três. Na dúvida, esconder vale mais que mostrar.

#: Visa 4; Mastercard 5 e 2221 a 2720; Elo 4, 5 e 6; Hipercard 6 e 38; Amex 34 e 37; Diners 30, 36, 38 e
#: 39; JCB 35; vale-refeição 5 e 6. Nenhuma bandeira usa 31, 32 e 33, que abrem telefone fixo. Data abre
#: com um ou dois dígitos, ano com 19 ou 20, e celular com o DDD ou 9.
_CARD_BRAND = re.compile(r"3[04-9]|[4-6]|222[1-9]|22[3-9]|2[3-6]|27[01]|2720")
#: O primeiro grupo. A segunda metade de um telefone ("99999-4111", "3322-4111") não abre cartão.
_CARD_OPENING = re.compile(r"(?<!9\d{4}-)(?<!3[1-3]\d\d-)(?<!\d)\d{4,}")
_DIGIT_GROUP = re.compile(r"[\W_]{0,3}(\d+)")
#: O que as formas de número da casa aceitam no meio ("(43) 3322-1100", "4111 1111").
_NUMBER_SIGN = re.compile(r"[\d\s().+-]")


def _passes_luhn(digits: str) -> bool:
    doubled = (int(digit) * 2 for digit in digits[-2::-2])
    return (sum(map(int, digits[-1::-2])) + sum(n - 9 if n > 9 else n for n in doubled)) % 10 == 0


def _card_end(text: str, start: int) -> int:
    """Onde termina o cartão que começa em ``start``, no trecho mais longo que fecha a conta; 0 se não é cartão."""
    digits, end = "", 0
    group = _DIGIT_GROUP.match(text, start)
    while group and len(digits) + len(group[1]) <= 19:
        digits += "".join(str(int(digit)) for digit in group[1])
        if len(digits) >= 13 and _passes_luhn(digits):
            end = group.end()
        group = _DIGIT_GROUP.match(text, group.end())
    return end if _CARD_BRAND.match(digits) else 0


def _redact_cards(text: str) -> str:
    """Apaga cada cartão, com os números colados nele por espaço, ponto ou hífen (validade, código)."""
    kept, done = "", 0
    for opening in _CARD_OPENING.finditer(text):
        start, end = opening.start(), _card_end(text, opening.start())
        if end <= done:
            continue
        while start > done and _NUMBER_SIGN.match(text[start - 1]):
            start -= 1
        while end < len(text) and _NUMBER_SIGN.match(text[end]):
            end += 1
        start += len(text[start:end]) - len(text[start:end].lstrip(" \n.-)"))
        end -= len(text[start:end]) - len(text[start:end].rstrip(" \n.-("))
        kept += text[done:max(start, done)] + (CARD_PLACEHOLDER if start >= done else "")
        done = end
    return kept + text[done:]


# ── Nome ──────────────────────────────────────────────────────────────
#
# Duas redes (WP-03 do plano da Concierge). A primeira é o padrão de quem se
# apresenta ("aqui é a Maria Souza", "meu nome é", "sou a", assinatura no fim).
# A segunda são os nomes que a casa já conhece da conversa (``customer_name``):
# pegam "Maria aqui" e o nome solto, que padrão nenhum pega sem apagar produto.
# A categoria ``name`` fica FORA do ``_DOMAIN_PATTERNS``: o cartão da equipe
# (``triage._redacted``) continua lendo o nome.

NAME_PLACEHOLDER = "[nome omitido]"
_UPPER = "A-ZÀ-ÖØ-Þ"
_LOWER = "a-zß-öø-ÿ"
_CAPITALIZED = rf"[{_UPPER}][{_LOWER}]+"
_ANY_WORD = rf"[{_UPPER}{_LOWER}]{{2,}}"
#: Sobrenomes: palavra com maiúscula, com "da/de/do/dos/das" no meio.
_SURNAMES = rf"(?:\s+(?:(?:d[aeo]s?)\s+)?{_CAPITALIZED}){{0,3}}"
_NAME_PATTERNS = (
    # "meu nome é maria", "me chamo Maria": gatilho forte, aceita minúscula.
    re.compile(
        rf"(?i:\b(?:meu\s+nome\s+(?:é|e)|me\s+chamo))\s+(?:(?i:[ao])\s+)?{_ANY_WORD}{_SURNAMES}"
    ),
    # "aqui é a Maria", "sou a Maria Souza", "fala o João": gatilho fraco, só com maiúscula,
    # para "sou alérgica", "aqui é a padaria?" e "sou cliente" não perderem o sentido.
    re.compile(
        rf"(?i:\b(?:aqui\s+(?:é|e)|sou|fala|quem\s+fala\s+(?:é|e)))\s+(?:(?i:[ao])\s+)?{_CAPITALIZED}{_SURNAMES}"
    ),
    # Assinatura no fim: "obrigada, Maria Souza", "att. Maria", "- Maria".
    re.compile(
        rf"(?:(?i:\b(?:obrigad[ao]|grat[ao]|att|atenciosamente|abs|abra[cç]os|bjs|beijos))[.,!]?\s*,?|\s[-–]\s*)"
        rf"\s*{_CAPITALIZED}{_SURNAMES}\s*[.!]*\s*$"
    ),
)
_NAME_LEAD = re.compile(
    r"^(?i:(?:meu\s+nome\s+(?:é|e)|me\s+chamo|aqui\s+(?:é|e)|quem\s+fala\s+(?:é|e)|sou|fala"
    r"|obrigad[ao]|grat[ao]|att|atenciosamente|abs|abra[cç]os|bjs|beijos)[.,!]?\s*,?\s*(?:[ao]\s+)?|\s[-–]\s*)"
)
#: Palavra de produto da casa antes do nome conhecido: "pão Maria", "bolo Helena"
#: são produto, e o nome do cliente não apaga o catálogo.
_PRODUCT_NOUNS = frozenset({
    "pão", "pao", "pães", "paes", "bolo", "bolos", "torta", "tortas", "broa", "broas", "biscoito",
    "biscoitos", "rosca", "roscas", "sonho", "sonhos", "doce", "doces", "café", "cafe", "croissant",
    "brioche", "baguete", "sanduíche", "sanduiche", "salada", "quiche", "cookie", "cookies", "geleia",
    "queijo", "chá", "cha", "suco", "pudim", "mousse", "tartelete", "panetone", "focaccia", "ciabatta",
})
_NAME_CONNECTORS = frozenset({"da", "de", "do", "das", "dos", "e"})

_known_names: ContextVar[tuple[str, ...]] = ContextVar("concierge_known_names", default=())


def bind_known_names(*names: str) -> Token:
    """Os nomes que a casa conhece desta conversa passam a sair de todo texto redigido.

    ``service.run_turn`` liga com o ``customer_name`` da conversa no começo do turno e
    solta no fim (``release_known_names``): o Jev (``triage.jev_scores``) e a leitura de
    partes recebem a fala sem o nome, sem que a triagem precise saber dele.
    """
    return _known_names.set(tuple(name for name in names if str(name or "").strip()))


def release_known_names(token: Token) -> None:
    _known_names.reset(token)


@contextmanager
def known_names(*names: str) -> Iterator[None]:
    """``bind_known_names`` num bloco ``with``."""
    token = bind_known_names(*names)
    try:
        yield
    finally:
        release_known_names(token)


def _name_tokens(names: Iterable[str]) -> list[str]:
    """O nome inteiro primeiro, depois cada palavra de três letras ou mais."""
    full: list[str] = []
    words: list[str] = []
    for name in names:
        clean = " ".join(str(name or "").split())
        if not clean:
            continue
        if " " in clean:
            full.append(clean)
        for word in clean.split(" "):
            if len(word) >= 3 and word.casefold() not in _NAME_CONNECTORS and not any(c.isdigit() for c in word):
                words.append(word)
    unique = list(dict.fromkeys([*sorted(full, key=len, reverse=True), *sorted(words, key=len, reverse=True)]))
    return unique


def _redact_known_names(text: str, names: Iterable[str]) -> tuple[str, int]:
    total = 0
    for token in _name_tokens(names):
        source = text
        pattern = re.compile(rf"(?<![\w])({re.escape(token)})(?![\w])", re.IGNORECASE)

        def _replace(match: re.Match, source: str = source) -> str:
            before = source[: match.start()].rstrip().rsplit(" ", 1)[-1].casefold()
            if before in _PRODUCT_NOUNS:
                return match.group(0)
            return NAME_PLACEHOLDER

        text = pattern.sub(_replace, source)
        if text != source:
            total += 1
    return text, total


def _redact_name_patterns(text: str) -> tuple[str, int]:
    total = 0
    for pattern in _NAME_PATTERNS:
        def _replace(match: re.Match) -> str:
            lead = _NAME_LEAD.match(match.group(0))
            kept = match.group(0)[: lead.end()] if lead else ""
            return f"{kept}{NAME_PLACEHOLDER}"

        text, count = pattern.subn(_replace, text)
        total += count
    return text, total


def redact_observation_text(value: str, *, names: Iterable[str] = ()) -> RedactedObservation:
    """Remove identificadores e categorias sensíveis sem rede ou IA.

    ``names``: nomes conhecidos da conversa (o ``customer_name``), somados aos do
    bloco ``known_names`` em curso.
    """
    text = value
    found: list[str] = []
    text, patterned = _redact_name_patterns(text)
    text, named = _redact_known_names(text, [*names, *_known_names.get()])
    if named or patterned:
        found.append("name")
    # Antes das outras formas: o CPF e o telefone comeriam um pedaço do cartão e deixariam o resto.
    without_cards = _redact_cards(text)
    if without_cards != text:
        text = without_cards
        found.append("numeric_identifier")
    for category, pattern, replacement in _DOMAIN_PATTERNS:
        text, count = pattern.subn(replacement, text)
        if count and category not in found:
            found.append(category)

    text = redact_text(text)
    for marker, category in (("[email]", "email"), ("[phone]", "phone"), (REDACTED, "secret")):
        if marker in text and category not in found:
            found.append(category)
    text = text.replace("[email]", EMAIL_PLACEHOLDER).replace("[phone]", PHONE_PLACEHOLDER)
    text, url_count = _URL_RE.subn("[link omitido]", text)
    if url_count and "url" not in found:
        found.append("url")
    return RedactedObservation(text=" ".join(text.split()), categories=tuple(found))
