"""A mudança num pedido já feito, pela régua da casa, para o motor cotar (``commerce_read.quote_change``, O7 (a)).

A porta de leitura do Shopman sela os termos; aqui só se diz qual pedido muda e como ele fica, pelos mesmos
executores que o efeito usa depois (``effect_site``): o cancelamento pela régua do site (``cancellation``) e o
acréscimo pelo plano do balcão (``order_addition``, sobre ``order_edit``). Nada é gravado aqui.
"""

from __future__ import annotations

from dataclasses import dataclass

from shopman.shop.conversational.commerce_read import OrderChange, OrderRefusal, order_version

from .ports import subject_of


@dataclass
class NiceOrderChanges:
    """A fonte das mudanças em pedido da conversa do turno (com a autoridade que o turno apurou)."""

    conversation: object
    channel_ref: str = "whatsapp"
    #: A fala do turno: o número de pedido que o cliente cita escolhe o pedido, nunca outro no lugar.
    said: str = ""

    def find(self, ctx, action: str, parameters: dict) -> OrderChange | OrderRefusal | str:
        from shopman.shop.services import order_composition

        from . import cancellation, order_addition

        conversation = self.conversation
        if ctx.subject != subject_of(conversation.pk):
            return "not_found"
        cited = cancellation.citation(conversation, self.said)
        said = self.said if cited is not None and cited.decides else ""
        if action == "cancel_order":
            order = cancellation.self_cancellable(conversation, said)
            if order is None:
                # Há um pedido aberto, e a régua do site não deixa: a equipe decide (R4).
                return "forbidden" if cancellation.target_order(conversation, said) is not None else "not_found"
            return _change(order, _lines(order), order_composition.effective_total_q(order))
        if action == "amend_order":
            order = cancellation.target_order(conversation, said)
            if order is None:
                return "not_found"
            additions = [{"sku": parameters.get("item"), "qty": parameters.get("quantity")}]
            outcome = order_addition.propose(conversation, order_ref=order.ref, additions=additions)
            pending = outcome.pending or {}
            if outcome.code == "refused" and outcome.reason:
                # O motivo do domínio, como o caminho antigo dizia ("tem um Pix esperando..."): o motor o diz.
                return OrderRefusal(reason=outcome.reason)
            if outcome.code != "asked" or not pending.get("lines"):
                return "forbidden"
            return _change(order, pending["lines"], int(pending["total_q"]), balance_q=pending.get("balance_q"),
                           added=tuple({"sku": entry["sku"], "qty": entry["qty"]} for entry in pending["add"]))
        if action == "grant_discount":
            from . import discount

            planned = discount.plan(conversation=conversation, channel_ref=self.channel_ref)
            if isinstance(planned, str):
                return "not_found" if planned == "no_cart" else "forbidden"
            session, before_q, discount_q = planned
            lines = [{"sku": line.get("sku"), "qty": line.get("qty"), "unit_price_q": line.get("unit_price_q"),
                      "line_total_q": line.get("line_total_q")} for line in session.items or []
                     if int(line.get("line_total_q") or 0) >= 0 and line.get("sku")]
            return OrderChange(order_ref=session.session_key, lines=tuple(lines), total_q=before_q - discount_q,
                               mode=str((session.data or {}).get("fulfillment_type") or "pickup"),
                               version=max(1, int(session.rev or 0)), previous_total_q=before_q)
        return "not_found"


def _lines(order) -> list[dict]:
    from shopman.shop.services import order_composition

    return [{"sku": item.sku, "qty": item.qty, "unit_price_q": int(item.unit_price_q or 0),
             "line_total_q": int(item.line_total_q or 0)} for item in order_composition.effective_items(order)]


def _change(order, lines, total_q: int, *, balance_q=None, added=()) -> OrderChange:
    mode = str((order.data or {}).get("fulfillment_type") or "pickup")
    return OrderChange(order_ref=order.ref, lines=tuple(lines), total_q=total_q, mode=mode,
                       version=order_version(order), added=added, balance_q=balance_q)
