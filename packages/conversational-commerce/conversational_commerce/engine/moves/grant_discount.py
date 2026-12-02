"""Conceder desconto (A4, com a linha do perfil): o desconto se aplica e se anuncia, nunca se pergunta (R7).

Desconto só favorece o cliente: perguntar se ele "aceita" não protege ninguém (dono, 02/12/2026: "desconto só se
comunica"). O pedido de desconto é cotado pela porta (``commerce_read.quote_change``): o domínio diz o arredondamento
que cabe no teto da casa, e a casa o concede pela linha do perfil que aprovou o teto, no mesmo turno, presa à versão
da sacola cotada. O executor confere de novo no instante do efeito (um desconto por pedido, o teto, a revisão da
sacola). O desconto mora na sacola: depois do pedido feito (a instrução de pagamento já saiu) não há sacola, e o
domínio recusa. Por isso o anúncio vem sempre antes da instrução de pagamento. A recusa do domínio (sem sacola, já
concedido, cupom em uso, teto zero) não concede nada: quem responde é a limitação, com a equipe. ``within_cap`` é a
regra do teto em moeda, lida do perfil.
"""

from __future__ import annotations

from conversational_commerce.contracts import Known
from conversational_commerce.policy import Proposal
from conversational_commerce.profile import read_line
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import EffectPlan
from ._effects import SHARED, receipt_part

MOVE = "grant_discount"
#: O pedido de desconto (``acts.ORDER_CHANGE_ACTS``): cotado como as mudanças no pedido, mas sem pergunta.
ASK_ACT = "ask_discount"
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
    quote = state.change_quotes.get(need.need_id)
    if need.act != ASK_ACT or quote is None or quote.action != MOVE or need.need_id in state.refused \
            or not isinstance(state.facts.get(state.change_key(need.need_id)), Known):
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
                    content={"terms": quote.terms.hash}, situation=situation)


def effect(state, need) -> EffectPlan:
    quote = state.change_quotes[need.need_id]
    return EffectPlan(action=MOVE, target=quote.target, parameters={},
                      expected_versions={quote.target: quote.terms.version}, basis="line")


def reply(state, need) -> PartSpec:
    key = ("fact", state.change_key(need.need_id))
    return receipt_part(state, need, MOVE, "grant_discount.done", "done", also=lambda _: {"before": key, "after": key})
