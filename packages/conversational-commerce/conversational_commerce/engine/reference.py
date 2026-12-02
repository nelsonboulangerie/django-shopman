"""Qual item o cliente quis: o trecho dito, a conversa, a sacola e o padrão da casa (O2 da reconstrução).

O leitor devolve só o trecho (``mention``: "baguete"), nunca o item. A porta de leitura diz o que o trecho pode
ser no catálogo e o que há na sacola (``CommerceReadPort.resolve_reference``); quem decide é o motor, aqui, numa
ordem fixa e sem palavra nenhuma (dono, 30/11/2026):

1. o trecho nomeia um item só: é ele;
2. nomeia vários, e um deles já está na conversa (na sacola, perguntado ou oferecido): é ele; dois ou mais na
   conversa, pergunta-se entre eles;
3. nenhum na conversa: o padrão da casa para o trecho (linha ``reference.house_defaults``), se for um deles;
4. senão, pergunta-se qual (``ask_clarification.which``).

Nenhum: o trecho não é nada do catálogo, e a necessidade fica sem item.

A quantidade relativa ("mais uma", "tira um", "troca por") vira absoluta pela sacola que a mesma leitura trouxe:
o comando diz o resultado, nunca a diferença (``change_cart``). Sem a sacola, ela fica relativa e a mudança,
inelegível.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from conversational_commerce.ports import ReferenceReading

from .state import NeedSpec

#: A linha do perfil com o padrão da casa: ``{chave do trecho: item}`` ("baguete" sozinha é a Tradition). A chave
#: é a que a porta devolve (``ReferenceReading.key``); o valor é a referência do item.
HOUSE_DEFAULTS_LINE = "reference.house_defaults"
#: Como a fala muda a quantidade. ``set`` (ou ausente) diz o resultado; as outras dizem a diferença, e só a sacola
#: diz o resultado. ``swap`` é "troca X por Y": Y entra na quantidade que X tinha.
CHANGES = ("set", "add", "remove", "remove_all", "swap")
#: Quantas referências da conversa o motor guarda para o passo 2 (as mais novas ficam).
RECENT_REFS = 8
#: O campo da leitura com o trecho que a porta leu e não achou no catálogo ("folhado de banana").
UNMATCHED = "unmatched"
#: A sugestão da porta para esse trecho (``ReferenceReading.suggestion``) e a espécie dela (``spelling``,
#: ``alternative``): o motor pergunta por ela, e o "sim" aplica o mesmo ato com o item sugerido.
SUGGESTED, SUGGESTION_KIND = "suggested", "suggestion"
SUGGESTION_KINDS = ("spelling", "alternative")


@dataclass(frozen=True, slots=True)
class Resolution:
    """O item que o trecho quer dizer, ou as opções para perguntar. Os dois vazios: nada do catálogo."""

    item: str | None = None
    options: tuple[str, ...] = ()


def resolve(reading: ReferenceReading, recent: Iterable[str], house_defaults: Mapping[str, str]) -> Resolution:
    """A ordem do dono sobre o fato da porta. ``recent``: as referências que a conversa já citou."""
    candidates = tuple(dict.fromkeys(reading.candidates))
    if len(candidates) <= 1:
        return Resolution(item=candidates[0] if candidates else None)
    talked = set(recent) | {line.ref for line in reading.cart}
    in_talk = tuple(ref for ref in candidates if ref in talked)
    if len(in_talk) == 1:
        return Resolution(item=in_talk[0])
    if in_talk:
        return Resolution(options=in_talk)
    default = house_defaults.get(reading.key)
    if default in candidates:
        return Resolution(item=default)
    return Resolution(options=candidates)


def in_cart(reading: ReferenceReading, ref: str) -> Decimal:
    return next((Decimal(line.quantity) for line in reading.cart if line.ref == ref), Decimal(0))


def absolute(change: str, quantity: str | None, current: Decimal) -> str | None:
    """A quantidade que a sacola deve ter depois da fala, ou ``None`` quando a fala não diz quanto."""
    said = Decimal(quantity) if quantity not in (None, "") else None
    if change == "remove_all":
        result = Decimal(0)
    elif change == "add":
        result = current + (said if said is not None else 1)
    elif change == "remove":
        result = max(current - (said if said is not None else 1), Decimal(0))
    else:
        return quantity if said is not None else None
    return format(result.normalize(), "f") if result != result.to_integral_value() else str(int(result))


def remember(recent: Iterable[str], refs: Iterable[str]) -> list[str]:
    """As referências da conversa, com as deste turno no fim (sem repetir) e o teto ``RECENT_REFS``."""
    new = list(dict.fromkeys(refs))
    return ([ref for ref in recent if ref not in new] + new)[-RECENT_REFS:]


def wants_reference(reading: Mapping[str, Any]) -> bool:
    """A leitura traz o trecho dito, ou diz como muda a sacola (``change``): só a porta e a sacola dizem o item e o
    resultado. A leitura que já traz o item e a quantidade absoluta não lê nada."""
    return "mention" in reading or reading.get("change") in CHANGES


def resolve_needs(needs: Sequence[NeedSpec], read: Callable[[str], ReferenceReading | None], recent: Iterable[str],
                  house_defaults: Mapping[str, str]) -> tuple[tuple[NeedSpec, ...], list[str]]:
    """As necessidades com o item no lugar do trecho e a quantidade absoluta, e as referências citadas no turno.

    ``read(trecho)`` é a leitura da porta (uma por trecho; ``""`` lê só a sacola), ou ``None`` quando ela falhou.
    Só lê quem precisa: nada a resolver, nenhuma leitura. A necessidade com mais de um item possível leva as
    opções (``NeedSpec.options``), e o ``ask_clarification`` pergunta entre elas.
    """
    if not any(wants_reference(reading) for need in needs for reading in need.readings):
        return tuple(needs), []
    recent = tuple(recent)
    readings: dict[str, ReferenceReading | None] = {}

    def once(mention: str) -> ReferenceReading | None:
        if mention not in readings:
            readings[mention] = read(mention)
        return readings[mention]

    resolved, cited = [], []
    for need in needs:
        options: tuple[str, ...] = ()
        fields = []
        for reading in need.readings:
            reading = dict(reading)
            if not wants_reference(reading):
                fields.append(reading)
                continue
            mention = str(reading.pop("mention", "") or "").strip()
            found = once(mention)
            item = reading.get("item")
            if found is not None and not item:
                if mention:
                    resolution = resolve(found, recent, house_defaults)
                    item, options = resolution.item, resolution.options
                    if not item and not options:
                        # A porta leu o trecho e não achou nada no catálogo: não é dúvida de leitura, é item que a
                        # casa não tem. Guarda-se o que foi dito, para dizer que não tem (``inform_limitation``), e
                        # a sugestão da porta, se houver, para perguntar por ela (``ask_clarification``).
                        reading[UNMATCHED] = mention
                        if found.suggestion and found.suggestion_kind in SUGGESTION_KINDS:
                            reading[SUGGESTED], reading[SUGGESTION_KIND] = found.suggestion, found.suggestion_kind
                            cited.append(found.suggestion)
                elif len(found.cart) == 1:
                    item = found.cart[0].ref  # "mais um", "quero 3" sem nome, e a sacola tem um item só: é dele
            if item:
                reading["item"] = str(item)
                cited.append(str(item))
            fields.append(reading)
        if len(fields) != 1:
            options = ()  # duas leituras já perguntam pelas leituras, não pelos itens
        cited.extend(options)
        confirm = need.confirm
        if confirm is None and len(fields) == 1 and fields[0].get(SUGGESTED):
            # "Você quis dizer X?": a leitura a confirmar é o mesmo ato com o item sugerido.
            said = {key: value for key, value in fields[0].items() if key not in (UNMATCHED, SUGGESTED, SUGGESTION_KIND)}
            confirm = {"acts": [{"act": need.act, "fields": {**said, "item": fields[0][SUGGESTED]}}]}
        resolved.append(dataclasses.replace(need, readings=tuple(fields), options=options, confirm=confirm))
    cart = next((found for found in readings.values() if found is not None), None)
    return tuple(_absolute_quantities(resolved, cart)), cited


def _absolute_quantities(needs: list[NeedSpec], cart: ReferenceReading | None) -> list[NeedSpec]:
    """A diferença dita vira o resultado pela sacola da mesma leitura. Sem sacola lida, fica ``relative`` e a
    mudança fica inelegível (``change_cart``); "troca X por Y" põe Y na quantidade que X tinha."""
    leaving = {dict(reading).get("item") for need in needs for reading in need.readings
               if dict(reading).get("change") == "remove_all"}
    out = []
    for need in needs:
        fields = []
        for reading in need.readings:
            reading = dict(reading)
            change = reading.pop("change", "set") or "set"
            if change != "set":
                item = reading.get("item")
                if cart is None or not item:
                    reading["relative"] = True
                elif change == "swap":
                    gone = [in_cart(cart, ref) for ref in leaving if ref and ref != item]
                    if len(gone) == 1 and gone[0] > 0:
                        reading["quantity"] = absolute("add", str(gone[0]), Decimal(0))
                    else:
                        reading["relative"] = True
                else:
                    reading["quantity"] = absolute(change, reading.get("quantity"), in_cart(cart, item))
            if reading.get("quantity") is None:
                reading.pop("quantity", None)
            fields.append(reading)
        out.append(dataclasses.replace(need, readings=tuple(fields)))
    return out
