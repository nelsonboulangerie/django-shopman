"""A conferência: só estrutura e valores. Nenhuma lista de palavras.

Vale para a mensagem inteira: o que uma parte cita sustenta as outras. Um campo com dia (``quantity@2026-12-29``) só
sustenta o que se diz daquele dia, e o dia de que a mensagem fala se reconhece pelos nomes que a tela dá a ele. Quem tem
campo com dia fala por si: numa parte sobre ele não valem os valores de outro nem os das listas daquele dia.
"""
from __future__ import annotations

import re

MARK = re.compile(r"\{([^{}\s.]+)\.([a-z_]+(?:@\d{4}-\d\d-\d\d)?)\}")
#: Referência a um trecho pessoal que a IA não vê ("[endereço 1]"): o número dela não é número de nada.
HIDDEN = re.compile(r"\[[^\[\]]*\]")
NUMBER = re.compile(r"\d+(?:[.,:h/]\d+)*")
#: Preço e desconto escritos à mão: só a loja os diz.
MONEY = re.compile(r"R\$\s*(\d+(?:[.,]\d+)*)|(\d+(?:[.,]\d+)*)\s*(?:%|reais\b)")
#: O que uma parte pode declarar no lugar de um fato.
NO_FACT = ("ask", "courtesy", "unknown")
#: Os campos de um dia que são nomes dele.
DAY_NAMES = ("day", "weekday", "date")


def _numbers(text: str) -> set[str]:
    """Os números do texto, inteiros e em partes ("09:00" também é 09); data não se parte: 30/12 não é doze de nada."""
    return {n for whole in NUMBER.findall(text) for n in (whole, *(() if "/" in whole else re.findall(r"\d+", whole)))}


def _day(field: str) -> str:
    return field.partition("@")[2]


def _list(value) -> list:
    return [value] if isinstance(value, str) else value if isinstance(value, list) else []


def _named_days(text: str, facts: dict) -> set[str]:
    """Os dias de que o texto fala, pelos nomes que a tela dá a cada um."""
    dated = {_day(field) for fields in facts.values() for field in fields} & set(facts)
    return {day for day in dated for name in DAY_NAMES
            if facts[day].get(name) and re.search(rf"(?<!\w){re.escape(facts[day][name])}(?!\w)", text, re.I)}


def cited(part: dict) -> set[str]:
    """O que a parte cita, em `from` ou por marcador."""
    return {ref for ref in _list(part.get("from")) if isinstance(ref, str)} | {ref for ref, _ in MARK.findall(part.get("text") or "")}


def _others(text: str, facts: dict) -> set[str]:
    """Os itens de que a frase não fala, quando ela fala de algum: preço e quantidade deles não valem nela."""
    items = {ref: fields["name"].lower() for ref, fields in facts.items() if fields.get("name") and fields.get("price")}
    starts, low, named = lambda words: [word[:4] for word in re.findall(r"\w{4,}", words)], text.lower(), set()
    for ref, name in sorted(items.items(), key=lambda item: -len(item[1])):  # o nome mais longo primeiro: um pode conter o outro
        if re.search(rf"(?<!\w){re.escape(name)}", low):
            low, named = low.replace(name, " "), named | {ref}
    said = set(starts(low))  # o nome dito pela metade ("a rosa", "a baguete") conta pela primeira palavra dele; na dúvida, por qualquer uma
    if not named and not any(set(starts(name)[:1]) & said for name in items.values()):
        return set()
    return {ref for ref, name in items.items() if ref not in named and not set(starts(name)) & said}


def _join(before: str, value: str) -> str:
    """O valor posto na frase. O que ela já dizia dele não se repete ("na quarta, " + "quarta, 30/12")."""
    words, starts = value.split(), [m.start() for m in re.finditer(r"\S+", before)]
    plain = [w.strip(",.;:").lower() for w in (*before.split(), *words)]
    for size in range(min(len(words), len(starts)), 0, -1):
        if plain[len(starts) - size:len(starts)] == plain[len(starts):len(starts) + size]:
            return before[:starts[-size]] + value
    return before + value


