"""Cancelar um pedido já feito (A3, só com a linha do perfil aprovada), pelo "sim" à mudança apresentada.

O pedido é cotado e apresentado antes (``present_change``): o domínio escolhe o pedido do sujeito que ainda se
cancela pelo autoatendimento e sela os termos dele. O "sim" do turno seguinte, à MESMA pergunta, na mesma época e do
mesmo sujeito, é a confirmação presa àquele pedido e àquele documento (``confirmation_bound_to_target``); a concessão
sai dela, e o executor confere a janela de novo no instante do efeito (``within_self_service_window``).
"""

from __future__ import annotations

from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import EffectPlan
from ._effects import SHARED, receipt_part

MOVE = "cancel_order"
EFFECT = True
TEMPLATES = (
    Template("cancel_order.done", "1", MOVE, "Your order {order} is cancelled.",
             {"order": SlotSpec(("receipt:success",), "effect")}),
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
        within_self_service_window=True,  # a cotação disse que cabe; o executor confere de novo no efeito
        confirmation_bound_to_target=problem is None,
    )
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"terms": state.change_offer.terms_hash}, situation=situation)


def effect(state, need) -> EffectPlan:
    offer = state.change_offer
    return EffectPlan(action=MOVE, target=offer.target, parameters={},
                      expected_versions={offer.target: offer.terms_version}, basis="confirmation")


def reply(state, need) -> PartSpec:
    return receipt_part(state, need, MOVE, "cancel_order.done", "order")
