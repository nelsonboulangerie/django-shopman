"""O que é pessoal na conversa vira referência ("[endereço 1]"): a IA passa a referência, a loja põe o que o cliente escreveu, idêntico.

O contrato é só o que se garante por construção (``docs/frentes/DEV-2026-1811.md``):

1. **Piso.** Quem decide o que some é a função do atendimento de hoje, ``redact_observation_text``: o que ela esconde aqui é referência. Do que ela
   leva junto, volta à vista só a lista fechada do contrato (dia, hora, forma de pagamento).
2. **Segredo.** Mensagem que fala de senha, de cartão pelo número ou de código longo sai inteira, da IA e da loja. Nada se recorta.
3. **Número.** Três algarismos ou mais viram referência, quantidade também. Data que a casa reconhece fica.
4. **Endereço.** Na resposta à pergunta da casa, somem inteiros os trechos que ``address_clauses`` reconhece.

O dado que ele conta por conta própria, sem nada disso, a IA lê: é a #6217, que trava abrir a Concierge a outro contato.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable

from django.utils import timezone

from shopman.shop import telemetry_redaction as telemetry
from shopman.storefront.concierge import address, order_closing
from shopman.storefront.concierge import observation_privacy as privacy

REF = re.compile(r"\[([a-zà-ÿ-]+ \d+)\]")
#: O que fica no lugar da mensagem que falava de segredo. A IA também o lê.
SECRET = "[mensagem não lida: falava de senha, número de cartão ou código]"
#: O que a loja diz a quem a escreveu.
SECRET_SAID = "Por segurança, não leio mensagem que fala de senha, número de cartão ou código longo. Pode escrever de novo só o pedido, sem esse dado?"
_CUT = "\x1f"  # entre uma mensagem e outra
_KINDS = {"cpf": "número", "phone": "número", "numeric_identifier": "número", "financial": "pagamento", "address": "endereço", "order_reference": "pedido", "health": "saúde"}
#: O que a função de hoje escreve no lugar de cada dado, e a referência que ele vira aqui. Categoria nova dela some sem volta.
_MARKS = {mark: _KINDS.get(category, "") for category, _, mark in privacy._DOMAIN_PATTERNS} | {
    privacy.NAME_PLACEHOLDER: "nome", privacy.EMAIL_PLACEHOLDER: "e-mail", privacy.PHONE_PLACEHOLDER: "número", "[document]": "número",
    "[link omitido]": "link", telemetry.REDACTED: "dado"}
_MARK = re.compile("(" + "|".join(map(re.escape, _MARKS)) + ")")

_ORDER = r"\b[A-Za-z]{2,12}-\d{6}-[A-Za-z0-9]+\b"
_WORD = r"\b(?:senha|password|cvv|cvc|c[óo]digo\s+de\s+seguran[çc]a)\b"
#: Mensagem com qualquer destes sai inteira. O cartão pelo número: oito algarismos depois da palavra, três depois de "é", ou quatro grupos de quatro.
_SECRETS = (
    re.compile(_WORD, re.I), re.compile(r"(?i)\bcart[ãa]o\b[^\d,;.!?\n]{0,40}(?:(?:\d[\s.-]?){8}|(?:\bé|:|=|n[úu]mero)\s*\d{3})"),
    re.compile(r"(?<!\d)\d{4}(?:[\s.-]?\d{4}){3}(?!\d)|\d{14}"), re.compile(r"(?<!\S)(?!https?:)[^\s@]{40,}"),
    re.compile(rf"(?<!\S)(?!{_ORDER})(?=\S*[A-Za-z])(?=\S*\d)[\w+=~-]{{20,}}(?!\S)"),
    telemetry._BEARER_RE, telemetry._SECRET_ASSIGNMENT_RE, telemetry._SHORT_SECRET_TEXT_RE)
#: A mensagem terminou sem o valor: ele vem na seguinte.
_END = r"(?:\s+d[aeo]\s+\w+)?[\s:=]*(?:é|eh|era)?[\s:=.,]*$"
_ASKED = re.compile(_WORD + _END, re.I)
_CARD_ASKED = re.compile(r"(?i)(?:\bmeu\s+cart[ãa]o|\bn[úu]mero\s+do\s+(?:meu\s+)?cart[ãa]o)" + _END + r"|\bcart[ãa]o\b[^\d,;.!?]{0,40}(?:\bé|:|=)\s*$")
_FILLER = re.compile(r"(?i)[\s:=.,]*(?:é|eh)?[\s:=.,]*")
_RUN = re.compile(r"\d+(?:[\s\x1f.-]{1,3}\d+)+")

_NUMBER = re.compile(rf"(?P<seen>R\$\s*[\d.,]+|{_ORDER}|\b\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?\b(?![/-]?\d))|{REF.pattern}|[+(]*\d+(?:[ ().\-/]+\d+)*")
#: Dia, hora e forma de pagamento, pelos padrões com que o fechamento da casa os lê (sobre o texto sem acento), e o dia da semana.
_SEEN = re.compile("|".join([r"\b(?:(?:depois de )?amanha|hoje|(?:segunda|terca|quarta|quinta|sexta)(?:[ -]feira)?|sabado|domingo|meio[ -]dia)\b",
                            r"\b(?:(?:as|pelas) )?\d{1,2} ?(?:h(?:\d{2})?|:\d{2}|horas?)\b", *(
    rule.pattern for rule in (order_closing._DATE_RE, order_closing._TIME_RE, order_closing._PIX_RE, order_closing._CARD_RE, order_closing._CASH_RE))]))
_LINKS = frozenset("a o as os e ou de do da no na em ate pra para pro dia la manha tarde noite pode ser".split())
_WAY = re.compile(r"(?:^|\W)(?:rua|r|avenida|av|alameda|travessa|rodovia|estrada|praca)\W+(?:d[aeo]s?\W+)?$")  # "Rua Sexta": o dia é o nome da rua
_PAID = re.compile(r"(?i)\b(?:pix|cart[ãa]o)\b(\s*(?:(?:é|:|=)(?:\s*(?:a\s+)?chave\b)?|chave\b)\s*[:=]?\s*)?")  # com o valor, se ele o diz
_ORDER_WORD = re.compile(r"(?i)(?:pedido|order)\s*(?:n[ºo°.]*)?\s*[:#-]?\s*")
_UNIT = re.compile(r"(?:ap(?:to|artamento)?|sala|bl(?:oco)?|torre|casa|conjunto|cj|lote|quadra|andar|edificio|condominio|fundos|terreo)\b")
_LABEL = re.compile(r"(?:o |meu )?(?:cep|numero|n[ºo°.])\s*(?:e |:)?\s*(?=\d)")


def _fold(text: str) -> str:
    """Sem acento e em minúsculas, letra por letra: a posição não muda."""
    return "".join(unicodedata.normalize("NFD", char)[0] for char in text).lower()


def _is_card(digits: str) -> bool:
    """O tamanho, o começo e o dígito verificador (Luhn) de um cartão, e não quantidades redondas em seguida."""
    return bool(re.fullmatch(r"3[47]\d{13}|3[0689]\d{12}|[2-6]\d{15}|6\d{18}", digits)) and not re.fullmatch(r"(?:\d\d00)+", digits) and sum(
        sum(divmod(int(d) * 2, 10)) if n % 2 else int(d) for n, d in enumerate(reversed(digits))) % 10 == 0


def unread(texts: list[str]) -> set[int]:
    """Quais mensagens saem inteiras: a que fala de segredo, a que traz o valor que a anterior anunciou, e as que juntas formam um cartão ou um código."""
    gone, word, card = set(), False, False
    for n, text in enumerate(texts):
        if word or card and re.search(r"\d", text) or any(form.search(text) for form in _SECRETS):
            gone.add(n)
        waits = bool(_FILLER.fullmatch(text))
        word, card = bool(_ASKED.search(text)) or word and waits, bool(_CARD_ASKED.search(text)) or card and waits
        near = re.search(r"\S{16,}$", texts[n - 1].strip()) if n else None
        if near and (more := re.match(r"\S{16,}", text.strip())) and len(near[0] + more[0]) >= 40 and not re.search(r"https?:|@", near[0] + more[0]):
            gone |= {n - 1, n}
    joined = _CUT.join(texts)
    for run in _RUN.finditer(joined):
        parts = list(re.finditer(r"\d+", run[0]))
        for first in range(len(parts)):
            for last in range(first, min(first + 19, len(parts))):
                if _is_card("".join(part[0] for part in parts[first:last + 1])):
                    gone |= set(range(*(joined[:run.start() + part.start()].count(_CUT) + end for end, part in enumerate((parts[first], parts[last])))))
    return gone


class Veil:
    """As referências de uma conversa. ``known`` é o que se guarda entre uma mensagem e outra; ``house``, o que a casa sabe dele: ``(tipo, valor)``."""

    def __init__(self, known: dict[str, str] | None = None, visible_orders: Iterable[str] = (), house: Iterable[tuple[str, str]] = ()) -> None:
        self.known = dict(known or {})
        self.orders = {ref.upper() for ref in visible_orders}
        self.house = [(kind, value) for kind, value in house if len(value) > 2]

    def ref(self, kind: str, value: str) -> str:
        """A referência deste valor, a mesma se ele já é conhecido: o número, igual; o resto, a menos de caixa e espaço."""
        for ref, kept in self.known.items():
            if ref.startswith(f"{kind} ") and (kept == value or kind != "número" and kept.casefold().split() == value.casefold().split()):
                return f"[{ref}]"
        ref = f"{kind} {1 + sum(1 for known in self.known if known.startswith(f'{kind} '))}"
        self.known[ref] = value
        return f"[{ref}]"

    def _hide(self, kind: str, span: str) -> str:
        """O trecho como referência; ponta de pontuação e palavra de ligação sozinha ficam. O complemento depois do número da rua é outra referência."""
        if kind == "endereço" and (unit := re.search(rf"(?<=\d)[\s-]+(?={_UNIT.pattern})", _fold(span))):
            return self._hide(kind, span[:unit.start()]) + span[unit.start():unit.end()] + self._hide("complemento", span[unit.end():])
        said = span.strip(" ,;.!?\n-")
        return span if set(_fold(said).split()) <= _LINKS else span.replace(said, self.ref(kind if re.search(r"[^\W\d_]", said) else "número", said), 1)

    def _around(self, kind: str, span: str) -> str:
        """O trecho escondido, com o dia, a hora e a forma de pagamento que a casa reconhece nele de volta à vista."""
        folded, out, at = _fold(span), "", 0
        for m in _SEEN.finditer(folded):
            if not _WAY.search(folded[at:m.start()]) and ("/" not in m[0] or order_closing._parse_day(m[0], timezone.localdate())):
                out, at = out + self._hide(kind, span[at:m.start()]) + span[m.start():m.end()], m.end()
        return out + self._hide(kind, span[at:])

    def _cover(self, kind: str, span: str) -> str:
        """O que a função de hoje escondeu, como referência, com as exceções do contrato."""
        if kind == "pagamento" and (word := _PAID.match(span)):
            return word[0] + self._around(kind, span[word.end():])
        if kind == "pedido" and (word := _ORDER_WORD.match(span)):
            seen = not re.search(r"\d", span) or span[word.end():].upper() in self.orders
            return span if seen else word[0] + self.ref(kind, span[word.end():])
        if kind == "nome" and "\n" in span:  # "sou a Ana", e na linha de baixo a rua
            first, rest = span.split("\n", 1)
            return self._hide(kind, first) + "\n" + (read if (read := self.floor(rest)) != rest else self._cover(kind, rest))
        if not kind:
            return "[dado sensível omitido]"
        return self._around(kind, span) if kind in ("endereço", "pagamento", "dado") else self._hide(kind, span)

    def floor(self, text: str) -> str:
        """O piso: o que ``redact_observation_text`` esconde deste texto, e só isso, vira referência. "Pix" e "cartão" sem valor dito ficam, e o piso
        recomeça depois deles."""
        if word := next((word for word in _PAID.finditer(text) if not word[1]), None):
            return self.floor(text[:word.start()]) + word[0] + self.floor(text[word.end():])
        today = privacy.redact_observation_text(text, names=[value for kind, value in self.house if kind == "nome"]).text
        pieces = _MARK.split(today)
        if len(pieces) == 1:
            return text
        read, at, day = "", 0, timezone.localdate()
        for n in range(0, len(pieces), 2):  # cada pedaço que ele deixou à vista, no lugar em que está na fala; entre um e outro está o que escondeu
            same = re.sub(r"=$", r"\\s*[:=]\\s*", r"\s+".join(map(re.escape, re.split(r"\s+", pieces[n]))))
            kept = re.compile((same if n else r"\s*" + same) + (r"\s*\Z" if n == len(pieces) - 1 else "")).search(text, at + 1 if n else 0)
            if kept and n and not pieces[n].strip() and n < len(pieces) - 1:  # dois dados em seguida: o segundo começa onde a forma dele começa
                spaces = re.compile(r"\s+").finditer(text, at + 1)
                kept = next((m for m in spaces if any(mark == pieces[n + 1] and form.match(text, m.end()) for _, form, mark in privacy._DOMAIN_PATTERNS)), kept)
            if kept is None or not n and kept.start():  # não se achou onde o de hoje cortou: some tudo
                return self.ref("dado", text)
            span = text[at:kept.start()]
            head, foot = (re.search(form, end) for form, end in ((r"^\d{1,2}\b", span), (r"(?<!\d)\d{1,2}$", span)))
            if head and (date := re.search(r"\b\d{1,2}/$", read)) and order_closing._parse_day(date[0] + head[0], day):
                read, span = read + head[0], span[head.end():]  # "29/12 43 99912-3456": o telefone não leva a data
            after = foot and re.match(r"/\d{1,2}\b|h\b|h?:?\d\d\b", kept[0])  # o dia ou a hora de que ele levou o começo
            foot = foot[0] if after and ("/" not in after[0] or order_closing._parse_day(foot[0] + after[0], day)) else ""
            read, at = read + (self._cover(_MARKS[pieces[n - 1]], span.removesuffix(foot)) + foot if n else "") + kept[0], kept.end()
        return read

    def _number(self, match: re.Match) -> str:
        run = match[0]
        if REF.fullmatch(run) or match["seen"] and (re.match(r"[A-Za-z]", run) or order_closing._parse_day(run, timezone.localdate())):
            return run
        sizes, after = [len(n) for n in re.findall(r"\d+", run)], match.string[match.end():]
        if len(sizes) > 1 and " " in run and re.match(r"\s?h(?:\d|\b)" if sum(sizes) in (10, 11) else r"\s?[^\W\d_]", after):  # "900 2 croissants": o último é da palavra
            return " ".join(_NUMBER.sub(self._number, part) for part in run.rsplit(" ", 1))
        return self.ref("número", run) if max(sizes) > 2 or sum(sizes) > 4 else run

    def _known(self, text: str) -> str:
        """O que a casa conhece, com ou sem acento, em qualquer caixa. O que ele tem de nome não apaga produto ("pão Maria")."""
        names = [("nome", name) for name in privacy._name_tokens([*privacy._known_names.get(), *(v for kind, v in self.house if kind == "nome")])]
        kept = [(ref.rsplit(" ", 1)[0], v) for ref, v in self.known.items() if ref.startswith("nome ") or len(v) > 4 and not ref.startswith(("número ", "restrição "))]  # a restrição a IA lê: só se guarda
        for kind, value in sorted({*names, *kept, *((k, v) for k, v in self.house if k != "nome")}, key=lambda each: (-len(each[1]), each)):
            for m in reversed(list(re.finditer(rf"(?<![\w\[]){re.escape(_fold(value))}(?!\w)", _fold(text)))):
                before = text[:m.start()]
                if (before.split() or [""])[-1].casefold() not in privacy._PRODUCT_NOUNS:
                    text = before + self.ref(kind, value) + text[m.end():]
        return text

    def _answer(self, text: str, clauses: Callable[[str], list]) -> str:
        """A resposta à pergunta da casa pelo endereço: cada trecho que ela reconhece some inteiro. As partes seguidas do complemento são um trecho só."""
        found, out = clauses(text), []
        for n, (piece, is_address) in enumerate(found):
            folded, after = _fold(piece), found[n + 1][0] if n + 1 < len(found) else ""
            if not is_address or folded in address._NO_COMPLEMENT | address._NO_NUMBER or "?" in after and not re.search(r"\d", folded) and not _UNIT.match(folded):
                out.append(("", piece))
            elif _UNIT.match(folded) and [kind for kind, _ in out[-2:]] == ["complemento", ""] and found[n - 1][1] is None:
                out[-2:] = [("complemento", out[-2][1] + out[-1][1] + piece)]
            else:
                label = (_LABEL.match(folded) or re.match("", folded)).end()
                out += [("", piece[:label])] * bool(label) + [("complemento" if _UNIT.match(folded) else "endereço", piece[label:])]
        return "".join(self._around(kind, piece) if kind else piece for kind, piece in out)

    def said(self, texts: Iterable[str]) -> list[str]:
        """As falas dele como a loja as recebe: idênticas, menos as que saem inteiras. O pedaço delas que já era referência também se apaga."""
        texts = [re.sub(r"[\0\x1f]", " ", str(each or "")) for each in texts]
        gone = unread(texts)
        lost, kept = (re.sub(r"\D", "", _CUT.join(text for n, text in enumerate(texts) if (n in gone) == out)) for out in (True, False))
        for ref, value in self.known.items():
            if ref.startswith("número ") and (digits := re.sub(r"\D", "", value)) and digits in lost and digits not in kept:
                self.known[ref] = SECRET
        return [SECRET if n in gone else text for n, text in enumerate(texts)]

    def hide_talk(self, texts: list[str], *, awaiting_address: Callable[[str], list] | None = None) -> list[str]:
        """As falas do cliente, em ordem, como a IA as lê. ``awaiting_address``: quem separa os trechos de endereço da última
        (``effect_site.address_clauses``), quando a casa espera por ele."""
        said, read = self.said(texts), []
        for n, text in enumerate(said):
            if text != SECRET:
                text = re.sub(r"[\[\]]", " ", text)  # colchete dele é só texto: referência, só a nossa
                text = self._known(self.floor(self._answer(text, awaiting_address) if awaiting_address and n == len(said) - 1 else text))
                text = re.sub(_ORDER, lambda m: m[0] if m[0].upper() in self.orders else self.ref("pedido", m[0]), text)
                text = _NUMBER.sub(self._number, text)
            read.append(text)
        return read

    def hide(self, text: str, *, awaiting_address: Callable[[str], list] | None = None) -> str:
        return self.hide_talk([text], awaiting_address=awaiting_address)[0]

    def cover(self, text: str) -> str:
        """O texto da casa como a IA o lê, e a última porta antes dela: sai o que se sabe pessoal, rua, telefone, documento e e-mail."""
        text = self._known(text)
        for kind, pattern in (("e-mail", telemetry._EMAIL_RE), *((_KINDS[c], p) for c, p, _ in privacy._DOMAIN_PATTERNS if c in ("address", "phone")),
                              ("número", telemetry._DOCUMENT_RE), ("número", telemetry._PHONE_RE)):
            text = pattern.sub(lambda m, kind=kind: m[0] if re.search(r"\d{4}-\d\d-\d\d", m[0]) else self._around(kind, m[0]), text)  # o dia da tela fica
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
    plain = _LINKS | tags | {"meu", "minha", "endereco", "manda", "entrega", "entregar", "quero"}
    return lambda text: [(piece, is_address and not (tags & set(words := _fold(piece).split()) and set(words) <= plain)) if is_address is not None
                         else (piece, None) for piece, is_address in address_clauses(text)]


def for_team(text: str) -> str:
    """A fala como a equipe a lê no cartão: o que ele escreveu, sem segredo, documento nem contato."""
    if unread([text]):
        return SECRET
    phones = [pattern for category, pattern, _ in privacy._DOMAIN_PATTERNS if category == "phone"]
    for label, pattern in (("e-mail", telemetry._EMAIL_RE), ("documento", telemetry._DOCUMENT_RE), *(("telefone", p) for p in (*phones, telemetry._PHONE_RE))):
        text = pattern.sub(f"[{label}]", text)
    return " ".join(text.split())
