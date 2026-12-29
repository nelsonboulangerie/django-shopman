"""O que é pessoal na conversa vira referência ("[endereço 1]"): a IA passa a referência, a loja põe o que o cliente escreveu, idêntico.

Uma regra só (``docs/frentes/DEV-2026-1811.md``): a função do atendimento de hoje, ``redact_observation_text``, roda primeiro, na fala inteira, e o
que ela esconde some. Do pedaço escondido só volta à vista a palavra inteira que está na lista fechada (``LISTED``), o dia e a hora.

O pedaço escondido que fala de crença, doença ou menor de idade some sem referência: não volta nem para a loja. A mensagem que fala de segredo sai inteira, da IA e da loja; quem decide é cada
mensagem, sozinha. Depois dela somem a resposta à pergunta do endereço, o que a casa sabe dele e todo número de três algarismos ou mais.

O dado que ele conta por conta própria, sem nada disso, e o segredo partido em duas mensagens são da #6217, que trava abrir a outro contato.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from itertools import islice

from django.utils import timezone

from shopman.shop import telemetry_redaction as telemetry
from shopman.storefront.concierge import address, order_closing
from shopman.storefront.concierge import observation_privacy as privacy

REF = re.compile(r"\[([a-zà-ÿ-]+ \d+)\]")
#: O que fica no lugar da mensagem que falava de segredo. A IA também o lê.
SECRET = "[mensagem não lida: falava de senha, número de cartão ou código]"
#: O que a loja diz a quem a escreveu.
SECRET_SAID = "Por segurança, não leio mensagem que fala de senha, número de cartão ou código longo. Pode escrever de novo só o pedido, sem esse dado?"
#: O que some sem volta: nem a loja o recebe pela referência.
GONE = "[dado não lido]"
_GAP = "\ue000"  # o lugar do que sumiu, enquanto o resto da fala se lê
_KINDS = {"cpf": "número", "phone": "número", "numeric_identifier": "número", "financial": "pagamento", "address": "endereço", "order_reference": "pedido", "health": "saúde"}
_SENSITIVE = [form for category, form, mark in privacy._DOMAIN_PATTERNS if category in ("sensitive_belief", "minor") or mark == "[condição de saúde omitida]"]
#: O que a função de hoje escreve no lugar de cada dado, e a referência que ele vira aqui. Categoria nova dela some sem volta.
_MARKS = {mark: _KINDS.get(category, "") for category, _, mark in privacy._DOMAIN_PATTERNS} | {
    privacy.NAME_PLACEHOLDER: "nome", privacy.EMAIL_PLACEHOLDER: "e-mail", privacy.PHONE_PLACEHOLDER: "número", "[document]": "número",
    "[link omitido]": "link", telemetry.REDACTED: "dado"}
_MARK = re.compile("(" + "|".join(map(re.escape, _MARKS)) + ")")

#: A lista fechada, sem acento. Nome, número, e-mail e código nunca entram aqui. "S" volta à vista: a forma de pagamento, o dia, o que se diz de um pedido.
#: "w", de ligação, só volta junto de uma dessas, e não parte um nome ("Rua das Flores"). "L", rótulo, só no começo do trecho ("o cep é").
LISTED = {word: how for how, words in {
    "S": "pix cartao credito debito dinheiro especie link troco hoje amanha ontem segunda terca quarta quinta sexta sabado domingo segunda-feira terca-feira "
         "quarta-feira quinta-feira sexta-feira meio-dia nao sim pedido chegou chega veio saiu caiu pagar pago paguei quero queria gostaria pode posso fazer "
         "vou manda mandar entrega entregar retirar retirada buscar confirmar confirmado cancelar mudar trocar funciona funcionou errado atrasado",
    "w": "a as o os e ou de do da dos das no na nos nas em ao ate para pra pro com sem por pelo pela pelas mais mas que se ja ainda meu minha um uma "
         "foi ta esta feira dia meio depois manha tarde noite partir chave",
    "L": "cep numero complemento"}.items() for word in words.split()}
#: Dia e hora em formato fechado contam como uma palavra; a referência que já está na fala, também.
_WORD = re.compile(r"\[[a-zà-ÿ-]+ \d+\]\S*|\bdia \d{1,2}(?=[\s,;.!?]|$)|\b\d{1,2} (?:h|horas?)(?=[\s,;.!?]|$)|\S+", re.I)
_WHEN = re.compile(r"\d{1,2}(?:h(?:\d{2})?|:\d{2}| h| horas?)|dia \d{1,2}")
_WAY = re.compile(r"(?:^|\W)(?:rua|r|avenida|av|alameda|travessa|rodovia|estrada|praca)\W+$")  # "Rua Sexta": o dia é o nome da rua

_ORDER = r"\b[A-Za-z]{2,12}-\d{6}-[A-Za-z0-9]+\b"
#: Mensagem com qualquer destes sai inteira. O cartão pelo número: oito algarismos depois da palavra, três depois de "é", ou o tamanho de um cartão.
_SECRETS = (
    re.compile(r"\b(?:senha|password|cvv|cvc|c[óo]digo\s+de\s+seguran[çc]a)\b", re.I),
    re.compile(r"(?i)\bcart[ãa]o\b[^\d,;.!?\n]{0,40}(?:(?:\d[\s.-]{0,3}){8}|(?:\bé|:|=|n[úu]mero)\s*(?:\d[\s.-]{0,3}){3})"),
    re.compile(r"(?<!\d)\d{4}(?:[\s.-]{0,3}\d{4}){3}(?!\d)|(?<!\d)3\d{3}[\s.-]{0,3}(?:\d{6}[\s.-]{0,3}\d{4,5}|\d{4}[\s.-]{0,3}\d{4}[\s.-]{0,3}\d{2,3})(?!\d)|\d{14}"),
    re.compile(r"(?<!\S)(?!https?:)[^\s@]{40,}"), re.compile(rf"(?<!\S)(?!{_ORDER})(?=\S*[A-Za-z])(?=\S*\d)[\w+=~-]{{20,}}(?!\S)"),
    telemetry._BEARER_RE, telemetry._SECRET_ASSIGNMENT_RE, telemetry._SHORT_SECRET_TEXT_RE)

_DAY = r"(?:0?[1-9]|[12]\d|3[01])/(?:0?[1-9]|1[0-2])(?:/\d{2,4})?\b(?![/-]?\d)"
_NUMBER = re.compile(rf"(?P<seen>R\$\s*[\d.,]+|{_ORDER}|\b{_DAY})|{REF.pattern}|[+(]*\d+(?:[ ().\-/]+(?!{_DAY}|\d\d?(?::\d|\s?h(?:\d|\b)))\d+)*")
_UNIT = re.compile(r"(?:ap(?:to|artamento)?|sala|bl(?:oco)?|torre|casa|conjunto|cj|lote|quadra|andar|edificio|condominio|fundos|terreo)\b")
_ENDS = " ,;.!?\n-"
_BREAK = re.compile(r"[\s,;()\"“”]")  # onde uma palavra acaba


def _fold(text: str) -> str:
    """Sem acento e em minúsculas, letra por letra: a posição não muda."""
    return "".join(unicodedata.normalize("NFD", char)[0] for char in text).lower()


def secret(text: str) -> bool:
    """A mensagem fala de senha, de cartão pelo número ou de código longo: sai inteira."""
    return any(form.search(text) for form in _SECRETS)


class Veil:
    """As referências de uma conversa. ``known`` é o que se guarda entre uma mensagem e outra; ``house``, o que a casa sabe dele: ``(tipo, valor)``."""

    def __init__(self, known: dict[str, str] | None = None, visible_orders: Iterable[str] = (), house: Iterable[tuple[str, str]] = ()) -> None:
        self.known = dict(known or {})
        self.orders = {ref.upper() for ref in visible_orders}
        self.house = [(kind, value) for kind, value in house if len(value) > 2]

    def ref(self, kind: str, value: str) -> str:
        """A referência deste valor: a mesma só se ele escreveu igual, letra por letra."""
        for ref, kept in self.known.items():
            if ref.startswith(f"{kind} ") and kept == value:
                return f"[{ref}]"
        ref = f"{kind} {1 + sum(1 for known in self.known if known.startswith(f'{kind} '))}"
        self.known[ref] = value
        return f"[{ref}]"

    def _today(self, text: str) -> list[str]:
        """O que o atendimento de hoje faz desta fala: o que deixou à vista e a marca do que escondeu, um depois do outro."""
        return _MARK.split(privacy.redact_observation_text(text, names=[value for kind, value in self.house if kind == "nome"]).text)

    def _only(self, text: str) -> str | None:
        """O tipo do dado, se hoje a fala inteira é um dado só. Vazio: some sem volta."""
        pieces = self._today(text)
        return _MARKS[pieces[1]] if len(pieces) == 3 and not (pieces[0] + pieces[2]).strip(_ENDS) else None

    def _seen(self, word: str) -> str:
        """A palavra na lista fechada (``LISTED``); fora dela, "."."""
        said = _fold(word).strip("(),;.!?")
        day = re.fullmatch(_DAY, said) and order_closing._parse_day(said, timezone.localdate())
        return "S" if day or _WHEN.fullmatch(said) or REF.fullmatch(word.strip("(),;.!?")) or said.upper() in self.orders else LISTED.get(said, ".")

    def _hide(self, kind: str, span: str) -> str:
        """O trecho como referência; ponta de pontuação fica. O complemento depois do número da rua é outra referência."""
        said = span.strip(_ENDS)
        if not said or _GAP in said:  # onde algo já sumiu, não há referência
            return _GAP if said else span
        if kind == "endereço" and (unit := re.search(rf"(?<=\d)[\s-]+(?={_UNIT.pattern})", _fold(said))):
            cut = span.index(said) + unit.start()
            return self._hide(kind, span[:cut]) + unit[0] + self._hide("complemento", span[cut + len(unit[0]):])
        found = self._only(said) if re.search(r"[^\W\d_]", said) else "número"
        return span.replace(said, self.ref(found or kind, said) if found != "" else _GAP, 1)

    def _cover(self, kind: str, span: str) -> str:
        """O trecho escondido, linha por linha, com as palavras da lista fechada de volta à vista."""
        if "\n" in span:
            return "\n".join(self._cover(kind, line) for line in span.split("\n"))
        words, out, at = list(_WORD.finditer(span)), "", 0
        for run in re.finditer(r"^[wL]*L[wL]*|w*S[wSL]*", "".join(self._seen(word[0]) for word in words)):
            start, end = words[run.start()].start(), words[run.end() - 1].end()
            if not _WAY.search(_fold(span[at:start])):
                out, at = out + self._hide(kind, span[at:start]) + span[start:end], end
        return out + self._hide(kind, span[at:])

    def floor(self, text: str) -> str:
        """O que ``redact_observation_text`` esconde da fala inteira vira referência. Entre um dado e outro tem de haver algo à vista: encostados, nada volta."""
        pieces = self._today(text)
        for n in range(len(pieces) - 3, 1, -2):
            if not pieces[n].strip():
                pieces[n - 1:n + 2] = [""]
        if len(pieces) == 1:
            return text
        read, at, cut = "", 0, 0
        private = [found.span() for form in _SENSITIVE for found in form.finditer(text)]
        for n, piece in enumerate(pieces[::2]):  # cada pedaço que ele deixou à vista, no lugar em que está na fala; entre um e outro está o que escondeu
            form = re.sub(r"=$", r"\\s*[:=]\\s*", r"\s+".join(map(re.escape, re.split(r"\s+", piece)))) + (r"\s*\Z" if 2 * n == len(pieces) - 1 else "")
            kept = re.compile(form if n else r"\s*" + form)
            if n:  # entre os lugares possíveis, o último em que o pedaço escondido, lido sozinho, ainda é aquele dado e mais nada
                mark, places = pieces[2 * n - 1], list(islice(kept.finditer(text, cut + 1), 12))
                kept = next((m for m in reversed(places) if mark and self._only(text[cut:m.start()]) == _MARKS[mark]), next(iter(places), None))
            else:
                kept = kept.match(text)
            if kept is None:  # não se achou onde o de hoje cortou: some tudo
                return _GAP
            if n:
                start, end = cut, kept.start()
                while at < start and not (_BREAK.match(text[start]) or _BREAK.match(text[start - 1])):  # a palavra inteira, dos dois lados
                    start -= 1
                while end < kept.end() and not (_BREAK.match(text[end]) or _BREAK.match(text[end - 1])):  # e não o dado seguinte
                    end += 1
                while end > kept.start() and text[end - 1] in ".!?":
                    end -= 1
                read, at = read + text[at:start] + self._apart(pieces[2 * n - 1], text[start:end], [(a - start, b - start) for a, b in private if a < end and b > start]), end
            cut = kept.end()
        return read + text[at:]

    def _apart(self, mark: str, span: str, private: list[tuple[int, int]]) -> str:
        """Um dado só, como referência. Dois encostados só se leem se cada um está na sua linha, e a linha é ele inteiro. ``private``: onde está o que some sem volta."""
        if mark:
            return self._cover(_MARKS[mark], span) if _MARKS[mark] and not private else _GAP
        out, at = [], 0
        for line in span.split("\n"):
            kind, gone = self._only(line), any(a < at + len(line) and b > at for a, b in private)
            if kind is None and line.strip() or "\n" not in span:
                return _GAP
            out.append(self._cover(kind, line) if kind and not gone else line and _GAP)
            at += len(line) + 1
        return "\n".join(out)

    def _number(self, match: re.Match) -> str:
        run = match[0]
        if REF.fullmatch(run) or match["seen"] and (re.match(r"[A-Za-z]", run) or order_closing._parse_day(run, timezone.localdate())):
            return run
        sizes = [len(n) for n in re.findall(r"\d+", run)]
        if len(sizes) > 1 and " " in run and re.match(r"\s?[^\W\d_]", match.string[match.end():]):  # "900 2 croissants": o último é da palavra
            return " ".join(_NUMBER.sub(self._number, part) for part in run.rsplit(" ", 1))
        return self.ref("número", run) if max(sizes) > 2 or sum(sizes) > 4 else run

    def _known(self, text: str) -> str:
        """O que a casa conhece, com ou sem acento, em qualquer caixa. O que ele tem de nome não apaga produto ("pão Maria")."""
        names = [("nome", name) for name in privacy._name_tokens([*privacy._known_names.get(), *(v for kind, v in self.house if kind == "nome")])]
        kept = [(ref.rsplit(" ", 1)[0], v) for ref, v in self.known.items() if ref.startswith("nome ") or len(v) > 4 and not ref.startswith("número ")]
        for kind, value in sorted({*names, *kept, *((k, v) for k, v in self.house if k != "nome")}, key=lambda each: (-len(each[1]), each)):
            for m in reversed(list(re.finditer(rf"(?<![\w\[]){re.escape(_fold(value))}(?!\w)", _fold(text)))):
                before = text[:m.start()]
                if (before.split() or [""])[-1].casefold() not in privacy._PRODUCT_NOUNS:
                    text = before + self.ref(kind, value) + text[m.end():]
        return text

    def _answer(self, text: str, clauses: Callable[[str], list]) -> str:
        """A resposta à pergunta da casa pelo endereço: some cada trecho que ela reconhece. As partes seguidas do complemento são um trecho só."""
        found, out = clauses(text), []
        for n, (piece, is_address) in enumerate(found):
            folded, after = _fold(piece), found[n + 1][0] if n + 1 < len(found) else ""
            if not is_address or folded in address._NO_COMPLEMENT | address._NO_NUMBER or "?" in after and not re.search(r"\d", folded) and not _UNIT.match(folded):
                out.append(("", piece))
            elif _UNIT.match(folded) and [kind for kind, _ in out[-2:]] == ["complemento", ""] and found[n - 1][1] is None:
                out[-2:] = [("complemento", out[-2][1] + out[-1][1] + piece)]
            else:
                out.append(("complemento" if _UNIT.match(folded) else "endereço", piece))
        return "".join(self._cover(kind, piece) if kind else piece for kind, piece in out)

    def said(self, texts: Iterable[str]) -> list[str]:
        """As falas dele como a loja as recebe: idênticas, menos as que falam de segredo."""
        return [SECRET if secret(text) else text for text in (re.sub(rf"[\0{_GAP}]", " ", str(each or "")) for each in texts)]

    def hide_talk(self, texts: list[str], *, awaiting_address: Callable[[str], list] | None = None) -> list[str]:
        """As falas do cliente, em ordem, como a IA as lê. ``awaiting_address``: quem separa os trechos de endereço da última
        (``effect_site.address_clauses``), quando a casa espera por ele."""
        said, read = self.said(texts), []
        for n, text in enumerate(said):
            if text != SECRET:
                text = re.sub(r"[\[\]]", " ", text)  # colchete dele é só texto: referência, só a nossa
                text = self.floor(text)
                text = self._known(self._answer(text, awaiting_address) if awaiting_address and n == len(said) - 1 else text)
                text = re.sub(_ORDER, lambda m: m[0] if m[0].upper() in self.orders else self.ref("pedido", m[0]), text)
                text = _NUMBER.sub(self._number, text).replace(_GAP, GONE)
            read.append(text)
        return read

    def hide(self, text: str, *, awaiting_address: Callable[[str], list] | None = None) -> str:
        return self.hide_talk([text], awaiting_address=awaiting_address)[0]

    def cover(self, text: str) -> str:
        """O texto da casa como a IA o lê, e a última porta antes dela: sai o que se sabe pessoal, rua, telefone, documento e e-mail."""
        text = self._known(text)
        for kind, pattern in (("e-mail", telemetry._EMAIL_RE), *((_KINDS[c], p) for c, p, _ in privacy._DOMAIN_PATTERNS if c in ("address", "phone")),
                              ("número", telemetry._DOCUMENT_RE), ("número", telemetry._PHONE_RE)):
            text = pattern.sub(lambda m, kind=kind: m[0] if re.search(r"\d{4}-\d\d-\d\d", m[0]) else self._cover(kind, m[0]), text)  # o dia da tela fica
        return text

    def restore(self, text: str) -> str:
        """O que ele escreveu no lugar de cada referência conhecida; a desconhecida fica como está."""
        for _ in range(3):  # uma referência pode ter outra dentro
            text = REF.sub(lambda m: self.known.get(m[1], m[0]), text)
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


def awaited(conversation) -> Callable[[str], list] | None:
    """Quem separa os trechos de endereço da resposta dele (``effect_site.address_clauses``), se a casa espera por um pedaço do endereço: a mesma régua do
    atendimento de hoje. O nome que ele deu a um endereço do cadastro ("no trabalho") fica: a IA já o lê na tela, e é como ele escolhe."""
    from .effect_site import address_clauses
    from .model_reader import address_detail_pending

    if not address_detail_pending(conversation):
        return None
    tags = {word for saved in address.saved_addresses(conversation.customer_ref or "") for word in _fold(address.saved_tag(saved) or "").split()}
    plain = LISTED.keys() | tags | {"endereco", "la", "ser"}
    return lambda text: [(piece, is_address and not (tags & set(words := _fold(piece).split()) and set(words) <= plain)) if is_address is not None
                         else (piece, None) for piece, is_address in address_clauses(text)]


def for_team(text: str) -> str:
    """A fala como a equipe a lê no cartão: o que ele escreveu, sem segredo, documento nem contato."""
    if secret(text):
        return SECRET
    phones = [pattern for category, pattern, _ in privacy._DOMAIN_PATTERNS if category == "phone"]
    for label, pattern in (("e-mail", telemetry._EMAIL_RE), ("documento", telemetry._DOCUMENT_RE), *(("telefone", p) for p in (*phones, telemetry._PHONE_RE))):
        text = pattern.sub(f"[{label}]", text)
    return " ".join(text.split())
