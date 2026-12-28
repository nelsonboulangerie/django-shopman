"""A mudança num pedido já feito, pela régua da casa, para o motor cotar (``commerce_read.quote_change``, O7 (a)).

A porta de leitura do Shopman sela os termos; aqui só se diz qual pedido muda e como ele fica, pelos mesmos
executores que o efeito usa depois (``effect_site``): o cancelamento pela régua do site (``cancellation``) e o
acréscimo pelo plano do balcão (``order_addition``, sobre ``order_edit``). Nada é gravado aqui.
"""

from __future__ import annotations

from dataclasses import dataclass

from shopman.shop.conversational.commerce_read import OrderChange, OrderRefusal, order_version

from .ports import subject_of

#: Mais de um pedido em andamento e nenhum número dito. O pedido se repete inteiro: a fala seguinte vale sozinha.
WHICH_ORDER = "Você tem mais de um pedido em andamento ({refs}). Peça de novo dizendo o número de qual deles."


@dataclass
class NiceOrderChanges:
    """A fonte das mudanças em pedido da conversa do turno (com a autoridade que o turno apurou)."""

    conversation: object
    channel_ref: str = "whatsapp"
    #: A fala do turno: é ela que diz de qual pedido o cliente fala (``subject_order``).
    said: str = ""

    def find(self, ctx, action: str, parameters: dict) -> OrderChange | OrderRefusal | str:
        from shopman.shop.services import order_composition

        from . import cancellation, order_addition
        from .subject_order import subject_order

        conversation = self.conversation
        if ctx.subject != subject_of(conversation.pk):
            return "not_found"
        if action == "change_cart":
            return self._short(parameters.get("lines") or ())
        if action in {"cancel_order", "amend_order"}:
            subject = subject_order(conversation, self.said)
            stop = self._no_single_order(subject)
            if stop is not None:
                return stop
            order = subject.order
        if action == "cancel_order":
            order = cancellation.self_cancellable(conversation, order_ref=order.ref)
            if order is None:
                return "forbidden"  # é dele e está em andamento, e a régua do site não deixa: a equipe decide (R4)
            return _change(order, _lines(order), order_composition.effective_total_q(order))
        if action == "amend_order":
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

    def _short(self, lines) -> OrderRefusal | str:
        """Quanto há do item que não coube na sacola: o que a linha já segura mais o livre, pela conta que a recusou."""
        from decimal import Decimal

        from shopman.offerman.models import Product

        from shopman.shop.services import availability

        from .tools import ToolContext, _display_name, _open_session

        session = _open_session(ToolContext(conversation=self.conversation, channel_ref=self.channel_ref))
        held = {item["sku"]: Decimal(str(item["qty"])) for item in (session.items if session is not None else None) or []}
        for line in lines:
            decision = availability.decide(line["item"], Decimal("1"), channel_ref=self.channel_ref)
            ceiling = decision.get("orderable_ceiling")
            most = None if ceiling is None else int(ceiling + held.get(line["item"], 0))
            if most and most < int(line["quantity"]):
                name = Product.objects.values_list("name", flat=True).get(sku=line["item"])
                return OrderRefusal(reason=f"Tenho {most} {_display_name(name)} agora.")
        return "forbidden"

    def _no_single_order(self, subject) -> OrderRefusal | str | None:
        """A recusa quando a fala não aponta um pedido que ainda mude; ``None`` quando aponta.

        O motivo só sai com a identidade confirmada do turno (a mesma que cancelar e acrescentar exigem).
        """
        from . import order_addition

        if subject.order is not None and not subject.closed:
            return None
        if not getattr(self.conversation, "_commercial_authority", False):
            return "not_found"
        if subject.options:
            return OrderRefusal(reason=WHICH_ORDER.format(refs=" e ".join(subject.options)))
        if subject.order is None:
            return OrderRefusal(reason=order_addition.NOT_FOUND_REASON) if subject.cited else "not_found"
        return OrderRefusal(reason=order_addition.reason_for(subject.order, "order_not_editable"))


def _lines(order) -> list[dict]:
    from shopman.shop.services import order_composition

    return [{"sku": item.sku, "qty": item.qty, "unit_price_q": int(item.unit_price_q or 0),
             "line_total_q": int(item.line_total_q or 0)} for item in order_composition.effective_items(order)]


def _change(order, lines, total_q: int, *, balance_q=None, added=()) -> OrderChange:
    mode = str((order.data or {}).get("fulfillment_type") or "pickup")
    return OrderChange(order_ref=order.ref, lines=tuple(lines), total_q=total_q, mode=mode,
                       version=order_version(order), added=added, balance_q=balance_q)
