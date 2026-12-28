"""A conferência: só estrutura e valores. Nenhuma lista de frases.

A IA escreve o texto e não declara de onde tirou: quem acha o apoio é o código. Cada número tem espécie (hora, data, dinheiro, desconto,
quantidade) e só se apoia em outro igual que a loja mostra. Dia, horário, sacola, pedido e resultado valem em qualquer frase. Preço e
quantidade são de um item, e só valem na frase que fala dele; os de um dia (``quantity@2026-12-29``), só quando a mensagem fala desse dia.
O dinheiro que só o cliente disse não vira dinheiro da loja.
"""
from __future__ import annotations

import re

MARK = re.compile(r"\{([^{}\s.]+)(?:\.([a-z_]+(?:@\d{4}-\d\d-\d\d)?))?\}")
#: Referência ao que o cliente escreveu e a IA não vê ("[endereço 1]", "[número 1]"). Na conferência ela é um número que ele disse: serve de quantidade, nunca de preço.
HIDDEN, UNSEEN = re.compile(r"\[[^\[\]]*\]"), "999999999"
#: Um número e a espécie dele; o preço zero se escreve por extenso.
NUMBER = re.compile(r"(R\$\s*)?(\d+(?:[.,:h/]\d+)*)(\s*h(?:oras?)?\b|\s*%|\s*reais\b)?|\b(gr[áa]tis|gratuit[oa]s?)\b", re.I)
#: Os campos de um dia que são nomes dele, e os que um marcador sem campo escreve.
DAY_NAMES, NAMES = ("day", "weekday", "date"), ("name", "day", "ref")


def _kind(found: re.Match) -> str:
    """O número de um jeito só: 09:00, 9h00 e 9h são o mesmo; R$ 5,00 e 5 reais também; 12 pães não são 12h."""
    money, number, unit, free = found.groups()
    unit = (unit or "").strip().lower()
    if free:
        return "$0"
    if "/" in number:
        return "/".join(part.lstrip("0") for part in number.split("/"))
    if unit.startswith("h") or re.search("[:h]", number):
        hour, _, minute = number.replace(":", "h").partition("h")
        return f"{int(hour) if hour.isdigit() else hour}h{'' if minute == '00' else minute}"
    if money or unit == "reais" or re.search(r",\d\d$", number):
        return "$" + number.removesuffix(",00")
    return number.lstrip("0") + unit if number.strip("0") else "0" + unit


def _numbers(text: str) -> set[str]:
    return {_kind(found) for found in NUMBER.finditer(HIDDEN.sub(UNSEEN, text))}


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
    low, named = text.lower(), set()
    for ref, name in sorted(items.items(), key=lambda item: -len(item[1])):  # o nome mais longo primeiro: um pode conter o outro
        if re.search(rf"(?<!\w){re.escape(name.lower())}", low):
            low, named = low.replace(name.lower(), " "), named | {ref}
    said, whole = set(_starts(low)), set(re.findall(r"\w{5,}", low))
    if not named and not any(set(_starts(name, True)[:1]) & said or whole & {w.lower() for w in re.findall(r"\b[A-ZÀ-Ý]\w{4,}", name)} for name in items.values()):
        return set()
    return named | {ref for ref, name in items.items() if set(_starts(name, True)) & said}


def _whole(text: str, items: dict[str, str]) -> set[str]:
    """Os itens de nome inteiro no texto, sem o que vem entre parênteses; o mais longo primeiro, que um pode conter o outro."""
    low, found = text.lower(), set()
    for ref, name in sorted(((ref, name.split(" (")[0].lower()) for ref, name in items.items()), key=lambda item: -len(item[1])):
        if re.search(rf"(?<!\w){re.escape(name)}", low):
            low, found = low.replace(name, " "), found | {ref}
    return found


def _led(text: str, items: dict[str, str]) -> set[str]:
    """Os que o texto chama pela primeira palavra do nome: "gergelim" sozinho é ingrediente, não a baguete dele."""
    said = set(_starts(text))
    return {ref for ref in nearest(text, items) if set(_starts(items[ref], True)[:1]) & said} | _whole(text, items)


def nearest(text: str, items: dict[str, str]) -> set[str]:
    """Os itens de que o texto fala, sem os que só dividem com eles parte do nome; quem tem o nome inteiro escrito, só eles."""
    if whole := _whole(text, items):
        return whole
    said = set(_starts(text))
    shared = {ref: set(_starts(items[ref], True)) & said for ref in _spoken(text, items)}
    led = {ref for ref in shared if set(_starts(items[ref], True)[:1]) & said}
    return {ref for ref, words in shared.items() if (ref in led or not led) and not any(words < other for other in shared.values())}


