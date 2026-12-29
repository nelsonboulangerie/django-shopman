"""O que a IA lê da conversa: a fala como a redação de hoje a deixa. O que ele escreveu, a loja lê da fala dele.

Duas regras (``docs/frentes/DEV-2026-1811.md``). A IA vê exatamente o que ``redact_observation_text`` deixa ver. A marca que ela repete
("[endereço omitido]") não carrega trecho nenhum: manda a loja ler a mensagem original, com o leitor que a casa já usa para aquele dado.
Se os achados não são tantos quantas as marcas, a loja não escolhe: recusa e pergunta.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from shopman.utils.documents import is_valid_tax_id

from shopman.shop import telemetry_redaction as telemetry
from shopman.storefront.concierge import address
from shopman.storefront.concierge import observation_privacy as privacy

#: O que fica no lugar da mensagem que falava de segredo. A IA também o lê.
SECRET = "[mensagem não lida: falava de senha, número de cartão ou código]"
#: O que a loja diz a quem a escreveu.
SECRET_SAID = "Por segurança, não leio mensagem que fala de senha, número de cartão ou código longo. Pode escrever de novo só o pedido, sem esse dado?"
ADDRESS = next(mark for category, _, mark in privacy._DOMAIN_PATTERNS if category == "address")
KNOWN = "[dado omitido]"  # no texto da casa, o que ela sabe dele: não é marca de fala nenhuma; num campo do endereço, a loja lê a fala (``_given_now``)
#: Ao lado da resposta do endereço em que a loja escondeu um trecho sem ter certeza.
HELD = " (há um trecho que a loja não mostrou)"
#: Some sem volta: crença, doença e menor de idade. A alergia volta: a cozinha precisa dela.
_GONE = {mark: form for category, form, mark in privacy._DOMAIN_PATTERNS if category in ("sensitive_belief", "minor") or mark == "[condição de saúde omitida]"}
_CONTACT = {privacy.NAME_PLACEHOLDER, ADDRESS, privacy.PHONE_PLACEHOLDER, privacy.EMAIL_PLACEHOLDER, "[documento omitido]", "[document]"}
MARK = re.compile("|".join(map(re.escape, [*(mark for _, _, mark in privacy._DOMAIN_PATTERNS), *sorted(_CONTACT), "[link omitido]", telemetry.REDACTED])))  # todas

#: O leitor de cada marca, sobre a mensagem original: as mesmas expressões da redação de hoje. O nome tem o seu (``_found``).
_READERS = [*((mark, form) for _, form, mark in privacy._DOMAIN_PATTERNS if mark not in _GONE), (telemetry.REDACTED, telemetry._PERSONAL_ASSIGNMENT_RE), (privacy.EMAIL_PLACEHOLDER, telemetry._EMAIL_RE),
            (privacy.PHONE_PLACEHOLDER, telemetry._PHONE_RE), ("[document]", telemetry._DOCUMENT_RE), ("[link omitido]", privacy._URL_RE)]
_PAID = "[dado financeiro ou segredo omitido]"  # "pix então", "no cartão agora": a redação leva a forma de pagamento junto

_ORDER = r"\b[A-Za-z]{2,12}-\d{6}-[A-Za-z0-9]+\b"
#: Mensagem com qualquer destes sai inteira. O cartão pelo número: oito algarismos depois da palavra, três depois de "é", ou o tamanho de um cartão.
_SECRETS = (
    re.compile(r"\b(?:senha|password|cvv|cvc|c[óo]digo\s+de\s+seguran[çc]a)\b", re.I),
    re.compile(r"(?i)\bcart[ãa]o\b[^\d,;.!?\n]{0,40}(?:(?:\d[\s.-]{0,3}){8}|(?:\bé|:|=|n[úu]mero)\s*(?:\d[\s.-]{0,3}){3})"),
    re.compile(r"(?<!\d)\d{4}(?:[\s.,-]{0,3}\d{4}){3}(?!\d)|(?<!\d)3\d{3}[\s.-]{0,3}(?:\d{6}[\s.-]{0,3}\d{4,5}|\d{4}[\s.-]{0,3}\d{4}[\s.-]{0,3}\d{2,3})(?!\d)|\d{14}"),
    re.compile(r"(?<!\S)(?!https?:)[^\s@]{40,}"), re.compile(rf"(?<!\S)(?!{_ORDER})(?=\S*[A-Za-z])(?=\S*\d)[\w+=~-]{{20,}}(?![^\s.,;:!?])"),
    telemetry._BEARER_RE, telemetry._SECRET_ASSIGNMENT_RE, telemetry._SHORT_SECRET_TEXT_RE)


def _fold(text: str) -> str:
    """Sem acento e em minúsculas, letra por letra: a posição não muda."""
    return "".join(unicodedata.normalize("NFD", char)[0] for char in text).lower()


def secret(text: str) -> bool:
    """A mensagem fala de senha, de cartão pelo número ou de código longo: sai inteira. O CNPJ que confere não é nenhum deles: é documento, e vira marca."""
    text = re.sub(r"(?<!\d)\d{14}(?!\d)", lambda m: "" if is_valid_tax_id(m[0]) else m[0], text)
    return any(form.search(text) for form in _SECRETS)


def documents(text: str) -> list[str]:
    """Os CPF e CNPJ que conferem no texto, só os algarismos."""
    return list(dict.fromkeys(digits for m in telemetry._DOCUMENT_RE.finditer(text) if is_valid_tax_id(digits := re.sub(r"\D", "", m[0]))))


def _found(text: str, mark: str, names: Iterable[str]) -> list[str]:
    """O que o leitor de hoje acha daquele dado na mensagem original, na ordem. Onde dois achados se cruzam, vale o maior."""
    spans = [(m.end(1) if form is telemetry._PERSONAL_ASSIGNMENT_RE else m.start(), m.end()) for kind, form in _READERS if kind == mark for m in form.finditer(text)]
    if mark == privacy.NAME_PLACEHOLDER:
        spans = [(m.start() + (lead.end() if (lead := privacy._NAME_LEAD.match(m[0])) else 0), m.end()) for form in privacy._NAME_PATTERNS for m in form.finditer(text)]
        known = "|".join(map(re.escape, privacy._name_tokens([*names, *privacy._known_names.get()]))) or r"(?!)"
        spans += [m.span() for m in re.finditer(rf"(?<!\w)(?:{known})(?!\w)", text, re.I) if not _after_product(text[:m.start()])]
    kept: list[tuple[int, int]] = []
    for start, end in sorted(spans, key=lambda span: span[0] - span[1]):
        if all(end <= first or start >= last for first, last in kept):
            kept.append((start, end))
    return ["" if re.match(r"[:/@-]?\w", text[end:]) else text[start:end].strip(" :=,;\n") for start, end in sorted(kept)]  # cortado no meio ("123, 10" de "123, 10:30"), é dúvida


def read(text: str, names: Iterable[str] = (), answer: bool = False, listed: int = 0) -> tuple[str, list[tuple[str, str | None]]]:
    """A mensagem como a IA a lê hoje, e cada marca com o que a loja lê no lugar dela; ``None``: sem volta, ou em dúvida.

    ``answer``: é a resposta à pergunta do endereço. Some o trecho que é endereço, ou que talvez seja, e o resto da fala chega (``turn_address``);
    a loja diz quando escondeu na dúvida. Cada marca, ali, é o endereço que ele deu nesta fala. ``listed``: as opções da última lista da casa.
    """
    from . import turn_address

    shown, doubt = turn_address.shown(text, ADDRESS, listed) if answer else (text, False)
    today = privacy.redact_observation_text(shown, names=names).text
    marks, values = MARK.findall(today), {}
    for mark in set(marks):
        found = [turn_address.told(text, doubt=True)] * marks.count(mark) if answer and mark == ADDRESS and shown != text else _found(text, mark, names)
        sure = len(found) == marks.count(mark)
        values[mark] = [each if sure and re.search(r"\w", each) and not any(form.search(each) for form in _GONE.values()) else None for each in found if sure] or [None] * marks.count(mark)
    return today + HELD * doubt, [(mark, values[mark].pop(0)) for mark in marks]


def paid_by(text: str) -> str:
    """O fato que a loja escreve ao lado da fala, se a redação levou a forma de pagamento: só o nome dela, e só se ele disse uma."""
    from .order_closing import _CARD_RE, _PIX_RE

    said = [name for name, form in (("Pix", _PIX_RE), ("Cartão", _CARD_RE)) if form.search(_fold(text))]
    return f" (a loja leu: forma de pagamento {said[0]})" if len(said) == 1 else ""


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

    def _read(self, text: str, answer: bool = False, listed: int = 0) -> tuple[str, list[tuple[str, str | None]]]:
        return (text, []) if text == SECRET else read(text, [value for kind, value in self.house if kind == "nome"], answer, listed)

    def hide_talk(self, texts: Iterable[str], *, awaiting_address: bool = False, listed: int = 0) -> list[str]:
        """As falas do cliente, em ordem, como a IA as lê. ``awaiting_address``: a última responde à pergunta do endereço (``awaited``); ``listed``: e a uma lista."""
        said = self.said(texts)
        if awaiting_address and said and said[-1] not in (SECRET, *self.known.values()):
            self.known[f"resposta {len(self.known) + 1}"] = said[-1]
        answers = {value for ref, value in self.known.items() if ref.startswith("resposta ")}
        found = [self._read(text, text in answers, listed * (n == len(said) - 1)) for n, text in enumerate(said)]
        self.marks = [marks for _, marks in found]
        return [seen + (paid_by(text) if _PAID in dict(marks) else "") for text, (seen, marks) in zip(said, found, strict=True)]

    def hide(self, text: str) -> str:
        return self._read(*self.said([text]))[0]  # um texto avulso, como a IA o leria: as marcas da conversa seguem as mesmas

    def restore(self, text: str) -> str:
        """O que ele escreveu no lugar de cada marca: a desta mensagem, se é uma só; a de outra, se a conversa não tem dois diferentes. Senão, fica a marca."""
        def value(m: re.Match) -> str:
            each = [found for marks in self.marks if (found := [kept for mark, kept in marks if mark == m[0]])] or [[]]
            clear = len(set(each[-1])) == 1 and (m[0] in dict(self.marks[-1]) or len({" ".join((kept or "").split()) for found in each for kept in found}) == 1)
            return each[-1][0] or m[0] if clear else m[0]
        return MARK.sub(value, text)

    def cover(self, text: str) -> str:
        """O texto da casa como a IA o lê: sem o que a casa sabe dele nem o que ele contou escondido, sem rua, telefone, documento nem e-mail."""
        told = [("nome" if mark == privacy.NAME_PLACEHOLDER else "", said) for marks in self.marks for mark, value in marks if mark in _CONTACT and len(said := (value or "").strip(" .,;:!?")) > 2]
        known = [*(("nome", name) for name in privacy._name_tokens(v for kind, v in [*self.house, *told] if kind == "nome")), *(each for each in [*self.house, *told] if each[0] != "nome")]
        for kind, value in sorted(set(known), key=lambda each: (-len(each[1]), each)):
            word = re.compile(rf"(?<!\w){re.escape(_fold(value))}(?!\w)")
            if kind != "nome" and not re.search(r"\d", value) and word.search(_fold(self.fixed)):
                continue  # "casa", que o texto fixo já diz, não é segredo dele
            for m in reversed(list(word.finditer(_fold(text)))):
                if kind != "nome" or not _after_product(text[:m.start()]):
                    text = text[:m.start()] + KNOWN + text[m.end():]
        text = telemetry._EMAIL_RE.sub(KNOWN, text)  # inteiro, antes de separar os dias
        for form in (*(form for category, form, _ in privacy._DOMAIN_PATTERNS if category in ("address", "phone")), telemetry._DOCUMENT_RE, telemetry._PHONE_RE):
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
