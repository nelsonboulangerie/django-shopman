"""O que é pessoal na conversa vira referência ("[número 1]"): a IA passa a referência, a loja põe o original.

Não se adivinha o que um número é: todo número de três algarismos ou mais que o cliente escreve vira referência, seja telefone, CEP, casa ou
quantidade, e a loja lê o original. Fora dos números, some o que a casa conhece (nome, endereço e contato dele e de quem recebe) e o que responde
à pergunta dela pelo endereço. Data, hora e valor em reais seguem à vista. Senha, cartão e código longo somem sem volta.

O que não some: o que ele conta por conta própria e a casa ainda não conhece, sem número nem forma de rua, nome ou e-mail (#6217).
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
SECRET = "[dado omitido]"
_CUT = "\x1f"  # entre uma mensagem e outra, ao ler as falas juntas
_HOUSE = {category: [p for c, p, _ in privacy._DOMAIN_PATTERNS if c == category] for category, *_ in privacy._DOMAIN_PATTERNS}
#: Some sem volta. "Qual a senha do wifi?" é pergunta, e segue.
_GONE = (re.compile(r"(?i)\b(?:senha|password)\b[^,;.!?\n\x1f]+(?=[,;.!\n\x1f]|$)"), re.compile(r"(?<!\d)(?:\d[ .-]?){12,}\d(?!\d)"),
         re.compile(r"(?<!\S)[^\s\[\]]{40,}"), telemetry._BEARER_RE, telemetry._SECRET_ASSIGNMENT_RE)
#: O número do cartão: dito como tal ("passa no cartão 1000 pães" é quantidade), ou inteiro em mais de uma mensagem.
_CARD_SAID = re.compile(r"(?i)\b((?:cart[ãa]o|cvv|c[óo]digo de seguran[çc]a)\b[^\d,.!?$\n\x1f]{0,40})(\d{4}(?:[ .-]?\d{4})+|\d{3,}(?![\d .-]*[^\W\d_]))")
_CARD_SPLIT = re.compile(r"(?<!\d)[3-6]\d{3}(?:(?:[\s\x1f.-]{0,3}\d{4}){3}|[\s\x1f.-]{0,3}\d{6}[\s\x1f.-]{0,3}\d{5})(?!\d)")
_ORDER = r"\b[A-Za-z]{2,12}-\d{6}-[A-Za-z0-9]+\b"
_NUMBER = re.compile(rf"(?P<seen>R\$\s*[\d.,]+|{_ORDER}|\b\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?\b(?![/-]?\d))|{REF.pattern}|[+(]*\d+(?:[ ().\-/]+\d+)*")
_AREA = re.compile(r"(?<!\d)\(?\d{2}\)?(?=\s*[\n\x1f]\s*\d[\d .-]{6})|(?<=\d{4}[\n\x1f])\d{1,2}(?=\s*(?:[\n\x1f]|$))")  # o DDD numa mensagem e o número na outra, ou o fim dele, sozinho
_SPOKEN = re.compile(r"(?i)\b(?:(?:zero|uma?|dois|duas|tr[êe]s|quatro|cinco|seis|meia|sete|oito|nove)\b[\s,.-]*){5,}")  # algarismo por algarismo, como o áudio chega
_WAY = r"\b(?i:rua|r\.|avenida|av\.?|alameda|travessa|rodovia|estrada|praça)\s+"
_STREET = re.compile(_WAY + r"(?:(?i:\b(?:prof|dra?|sen|gov|gen|cel|pres|st[oa])\.)|(?!\s+(?i:e|mas|que|pra|para|às|com|por|no|na|em|é|d[áa])\b)[^\d,;.!?\n\x1f\[\]])+(?:\s*,?\s*(?:n[ºo°.]*\s*)?\d+(?![:/h\d]))?")
#: As partes do complemento: a que tem número ou letra, a que tem nome, a posição, a referência. Ponto vizinho só conta ao lado de uma delas ou da rua.
_UNIT = r"(?i:ap(?:to|artamento)?|sala|bl(?:oco)?|torre|casa|c(?:on)?j(?:unto)?|lote|quadra|qd|lt|unidade|andar)\.?[ ]*(?:n[º°o.]*[ ]*)?"
_PIECE = re.compile(rf"(?P<way>{_WAY}\S+(?:\s+\S+)?)|\b(?:(?P<part>{_UNIT}(?:\d+\w*(?:[ -]?[A-Z]\b|-[a-z]\b)?|(?:[A-Zb-df-np-z]|(?<=(?i:bloco|torre) )[aeo])\b)|(?i:bloco|torre|edif[íi]cio|"
                    r"pr[ée]dio|condom[íi]nio|residencial)\s+(?:d[aeo]s?\s+)?(?:(?i:norte|sul|leste|oeste)\b|[A-ZÀ-Ý]\w+(?:\s+[A-ZÀ-Ý]\w+)*)|(?i:\d+[ºª°o]?\s+andar|t[ée]rreo|"
                    r"(?:casa\s+)?(?:[nd]?os\s+)?fundos|casa\s+da\s+frente)\b|(?i:(?:ponto\s+de\s+)?refer[êe]ncia)(?:\s*:|\s+é)?\s+[^,;.!?\n\x1f\[\]]+)|(?P<near>(?i:ao\s+lado|"
                    r"em\s+frente|perto|pr[óo]xim[ao]|atr[áa]s|esquina|port[ãa]o|interfone|cobertura|pr[ée]dio|edif[íi]cio|torre)\b"
                    r"(?:(?!\s+(?i:e|mas|que|pra|para|às|hoje|amanh[ãa]|quero)\b)[^,;.!?\n\x1f\[\]])*(?!\?)))")
_HOMES = {"ap", "casa", "sala", "conjunto", "unidade"}
_DAY = re.compile(r"\b(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)\b")


def _fold(text: str) -> str:
    """Sem acento e em minúsculas, letra por letra: a posição não muda."""
    return "".join(unicodedata.normalize("NFD", char)[0] for char in text).lower()


def _is_card(digits: str) -> bool:
    """O dígito verificador fecha (Luhn), e não são quantidades redondas em seguida."""
    return not re.fullmatch(r"(?:\d\d00)+", digits) and sum(sum(divmod(int(d) * 2, 10)) if n % 2 else int(d) for n, d in enumerate(reversed(digits))) % 10 == 0


def wipe(text: str) -> str:
    """O texto sem senha, cartão nem código longo. A loja também só o recebe assim: nada disso chega a sacola, pedido, equipe ou registro."""
    for pattern in _GONE:
        text = pattern.sub(SECRET, text)
    text = _CARD_SAID.sub(rf"\g<1>{SECRET}", text)
    return _CARD_SPLIT.sub(lambda m: _CUT.join(SECRET for _ in m[0].split(_CUT)) if _is_card(re.sub(r"\D", "", m[0])) else m[0], text)


class Veil:
    """As referências de uma conversa. ``known`` é o que se guarda entre uma mensagem e outra; ``house``, o que a casa sabe dele: ``(tipo, valor)``."""

    def __init__(self, known: dict[str, str] | None = None, visible_orders: Iterable[str] = (), house: Iterable[tuple[str, str]] = ()) -> None:
        self.known = dict(known or {})
        self.orders = {ref.upper() for ref in visible_orders}
        self.house = [(kind, value) for kind, value in house if len(value) > 2]

    def ref(self, kind: str, value: str) -> str:
        """A referência deste valor, a mesma se ele já é conhecido. De um número, a loja recebe só os algarismos."""
        value = re.sub(r"\D", "", value) if kind == "número" and re.search(r"\d", value) else " ".join(value.split())
        for ref, kept in self.known.items():
            if ref.startswith(f"{kind} ") and kept.casefold() == value.casefold():
                return f"[{ref}]"
        ref = f"{kind} {1 + sum(1 for known in self.known if known.startswith(f'{kind} '))}"
        self.known[ref] = value
        return f"[{ref}]"

    def _swap(self, kind: str) -> Callable[[re.Match], str]:
        def swapped(match: re.Match) -> str:  # o que se partiu em duas mensagens ganha uma referência em cada
            parts = [(part, part.strip(" ,\n")) for part in match[0].split(_CUT)]
            return _CUT.join(part.replace(said, self.ref(kind if re.search(r"[^\W\d_]", said) else "número", said), 1) if said else part for part, said in parts)
        return swapped

    def _complement(self, text: str) -> str:
        """O complemento é a soma das partes ditas para o mesmo endereço, e uma referência só em todas elas: a IA não tem como passar um pedaço à loja.
        A parte que se repete corrige; outra rua, ou outra casa dita à parte, é outro endereço."""
        groups, way, end = [({}, [])], "", None
        for m in _PIECE.finditer(text):
            beside = end is not None and re.fullmatch(r"[\s,;/-]*(?:e\s+)?", text[end:m.start()])
            alone = (text[:m.start()][-1:] or _CUT) == _CUT == (text[m.end():].lstrip(".! ")[:1] or _CUT)
            if m["way"]:
                if way not in ("", way := " ".join(_fold(m[0]).strip(",").split())):
                    groups.append(({}, []))
            elif not (m["part"] or beside or end is not None and (alone or _CUT not in text[end:m.start()])):
                continue
            else:
                words = re.findall(r"[a-z]{2,}", _fold(m[0]))
                kind = "fundos" if words[-1] == "fundos" else re.sub("^(ap|bl).*", r"\1", words[0])
                if kind in _HOMES and groups[-1][0].keys() & _HOMES - {kind} and not beside:
                    groups.append(({}, []))
                groups[-1][0][kind] = m[0].strip()
                groups[-1][1].append(m)
            end = m.end()
        for m, ref in reversed([(m, self.ref("complemento", ", ".join(parts.values()))) for parts, found in groups for m in found]):
            text = text[:m.start()] + ref + text[m.end():]
        return re.sub(r"(\[complemento \d+\])(?:[ ,;/-]*(?:e )?\1)+", r"\1", text)

    def _number(self, match: re.Match) -> str:
        run = match[0]
        if REF.fullmatch(run) or match["seen"] and (re.match(r"[A-Za-z]", run) or order_closing._parse_day(run, timezone.localdate())):
            return run
        sizes, after = [len(n) for n in re.findall(r"\d+", run)], match.string[match.end():match.end() + 2]
        if len(sizes) > 1 and " " in run and re.match(r"\s?[^\W\d_]", after) and sum(sizes) not in (10, 11):  # "900 2 croissants": o último é da palavra
            head, last = run.rsplit(" ", 1)
            return " ".join(_NUMBER.sub(self._number, part) for part in (head, last))
        return self.ref("número", run) if max(sizes) > 2 or sum(sizes) > 4 else run

    def _known(self, text: str) -> str:
        """O que a casa conhece, com ou sem acento, em qualquer caixa. O que ele tem de nome não apaga produto ("pão Maria")."""
        names = [("nome", name) for name in privacy._name_tokens([*privacy._known_names.get(), *(v for kind, v in self.house if kind == "nome")])]
        kept = [(ref.rsplit(" ", 1)[0], v) for ref, v in self.known.items()
                if ref.startswith("nome ") or len(v) > 4 and not v.isdigit() and not ref.startswith("restrição ")]  # a restrição a IA lê: só se guarda
        for kind, value in sorted({*names, *kept, *((k, v) for k, v in self.house if k != "nome")}, key=lambda each: (-len(each[1]), each)):
            for m in reversed(list(re.finditer(rf"(?<![\w\[]){re.escape(_fold(value))}(?!\w)", _fold(text)))):
                before = text[:m.start()]
                if (before.split() or [""])[-1].casefold() not in privacy._PRODUCT_NOUNS:
                    text = before + self.ref(kind, value) + text[m.end():]
        return text

    def _answer(self, text: str, clauses: Callable[[str], list]) -> str:
        """A resposta à pergunta da casa pelo endereço, pelos trechos que ela mesma reconhece; pergunta, dia e "sem complemento" seguem."""
        found, out = clauses(text), ""
        for n, (piece, is_address) in enumerate(found):
            folded, after = _fold(piece), found[n + 1][0] if n + 1 < len(found) else ""
            if not is_address or "?" in after or folded in address._NO_COMPLEMENT | address._NO_NUMBER:
                out += piece
            elif not REF.search(piece) and (_STREET.search(piece) or not re.search(r"\d", piece)):
                when = _DAY.search(folded) or order_closing._parse_day(folded, timezone.localdate())
                out += piece if when and not _STREET.search(piece) else self.ref("endereço", piece)
            else:
                out += piece if order_closing._TIME_RE.search(folded) else re.sub(rf"{REF.pattern}|\d(?:[\d .-]*\d)?", lambda m: m[0] if m[1] else self._swap("número")(m), piece)
        return out

    def said(self, texts: Iterable[str]) -> list[str]:
        """As falas dele, juntas, como a loja as recebe (``wipe``). O pedaço de cartão que já era referência também se apaga."""
        text = _CUT.join(re.sub(r"[\0\x1f]", " ", str(each or "")) for each in texts)
        clean = wipe(text)
        before, after = re.sub(r"\D", "", text), re.sub(r"\D", "", clean)
        for ref, value in self.known.items():
            if ref.startswith("número ") and value in before and value not in after:
                self.known[ref] = SECRET
        return clean.split(_CUT)

    def hide_talk(self, texts: list[str], *, awaiting_address: Callable[[str], list] | None = None) -> list[str]:
        """As falas do cliente, em ordem e lidas juntas, como a IA as lê. ``awaiting_address``: quem separa os trechos de endereço da última
        (``effect_site.address_clauses``), quando a casa espera por ele."""
        text = re.sub(r"[\[\]]", " ", _CUT.join(self.said(texts)).replace(SECRET, "\0"))  # colchete dele é só texto: referência, só a nossa
        text = text.replace("\0", SECRET)
        text = self._known(self._complement(privacy._URL_RE.sub(self._swap("link"), text)))  # antes do cadastro, que só sabe uma parte
        text = telemetry._EMAIL_RE.sub(self._swap("e-mail"), text)
        *before, last = text.split(_CUT)
        text = _CUT.join([*before, self._answer(last, awaiting_address) if awaiting_address else last])
        for kind, pattern in (("endereço", _STREET), ("pedido", re.compile(_ORDER))):
            text = pattern.sub(lambda m, swap=self._swap(kind): m[0] if m[0].upper() in self.orders else swap(m), text)
        for pattern in privacy._NAME_PATTERNS:
            text = pattern.sub(self._said_name, text)
        text = _NUMBER.sub(self._number, _SPOKEN.sub(self._swap("número"), _AREA.sub(self._swap("número"), text)))
        for pattern in _HOUSE["health"]:
            text = pattern.sub(self._swap("saúde"), text)
        for pattern in (*_HOUSE["sensitive_belief"], *_HOUSE["minor"]):
            text = pattern.sub("[dado sensível omitido]", text)
        return text.split(_CUT)

    def _said_name(self, match: re.Match) -> str:
        lead = privacy._NAME_LEAD.match(match[0])
        kept = match[0][:lead.end()] if lead else ""
        return kept + self.ref("nome", match[0][len(kept):].strip(" .!"))

    def hide(self, text: str, *, awaiting_address: Callable[[str], list] | None = None) -> str:
        return self.hide_talk([text], awaiting_address=awaiting_address)[0]

    def cover(self, text: str) -> str:
        """O texto da casa como a IA o lê, e a última porta antes dela: sai o que se sabe pessoal, rua, telefone, documento e e-mail."""
        text = self._known(text)
        for kind, pattern in (("e-mail", telemetry._EMAIL_RE), ("endereço", _STREET), ("número", _HOUSE["phone"][0]), ("número", telemetry._DOCUMENT_RE),
                              ("número", telemetry._PHONE_RE)):
            text = pattern.sub(lambda m, swap=self._swap(kind): m[0] if re.search(r"\d{4}-\d\d-\d\d", m[0]) else swap(m), text)  # o dia da tela fica
        return text

    def restore(self, text: str) -> str:
        """O original no lugar de cada referência conhecida; a desconhecida fica como está."""
        return REF.sub(lambda m: self.known.get(m[1], m[0]), text)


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


def for_team(text: str) -> str:
    """A fala como a equipe a lê no cartão: o que ele escreveu, sem segredo, documento nem contato."""
    text = wipe(text)
    for label, pattern in (("e-mail", telemetry._EMAIL_RE), ("documento", telemetry._DOCUMENT_RE), ("telefone", _HOUSE["phone"][0]), ("telefone", telemetry._PHONE_RE)):
        text = pattern.sub(f"[{label}]", text)
    return " ".join(text.split())
