"""Acrescentar a um pedido já feito (A3, só com a linha do perfil aprovada, só aumento), pelo "sim" à mudança.

O acréscimo é cotado e apresentado antes (``present_change``): o domínio escolhe o pedido do sujeito que ainda aceita
acréscimo e sela os termos dele com o acréscimo (o total novo). O "sim" do turno seguinte é a confirmação presa àquele
pedido e àquele total (``confirmation_bound_to_target``); o que se acrescenta é o que o cliente viu
(``Offer.parameters``), e o executor confere o total de novo no instante do efeito.
"""

from __future__ import annotations

from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import EffectPlan
from ._effects import SHARED, receipt_part

MOVE = "amend_order"
EFFECT = True
TEMPLATES = (
    # O dinheiro (o total novo e o destino da diferença) é o que o recibo diz (``domain_refs["money"]``).
    Template("amend_order.done", "1", MOVE, "Done, I added {added_items} to your order {order}. {money}",
             {"added_items": SlotSpec(("fact",), "added"), "order": SlotSpec(("receipt:success",), "effect"),
              "money": SlotSpec(("receipt:success",), "money")}),
    *SHARED,
)


def propose(state, need):
    if not state.answers_change(need, MOVE) or need.need_id in state.refused:
        return None
    problem = state.confirmation_problems.get(need.need_id)
    situation = state.situation(
        need,
        identity="anonymous" if problem == "identity_insufficient" else state.identity,
        event_assurance="none" if problem == "event_identity_unstable" else state.event_assurance,
        amendment_addition_only=True,  # a cotação só cota acréscimo; o executor confere de novo no efeito
        confirmation_bound_to_target=problem is None,
    )
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"terms": state.change_offer.terms_hash}, situation=situation)


def effect(state, need) -> EffectPlan:
    offer = state.change_offer
    return EffectPlan(action=MOVE, target=offer.target, parameters=dict(offer.parameters),
                      expected_versions={offer.target: offer.terms_version}, basis="confirmation")


def reply(state, need) -> PartSpec:
    from .acknowledge import CHANGE_OFFER_FACT

    return receipt_part(state, need, MOVE, "amend_order.done", "order",
                        also=lambda receipt: {"added_items": ("fact", CHANGE_OFFER_FACT),
                                              "money": ("receipt", receipt.command_id if receipt is not None
                                                        else f"none.{need.need_id}")})