def message(parts: list, facts: dict[str, dict[str, str]], said: str, about: dict[str, set[str]],
            shown: set[str], offer: dict | None = None) -> tuple[list[str | None], list[str]]:
    """As partes prontas para sair, com ``None`` no lugar das reprovadas, e os problemas destas.

    ``about``: do que trata cada resultado (o item, o dia, o horário da ação), que entra na base junto com ele.
    ``shown``: o que a mensagem mostra em opções, que também é base.
    ``offer``: a proposta da mensagem; a pergunta que a faz pode dizer a quantidade dela.
    """
    parts = [part if isinstance(part, dict) else {} for part in parts]
    raws = [part["text"] if isinstance(part.get("text"), str) else "" for part in parts]
    bases = [[ref for ref in _list(part.get("from")) if isinstance(ref, str)] for part in parts]
    marks = [mark for raw in raws for mark in MARK.findall(raw)]
    used = {ref for base in bases for ref in base} | {ref for ref, _ in marks} | shown
    direct, lent = set(used), set(shown)
    for ref in direct:
        used |= about.get(ref, set())
        lent |= about.get(ref, set()) if "weekday" in facts.get(ref, {}) else set()
    own = {ref for ref in used if any(map(_day, facts.get(ref, {})))}
    days = _named_days(" ".join(MARK.sub(lambda m: str((facts.get(m[1]) or {}).get(m[2]) or ""), raw) for raw in raws), facts)
    heard = _numbers(HIDDEN.sub(" ", said))

    def backing(refs: set[str]) -> set[str]:
        return set().union(*(_numbers(str(value)) for ref in refs & set(facts) for field, value in facts[ref].items()
                             if not _day(field) or _day(field) in days))

    texts, problems = [], []
    for raw, base in zip(raws, bases, strict=True):
        asked = _numbers(str(offer.get("quantity"))) if "ask" in base and isinstance(offer, dict) else set()
        mine = {*base, *(ref for ref, _ in MARK.findall(raw))}
        others = _others(MARK.sub(lambda m: str((facts.get(m[1]) or {}).get(m[2]) or ""), raw), facts)
        told = backing((used - own - (lent - mine) | mine if mine & own else used) - others)
        text, wrong = _part(raw, base, facts, days, asked | heard | told)
        wrong += [f"{n} é o que o cliente disse, não a loja: use o valor dela, ou responda sem ele"
                  for pair in MONEY.findall(MARK.sub(" ", raw)) for n in pair if n in heard - told]
        wrong += [f"{{{ref}.{field}}} é de outro item, não do que a frase fala" for ref, field in MARK.findall(raw) if ref in others]
        problems += [f"{w} (em: {raw[:80]})" for w in wrong]
        texts.append(None if wrong else text)
    return texts, problems


def _part(raw: str, base: list[str], facts: dict, days: set[str], backed: set[str]) -> tuple[str, list[str]]:
    if not raw.strip():
        return "", ["parte sem texto"]
    problems = []
    if not any(ref in facts or ref in NO_FACT for ref in base) and not MARK.search(raw):
        problems.append(f"a base {', '.join(base)} não existe" if base else "parte sem base")

    def value(match: re.Match) -> str:
        found, day = (facts.get(match.group(1)) or {}).get(match.group(2)), _day(match.group(2))
        if found in (None, ""):
            problems.append(f"o marcador {match.group(0)} não tem valor")
            return ""
        if day and days and day not in days:
            problems.append(f"{match.group(0)} é do dia {day}, e a mensagem fala de {', '.join(sorted(days))}")
        return str(found)

    text, end = "", 0
    for match in MARK.finditer(raw):
        text, end = _join(text + raw[end:match.start()], value(match)), match.end()
    text = " ".join((text + raw[end:]).split())
    literal = HIDDEN.sub(" ", MARK.sub(" ", raw))
    if "{" in literal or "}" in literal:
        problems.append("marcador malformado")
    loose = sorted(n for n in NUMBER.findall(literal) if n not in backed)
    if loose:
        problems.append(f"número sem fato: {', '.join(loose)}. Use o marcador, ou cite em `from` de onde ele vem "
                        "(quantidade: diga também o dia)")
    return text, problems


def arguments(action, given: dict, facts: dict, choices: dict) -> list[str]:
    """Os problemas dos argumentos de uma ação, pelo que a tela mostra."""
    problems = [f"falta {name}" for name, arg in action.args.items() if arg.required and given.get(name) in (None, "")]
    listed = {option.ref for found in choices.values() for option in found.options}
    known, words = lambda v: isinstance(v, str) and v in facts, lambda v: isinstance(v, str)
    rules = {
        "quantity": (lambda v: isinstance(v, int) and not isinstance(v, bool) and v >= 0, "precisa ser um número inteiro"),
        "listed": (lambda v: words(v) and v in listed, "não está em nenhuma lista da tela"),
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
