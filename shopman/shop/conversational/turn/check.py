"""A conferência: só estrutura e valores. Nenhuma lista de frases.

A IA escreve o texto e não declara de onde tirou: quem acha o apoio é o código, frase por frase e por espécie (hora, data, dinheiro, desconto,
quantidade). Um marcador traz item e dia: na frase que fala de um item só valem os dele, e o de um dia (``quantity@2026-12-29``) só se ela, ou a
anterior, diz esse dia. O número escrito à mão só passa se é o que um marcador válido ali escreveria, a quantidade que o cliente disse ou, na
pergunta que propõe, a da proposta. O dinheiro que só o cliente disse não vira dinheiro da loja, e a hora, a data e o prazo dele não viram promessa dela:
a hora dele só se repete para negar, e só se a loja não a oferece.
"""
import re
from functools import cache

MARK = re.compile(r"\{([^{}\s.]+)(?:\.([a-z_]+(?:@\d{4}-\d\d-\d\d)?))?\}")
#: Entre colchetes, só a marca do que a IA não vê ("[endereço omitido]"), sem algarismo, sai da vista: conta como um número que ele disse, e nunca como preço. Se ela
#: existe nesta conversa, quem confere é o turno, ao pôr de volta o que ele escreveu. O outro sinal é o lugar de um marcador.
HIDDEN, UNREAD, UNSEEN, PLACED = re.compile(r"\[[^\[\]]*\]"), re.compile(r"\[[^\[\]\d]+\]"), "\x00", "\x01"
#: Um número e a espécie dele; "farinha T55" não é conta, e o preço zero se escreve por extenso.
NUMBER = re.compile(r"(R\$\s*)?(\x00|(?<!\d)(?<!(?-i:[A-Z]))\d+(?:[.,:h/]\d+)*)(\s*h(?:oras?)?\b|\s*%|\s*rea(?:l|is)\b)?|\b(gr[áa]tis|gratuit[oa]s?)\b", re.I)
#: O campo que é só um valor; dinheiro sem algarismo; marcador torto ou colado num algarismo; e o que vem depois de uma quantidade.
BARE, MONEY = re.compile(r"(?:R\$\s*)?[\d.,]+"), re.compile(r"R\$|\breais\b|\bcentavos?\b|(?:\x01|\bum)\s*real\b", re.I)
BROKEN, COUNTED = re.compile(r"[{}]|[\d\x01]\x01|\x01[.,]?\d"), re.compile(r"\s*(?:[^\W\d_]|[{×\x01])|.*\?$")
#: O número que diz quando, e não quanto, sem trazer a hora nem a barra da data: "às 10", "dia 30", "em 40 minutos".
WHEN, LASTS = re.compile(r"(?:\b[àÀ]s|\b(?:at[ée]|desde|para|pr[ao]s?)\s+as|\bdas|\bdia)\s+$", re.I), re.compile(r"\s*(?:min(?:utos?)?|horas?|dias?|semanas?|m[êe]s(?:es)?)\b", re.I)
LASTED = re.compile(r"\b(?:em|h[áa]|por|daqui\s+a|dentro\s+de)\s+(?:at[ée]\s+)?$", re.I)
#: A frase que nega a hora: "às 10h não dá". "Não tem problema, às 10h" não nega.
DENIES = re.compile(r"\bn[ãa]o\b(?!\s+(?:tem\s+|h[áa]\s+)?(?:problema|se\s+preocup))|\bnem\b", re.I)
#: Os campos de um dia que são nomes dele, os que um marcador sem campo escreve, e onde acaba uma frase: o ponto entre parênteses é abreviatura.
DAY_NAMES, NAMES, PHRASE = ("day", "weekday", "date"), ("name", "day", "ref"), re.compile(r"(?<=[.!?])\s+(?![^()]*\))|\n+")


