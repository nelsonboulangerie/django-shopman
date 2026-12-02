"""Conceder desconto (A4, com a linha do perfil), pelo "sim" ao arredondamento apresentado (R7, O7 (a)).

O pedido de desconto é cotado e apresentado antes (``present_change``): o domínio diz o arredondamento que cabe no
teto da casa e sela os termos da sacola com ele ("o total passa de X para Y, aplico?"). O "sim" do turno seguinte é
a confirmação presa àquela sacola e àquele total; o executor confere de novo no instante do efeito (um desconto por
pedido, o teto, a revisão da sacola). A recusa do domínio (sem sacola, já concedido, cupom em uso, teto zero) não
apresenta nada: quem responde é a limitação, com a equipe. ``within_cap`` é a regra do teto em moeda, lida do perfil.
"""

from __future__ import annotations

from conversational_commerce.policy import Proposal
from conversational_commerce.profile import read_line
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import EffectPlan
from ._effects import SHARED, receipt_part

MOVE = "grant_discount"
EFFECT = True
CAP_LINE = "commerce.discount_cap_minor"
TEMPLATES = (
    Template("grant_discount.done", "1", MOVE, "{done} Your total goes from {before} to {after}.",
             {"done": SlotSpec(("receipt:success",)), "before": SlotSpec(("fact",), "before"),
              "after": SlotSpec(("fact",), "total")}),
    *SHARED,
)


def cap_minor(profile) -> int | None:
    reading = read_line(profile, CAP_LINE)
    value = reading.value if reading.usable else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def within_cap(profile, amount_minor: int) -> bool:
    cap = cap_minor(profile)
    return cap is not None and 0 < amount_minor <= cap


def propose(state, need):
    if not state.answers_change(need, MOVE) or need.need_id in state.refused:
        return None
    problem = state.confirmation_problems.get(need.need_id)
    situation = state.situation(
        need,
        identity="anonymous" if problem == "identity_insufficient" else state.identity,
        event_assurance="none" if problem == "event_identity_unstable" else state.event_assurance,
        discounts_on_order=0,  # a cotação só cota sem desconto concedido; o executor confere de novo no efeito
        open_problem=state.open_problem,
    )
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"terms": state.change_offer.terms_hash}, situation=situation)


def effect(state, need) -> EffectPlan:
    offer = state.change_offer
    return EffectPlan(action=MOVE, target=offer.target, parameters={},
                      expected_versions={offer.target: offer.terms_version}, basis="confirmation")


def reply(state, need) -> PartSpec:
    from .acknowledge import CHANGE_OFFER_FACT

    return receipt_part(state, need, MOVE, "grant_discount.done", "done",
                        also=lambda _: {"before": ("fact", CHANGE_OFFER_FACT), "after": ("fact", CHANGE_OFFER_FACT)})
