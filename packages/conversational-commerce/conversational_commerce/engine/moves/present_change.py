"""Apresentar a mudança num pedido já feito: cotar pela porta e perguntar antes de mudar (A1).

Proposto para o pedido de cancelar (``cancel_order``) e de acrescentar a um pedido (``add_to_order``). A cotação é do
sistema de registro (``commerce_read.quote_change``): o domínio escolhe o pedido do sujeito e sela os termos do pedido
como a mudança o deixa. Escolhido, a pergunta fica no ar presa ao hash desses termos (``Offer.action`` com o movimento
que executa): o "sim" do turno seguinte cancela ou acrescenta (``cancel_order``, ``amend_order``), o "não" mantém. Sem
cotação (o domínio recusou, ou a fonte caiu), não é proposto: quem responde é a limitação, com a equipe.
"""

from __future__ import annotations

from conversational_commerce.contracts import Known
from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..acts import ORDER_CHANGE_ACTS

MOVE = "present_change"
TEMPLATES = (
    Template("present_change.cancel_order", "1", MOVE, "Shall I cancel order {order}, with {order_items}? "
             "Reply yes or no.", {"order": SlotSpec(("fact",), "order"), "order_items": SlotSpec(("fact",), "items")}),
    Template("present_change.amend_order", "1", MOVE, "Shall I add {added_items} to order {order}? New total {total}, "
             "balance due {balance}. Reply yes or no.",
             {"added_items": SlotSpec(("fact",), "added"), "order": SlotSpec(("fact",), "order"),
              "total": SlotSpec(("fact",), "total"), "balance": SlotSpec(("fact",), "balance")}),
    Template("present_change.grant_discount", "1", MOVE, "I can round your total from {before} to {after}. "
             "Shall I apply it?", {"before": SlotSpec(("fact",), "before"), "after": SlotSpec(("fact",), "total")}),
)


def propose(state, need):
    action = ORDER_CHANGE_ACTS.get(need.act)
    quote = state.change_quotes.get(need.need_id)
    if action is None or quote is None or need.need_id in state.refused or action not in state.profile.actions \
            or not isinstance(state.facts.get(state.change_key(need.need_id)), Known):
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"terms": quote.terms.hash, "action": action}, situation=state.situation(need))


def reply(state, need):
    action = ORDER_CHANGE_ACTS[need.act]
    key = ("fact", state.change_key(need.need_id))
    if action == "cancel_order":
        return PartSpec(MOVE, "present_change.cancel_order", {"order": key, "order_items": key})
    if action == "grant_discount":
        return PartSpec(MOVE, "present_change.grant_discount", {"before": key, "after": key})
    return PartSpec(MOVE, "present_change.amend_order", dict.fromkeys(("added_items", "order", "total", "balance"), key))
