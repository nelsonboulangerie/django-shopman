"""Informar um fato, com o fato como lastro de cada afirmação."""

from __future__ import annotations

from collections.abc import Mapping

from conversational_commerce.contracts import Known
from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

MOVE = "inform"
_HOURS = {"opens": SlotSpec(("fact",), "opens"), "closes": SlotSpec(("fact",), "closes")}
_NEXT_OPEN = {"next_open": SlotSpec(("fact",), "next_open")}
_CLOSURE = {"closure": SlotSpec(("fact",), "closure")}
_STOCK = {"name": SlotSpec(("fact:promisable",), "name"), "price": SlotSpec(("fact:promisable",))}
TEMPLATES = (
    # O expediente é o fato do relógio da casa (``ClockPort.business_hours``): aberta ou não agora, o
    # horário do dia, a próxima abertura e o fechamento excepcional cadastrado (feriado, férias). O molde
    # sai do fato, nunca de texto fixo: "abrimos das 9h às 18h" no meio das férias seria promessa errada.
    Template("inform.hours", "1", MOVE, "We are open from {opens} to {closes}.", dict(_HOURS)),
    Template("inform.hours_closure_ahead", "1", MOVE, "We are open from {opens} to {closes}. Closed {closure}.",
             {**_HOURS, **_CLOSURE}),
    Template("inform.hours_closed", "1", MOVE, "We are closed now. We open {next_open}.", dict(_NEXT_OPEN)),
    Template("inform.hours_closed_for", "1", MOVE, "We are closed now. Closed {closure}. We open {next_open}.",
             {**_CLOSURE, **_NEXT_OPEN}),
    Template("inform.hours_closed_until", "1", MOVE, "We are closed now. Closed {closure}.", dict(_CLOSURE)),
    Template("inform.price", "1", MOVE, "{name} costs {price}.",
             {"name": SlotSpec(("fact",), "name"), "price": SlotSpec(("fact",))}),
    # "Tem X?": a frase sai da leitura de disponibilidade (``turn._availability``), e cada espaço aceita só o fato
    # que decidiu a frase (``fact:promisable``). Fato desconhecido deixa o espaço vazio e a resposta segura.
    # Indisponível não diz motivo nem oferece nada: oferecer é o ``recommend``, sob a restrição de conselheiro.
    Template("inform.item_available", "1", MOVE, "{name} is available today: {price}.", dict(_STOCK)),
    # Cabe hoje, mas só a partir de uma hora (a fornada das 15h): a hora vai na frase, a mesma regra da loja.
    # "Disponível hoje" sem hora sugeriria "agora"; e nunca "pronto".
    Template("inform.item_available_from", "1", MOVE, "{name} is available today from {available_from}: {price}.",
             {**_STOCK, "available_from": SlotSpec(("fact:promisable",), "available_from")}),
    Template("inform.item_unavailable", "1", MOVE, "{name} ({price}) is unavailable today.", dict(_STOCK)),
    Template("inform.item_not_for_sale", "1", MOVE, "{name} is not for sale right now.",
             {"name": _STOCK["name"]}),
)
STOCK_TEMPLATES = {"available": "inform.item_available", "available_from": "inform.item_available_from",
                   "unavailable": "inform.item_unavailable",
                   "not_for_sale": "inform.item_not_for_sale"}


def propose(state, need):
    if not need.is_query or len(need.readings) != 1:
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"facts": list(state.fact_keys_for(need))}, situation=state.situation(need))


def hours_template(fact) -> str:
    """O molde do expediente pelo que o fato diz. Fato que não se leu fica com ``inform.hours``: o espaço
    sem lastro segura a resposta, nunca vira frase."""
    value = fact.value if isinstance(fact, Known) else None
    if not isinstance(value, Mapping):
        return "inform.hours"
    closure, next_open = value.get("closure"), value.get("next_open")
    if value.get("open"):
        return "inform.hours_closure_ahead" if closure else "inform.hours"
    if closure:
        return "inform.hours_closed_for" if next_open else "inform.hours_closed_until"
    return "inform.hours_closed" if next_open else "inform.hours"


def stock_template(fact) -> str:
    """O molde da disponibilidade pelo que o fato diz. Fato que não se leu fica com ``inform.item_available``: o
    espaço sem lastro segura a resposta, nunca vira "indisponível"."""
    value = fact.value if isinstance(fact, Known) else None
    state = value.get("stock") if isinstance(value, Mapping) else None
    return STOCK_TEMPLATES.get(state, "inform.item_available")


def reply(state, need):
    if need.act == "ask_item":
        key = state.fact_keys_for(need)[0]
        template_id = stock_template(state.facts.get(key))
        slots = next(t for t in TEMPLATES if t.template_id == template_id).slots
        return PartSpec(MOVE, template_id, dict.fromkeys(slots, ("fact", key)))
    if need.act == "ask_hours":
        template_id = hours_template(state.facts.get("hours"))
        slots = next(t for t in TEMPLATES if t.template_id == template_id).slots
        return PartSpec(MOVE, template_id, dict.fromkeys(slots, ("fact", "hours")))
    key = state.fact_keys_for(need)[0]
    return PartSpec(MOVE, "inform.price", {"name": ("fact", key), "price": ("fact", key)})