def subjects(text: str, said: str, facts: dict) -> tuple[set[str], set[str]]:
    """De que itens e dias o texto fala; se não diz, os da fala a que responde."""
    items = {ref: fields["name"] for ref, fields in facts.items() if fields.get("name") and fields.get("price")}
    return _led(text, items) or _led(said, items) or nearest(text, items) or nearest(said, items), _named_days(text, facts) or _named_days(said, facts)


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
    """As frases prontas para sair, com ``None`` no lugar das reprovadas, e os problemas destas.

    ``lists``: as listas da tela; ``about``: as listas de cada dia e o que cada ação tratou.
    ``said``: o que o cliente escreveu; ``asked``: a última fala, que diz de que item é a resposta sem nome.
    ``offer``: a proposta da mensagem; a pergunta que a faz pode dizer a quantidade dela.
    """
    items = {ref: fields["name"] for ref, fields in facts.items() if fields.get("name") and fields.get("price")}
    plain = [MARK.sub(lambda m: _value(facts, m[1], m[2]), part) for part in parts]
    marks = [{ref for ref, _ in MARK.findall(part)} for part in parts]
    days, spoken = _named_days(" ".join(plain), facts), _spoken(" ".join(plain), items)
    in_play = spoken | set().union(*marks) & set(items) or _spoken(asked, items) | set().union(*about.values()) & set(items)
    dated = {ref: about.get(ref, set()) for ref, fields in facts.items() if "weekday" in fields}
    other_days = set().union(*(found for day, found in dated.items() if day not in days)) - set().union(*(dated[day] for day in days)) if days else set()
    public = {ref for ref, fields in facts.items() if ref not in items and "answer" not in fields}
    said_numbers = {n for n in _numbers(said) if n[0] != "$" and n[-1] != "%"}
    heard = {UNSEEN} | said_numbers | {f"{n}h" for n in said_numbers} | (_numbers(str(offer.get("quantity"))) if isinstance(offer, dict) else set())
    everything = {**facts, **lists}

    def backing(refs: set[str]) -> set[str]:
        return set().union(*(_numbers(str(value)) for ref in refs for field, value in everything.get(ref, {}).items()
                             if not _day(field) or _day(field) in days))

    texts, problems = [], []
    for raw, words, marked in zip(parts, plain, marks, strict=True):
        here = _spoken(words, items)
        answers = {ref for ref, fields in facts.items() if "answer" in fields and len({*_starts(words)} & {*_starts(" ".join(fields.values()))}) > 1
                   and (not here or here & _spoken(fields["answer"], items))}  # a resposta geral da casa não fala deste item
        # Na frase que fala de um item, não vale o resultado de outro, nem a hora de uma lista: ela é de buscar ou receber, não a de ele sair.
        foreign = {ref for ref in public if about.get(ref, set()) & set(items) and not about[ref] & here} if here else other_days
        told = backing((here or in_play) | answers | marked - set(items) | (public | (set() if here else set(lists))) - foreign)
        text, wrong = _part(raw, facts, days, heard | told)
        if his := sorted(_numbers(raw) & (_numbers(said) - heard) - told):
            wrong = [f"{', '.join(n.replace('$', 'R$ ').replace(UNSEEN, '[...]') for n in his)} é o que ele disse, não a loja: não repita o número (\"o valor que você pediu\")"]
        wrong += [f"{{{ref}}} é de outro item, não do que a frase fala" for ref in marked & set(items) - here if here]
        problems += [f"{w} (em: {raw[:80]})" for w in wrong]
        texts.append(None if wrong else text)
    return texts, problems


def _part(raw: str, facts: dict, days: set[str], backed: set[str]) -> tuple[str, list[str]]:
    problems = []

    def value(match: re.Match) -> str:
        found, day = _value(facts, match[1], match[2]), _day(match[2] or "")
        if not found:
            problems.append(f"o marcador {match[0]} não tem valor")
        elif day and days and day not in days:
            problems.append(f"{match[0]} é do dia {day}, e a mensagem fala de {', '.join(sorted(days))}")
        return found

    text, end = "", 0
    for match in MARK.finditer(raw):
        text = _join(text + raw[end:match.start()], value(match))
        end = match.end() + (text[-1:] == "h" and re.match(r"h\b", raw[match.end():]) is not None)  # o valor já traz o "h" da hora
    text = " ".join((text + raw[end:]).split())
    literal = HIDDEN.sub(UNSEEN, MARK.sub(" ", raw))
    if "{" in literal or "}" in literal:
        problems.append("marcador malformado")
    loose = sorted({found[0].strip() for found in NUMBER.finditer(literal) if _kind(found) not in backed})
    if loose:
        problems.append(f"a loja não mostra: {', '.join(loose).replace(UNSEEN, '[...]')}. Use o marcador, ou não diga; preço e quantidade vão na mesma frase do nome do item, e a mensagem diz o dia")
    return text, problems


def arguments(action, given: dict, facts: dict, choices: dict) -> list[str]:
    """Os problemas dos argumentos de uma ação, pelo que a tela mostra."""
    problems = [f"falta {name}" for name, arg in action.args.items() if arg.required and given.get(name) in (None, "")]
    known, words = lambda v: isinstance(v, str) and v in facts, lambda v: isinstance(v, str)
    rules = {
        "quantity": (lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0, "precisa ser um número inteiro"),
        "item": (known, "não está na tela"), "order": (known, "não está na tela"),
        "items": (lambda v: all(map(known, _list(v) or [None])), "precisa ser uma lista de referências da tela"),
        "text": (words, "precisa ser texto"), "day": (words, "precisa ser texto")}
    for name, value in given.items():
        arg = action.args.get(name)
        if arg is None:
            problems.append(f"{name} não existe em {action.name}")
        elif value not in (None, ""):
            holds, why = rules.get(arg.kind, (lambda v, arg=arg: v in arg.values, f"precisa ser um de: {', '.join(arg.values)}"))
            if not holds(value):
                problems.append(f"{name} {value} {why}")
    return problems
