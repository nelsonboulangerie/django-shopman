"""Recomendar pela necessidade explícita: o primeiro movimento comercial, sob a restrição de conselheiro (J6).

Só quando o cliente pede e diz o que precisa (``need_explicit``), e só o item que
atende cada exigência declarada (``advisor_constraint``, v2 4.3, substituto (i)):
aceite da oferta não é medida, e exigência desconhecida no item é não atendida.
Fica inelegível com problema aberto, atrito alto ou compromisso vencido, e com a
recusa do cliente guardada na memória declarada, até ele mudar de ideia
(``refusal_respected``). A família ``commerce`` cede a todas as outras.

O preço e o nome saem do fato lido do item, nunca do texto do modelo.
"""

from __future__ import annotations

from collections.abc import Mapping

from conversational_commerce.contracts import Known
from conversational_commerce.policy import Proposal
from conversational_commerce.reply import SlotSpec, Template

from ..state import SUBSTITUTE_ACT

MOVE = "recommend"
_SUBSTITUTE = {"name": SlotSpec(("fact:promisable",), "name"), "price": SlotSpec(("fact:promisable",))}
TEMPLATES = (
    Template("recommend.item", "1", MOVE, "For that, I'd suggest {name} at {price}.",
             {"name": SlotSpec(("fact",), "name"), "price": SlotSpec(("fact",))}),
    # UMA alternativa relevante ao item indisponível (D-043), dita pela promessa dela: em mãos, ou a partir da hora.
    Template("recommend.substitute", "1", MOVE, "Instead, I can offer {name}: {price}.", dict(_SUBSTITUTE)),
    Template("recommend.substitute_from", "1", MOVE,
             "Instead, I can offer {name}, available today from {available_from}: {price}.",
             {**_SUBSTITUTE, "available_from": SlotSpec(("fact:promisable",), "available_from")}),
)
SUBSTITUTE_TEMPLATES = {"available": "recommend.substitute", "available_from": "recommend.substitute_from"}


def declared_need(need) -> dict:
    declared = need.readings[0].get("need") if need.readings else None
    return dict(declared) if isinstance(declared, Mapping) else {}


def propose(state, need):
    if need.need_id in state.refused:
        return None
    if need.act == SUBSTITUTE_ACT:
        # O item pedido está indisponível: o pedido é a necessidade declarada, e o substituto da mesma função
        # (lido pela porta, à venda agora) é o que a atende (D-043). Conta como iniciativa não pedida.
        return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                        content={"item": state.recommendations.get(need.need_id)},
                        situation=state.situation(
                            need, need_explicit=True,
                            advisor_constraint_satisfied=need.need_id in state.recommendations,
                            unsolicited_initiatives_in_episode=state.unsolicited_in_episode,
                            open_problem=state.open_problem, friction_high=state.friction == "high",
                            overdue_commitment=state.overdue_commitment,
                            customer_declined_offers=state.declined_offers))
    if need.act != "ask_recommendation":
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"item": state.recommendations.get(need.need_id)},
                    situation=state.situation(
                        need, need_explicit=bool(declared_need(need)),
                        advisor_constraint_satisfied=need.need_id in state.recommendations,
                        unsolicited_initiatives_in_episode=0, open_problem=state.open_problem,
                        friction_high=state.friction == "high", overdue_commitment=state.overdue_commitment,
                        customer_declined_offers=state.declined_offers))


def reply(state, need):
    from conversational_commerce.reply import PartSpec

    if need.act == SUBSTITUTE_ACT:
        key = state.fact_keys_for(need)[0]
        fact = state.facts.get(key)
        stock = fact.value.get("stock") if isinstance(fact, Known) and isinstance(fact.value, Mapping) else None
        template_id = SUBSTITUTE_TEMPLATES.get(stock, "recommend.substitute")
        slots = next(t for t in TEMPLATES if t.template_id == template_id).slots
        return PartSpec(MOVE, template_id, dict.fromkeys(slots, ("fact", key)))
    key = f"item.{state.recommendations.get(need.need_id, 'none')}"
    return PartSpec(MOVE, "recommend.item", {"name": ("fact", key), "price": ("fact", key)})
