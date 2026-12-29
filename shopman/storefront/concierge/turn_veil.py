"""O que a IA lê da conversa: a fala dele sem o que é pessoal. O que ele escreveu, a loja lê da fala original.

Três regras (``docs/frentes/DEV-2026-1811.md``). O segredo se conta: doze algarismos sem letra no meio, e a mensagem sai inteira. O resto sai em pedaços,
numa passada só e em ordem fixa (``_pieces``): o que um tomou nenhum outro lê, na fala dele e no texto da casa. Na dúvida, some e não volta: a loja pergunta.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from shopman.utils.documents import is_valid_tax_id

from shopman.shop import telemetry_redaction as telemetry
from shopman.storefront.concierge import observation_privacy as privacy

SECRET = "[mensagem não lida: falava de senha, número de cartão ou código]"  # no lugar da mensagem que falava de segredo; a IA também o lê
SECRET_SAID = "Por segurança, não leio mensagem que fala de senha, número de cartão ou código longo. Pode escrever de novo só o pedido, sem esse dado?"
ADDRESS, NAME, PHONE, EMAIL, DOCUMENT = "[endereço omitido]", privacy.NAME_PLACEHOLDER, privacy.PHONE_PLACEHOLDER, privacy.EMAIL_PLACEHOLDER, "[documento omitido]"
KNOWN = "[dado omitido]"  # no texto da casa, o que ela sabe dele: não é marca de fala nenhuma, e repetida a loja recusa
LINK, ORDER, ALLERGY, MONEY, SHOWN = "[link omitido]", "[pedido omitido]", "[alergia: detalhe omitido]", "[dado financeiro ou segredo omitido]", ""  # ``SHOWN``: a IA lê
_DOMAIN = {mark: form for _, form, mark in privacy._DOMAIN_PATTERNS}
_GONE = {mark: _DOMAIN[mark] for mark in ("[dado sensível omitido]", "[referência a menor omitida]", "[condição de saúde omitida]")}  # somem sem volta; a alergia volta: a cozinha precisa dela
MARK = re.compile("|".join(map(re.escape, dict.fromkeys([*_DOMAIN, NAME, EMAIL, "[document]", LINK, telemetry.REDACTED]))))  # todas

_S, _N = r"(?:[^\w\n;]|_){0,3}", r"(?<!\d)(?<!\d[/:])"  # entre dois algarismos do mesmo número; ``;`` fica no lugar do pedaço já tomado. E onde um número começa
_ROAD = r"\b(?:(?:rua|r\.|avenida|av\.?|alameda|travessa|rodovia)\s|(?:r|al|p[çc]a|pra[çc]a|estrada|viela)\.?\s(?=\s*[^\W\d][^,;.!?\n]*,?\s*\d))"
_STOP = rf"[\s:()–-]+{_ROAD}|(?:(?<=\d)|(?<=\d[a-z]))[\s:()–-]+(?:hoje|amanh[ãa]|[àa]s|at[ée]|dia|para|pra|mas|quero|pag[oa]r?|no\s+(?:pix|cart[ãa]o)|cep|obrig\w+|e(?!\s*\d))\b"  # depois do número da casa, é outra coisa
_PLACE = rf"(?:(?!{_STOP})[^,;.!?\n])+(?:,\s*\d[\w/-]*(?:[.,:]\d[\w/-]*)*)?"  # com a vírgula, some tudo o que encosta no número
_NEAR = r"\b(?:(?!quer|dia\b|entreg)[^\d,;.!?\n]){0,25}[\W_]*(?!\d+\s*reais\b|\d{1,3}\s*x?\s*[^\W\d_]{2,}|\d+,\d\d(?![\W_]*\d)|\d\d?/\d\d?(?![\d/]))\d(?:[\W_]{0,3}\d)"  # algarismos perto da palavra, sem ser preço, dia nem quantidade
_FORMS = {kind: [(mark, form if isinstance(form, re.Pattern) else re.compile(form.removeprefix("(?i)"), re.I)) for mark, form in forms] for kind, forms in {
    # O que a loja procura, na ordem em que toma. Com grupo na forma, o pedaço é o grupo.
    "link": [(LINK, r"(?:https?://|\bwww\.)(?:[^\s;,]|,(?=[\d-]))+")], "email": [(EMAIL, telemetry._EMAIL_RE)],
    "order": [(ORDER, r"\b(?:pedido|order)\s*(?:n[ºo°.]*)?\s*[:#-]?\s*(?=[A-Z-]*\d)[A-Z0-9-]{4,}\b")],
    "shown": [(SHOWN, r"\b[A-Z]{2,12}-\d{6}-[A-Z0-9]{1,8}\b"), (SHOWN, r"(?<![\d:/.-])(?:\d{4}-\d\d-\d\d|(?:0?[1-9]|[12]\d|3[01])/(?:0?[1-9]|1[0-2])/(?:\d{4}|\d\d)"
                                                                r"|(?:[01]?\d|2[0-3])(?::[0-5]\d|h(?:[0-5]\d)?\b))(?!\d|[:/]\d|-\d{3})")],
    "number": [(PHONE, r"(?<!\d)\d{5}-\d{3}(?!\d)"),  # o CEP
               (PHONE, rf"{_N}(?:(?:\+?55{_S})?\(?0?[1-9]\d{_S}9|\(?0?[1-9]\d{_S}(?=[2-5])|\+55{_S}\(?[1-9]\d{_S}|9){_S}\d{{4}}{_S}\d{{4}}(?!\d|{_S}\d{{4}}(?!\d))"),
               (DOCUMENT, telemetry._DOCUMENT_RE), (DOCUMENT, rf"{_N}\d{{3}}(?:{_S}(?<!\d)\d{{3}}){{2}}{_S}(?<!\d)\d{{2}}(?!\d)"), (PHONE, rf"{_N}\d{{5}}{_S}\d{{3}}(?!\d)")],
    "place": [(ADDRESS, rf"{_ROAD}\s*{_PLACE}"), (ADDRESS, rf"\b(?:endere[cç]o|address)\s*[:=]\s*({_PLACE})")],
    "name": [(NAME, form) for form in privacy._NAME_PATTERNS],
    "rest": [(ALLERGY, _DOMAIN[ALLERGY]), *_GONE.items(), (MONEY, r"\b(?:meu|minha|chave)\s+(?:d[eo]\s+)?pix\b\s*(?:(?:é|e|:|=)\s)?([^,;.!?\n]+)"),
             (MONEY, r"\b(?:pix|cart[aã]o)\b(?![\s(]*(?:e|ou|hoje|agora|ent[ãa]o|amanh[ãa]|dia|[àa]s|na|no|para|pra|quando|mesmo|quero|pago)\b)[ \t]*(?:(?:é|:|=)\s)?([^,;.!?\n]+)"),
             (telemetry.REDACTED, telemetry._PERSONAL_ASSIGNMENT_RE.pattern.replace("(customer", "(?:customer", 1).replace("[^,;]+", "([^,;]+)"))],
    "plain": [(SHOWN, r"(?<!\d)\d{5}-?\d{3}(?!\d)"), (SHOWN, r"(?<![\d/])[0-3]?\d/[01]?\d(?![\d/])")],  # um CEP, e o dia
    "loose": [(PHONE, rf"{_N}{telemetry._PHONE_RE.pattern}"), (PHONE, rf"{_N}(?=[\d\W_]*\d{{4}})\d(?:{_S}\d){{7,}}")],
    "secret": [(SECRET, r"\b(?:senha|password|cvv|cvc|c[óo]digo\s+de\s+seguran[çc]a)\b"), (SECRET, r"(?=[\w+=~/-]*\d)(?=[\w+=~/-]*[a-z])[\w+=~/-]{20,}|[^\s;]{40,}"),
               (SECRET, telemetry._BEARER_RE), (SECRET, telemetry._SECRET_ASSIGNMENT_RE)],
    "near": [(SECRET, rf"\bcart[ãa]o{_NEAR}{{2}}"), (SECRET, rf"\b(?:code|c[óo]digo(?!\s+postal)|otp|pin|token){_NEAR}{{3}}")]}.items()}
_BUY = re.compile(r"[\s,]*(?:\be\s+)?(?<!\d)\d{1,3}\s*x?\s*([^\W\d_]{4,})", re.I)


def _fold(text: str) -> str:  # sem acento e em minúsculas, letra por letra: a posição não muda
    return "".join(unicodedata.normalize("NFD", char)[0] for char in text).lower()


def _any(values: Iterable[str]) -> re.Pattern:
    """Acha qualquer destes textos no texto dobrado, com o que houver entre as palavras; o maior primeiro."""
    each = [r"[\W_]+".join(re.findall(r"[^\W_]+", _fold(value))) for value in sorted(values, key=len, reverse=True)]
    return re.compile(rf"(?<![^\W_])(?:{'|'.join(filter(None, each)) or '(?!)'})(?![^\W_])")


def _buys(text: str, start: int, end: int) -> int:
    """Onde começa, até ``end``, o primeiro item com a quantidade ("e 2 croissants"), que nenhum pedaço engole; ``end``, se não há."""
    from .effect_site import _product_words

    return next((m.start() for m in _BUY.finditer(text, start) if m.start() < end and {word := _fold(m[1]), word.rstrip("s")} & _product_words()), end)


def _pieces(text: str, kinds: str, names: Iterable[str] = (), told: Iterable[str] = ()) -> tuple[list[tuple[int, int, str]], str]:
    """Os pedaços ``(começo, fim, marca)`` na ordem do texto, e o texto com ``;`` no lugar deles. ``names``: de gente; ``told``: o que a casa sabe dele."""
    forms = {**_FORMS, "people": [(NAME, _any(privacy._name_tokens([*names, *privacy._known_names.get()])))], "told": [(KNOWN, _any(told))]}
    left, found = text, []
    for kind, (mark, form) in ((name, each) for name in kinds.split() for each in forms[name]):
        at = 0
        while m := form.search(_fold(left) if kind in ("people", "told") else left, at):
            start, end = m.span(form.groups)
            start += lead.end() if kind == "name" and (lead := privacy._NAME_LEAD.match(m[0])) else 0
            end = start + len(re.sub(r"(?:[\s:=,(-]|\s(?:e|mas))+$", "", left[start:_buys(left, start, end)]))
            start += len(left[start:end]) - len(left[start:end].lstrip(" \t\n:=,"))
            at = max(end, m.start() + 1)
            product = mark == NAME and left[:start].rstrip().rsplit(" ", 1)[-1].casefold() in privacy._PRODUCT_NOUNS  # "pão Maria"
            if not product and re.search(r"\w{3}|\d" if mark == MONEY else r"\w", left[start:end]):
                found.append((start, end, mark))
                left = left[:start] + ";" * (end - start) + left[end:]
    return sorted(found), left


def secret(text: str) -> bool:
    """Fala de senha, de cartão ou de código: sai inteira. Doze algarismos sem letra no meio só passam se são telefone, documento que confere, CEP e dia."""
    for run in re.findall(r"\d(?:[\W_]*\d){11,}", _pieces(text, "link shown")[1]):
        for n, (mark, form) in enumerate([*_FORMS["plain"], *_FORMS["number"][1:-1]]):
            run = form.sub(lambda m, mark=mark: ";" if mark != DOCUMENT or is_valid_tax_id(re.sub(r"\D", "", m[0])) else m[0], run, count=not n)
        if len(re.findall(r"\d", run)) > 5:  # sobrou mais que o número da casa ou o do pedido
            return True
    return SECRET in (mark for *_, mark in _pieces(text, "link email shown secret order number place near")[0])


def read(text: str, names: Iterable[str] = (), answer: bool = False) -> tuple[str, list[tuple[str, str | None]], list[tuple[str, str]]]:
    """A mensagem como a IA a lê; cada marca com o que a loja lê no lugar dela, ou ``None`` (sem volta, ou em dúvida); e tudo o que
    se escondeu. ``answer``: é a resposta à pergunta do endereço, que some inteira (``masked_for_reading``) e a loja lê por ``address_of``."""
    from .effect_site import address_of, masked_for_reading

    shown = masked_for_reading(text) if answer else text
    ours = [(m.start(), m.end(), m[0]) for m in MARK.finditer(shown)]  # a da resposta, ou a que ele mesmo escreveu
    told = address_of(text) if answer and len(ours) == 1 and not MARK.search(text) else ""
    found, left = _pieces(MARK.sub(lambda m: ";" * len(m[0]), shown), "link email order shown number place name people rest loose", names)
    seen, at, marks, hidden = "", 0, [], []
    for start, end, mark in sorted([*ours, *(each for each in found if each[2] != SHOWN)]):
        piece = shown[start:end] if (start, end, mark) not in ours else told
        value = piece or None if piece == told or not _unsure(mark, piece, shown[:start], left[:start], left[end:]) else None
        seen, at = seen + shown[at:start] + mark, end
        marks, hidden = [*marks, (mark, value)], [*hidden, (mark, piece)]
    return " ".join((seen + shown[at:]).split()), marks, hidden


def _unsure(mark: str, piece: str, said: str, before: str, after: str) -> bool:
    """O pedaço não volta: a loja não sabe onde ele acaba (encosta em outro número, ou tem outra coisa dentro), ou leva o que some sem volta."""
    return bool(re.search(r"\d[,.]$", before) and piece[0].isdigit() or re.search(r"\d\w?$", piece) and re.match(r"[^\w;]*\d", after) and _buys(after, 0, 1)
                or mark == ADDRESS and re.search(r"(?i)\d\w?\s*[^\w/-][\W_]*(?:(?:e|ou)\s+)?\d|\b(?:hoje|amanh[ãa])\b", piece)
                or mark == PHONE and ("," in piece or len(re.sub(r"\D", "", piece)) > 13 or re.search(rf"(?i){_ROAD}[^\d,;.!?\n]*$", said))  # "Rua X 71 999123456": DDD ou casa?
                or any(form.search(piece) for form in _GONE.values()))


class Veil:
    """``known`` se guarda entre uma mensagem e outra: as respostas de endereço, para seguirem escondidas. ``house``: o que a casa sabe dele, ``(tipo, valor)``."""

    def __init__(self, known: dict[str, str] | None = None, house: Iterable[tuple[str, str]] = ()) -> None:
        self.known, self.fixed = dict(known or {}), ""  # ``fixed``: o texto fixo da casa, que a IA lê sempre
        self.house = [(kind, value) for kind, value in house if len(value) > 2]
        self.marks: list[list[tuple[str, str | None]]] = []  # de cada mensagem, na ordem
        self.hidden: list[tuple[str, str]] = []  # tudo o que ele escreveu e a IA não leu, até o que ficou em dúvida

    def said(self, texts: Iterable[str]) -> list[str]:
        """As falas dele como a loja as recebe: idênticas, menos as que falam de segredo."""
        return [SECRET if secret(text) else text for text in (str(each or "").replace("\0", " ") for each in texts)]

    def _read(self, text: str, answer: bool = False) -> tuple[str, list[tuple[str, str | None]], list[tuple[str, str]]]:
        return (text, [], []) if text == SECRET else read(text, [value for kind, value in self.house if kind == "nome"], answer)

    def hide_talk(self, texts: Iterable[str], *, awaiting_address: bool = False) -> list[str]:
        """As falas do cliente, em ordem, como a IA as lê. ``awaiting_address``: a última responde à pergunta do endereço."""
        said = self.said(texts)
        if awaiting_address and said and said[-1] not in (SECRET, *self.known.values()):
            self.known[f"resposta {len(self.known) + 1}"] = said[-1]
        answers = {value for ref, value in self.known.items() if ref.startswith("resposta ")}
        found = [self._read(text, text in answers) for text in said]
        self.marks, self.hidden = [marks for _, marks, _ in found], [each for *_, hidden in found for each in hidden]
        return [seen for seen, *_ in found]

    def hide(self, text: str) -> str:
        return self._read(*self.said([text]))[0]  # um texto avulso, como a IA o leria: as marcas da conversa seguem as mesmas

    def restore(self, text: str) -> str:
        """O que ele escreveu no lugar de cada marca: a desta mensagem, se é uma só; a de outra, se a conversa não tem dois diferentes. Senão, fica a marca."""
        def value(m: re.Match) -> str:
            each = [found for marks in self.marks if (found := [kept for mark, kept in marks if mark == m[0]])] or [[]]
            clear = len(each[-1]) == 1 and (m[0] in dict(self.marks[-1]) or len({" ".join((kept or "").split()) for found in each for kept in found}) == 1)
            return each[-1][0] or m[0] if clear else m[0]
        return MARK.sub(value, text)

    def cover(self, text: str) -> str:
        """O texto da casa como a IA o lê: sem o que a casa sabe dele nem o que ele contou escondido, sem rua, telefone, documento nem e-mail."""
        contact = [("nome" if mark == NAME else "", piece) for mark, piece in self.hidden if mark in (NAME, ADDRESS, PHONE, EMAIL, DOCUMENT) and len(piece.strip(" .,;:!?")) > 2]
        told = [value for kind, value in [*self.house, *contact] if kind != "nome" and (re.search(r"\d", value) or not _any([value]).search(_fold(self.fixed)))]  # "casa", que o texto fixo já diz, não é segredo dele
        for start, end, mark in reversed(_pieces(text, "link email shown number place people told loose", [value for kind, value in [*self.house, *contact] if kind == "nome"], told)[0]):
            text = text if mark in (SHOWN, LINK) else text[:start] + KNOWN + text[end:]
        return text


def for_team(text: str) -> str:
    """A fala como a equipe a lê no cartão: o que ele escreveu, sem segredo, documento nem contato."""
    if secret(text):
        return SECRET
    for start, end, mark in reversed(_pieces(text, "link email shown number place loose")[0]):
        text = text[:start] + {PHONE: "[telefone]", EMAIL: "[e-mail]", DOCUMENT: "[documento]"}.get(mark, text[start:end]) + text[end:]
    return " ".join(text.split())
