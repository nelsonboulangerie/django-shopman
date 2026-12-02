"""Pagar de novo o pedido já feito, ou de outra forma (A2): a cobrança que venceu, falhou ou foi recusada.

Proposto para o ato ``pay_again`` (``{"method"}`` opcional: a forma pedida). O alvo é o sujeito, não um pedido:
qual pedido espera pagamento e o que dá para fazer nele (refazer a cobrança, trocar a forma, ou nada, e por quê)
é do domínio, que já decide isso para a página do pedido. Pedir duas vezes não abre outra cobrança: o domínio
devolve a que está de pé (``unchanged``).

O recibo diz o desfecho (``outcome``, um dos ``OUTCOMES``) e o pedido (``order``); a forma pedida (``wanted``) e a de
agora (``current``) quando o desfecho as cita. Cada desfecho tem o seu molde. Desfecho fora da lista não se diz:
a resposta é a limitação, sem afirmar efeito. O recibo pode deixar no ar a oferta de um próximo ato (``offers``,
``Engine``): o pedido vencido sem pagamento não renasce, mas pode ser remontado (``repeat_order``).
"""

from __future__ import annotations

from string import Formatter

from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import EffectPlan
from ._effects import FAILED, SHARED, receipt_part

MOVE = "repay_order"
ACT = "pay_again"
EFFECT = True

#: Desfecho → texto neutro. Os quatro primeiros fizeram algo (ou acharam a cobrança de pé); os outros dizem o que vale
#: e por quê. Os espaços saem do recibo: ``order`` e ``track`` do pedido, ``wanted`` e ``current`` das formas.
OUTCOMES = {
    "retried": "Done: a new payment for order {order} is ready. Track it: {track}.",
    "switched": "Done: order {order} is now paid by {wanted}. Track it: {track}.",
    "unchanged": "The payment for order {order} still stands. Track it: {track}.",
    "still_failing": "I couldn't create the payment for order {order} yet. Try again shortly. Track it: {track}.",
    "expired": "The time to pay order {order} ran out. Track it: {track}.",
    "expired_old_code": "The time to pay order {order} ran out. Don't pay the old code. Track it: {track}.",
    "expired_cancelled": ("The time to pay order {order} ran out, and it was cancelled. "
                          "I can put the same order in your cart again. Track it: {track}."),
    "expired_cancelled_old_code": ("The time to pay order {order} ran out, and it was cancelled. Don't pay the old "
                                   "code. I can put the same order in your cart again. Track it: {track}."),
    "cancelled": "Order {order} was cancelled. Track it: {track}.",
    "already_paid": "Order {order} is already paid. Track it: {track}.",
    "authorized": "The payment for order {order} is already authorized. Track it: {track}.",
    "not_awaiting_payment": "Order {order} is not waiting for payment now. Track it: {track}.",
    "method_not_accepted": "We don't take {wanted} here. Track it: {track}.",
    "switch_refused": "This order can't change from {current} to {wanted}. Track it: {track}.",
    "switch_needs_decline": "Changing to {wanted} only works after the {current} payment is declined. Track it: {track}.",
}
#: O campo do recibo de cada espaço: ``track`` é o pedido, dito como o lugar de acompanhar.
FIELD_OF = {"order": "order", "track": "order", "wanted": "wanted", "current": "current"}


def _slots(text: str) -> dict:
    return {name: SlotSpec(("receipt:success",), FIELD_OF[name])
            for _, name, _, _ in Formatter().parse(text) if name}


TEMPLATES = (
    *(Template(f"{MOVE}.{code}", "1", MOVE, text, _slots(text)) for code, text in OUTCOMES.items()),
    *SHARED,
)


def _method(need) -> str:
    return str(need.readings[0].get("method") or "") if len(need.readings) == 1 else ""


def propose(state, need):
    if need.act != ACT or state.subject.subject_ref is None or need.need_id in state.refused:
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE,
                    content={"method": _method(need)}, situation=state.situation(need))


def effect(state, need) -> EffectPlan:
    method = _method(need)
    return EffectPlan(action=MOVE, target=state.subject.subject_ref,
                      parameters={"method": method} if method else {}, expected_versions={}, basis="line")


def reply(state, need) -> PartSpec:
    receipt = state.receipts.get(need.need_id)
    outcome = receipt.domain_refs.get("outcome") if receipt is not None and receipt.status == "success" else None
    if receipt is not None and receipt.status == "success" and outcome not in OUTCOMES:
        return PartSpec("inform_limitation", FAILED.template_id)  # desfecho que o pacote não sabe dizer
    code = outcome if outcome in OUTCOMES else "retried"
    slots = _slots(OUTCOMES[code])
    part = receipt_part(state, need, MOVE, f"{MOVE}.{code}", "order")
    if part.template_id != f"{MOVE}.{code}":
        return part  # espera ou falha: o degrau do recibo
    return PartSpec(MOVE, part.template_id, dict.fromkeys(slots, part.bindings["order"]))
