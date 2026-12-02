"""Remontar no carrinho o pedido que venceu sem pagamento (A2), com o preço e a disponibilidade de agora.

Proposto para o ato ``repeat_order``, ou para o "sim" à oferta que o recibo do ``repay_order`` deixou no ar. O
alvo é o carrinho do sujeito (o efeito pode criá-lo, como o ``change_cart``); qual pedido se remonta é do domínio,
que só remonta o que ofereceu. Não faz pedido: o carrinho remontado pede o fechamento de sempre (o dia, o
recebimento, a forma e a confirmação nova).

O recibo diz o pedido (``order``), o desfecho (``outcome``: ``repeated`` ou ``nothing_available``) e o que ficou de
fora (``skipped``, referências separadas por vírgula). A sacola sai dos termos cotados de novo depois do efeito,
como no ``change_cart``.
"""

from __future__ import annotations

from conversational_commerce.policy import Proposal
from conversational_commerce.reply import PartSpec, SlotSpec, Template

from ..state import EffectPlan
from ._effects import SHARED, known_with, receipt_part

MOVE = "repeat_order"
ACT = "repeat_order"
EFFECT = True
_ORDER = {"order": SlotSpec(("receipt:success",), "order")}
_CART = {**_ORDER, "items": SlotSpec(("fact",), "items"), "total": SlotSpec(("fact",), "total")}
TEMPLATES = (
    Template("repeat_order.done", "1", MOVE, "Done: order {order} is in your cart again, at today's prices:\n"
             "{items}\nTotal: {total}.", _CART),
    Template("repeat_order.done_skipped", "1", MOVE, "Done: order {order} is in your cart again, at today's "
             "prices. Not available now: {skipped}.\n{items}\nTotal: {total}.",
             {**_CART, "skipped": SlotSpec(("receipt:success",), "skipped")}),
    # Degrau de baixo: o carrinho mudou, e os termos novos não vieram. Diz-se só o efeito.
    Template("repeat_order.done_receipt", "1", MOVE, "Done: order {order} is in your cart again.", _ORDER),
    Template("repeat_order.nothing_available", "1", MOVE, "Nothing from order {order} is available now.", _ORDER),
    *SHARED,
)


def propose(state, need):
    if need.act != ACT or state.subject.cart_ref is None or need.need_id in state.refused:
        return None
    return Proposal(candidate_ref=f"{need.need_id}:{MOVE}", need_id=need.need_id, move=MOVE, content={},
                    situation=state.situation(need))


def effect(state, need) -> EffectPlan:
    return EffectPlan(action=MOVE, target=state.subject.cart_ref, parameters={}, expected_versions={}, basis="line")


def reply(state, need) -> PartSpec:
    receipt = state.receipts.get(need.need_id)
    refs = receipt.domain_refs if receipt is not None and receipt.status == "success" else {}
    if refs.get("outcome") == "nothing_available":
        return receipt_part(state, need, MOVE, "repeat_order.nothing_available", "order")
    key = state.terms_key(state.subject.cart_ref) if state.subject.cart_ref else "terms.none"
    if refs and not known_with(state, key, "items", "total"):
        return receipt_part(state, need, MOVE, "repeat_order.done_receipt", "order")
    cart = {"items": ("fact", key), "total": ("fact", key)}
    if refs.get("skipped"):
        return receipt_part(state, need, MOVE, "repeat_order.done_skipped", "order",
                            also=lambda r: {**cart, "skipped": ("receipt", r.command_id)})
    return receipt_part(state, need, MOVE, "repeat_order.done", "order", also=lambda _: cart)