def _kind(found: re.Match, cited: bool = False) -> str:
    """O número de um jeito só: 09:00, 9h00 e 9h são o mesmo; R$ 5,00 e 5 reais também; 12 pães não são 12h. Como se cita (``cited``), a conta leva
    o começo do que se conta: "150 g" não são 150 rosas, "3x" são três do item, e "18 x 10" é medida."""
    money, number, unit, free = found.groups()
    unit = (unit or "").strip().lower()
    if free:
        return "$0"
    if "/" in number:
        return "/".join(part.lstrip("0") for part in number.split("/"))
    if unit.startswith("h") or re.search("[:h]", number):
        hour, _, minute = number.replace(":", "h").partition("h")
        return f"{int(hour) if hour.isdigit() else hour}h{'' if minute == '00' else minute}"
    if money or unit[:3] == "rea" or re.search(r",\d\d$", number):
        return "$" + number.removesuffix(",00")
    after = re.match(r"\s*([^\W\d_]|×)?(\s*\d)?", found.string[found.end():]) if cited and not unit else None
    return (number.lstrip("0") or "0") + (unit if not after else "#" if after[2] else (after[1] or ".").lower().replace("×", "x"))


def _numbers(text: str, cited: bool = False) -> set[str]:
    return {_kind(found, cited) for found in NUMBER.finditer(UNREAD.sub(UNSEEN, text))}


def _clock(found: re.Match) -> str:
    """A hora ou a data que este número diz, como ``_kind`` a escreve ("10h", "30/"); vazio, se ele conta alguma coisa. O prazo é "?": só a loja o tem."""
    kind, before = _kind(found), found.string[:found.start()]
    if kind[0] == "$" or kind[-1] == "%" or found[2] == UNSEEN:
        return ""
    if LASTS.match(found.string, found.end()) and not (found[3] or "").strip():
        return "?"
    if "h" in kind or "/" in kind:
        return kind if not LASTED.search(before) or "/" in kind else "?"
    said = WHEN.search(before)
    if said and said[0][-3:-1].lower() == "as" and re.match(r"\s*[^\W\d_]{3,}", found.string[found.end():]):
        return ""  # "para as 9 unidades"; "às 9" é sempre hora
    return "" if not said else f"{kind}/" if said[0].lower().startswith("dia") else f"{kind}h"


def _hours(text: str) -> list[int]:
    """As horas de um texto, em minutos."""
    return [int(hour) * 60 + int(minute or 0) for hour, minute in (kind.split("h") for kind in _numbers(text) if re.fullmatch(r"\d+h\d*", kind))]


def _offered(clock: str, labels: set[str], closes: int) -> bool:
    """A loja oferece esta hora: a de uma lista, a de dentro de uma faixa, ou a que vem depois de um "a partir das", até ela fechar."""
    [at] = _hours(clock) or [None]
    return at is None or any(min(hours) <= at <= (max(hours) if "partir" not in label.lower() else closes) for label in labels if (hours := _hours(label)))


def _day(field: str) -> str:
    return field.partition("@")[2]


def _list(value) -> list:
    return [value] if isinstance(value, str) else value if isinstance(value, list) else []


def _starts(text: str, name: bool = False) -> list[str]:
    """O começo de cada palavra: "a baguete" e "Baguette de Tradition" se encontram por ele. Num nome, só as que têm maiúscula: "para" não é o pão."""
    return [word[:4].lower() for word in re.findall(r"\w{4,}", text) if not name or word[0].isupper()]


def _value(facts: dict, ref: str, field: str) -> str:
    fields = facts.get(ref) or {}
    return str(fields.get(field) or "") if field else next((str(fields[name]) for name in NAMES if fields.get(name)), "")


def _named_days(text: str, facts: dict) -> set[str]:
    """Os dias de que o texto fala, pelos nomes que a tela dá a cada um."""
    return {ref for ref, fields in facts.items() if "weekday" in fields for name in DAY_NAMES
            if fields.get(name) and re.search(rf"(?<!\w){re.escape(fields[name])}(?!\w)", text, re.I)}


