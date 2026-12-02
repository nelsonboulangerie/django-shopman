"""Trazer para cá a sacola que o sujeito tem no outro canal da casa (OC-18, A2, reversível).

Proposto para o ato ``ask_this_channel`` ("traz a sacola pra cá", "prefiro pedir por aqui") quando o fato
``cart_elsewhere`` diz que há sacola aberta lá e que a casa deixa trazê-la agora (``can_bring``). O efeito é a
oferta e o aceite no mesmo turno, pelo serviço de passagem da casa, que decide dono, revisão e reserva; com
sacola aqui também, os itens entram nela. Recusar o outro canal ("não quero o site") não traz nada.

A resposta sai do recibo (``arrived``: chegou agora, ou ``again``, já tinha chegado) e da sacola daqui cotada de
novo (os termos depois do efeito, como na mudança de sacola). O que mudou na passagem (preço, item que não veio)
vem no recibo como referência opaca (``changes``), que a casa diz pelo formatador dela.
"""

from __future__ import annotations

from collections.abc import Mapping

from conversational_commerce.contracts import Known
from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import CART_ELSEWHERE_KEY, EffectPlan
from ._effects import FAILED, PENDING, SHARED, commitment_id, known_with

MOVE = "bring_cart"
ACT = "ask_this_channel"
EFFECT = True
_ARRIVED = {"arrived": SlotSpec(("receipt:success",), "arrived")}
_CART = {"items": SlotSpec(("fact",), "items"), "total": SlotSpec(("fact",), "total")}
TEMPLATES = (
    Template("bring_cart.done", "1", MOVE, "{arrived}\n{items}\nTotal: {total}", {**_ARRIVED, **_CART}),
    Template("bring_cart.done_changed", "1", MOVE, "{arrived}\nWhat changed:\n{changes}\n{items}\nTotal: {total}",
             {**_ARRIVED, **_CART, "changes": SlotSpec(("receipt:success",), "changes")}),
    # Degrau de baixo: o efeito aconteceu, e a sacola daqui não se leu depois dele.
    Template("bring_cart.done_receipt", "1", MOVE, "{arrived}", dict(_ARRIVED)),
    *SHARED,
)


def elsewhere(state) -> Mapping | None:
    """A sacola do sujeito no outro canal, como o fato a diz, ou ``None`` (não há, ou não se leu)."""
    fact = state.facts.get(CART_ELSEWHERE_KEY)
    value = fact.value if isinstance(fact, Known) else None
    return value if isinstance(value, Mapping) else None


def propose(state, need):
    there = elsewhere(state)
    if need.act != ACT or state.subject.cart_ref is None or need.need_id in state.refused \
            or there is None or not there.get("can_bring"):
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"from": str(there.get("ref"))}, situation=state.situation(need, change_reversible=True))


def effect(state, need) -> EffectPlan:
    there = elsewhere(state) or {}
    return EffectPlan(action=MOVE, target=state.subject.cart_ref, parameters={"from": str(there.get("ref") or "")},
                      expected_versions={}, basis="line")


def reply(state, need):
    receipt = state.receipts.get(need.need_id)
    if receipt is None:
        return PartSpec(MOVE, "bring_cart.done_receipt", {"arrived": ("receipt", f"none.{need.need_id}")})
    if receipt.status == "failure":
        return PartSpec("inform_limitation", FAILED.template_id)
    if receipt.status != "success":
        return PartSpec("wait", PENDING.template_id, {"deadline": ("commitment", commitment_id(receipt.command_id))})
    done = ("receipt", receipt.command_id)
    key = state.terms_key(state.subject.cart_ref or "")
    if not known_with(state, key, "items", "total"):
        return PartSpec(MOVE, "bring_cart.done_receipt", {"arrived": done})
    cart = {"items": ("fact", key), "total": ("fact", key)}
    if receipt.domain_refs.get("changes"):
        return PartSpec(MOVE, "bring_cart.done_changed", {"arrived": done, "changes": done, **cart})
    return PartSpec(MOVE, "bring_cart.done", {"arrived": done, **cart})
