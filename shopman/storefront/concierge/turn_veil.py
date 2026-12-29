"""O que a IA lê da conversa: a fala como a redação de hoje a deixa. O que ele escreveu, a loja lê da fala dele.

Uma regra só (``docs/frentes/DEV-2026-1811.md``): a IA vê o que ``redact_observation_text`` deixa ver, e a marca que ela repete ("[endereço omitido]")
vale o trecho exato que aquela redação escondeu naquela mensagem. Entre dois trechos a loja não escolhe: recusa e pergunta.
A fala só se parte no dia, na hora, em "pix" ou "cartão" sem valor e no número do próprio pedido, que ficam à vista; cada resto passa pela redação.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from shopman.shop import telemetry_redaction as telemetry
from shopman.storefront.concierge import address
from shopman.storefront.concierge import observation_privacy as privacy

#: O que fica no lugar da mensagem que falava de segredo. A IA também o lê.
SECRET = "[mensagem não lida: falava de senha, número de cartão ou código]"
#: O que a loja diz a quem a escreveu.
SECRET_SAID = "Por segurança, não leio mensagem que fala de senha, número de cartão ou código longo. Pode escrever de novo só o pedido, sem esse dado?"
ADDRESS = next(mark for category, _, mark in privacy._DOMAIN_PATTERNS if category == "address")
KNOWN = "[dado omitido]"  # no texto da casa, o que ela sabe dele: não é marca de fala nenhuma, e repetida a loja recusa
#: Some sem volta: crença, doença e menor de idade. A alergia volta: a cozinha precisa dela.
_GONE = {mark: form for category, form, mark in privacy._DOMAIN_PATTERNS if category in ("sensitive_belief", "minor") or mark == "[condição de saúde omitida]"}
_CONTACT = {privacy.NAME_PLACEHOLDER, ADDRESS, privacy.PHONE_PLACEHOLDER, privacy.EMAIL_PLACEHOLDER, "[documento omitido]", "[document]"}
MARK = re.compile("|".join(map(re.escape, [*(mark for _, _, mark in privacy._DOMAIN_PATTERNS), *sorted(_CONTACT), "[link omitido]", telemetry.REDACTED])))  # todas

#: A palavra completa e solta, sobre o texto sem acento: entre espaços ou pontuação de frase. Colada em ponto, "@", algarismo ou parêntese, não é.
_LOOSE, _ENDS = r"(?<![^\s,;!?])", r"(?=[\s,;!?]|\.(?:\s|$)|$)"
_CLOCK, _DAY = r"(?:[01]?\d|2[0-3])", r"(?:0?[1-9]|[12]\d|3[01])"
_HOUR = re.compile(rf"{_LOOSE}(?:(?:(?:as|pelas) )?{_CLOCK}(?: ?h(?:[0-5]\d|oras?)?|:[0-5]\d)|(?:as|pelas) {_CLOCK}(?! ?\d)){_ENDS}")
_DATE = re.compile(rf"{_LOOSE}(?:(?:depois de )?amanha|hoje|(?:segunda|terca|quarta|quinta|sexta)(?:[ -]feira)?|sabado|domingo|meio[ -]dia"
                   rf"|(?:dia )?{_DAY}/(?:0?[1-9]|1[0-2])(?:/\d{{2,4}})?|dia {_DAY}(?! ?\d)){_ENDS}")
#: O dia que é nome de rua não é dia: "Rua Sexta", "Rua Bela Quinta 45". Depois do número da rua, é.
_WEEKDAY = re.compile("segun|terc|quart|quint|sext|sab|domin")
_WAY = re.compile(r"(?:^|\W)(?:rua|r|avenida|av|alameda|travessa|rodovia|estrada|praca)\W+(?:d[aeo]s?\W+)?(?P<name>[^\d,;.!?\n]*)$")
_START, _STOP = re.compile(r"(?:^|[\s,;:=(\"'])$"), re.compile(r"$|[\s,;:!?)\"']|\.+(?:\s|$)")

_ORDER = r"\b[A-Za-z]{2,12}-\d{6}-[A-Za-z0-9]+\b"
#: Mensagem com qualquer destes sai inteira. O cartão pelo número: oito algarismos depois da palavra, três depois de "é", ou o tamanho de um cartão.
_SECRETS = (
    re.compile(r"\b(?:senha|password|cvv|cvc|c[óo]digo\s+de\s+seguran[çc]a)\b", re.I),
    re.compile(r"(?i)\bcart[ãa]o\b[^\d,;.!?\n]{0,40}(?:(?:\d[\s.-]{0,3}){8}|(?:\bé|:|=|n[úu]mero)\s*(?:\d[\s.-]{0,3}){3})"),
    re.compile(r"(?<!\d)\d{4}(?:[\s.-]{0,3}\d{4}){3}(?!\d)|(?<!\d)3\d{3}[\s.-]{0,3}(?:\d{6}[\s.-]{0,3}\d{4,5}|\d{4}[\s.-]{0,3}\d{4}[\s.-]{0,3}\d{2,3})(?!\d)|\d{14}"),
    re.compile(r"(?<!\S)(?!https?:)[^\s@]{40,}"), re.compile(rf"(?<!\S)(?!{_ORDER})(?=\S*[A-Za-z])(?=\S*\d)[\w+=~-]{{20,}}(?!\S)"),
    telemetry._BEARER_RE, telemetry._SECRET_ASSIGNMENT_RE, telemetry._SHORT_SECRET_TEXT_RE)


def _fold(text: str) -> str:
    """Sem acento e em minúsculas, letra por letra: a posição não muda."""
    return "".join(unicodedata.normalize("NFD", char)[0] for char in text).lower()


def secret(text: str) -> bool:
    """A mensagem fala de senha, de cartão pelo número ou de código longo: sai inteira."""
    return any(form.search(text) for form in _SECRETS)


def _words(text: str) -> list[tuple[int, int]]:
    """As únicas palavras que voltam à vista: o dia, a hora e, sem outro algarismo nem "@" na mensagem inteira, "pix" e "cartão"."""
    folded = _fold(text)
    paid = [] if re.search(r"[\d@]", _HOUR.sub(" ", folded)) else [m.span() for m in re.finditer(rf"{_LOOSE}(?:pix|cartao){_ENDS}", folded)]
    return sorted(paid + [m.span() for form in (_HOUR, _DATE) for m in form.finditer(folded)
                          if not (way := _WAY.search(folded[:m.start()])) or way["name"].strip() and not _WEEKDAY.match(m[0])])


def redacted(text: str, names: Iterable[str], answers: Iterable[tuple[int, int]] = ()) -> tuple[str, list[tuple[str, str | None]]]:
    """O que a redação de hoje deixa ver da mensagem inteira, e cada marca com o trecho exato que ela escondeu; ``None``, sem volta.

    ``answers``: os trechos que respondem à pergunta do endereço, que somem antes, inteiros, como hoje.

    Os passos são os dela, na ordem dela, e cada letra lembra de onde veio. Se o resultado não for idêntico ao dela, nenhuma marca volta.
    """
    said, raw = text, list(text)  # letra por letra; a primeira letra de uma marca leva o trecho inteiro
    names, answers = [*names, *privacy._known_names.get()], list(answers)
    words = [(start, end) for start, end in _words(said) if not any(start < last and end > first for first, last in answers)]
    for start, end in reversed(answers):
        raw[start:end] = [text[start:end], *[""] * (len(ADDRESS) - 1)]
        text = text[:start] + ADDRESS + text[end:]
    today = privacy.redact_observation_text(text, names=names).text

    def hide(form: re.Pattern, mark, lead=lambda m: 0) -> None:
        nonlocal text
        for m in reversed(list(form.finditer(text))):
            start, new = m.start() + lead(m), mark(m) if callable(mark) else mark
            if new and start < m.end():
                raw[start:m.end()] = ["".join(raw[start:m.end()]), *[""] * (len(new) - 1)]
                text = text[:start] + new + text[m.end():]

    for form in privacy._NAME_PATTERNS:
        hide(form, privacy.NAME_PLACEHOLDER, lambda m: found.end() if (found := privacy._NAME_LEAD.match(m[0])) else 0)
    for name in privacy._name_tokens(names):
        hide(re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I), lambda m: "" if _after_product(text[:m.start()]) else privacy.NAME_PLACEHOLDER)
    for _, form, mark in (*privacy._DOMAIN_PATTERNS, ("url", telemetry._URL_RE, lambda m: telemetry.strip_url_query(m[0]))):
        hide(form, mark)
    hide(telemetry._PERSONAL_ASSIGNMENT_RE, f"={telemetry.REDACTED}", lambda m: len(m[1]))  # "cpf: 123"
    hide(telemetry._EMAIL_RE, privacy.EMAIL_PLACEHOLDER)
    hide(telemetry._PHONE_RE, privacy.PHONE_PLACEHOLDER)
    hide(telemetry._DOCUMENT_RE, "[document]")
    hide(privacy._URL_RE, "[link omitido]")
    if " ".join(text.split()) != today:
        return today, [(m[0], None) for m in MARK.finditer(today)]
    read, marks, seen = "", [], 0
    for m in MARK.finditer(text):
        first = m.start() - (m[0] == telemetry.REDACTED)
        at = begun = len("".join(raw[:first]))
        end = at + len("".join(raw[first:m.end()]))
        read, seen, back = read + text[seen:m.start()], m.end(), m[0] not in _GONE and not any(form.search(said[at:end]) for form in _GONE.values())
        for start, stop in [*(word for word in words if at <= word[0] and word[1] <= end and m[0] != privacy.NAME_PLACEHOLDER), (end, end)]:  # do nome, nada volta
            hidden, value, shown = said[at:start], said[at:start].strip(" :=,;\n"), " "
            if re.search(r"\w", value):
                begins = at + hidden.index(value)
                whole = _START.search(said[:begins]) and _STOP.match(said, begins + len(value))  # cortado no meio de uma palavra, não é o dado dele
                marks.append((m[0], value if whole and back else None))
                shown = " " * (at > begun or hidden[:1].isspace()) + m[0] + " " * (start < stop or hidden[-1:].isspace())
            read, at = read + shown * (at < start) + said[start:stop], stop
    return " ".join((read + text[seen:]).split()), marks


def _after_product(before: str) -> bool:
    """O nome vem depois de um produto da casa ("pão Maria"): não é o nome dele."""
    return before.rstrip().rsplit(" ", 1)[-1].casefold() in privacy._PRODUCT_NOUNS


class Veil:
    """``known`` se guarda entre uma mensagem e outra: as respostas de endereço, para seguirem escondidas. ``house``: o que a casa sabe dele, ``(tipo, valor)``."""

    def __init__(self, known: dict[str, str] | None = None, house: Iterable[tuple[str, str]] = ()) -> None:
        self.known, self.fixed = dict(known or {}), ""  # ``fixed``: o texto fixo da casa, que a IA lê sempre
        self.house = [(kind, value) for kind, value in house if len(value) > 2]
        self.marks: list[list[tuple[str, str | None]]] = []  # de cada mensagem, na ordem

    def said(self, texts: Iterable[str]) -> list[str]:
        """As falas dele como a loja as recebe: idênticas, menos as que falam de segredo."""
        return [SECRET if secret(text) else text for text in (str(each or "").replace("\0", " ") for each in texts)]

    @staticmethod
    def _answer(text: str) -> list[tuple[int, int]]:
        """A resposta à pergunta do endereço, como hoje (``masked_for_reading``): cada sequência de trechos de endereço é uma marca só."""
        from .effect_site import address_clauses

        runs, at, open_ = [], 0, False
        for piece, ours in address_clauses(text):
            start = text.index(piece, at)
            at = start + len(piece)
            if ours:
                runs = [*runs[:-1], (runs[-1][0], at)] if open_ else [*runs, (start, at)]
            open_ = open_ if ours is None else ours
        return runs

    def _read(self, text: str, answer: bool = False) -> tuple[str, list[tuple[str, str | None]]]:
        if text == SECRET:
            return text, []
        plain = re.sub(r"[\[\]\x00]", " ", text)  # colchete dele é só texto: marca, só a da redação
        return redacted(plain, [value for kind, value in self.house if kind == "nome"], self._answer(plain) if answer else ())

    def hide_talk(self, texts: Iterable[str], *, awaiting_address: bool = False) -> list[str]:
        """As falas do cliente, em ordem, como a IA as lê. ``awaiting_address``: a última responde à pergunta do endereço (``awaited``)."""
        said = self.said(texts)
        if awaiting_address and said and said[-1] not in (SECRET, *self.known.values()):
            self.known[f"resposta {len(self.known) + 1}"] = said[-1]
        answers = {value for ref, value in self.known.items() if ref.startswith("resposta ")}
        read = [self._read(text, text in answers) for text in said]
        self.marks = [marks for _, marks in read]
        return [text for text, _ in read]

    def hide(self, text: str) -> str:
        return self._read(*self.said([text]))[0]  # um texto avulso, como a IA o leria: as marcas da conversa seguem as mesmas

    def restore(self, text: str) -> str:
        """O que ele escreveu no lugar de cada marca: a desta mensagem, se é uma só; a de outra, se a conversa não tem dois diferentes. Senão, fica a marca."""
        def value(m: re.Match) -> str:
            each = [found for marks in self.marks if (found := [kept for mark, kept in marks if mark == m[0]])] or [[]]
            clear = len(each[-1]) == 1 and (m[0] in dict(self.marks[-1]) or len({" ".join(_fold(kept or "").split()) for found in each for kept in found}) == 1)
            return each[-1][0] or m[0] if clear else m[0]
        return MARK.sub(value, text)

    def cover(self, text: str) -> str:
        """O texto da casa como a IA o lê: sem o que a casa sabe dele nem o que ele contou escondido, sem rua, telefone, documento nem e-mail."""
        told = [("nome" if mark == privacy.NAME_PLACEHOLDER else "", value) for marks in self.marks for mark, value in marks if mark in _CONTACT and len(value or "") > 2]
        known = [*(("nome", name) for name in privacy._name_tokens(v for kind, v in [*self.house, *told] if kind == "nome")), *(each for each in [*self.house, *told] if each[0] != "nome")]
        for kind, value in sorted(set(known), key=lambda each: (-len(each[1]), each)):
            word = re.compile(rf"(?<!\w){re.escape(_fold(value))}(?!\w)")
            if kind != "nome" and not re.search(r"\d", value) and word.search(_fold(self.fixed)):
                continue  # "casa", que o texto fixo já diz, não é segredo dele
            for m in reversed(list(word.finditer(_fold(text)))):
                if kind != "nome" or not _after_product(text[:m.start()]):
                    text = text[:m.start()] + KNOWN + text[m.end():]
        for form in (telemetry._EMAIL_RE, *(form for category, form, _ in privacy._DOMAIN_PATTERNS if category in ("address", "phone")), telemetry._DOCUMENT_RE, telemetry._PHONE_RE):
            text = "".join(piece if n % 2 else form.sub(KNOWN, piece) for n, piece in enumerate(re.split(r"(?<!\d)(\d{4}-\d\d-\d\d)(?!\d)", text)))  # o dia da tela fica
        return text


def known_to_house(conversation) -> list[tuple[str, str]]:
    """O que a casa sabe dele e de quem recebe (``Veil.house``): o nome, os endereços do cadastro e a entrega que a sacola já tem."""
    from shopman.orderman.models import Session

    bag = Session.objects.filter(session_key=conversation.session_key).first() if conversation.session_key else None
    data = dict(bag.data or {}) if bag else {}
    found = [("nome", conversation.customer_name), ("nome", (data.get("recipient") or {}).get("name"))]
    for place in (*map(vars, address.saved_addresses(conversation.customer_ref or "")), data.get("delivery_address_structured") or {}):
        route = str(place.get("route") or "")
        found += [("endereço", f"{route}, {place.get('street_number') or ''}".strip(", ")), ("endereço", route), ("endereço", re.sub(r"^\S+\s+", "", route)),
                  ("bairro", place.get("neighborhood")), ("complemento", place.get("complement"))]
    return [(kind, str(value)) for kind, value in dict.fromkeys(found) if value]


def awaited(conversation) -> bool:
    """A casa espera um pedaço do endereço: a mesma régua do atendimento de hoje."""
    from .model_reader import address_detail_pending

    return address_detail_pending(conversation)


def for_team(text: str) -> str:
    """A fala como a equipe a lê no cartão: o que ele escreveu, sem segredo, documento nem contato."""
    if secret(text):
        return SECRET
    phones = [pattern for category, pattern, _ in privacy._DOMAIN_PATTERNS if category == "phone"]
    for label, pattern in (("e-mail", telemetry._EMAIL_RE), ("documento", telemetry._DOCUMENT_RE), *(("telefone", p) for p in (*phones, telemetry._PHONE_RE))):
        text = pattern.sub(f"[{label}]", text)
    return " ".join(text.split())