def _spoken(text: str, items: dict[str, str]) -> set[str]:
    """Os itens de que o texto fala: pelo nome inteiro, pela primeira palavra dele ou por outra igual; na dúvida entre parecidos, todos."""
    named, low = _whole(text, items)
    said, whole = set(_starts(low)), set(re.findall(r"\w{5,}", low))
    if not named and not any(set(_starts(name, True)[:1]) & said or whole & {w.lower() for w in re.findall(r"\b[A-ZÀ-Ý]\w{4,}", name)} for name in items.values()):
        return set()
    return named | {ref for ref, name in items.items() if set(_starts(name, True)) & said}


def _whole(text: str, items: dict[str, str]) -> tuple[set[str], str]:
    """Os itens de nome inteiro no texto, sem o que vem entre parênteses, e o que sobra dele; o mais longo primeiro, que um pode conter o outro."""
    low, found = text.lower(), set()
    for ref, name in sorted(((ref, name.split(" (")[0].lower()) for ref, name in items.items()), key=lambda item: -len(item[1])):
        if re.search(rf"(?<!\w){re.escape(name)}", low):
            low, found = low.replace(name, " "), found | {ref}
    return found, low


def nearest(text: str, items: dict[str, str], first: bool = False) -> set[str]:
    """Os itens de que o texto fala, sem os que só dividem com eles parte do nome; quem tem o nome inteiro escrito, só eles. Com ``first``, só os que ele
    chama pela primeira palavra: "gergelim" sozinho é ingrediente, não a baguete dele."""
    if whole := _whole(text, items)[0]:
        return whole
    said = set(_starts(text))
    shared = {ref: set(_starts(items[ref], True)) & said for ref in _spoken(text, items)}
    led = {ref for ref in shared if set(_starts(items[ref], True)[:1]) & said}
    return {ref for ref, words in shared.items() if (ref in led or not (led or first)) and not any(words < other for other in shared.values())}


def subjects(text: str, said: str, facts: dict) -> tuple[set[str], set[str]]:
    """De que itens e dias o texto fala; se não diz, os da fala a que responde."""
    items = {ref: fields["name"] for ref, fields in facts.items() if fields.get("name") and fields.get("price")}
    return nearest(text, items, True) or nearest(said, items, True) or nearest(text, items) or nearest(said, items), _named_days(text, facts) or _named_days(said, facts)


def repeats(part: str, receipts: list[str]) -> bool:
    """A frase só repete o recibo da casa, que sai na mesma mensagem ("Pedido registrado.")."""
    words = set(_starts(re.split(",", part)[0]))
    return bool(words) and not _numbers(part) and any(words <= set(_starts(text)) for text in receipts)


def _join(before: str, value: str) -> str:
    """O valor posto na frase. O que ela já dizia dele não se repete ("na quarta, " + "quarta, 30/12")."""
    words, starts = value.split(), [m.start() for m in re.finditer(r"\S+", before)]
    plain = [w.strip(",.;:").lower() for w in (*before.split(), *words)]
    for size in range(min(len(words), len(starts)), 0, -1):
        if plain[len(starts) - size:len(starts)] == plain[len(starts):len(starts) + size]:
            return before[:starts[-size]] + value
    return before + value


