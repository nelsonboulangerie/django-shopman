"""O que é pessoal na conversa vira referência ("[endereço 1]"): a IA passa a referência, o código põe o original.

Só esconde o que é dado da pessoa. Forma de pagamento, dia, quantidade e o resto da fala seguem à vista. O que é segredo
(senha, cartão, código longo) some sem volta: nenhuma ação precisa dele.

É uma lista de formas, não uma garantia. Fica à vista o que não tem forma: nome sozinho em minúscula ("sou a ana"), prédio ou
rua dita sem dizer que é uma ("é no san remo"), a
primeira metade de um número sem nome, enquanto a outra não chega, e o número da casa que chega depois da rua no meio de outra frase
("120 amanhã às 10h"), que tem a forma de uma quantidade.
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
#: Número dito por extenso, como o áudio chega.
_SAID = (r"(?i:zero|uma?|dois|duas|tr[êe]s|quatro|cinco|seis|meia|sete|oito|nove|dez|onze|doze|treze|quatorze|catorze|quinze|dezesseis|dezessete"
         r"|dezoito|dezenove|vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|duzentos|trezentos|quatrocentos|quinhentos"
         r"|seiscentos|setecentos|oitocentos|novecentos|mil)\b")
_SAID_NUMBER = rf"{_SAID}(?:\s+(?i:e\s+)?{_SAID})*"
_NUMBER = r"(?i:n[ºo°.]{0,2}\s*|n[uú]mero\s*)?\d{1,5}[A-Za-z]?\b(?!-\d|[:/]|\s*(?i:h\b|horas?\b|reais\b))|(?i:s/n)"
_CEP = r"(?<!\d)\d{2}\.?\d{3}[- ]?\d{3}(?!\d)"
_PIECE = rf"\b(?i:ap(?:to|artamento)?\.?|sala|bloco|bl\.|casa|andar|conj(?:unto)?\.?|cj\.?|lote|quadra)\s*(?:\d+\w*|[A-Z]\b|{_SAID_NUMBER})\b|\b\d{{1,2}}\s?[ºo°]?\s?(?i:andar)\b"
_STREET = rf"\b(?:(?i:rua|avenida|av|alameda|travessa|rodovia|estrada|praça|edif[íi]cio|condom[íi]nio|residencial)\s+|(?i:r|av)\.\s*){_NAME}(?:\s*,?\s*(?:{_NUMBER})|(?:\s+e\s+{_SAID})+)?"
#: Rua sem dizer que é rua: "moro na higienópolis 1340", "na belo horizonte 620 apto 31". O número fecha a frase ou puxa o complemento.
_PLACE = (r"(?<=\b(?i:na) )(?!(?i:sacola|loja|conta|minha|sua|segunda|ter[çc]a|quarta|quinta|sexta|entrega|retirada)\b)(?:[A-Za-zÀ-ÿ]+ ){1,3}\d{3,5}\b"
          r"(?=\s*(?:$|[,.;!?\n]|(?i:ap|bloco|casa|sala|perto|esquina|fundos)))")
_GLUED = r"(?:Rua|Avenida|Av)[A-ZÀ-Ý][A-Za-zÀ-ÿ]*\d\w*"
_ORDER = re.compile(r"\b[A-Z]{2,12}-\d{6}-[A-Z0-9]+\b|(?<=pedido )(?=[A-Z0-9-]*\d)[A-Z0-9-]{4,}\b", re.I)
_PERSON = r"[A-ZÀ-Ý][a-zà-ÿ]+(?:\s+(?:d[aeo]s?\s+)?[A-ZÀ-Ý][a-zà-ÿ]+)*"
#: Quem recebe, pelo tratamento, pelo parentesco ou por "é para": com o apartamento que vier colado.
_OTHER = (rf"(?:\b\d{{2,5}}\s+d[ao]\s+)?\b(?i:dona|sr\.?a?|senhora?|marido|esposa|esposo|mulher|m[ãa]e|pai|filh[ao]|irm[ãa]o?|namorad[ao]|amig[ao]|vizinh[ao]"
          rf"|porteir[ao]|sogr[ao]|ti[ao]|v[óô])\s+{_PERSON}(?:\s+d[ao]\s+\d{{2,5}}\b)?"
          rf"|(?:(?<=é para )|(?<=é pra ))(?!Entrega|Retirada|Hoje|Amanh|Segunda|Ter[çc]a|Quarta|Quinta|Sexta|S[áa]bado|Domingo|Pix){_PERSON}")
#: O número que ele diz ser telefone ou documento, mesmo incompleto ou por extenso; e o ditado que só um deles tem de comprido.
_TOLD = r"(?i:\b{lead}\b(?:\s+(?:é|eh|:|n[ºo°.]*|número|do|da|meu|minha))*\s*:?\s*)"
_DIGITS = rf"(?:\+?\d[\d .()/-]*\d\w?|{_SAID_NUMBER})"
_DICTATED = rf"\b{_SAID}(?:[\s,.-]+(?i:e\s+)?{_SAID}){{4,}}"
_SPOKEN_EMAIL = r"(?i)\b[\w.-]+(?:\s+ponto\s+[\w-]+){0,4}\s*(?:\barroba\b|@)\s*[\w-]+(?:\s*(?:\bponto\b|\.)\s*\w+)+"
#: Entre uma mensagem e outra, ao olhar todas juntas.
_CUT = "\x1f"
_RUN = r"[\d(][\d .()-]*+"
_JOINT = re.compile(rf"(?<![\d.()-])(?<![\d.()-] ){_RUN}(?:\s*[\n{_CUT}]\s*{_RUN})+(?:(?<= )(?!\w*[a-zà-ÿ]{{3}})|(?![\w,/:])|(?<=\d{{4}} ))")
_STREET_AHEAD = re.compile(rf"((?i:\b(?:rua|avenida|av\.?|alameda|travessa|praça))\s*[\n{_CUT}]\s*)([^\n{_CUT}]+)((?:[\n{_CUT}]\s*)?)(\d{{1,5}}\b)?")
_ISO_DAY = re.compile(r"\d{4}-\d\d-\d\d")  # o dia, como a tela o escreve
_BY_CATEGORY = {}
for _category, _pattern, _ in privacy._DOMAIN_PATTERNS:
    _BY_CATEGORY.setdefault(_category, []).append(_pattern)

#: Some sem volta.
_GONE = (
    re.compile(r"(?i)\b(?:senha|password|cvv)\s*(?:(?:é|:|=)\s*\S+|(?:\s\w+){0,3}?\s+(?=\S*\d)\S{3,})"),
    re.compile(r"(?i)\bcart[ãa]o[^\d,;.\n]{0,12}\d{4}[\d .-]*"), re.compile(r"(?<!\d)\d(?:[ .-]?\d){19,}"),
    re.compile(r"(?i)\b(?:cvv|cvc|c[óo]d(?:igo)?\.? de seguran[çc]a|cart[ãa]o\s+(?:é|eh|n[ºo°]|número|final))\D{0,4}\d[\d .-]*"), telemetry._BEARER_RE, telemetry._SECRET_ASSIGNMENT_RE,
    re.compile(r"(?<!\S)[^\s\[\]]{40,}"), *_BY_CATEGORY["numeric_identifier"])
#: Vira referência, na ordem em que se procura.
_KINDS: tuple[tuple[str, re.Pattern], ...] = (
    ("e-mail", telemetry._EMAIL_RE),
    ("e-mail", re.compile(_SPOKEN_EMAIL)),
    ("nome", re.compile(_OTHER)),
    ("endereço", re.compile(_STREET)),
    ("endereço", re.compile(_PLACE)),
    ("endereço", re.compile(_GLUED)),
    ("endereço", re.compile(r"(?<=endereço: )[^,;\n\[\]]+", re.I)),
    ("cep", re.compile(_CEP)),
    ("bairro", re.compile(r"(?:(?<=(?i:bairro) )|(?<=(?i:bairro): )|(?<=(?i:bairro) é ))(?:[A-ZÀ-Ý][\wà-ÿ]*(?:\s+[A-ZÀ-Ý][\wà-ÿ]*)*"
                          r"|(?!(?:voc[êe]s?|vcs?|que|é|fica|d[aeo]|a[íi]|aqui|todo|tal)\b)[a-zà-ÿ]+(?:\s+[a-zà-ÿ]+){0,2}(?=\s*(?:$|[,.;!?\n])))")),
    ("complemento", re.compile(_PIECE)),
    ("documento", telemetry._DOCUMENT_RE),
    *(("documento", p) for p in _BY_CATEGORY["cpf"]),
    *(("telefone", p) for p in _BY_CATEGORY["phone"]),
    ("telefone", telemetry._PHONE_RE),
    ("telefone", re.compile(_DICTATED)),
    *(("saúde", p) for p in _BY_CATEGORY["health"]),
)
#: Some sem volta, com o nome do que era (nenhuma ação usa).
_SENSITIVE = tuple((p, "[dado sensível omitido]") for p in (*_BY_CATEGORY["sensitive_belief"], *_BY_CATEGORY["minor"]))
#: Resposta curta ao número que falta ("620", "nº 620 B", "é 1340", "s/n").
_BARE = re.compile(rf"(\s*(?:(?:\w{{1,2}}\s+)+(?=\d{{3}}))?)({_NUMBER}|{_SAID_NUMBER})(\s*[.!]?\s*)")
#: Dito o que é, some antes de tudo, inteiro ou não.
_LED = tuple((kind, re.compile(f"({_TOLD.format(lead=lead)})({_DIGITS})")) for kind, lead in (
    ("documento", "(?:cpf|cnpj|rg)"), ("telefone", "(?:telefone|fone|celular|zap|zapzap|whats|whatsapp|contato)")))
_ABOUT_DOCUMENT = re.compile(r"(?i)\b(?:cpf|cnpj|rg)\b\W*(?:\w+\W+){0,2}$")
_CLAUSE = re.compile(r"(\s*(?:[;!?\n]|(?<!\d),|,(?!\d))\s*)")  # a vírgula de R$ 61,20 não separa nada


class Veil:
    """As referências de uma conversa. ``known`` é o que se guarda entre uma mensagem e outra."""

    def __init__(self, known: dict[str, str] | None = None, visible_orders: Iterable[str] = ()) -> None:
        self.known = dict(known or {})
        self.orders = {ref.upper() for ref in visible_orders}
        self._seen = {(ref.rsplit(" ", 1)[0], kept.casefold()): ref for ref, kept in self.known.items()}

    def ref(self, kind: str, value: str) -> str:
        """A referência deste valor, a mesma se ele já é conhecido."""
        value = " ".join(value.split())
        ref = self._seen.get((kind, value.casefold()))
        if ref is None:
            ref = f"{kind} {1 + sum(1 for known, _ in self._seen if known == kind)}"
            self.known[ref], self._seen[kind, value.casefold()] = value, ref
        return f"[{ref}]"

    def _swap(self, kind: str) -> Callable[[re.Match], str]:
        return lambda m: m[0].replace(m[0].strip(" ,"), self.ref(kind, m[0].strip(" ,")), 1)

    def hide_talk(self, texts: list[str], *, awaiting_address: bool = False) -> list[str]:
        """As falas do cliente em ordem, lidas juntas: o número e o endereço partidos entre mensagens somem em todas elas."""
        def joined(match: re.Match) -> str:
            pieces = [len(re.sub(r"\D", "", run)) for run in re.findall(_RUN, match[0])]
            area = pieces[0] == 2 and sum(pieces) in {10, 11}  # o DDD numa mensagem, o número na outra
            whole = max(pieces) in {10, 11} or max(pieces) > 7 and sum(pieces) < 13 and not area  # um número inteiro, e outra coisa ao lado
            amounts = pieces == [4, 4] and match[0].lstrip("(")[0] in "01"  # "1000" e "2000": telefone nenhum começa assim
            if whole or amounts or sum(pieces) < 8 or re.search(_CEP, match[0]):
                return match[0]
            kind = "documento" if _ABOUT_DOCUMENT.search(match.string[:match.start()]) else "telefone"
            return re.sub(_RUN, lambda run: SECRET if sum(pieces) > 12 else self.ref(kind, run[0].strip()) + run[0][len(run[0].rstrip()):], match[0])

        whole = _JOINT.sub(joined, _CUT.join(texts))
        whole = _STREET_AHEAD.sub(lambda m: m[1] + self.ref("endereço", m[2]) + m[3] + (self.ref("número", m[4]) if m[4] else ""), whole)
        parts, read = whole.split(_CUT), []
        for n, part in enumerate(parts, 1):
            read.append(self.hide(part, awaiting_address=awaiting_address and n == len(parts) or self._street_number(read, part)))
        return read

    def _street_number(self, read: list[str], part: str) -> bool:
        """O número sozinho logo depois da rua é o dela: com dois algarismos, se a rua veio sem número; com três, se é a correção."""
        street = re.search(r"\[(endereço \d+)\]\W*$", read[-1]) if read else None
        return bool(street) and len(re.sub(r"\D", "", part)) >= (3 if re.search(r"\d", self.known[street[1]]) else 2)

    def cover(self, text: str) -> str:
        """A última porta antes da IA: o que já se sabe pessoal, o telefone, o documento e o e-mail, venham de onde vierem."""
        for ref, kept in self.known.items():
            short = len(kept) < 5  # "Ana" é nome, "ana" pode ser pedaço de outra coisa
            if not kept.isdigit() and (not short or ref.startswith("nome ")):
                text = re.sub(rf"(?<![\w\[]){re.escape(kept)}(?!\w)", f"[{ref}]", text, flags=0 if short else re.I)
        for kind, pattern in _KINDS:
            if kind in {"documento", "telefone", "e-mail"}:
                text = pattern.sub(lambda m, swap=self._swap(kind): m[0] if _ISO_DAY.search(m[0]) else swap(m), text)
        return text

    def hide(self, text: str, *, awaiting_address: bool = False) -> str:
        """O texto como a IA o lê. ``awaiting_address``: a casa espera um pedaço do endereço, e um número só é ele."""
        text = privacy._URL_RE.sub(self._swap("link"), str(text or ""))
        for pattern in _GONE:
            text = pattern.sub(SECRET, text)
        text = _ORDER.sub(lambda m: m[0] if m[0].upper() in self.orders else self.ref("pedido", m[0]), text)
        pieces = {kept.casefold() for ref, kept in self.known.items() if ref.startswith("número ")}
        bare = lambda m: m[1] + self.ref("número", m[2]) + m[3] if awaiting_address or m[2].casefold() in pieces else m[0]  # noqa: E731
        text = "".join(bare(m) if (m := _BARE.fullmatch(part)) else part for part in _CLAUSE.split(text))
        for kind, pattern in _LED:
            text = pattern.sub(lambda m, kind=kind: m[1] + self.ref(kind, m[2]), text)
        for kind, pattern in _KINDS:
            text = pattern.sub(self._swap(kind), text)
        for pattern, label in _SENSITIVE:
            text = pattern.sub(label, text)
        return self._names(text)

    def _names(self, text: str) -> str:
        def said(match: re.Match) -> str:
            lead = privacy._NAME_LEAD.match(match.group(0))
            kept = match.group(0)[:lead.end()] if lead else ""
            return kept + self.ref("nome", match.group(0)[len(kept):].strip(" .!"))

        for pattern in privacy._NAME_PATTERNS:
            text = pattern.sub(said, text)
        for name in privacy._name_tokens(privacy._known_names.get()):
            text = re.sub(rf"(?<![\w\[]){re.escape(name)}(?!\w)", lambda m: m[0] if m.string[:m.start()].rstrip().rsplit(" ", 1)[-1].casefold()
                          in privacy._PRODUCT_NOUNS else self.ref("nome", m[0]), text, flags=re.I)
        return text

    def restore(self, text: str) -> str:
        """O original no lugar de cada referência conhecida; a desconhecida fica como está."""
        return REF.sub(lambda m: self.known.get(m[1], m[0]), text)


def for_team(text: str) -> str:
    """A fala como a equipe a lê no cartão: o que ele escreveu, sem segredo, documento nem contato."""
    for pattern in _GONE:
        text = pattern.sub(SECRET, text)
    for kind, pattern in _LED:
        text = pattern.sub(rf"\1[{kind}]", text)
    for kind, pattern in _KINDS:
        if kind in {"documento", "telefone", "e-mail"}:
            text = pattern.sub(f"[{kind}]", text)
    return " ".join(text.split())
