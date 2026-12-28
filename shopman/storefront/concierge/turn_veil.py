"""O que é pessoal na conversa vira referência ("[endereço 1]"): a IA passa a referência, o código põe o original.

Só esconde o que é dado da pessoa. Forma de pagamento, dia, quantidade e o resto da fala seguem à vista. O que é segredo
(senha, cartão, código longo) some sem volta: nenhuma ação precisa dele.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from shopman.shop import telemetry_redaction as telemetry
from shopman.storefront.concierge import observation_privacy as privacy

REF = re.compile(r"\[([a-zà-ÿ-]+ \d+)\]")
SECRET = "[dado omitido]"
#: Onde o nome da rua acaba quando não há número nem vírgula: a frase seguiu.
_STOP = r"(?!\s+(?i:e|mas|que|pra|para|às|com|por|no|na|em|é)\b)"
_NAME = rf"(?:\d{{1,2}}\s+(?i:de)\s+)?(?:(?i:\b(?:prof|dra?|sen|gov|pres|cel|gen|des|eng|pe|st[oa]|cap|mal|alm|brig|ver|dep)\.)|{_STOP}[^\d,;.!?\n\[\]])+"
_NUMBER = r"(?i:n[ºo°.]{0,2}\s*|n[uú]mero\s*)?\d{1,5}[A-Za-z]?\b(?!-\d|[:/]|\s*(?i:h\b|horas?\b|reais\b))|(?i:s/n)"
_CEP = r"(?<!\d)\d{5}-?\d{3}(?!\d)"
_PIECE = r"\b(?i:ap(?:to|artamento)?\.?|sala|bloco|bl\.|casa|andar|conj(?:unto)?\.?|cj\.?|lote|quadra)\s*(?:\d+\w*|[A-Z])\b"
_STREET = rf"\b(?i:rua|r\.|avenida|av\.?|alameda|travessa|rodovia|estrada|praça)\s+{_NAME}(?:\s*,?\s*(?:{_NUMBER}))?"
_ORDER = re.compile(r"\b[A-Z]{2,12}-\d{6}-[A-Z0-9]+\b|(?<=pedido )(?=[A-Z0-9-]*\d)[A-Z0-9-]{4,}\b", re.I)
_BY_CATEGORY = {}
for _category, _pattern, _ in privacy._DOMAIN_PATTERNS:
    _BY_CATEGORY.setdefault(_category, []).append(_pattern)

#: Some sem volta.
_GONE = (
    re.compile(r"(?i)\b(?:senha|password|cvv)\s*(?:é|:|=)\s*\S+"), telemetry._BEARER_RE, telemetry._SECRET_ASSIGNMENT_RE,
    re.compile(r"(?<!\S)[^\s\[\]]{40,}"), *_BY_CATEGORY["numeric_identifier"])
#: Vira referência, na ordem em que se procura.
_KINDS: tuple[tuple[str, re.Pattern], ...] = (
    ("e-mail", telemetry._EMAIL_RE),
    ("endereço", re.compile(_STREET)),
    ("endereço", re.compile(r"(?<=endereço: )[^,;\n\[\]]+", re.I)),
    ("cep", re.compile(_CEP)),
    ("bairro", re.compile(r"(?<=(?i:bairro) )[A-ZÀ-Ý][\wà-ÿ]*(?:\s+[A-ZÀ-Ý][\wà-ÿ]*)*")),
    ("complemento", re.compile(_PIECE)),
    ("documento", telemetry._DOCUMENT_RE),
    *(("documento", p) for p in _BY_CATEGORY["cpf"]),
    *(("telefone", p) for p in _BY_CATEGORY["phone"]),
    ("telefone", telemetry._PHONE_RE),
    *(("saúde", p) for p in _BY_CATEGORY["health"]),
)
#: Some sem volta, com o nome do que era (nenhuma ação usa).
_SENSITIVE = tuple((p, "[dado sensível omitido]") for p in (*_BY_CATEGORY["sensitive_belief"], *_BY_CATEGORY["minor"]))
#: Resposta curta ao número que falta ("620", "nº 620 B", "é 1340", "s/n").
_BARE = re.compile(rf"(\s*(?:(?:\w{{1,2}}\s+)+(?=\d{{3}}))?)({_NUMBER})(\s*[.!]?\s*)")
_CLAUSE = re.compile(r"(\s*[,;!?\n]\s*)")


class Veil:
    """As referências de uma conversa. ``known`` é o que se guarda entre uma mensagem e outra."""

    def __init__(self, known: dict[str, str] | None = None, visible_orders: Iterable[str] = ()) -> None:
        self.known = dict(known or {})
        self.orders = {ref.upper() for ref in visible_orders}

    def _ref(self, kind: str, value: str) -> str:
        value = " ".join(value.split())
        for ref, kept in self.known.items():
            if ref.startswith(f"{kind} ") and kept.casefold() == value.casefold():
                return f"[{ref}]"
        ref = f"{kind} {1 + sum(1 for known in self.known if known.startswith(f'{kind} '))}"
        self.known[ref] = value
        return f"[{ref}]"

    def _swap(self, kind: str) -> Callable[[re.Match], str]:
        return lambda m: m[0].replace(m[0].strip(" ,"), self._ref(kind, m[0].strip(" ,")), 1)

    def hide(self, text: str, *, awaiting_address: bool = False) -> str:
        """O texto como a IA o lê. ``awaiting_address``: a casa espera um pedaço do endereço, e um número só é ele."""
        text = privacy._URL_RE.sub(self._swap("link"), str(text or ""))
        for pattern in _GONE:
            text = pattern.sub(SECRET, text)
        text = _ORDER.sub(lambda m: m[0] if m[0].upper() in self.orders else self._ref("pedido", m[0]), text)
        pieces = {kept.casefold() for ref, kept in self.known.items() if ref.startswith("número ")}
        bare = lambda m: m[1] + self._ref("número", m[2]) + m[3] if awaiting_address or m[2].casefold() in pieces else m[0]  # noqa: E731
        text = "".join(bare(m) if (m := _BARE.fullmatch(part)) else part for part in _CLAUSE.split(text))
        for kind, pattern in _KINDS:
            text = pattern.sub(self._swap(kind), text)
        for pattern, label in _SENSITIVE:
            text = pattern.sub(label, text)
        return self._names(text)

    def _names(self, text: str) -> str:
        def said(match: re.Match) -> str:
            lead = privacy._NAME_LEAD.match(match.group(0))
            kept = match.group(0)[:lead.end()] if lead else ""
            return kept + self._ref("nome", match.group(0)[len(kept):].strip(" .!"))

        for pattern in privacy._NAME_PATTERNS:
            text = pattern.sub(said, text)
        for name in privacy._name_tokens(privacy._known_names.get()):
            text = re.sub(rf"(?<![\w\[]){re.escape(name)}(?!\w)", lambda m: m[0] if m.string[:m.start()].rstrip().rsplit(" ", 1)[-1].casefold()
                          in privacy._PRODUCT_NOUNS else self._ref("nome", m[0]), text, flags=re.I)
        return text

    def restore(self, text: str) -> str:
        """O original no lugar de cada referência conhecida; a desconhecida fica como está."""
        return REF.sub(lambda m: self.known.get(m[1], m[0]), text)


def for_team(text: str) -> str:
    """A fala como a equipe a lê no cartão: o que ele escreveu, sem segredo, documento nem contato."""
    for pattern in _GONE:
        text = pattern.sub(SECRET, text)
    for kind, pattern in _KINDS:
        if kind in {"documento", "telefone", "e-mail"}:
            text = pattern.sub(f"[{kind}]", text)
    return " ".join(text.split())