def message(parts: list[str], facts: dict[str, dict[str, str]], lists: dict[str, dict[str, str]], about: dict[str, set[str]],
            said: str, asked: str, offer: dict | None = None) -> tuple[list[str | None], list[str]]:
    """As frases prontas para sair, com ``None`` no lugar das reprovadas, e os problemas destas. ``lists``: as listas da tela; ``about``: as de cada dia e
    o que cada ação tratou; ``said``: o que o cliente escreveu; ``asked``: a última fala, que diz de que item é a resposta sem nome; ``offer``: a proposta."""
    items = {ref: fields["name"] for ref, fields in facts.items() if fields.get("name") and fields.get("price")}
    spoken = cache(lambda text: _spoken(text, items))  # os itens de que o texto fala
    everything, dated = {**facts, **lists}, {ref: about.get(ref, set()) for ref, fields in facts.items() if "weekday" in fields}
    public = {ref for ref, fields in facts.items() if ref not in items and "answer" not in fields}
    in_play = spoken(_part(" ".join(parts), facts)) | set().union(*about.values()) & set(items)
    heard = {UNSEEN} | {n for n in _numbers(said) if n[0] != "$" and n[-1] != "%"}
    listed = {label for options in lists.values() for label in options.values() if _hours(label)}
    closes = max((hour for fields in facts.values() if "weekday" in fields for value in fields.values() for hour in _hours(value)), default=24 * 60)

    def sustained(m: re.Match, told: set[str], more: set[str]) -> bool:
        """O número tem apoio: o que conta alguma coisa, o da loja ou o que ele disse; o que diz quando, só o da loja, ou a hora que se nega e ela não oferece."""
        if not (when := _clock(m)):
            return bool({_kind(m), _kind(m, True), _kind(m) + "x" * bool(COUNTED.match(m.string, m.end()))} & (told | more))
        if {when, _kind(m, True)} & told or when[-1] == "/" and any(n.startswith(when) for n in told):
            return True
        start, end = (max(m.string.rfind(mark, 0, m.start()) for mark in ",;") + 1, min((at for mark in ",;" if (at := m.string.find(mark, m.end())) > 0), default=None))
        return when[-1] != "/" and {when, _kind(m), when[:-1]} & heard and bool(listed) and not _offered(when, listed, closes) and bool(DENIES.search(m.string[start:end]))

    def fits(ref: str, field: str, value: str, here: set[str], words: str) -> bool:
        """O valor é do que a frase fala: o de um item, na frase dele; o total de vários, na que diz quais e quantos, para não virar o preço de um."""
        if not here or spoken(value) & here or {*about.get(ref, ())} & here or ref in here and (field == "price" or value.isdigit()):
            return True
        if not BARE.fullmatch(value) and "R$" not in value:
            return ref in here or ref not in items and not spoken(value)
        rows = [v for f, v in everything[ref].items() if v.isdigit() and not _day(f) or ref not in items and spoken(v)]
        whole = ref in here or all(spoken(row) <= here for row in rows) and any(map(spoken, rows))
        return whole and {n for row in rows for n in _numbers(row) if n.isdigit()} - {"1"} <= _numbers(words)

    def told(here: set[str], near: set[str], days: set[str], words: str) -> set[str]:
        """Os números que os marcadores que valem nesta frase escreveriam."""
        answers = {ref for ref, fields in facts.items() if "answer" in fields and len({*_starts(words)} & {*_starts(" ".join(fields.values()))}) > 1
                   and (not here or here & spoken(fields["answer"]))}  # a resposta geral da casa não fala deste item
        # Na frase que fala de um item, não vale o resultado de outro, nem a hora de uma lista: ela é de buscar ou receber, não a de ele sair.
        elsewhen = set().union(*(found for day, found in dated.items() if day not in days)) - set().union(*(dated[day] for day in days)) if days else set()
        foreign = {ref for ref in public if about.get(ref, set()) & set(items) and not about[ref] & here} if here else elsewhen
        return set().union(*(_numbers(f"{value}x" if value.isdigit() else value, True)
                             for ref in (near or in_play) | answers | (public | (set() if here else set(lists))) - foreign
                             for field, value in everything.get(ref, {}).items() if (_day(field) or None) in {None, *days} and fits(ref, field, value, here, words)))

    def wrong_mark(mark: re.Match, here: set[str], near: set[str], days: set[str], words: str) -> str:
        """Por que este marcador não vale nesta frase, se não vale."""
        value, day = _value(facts, mark[1], mark[2]), _day(mark[2] or "")
        return ("não tem valor" if not value else f"é do dia {day}, e a frase não diz esse dia" if day and day not in days
                else "não é do item de que a frase fala" if mark[1] in items and near and mark[1] not in near or not fits(mark[1], mark[2] or "", value, here, words)
                else "é uma quantidade: diga de quê, logo depois" if value.isdigit() and not day and not COUNTED.match(mark.string, mark.end()) else "")

    texts, problems, last, near = [], [], set(), spoken(asked)
    for part in parts:
        wrong = []
        for raw in PHRASE.split(part):
            words = _part(raw, facts)
            here, named = spoken(words), _named_days(words, facts)
            near, days, last = here or near, named or last, named  # sem nome, a frase fala do item de antes; sem dia, do dia da anterior
            wrong += [f"{mark[0]} {why}" for mark in MARK.finditer(raw) if (why := wrong_mark(mark, here, near, days, words))]
            asks = isinstance(offer, dict) and raw.endswith("?") and (not here or offer.get("item") in here | {None})
            may, more = told(here, near, days, words), heard | ({str(offer.get("quantity"))} if asks else set())
            literal = UNREAD.sub(UNSEEN, MARK.sub(PLACED, re.sub(r"[\x00\x01]", " ", raw)))
            literal = re.sub(r"[\w-]*[^\W\d][\w-]*", lambda m: " " if m[0] in facts else m[0], literal)  # o número de um pedido não é conta
            when = {m[0].strip() for m in NUMBER.finditer(literal) if _clock(m) and not sustained(m, may, more)}
            left = NUMBER.sub(lambda m, may=may, more=more: " " if sustained(m, may, more) else m[0], literal)
            if loose := sorted({m[0].strip() for m in NUMBER.finditer(left)} or {m[0] for m in MONEY.finditer(left)}):
                wrong.append(f"{', '.join(sorted(when))}: hora, data e prazo só a loja diz. Use o que a tela mostra; se ela não mostra, faça a ação ou veja o dia antes de afirmar" if when else
                             f"{', '.join(loose)} é o que ele disse, não a loja: não repita o número (\"o valor que você pediu\")" if _numbers(left) & _numbers(said) else
                             f"a loja não mostra: {', '.join(loose)}. Use o marcador, ou não diga; preço e estoque vão na mesma frase do nome do item e do dia")
            wrong += ["marcador malformado"] * bool(BROKEN.search(literal))
        problems += [f"{w} (em: {part[:80]})".replace(UNSEEN, "[...]").replace(PLACED, "{...}") for w in wrong]
        texts.append(None if wrong else _part(part, facts))
    return texts, problems


