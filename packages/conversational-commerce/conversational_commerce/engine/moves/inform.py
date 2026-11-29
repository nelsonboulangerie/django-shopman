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
)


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


def reply(state, need):
    if need.act == "ask_hours":
        template_id = hours_template(state.facts.get("hours"))
        slots = next(t for t in TEMPLATES if t.template_id == template_id).slots
        return PartSpec(MOVE, template_id, dict.fromkeys(slots, ("fact", "hours")))
    key = state.fact_keys_for(need)[0]
    return PartSpec(MOVE, "inform.price", {"name": ("fact", key), "price": ("fact", key)})