def _part(raw: str, facts: dict) -> str:
    """O texto com o valor no lugar de cada marcador."""
    text, end = "", 0
    for match in MARK.finditer(raw):
        text = _join(text + raw[end:match.start()], _value(facts, match[1], match[2]))
        end = match.end() + (text[-1:] == "h" and re.match(r"h\b", raw[match.end():]) is not None)  # o valor já traz o "h" da hora
    return " ".join((text + raw[end:]).split())


def arguments(action, given: dict, facts: dict, choices: dict) -> list[str]:
    """Os problemas dos argumentos de uma ação, pelo que a tela mostra."""
    problems = [f"falta {name}" for name, arg in action.args.items() if arg.required and given.get(name) in (None, "")]
    known, words = (lambda v: isinstance(v, str) and v in facts, "não está na tela"), (lambda v: isinstance(v, str), "precisa ser texto")
    rules = {
        "quantity": (lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0, "precisa ser um número inteiro"),
        "items": (lambda v: all(map(known[0], _list(v) or [None])), "precisa ser uma lista de referências da tela"),
        "item": known, "order": known, "text": words, "day": words}
    for name, value in given.items():
        arg = action.args.get(name)
        if arg is None:
            problems.append(f"{name} não existe em {action.name}")
        elif value not in (None, ""):
            holds, why = rules.get(arg.kind, (lambda v, arg=arg: v in arg.values, f"precisa ser um de: {', '.join(arg.values)}"))
            if not holds(value):
                problems.append(f"{name} {value} {why}")
    return problems
