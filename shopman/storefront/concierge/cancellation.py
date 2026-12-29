"""Cancelamento pela Concierge, conforme a etapa (dono, 03/10/2026).

"Depende da etapa: se nada foi feito ainda, ela poderia confirmar sim. E isso
deve ser transparente para todos: algo como 'Concierge cancelou conforme
solicitado pelo cliente'."

A regra é a do site, não uma nova:

- **Quando**: exatamente quando o próprio cliente poderia cancelar pela conta
  (``customer_orders.can_cancel``: preparo ainda não começado, pago ou não; o
  que entrou volta pelo próprio cancelamento). Fora disso, a regra R4 manda para
  a equipe.
- **Como**: pelo mesmo serviço (``customer_orders.cancel``), com o ator
  ``concierge``. Estorno, liberação de estoque, nota e o aviso de cancelamento
  seguem o lifecycle de qualquer cancelamento.
- **De quem**: só pedido do próprio cliente, e qual deles quem responde é o
  ``subject_order``, o mesmo de alterar e acrescentar.
- **Com confirmação**: antes de cancelar, uma pergunta de uma linha ("Cancelo o
  pedido X, com 2 croissants? Responda sim ou não."), guardada em
  ``Conversation.flags["pending_cancel"]``; só o "sim" do turno seguinte cancela.
- **Transparente**: o histórico do pedido ganha o evento ``concierge_cancelled``
  ("Cancelado pela Concierge a pedido do cliente", com a mensagem dele), e a
  conversa ganha uma nota para quem a lê no Admin.
- **Verdade sobre o dinheiro** (R6): a resposta diz o que o sistema de fato fez
  com o pagamento, lido depois do cancelamento.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

logger = logging.getLogger(__name__)

PENDING_FLAG = "pending_cancel"
#: A pergunta vale por este tempo; depois, o "sim" não cancela nada.
PENDING_TTL = timedelta(minutes=30)
#: O ator gravado no pedido (``cancelled_by``, eventos).
ACTOR = "concierge"

CONFIRM_COPY_KEY = "CONCIERGE_CANCEL_CONFIRM"
DONE_COPY_KEY = "CONCIERGE_CANCEL_DONE"
KEPT_COPY_KEY = "CONCIERGE_CANCEL_KEPT"

_YES = {"sim", "s", "pode", "pode cancelar", "sim pode", "sim, pode", "sim, cancela", "sim cancela",
        "cancela", "pode sim", "confirmo", "isso", "sim por favor", "sim, por favor"}
_NO = {"nao", "n", "nao cancela", "nao precisa", "deixa", "deixa assim", "nao, deixa", "melhor nao",
       "esquece", "nao obrigado", "nao, obrigado", "nao obrigada", "nao, obrigada"}


@dataclass(frozen=True)
class Outcome:
    #: ``asked`` · ``cancelled`` · ``kept`` · ``refused`` (não dá mais: equipe)
    code: str
    text: str = ""
    order_ref: str = ""


def _fold(text: str) -> str:
    from .house_rules import fold

    return " ".join(fold(text).replace("!", " ").replace(".", " ").split())


def _copy(key: str, **values) -> str:
    from .service import copy_message

    text = copy_message(key)
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text.strip()


# ── O pedido ──────────────────────────────────────────────────────────


def may_cancel(conversation) -> bool:
    """Esta conversa pode cancelar pedido? Quem oferece e quem faz leem daqui. Basta o número provado: o sim é à prévia
    que ele leu, e o pedido se relê travado (ADR-050 §5)."""
    return bool(getattr(conversation, "_commercial_authority", False) or getattr(conversation, "_cart_authority", False))


def self_cancellable(conversation, *, order_ref: str = ""):
    """O pedido ``order_ref`` do cliente, se a Concierge pode cancelá-lo sozinha pela régua do site; senão ``None``."""
    if not may_cancel(conversation):
        return None
    from .subject_order import subject_order

    subject = subject_order(conversation, order_ref=order_ref)
    if subject.order is None or subject.closed:
        return None
    order = subject.order
    from shopman.shop.services import customer_orders, ifood_cancellation

    try:
        from shopman.storefront.services.orders import resolve_timeouts_if_due

        resolve_timeouts_if_due(order)
        order.refresh_from_db()
    except Exception:
        logger.warning("concierge.cancel: timeout resolution failed order=%s", order.ref, exc_info=True)
        return None
    if ifood_cancellation.requires_remote_decision(order) or not customer_orders.can_cancel(order):
        return None
    return order


def _items_summary(order) -> str:
    parts = []
    for item in order.items.all()[:4]:
        qty = Decimal(str(item.qty))
        qty_text = str(int(qty)) if qty == qty.to_integral_value() else str(qty.normalize()).replace(".", ",")
        parts.append(f"{qty_text} × {item.name or item.sku}")
    if order.items.count() > 4:
        parts.append("e mais itens")
    return ", ".join(parts)


def question(order) -> str:
    """O pedido e o que acontece com o dinheiro, como a página diz, antes de cancelar. Mudou um dos dois, a pergunta é outra."""
    from shopman.shop.services.order_composition import effective_total_q
    from shopman.storefront.presentation.order_tracking import build_order_tracking

    from .order_amendment import _brl

    ask, money = _copy(CONFIRM_COPY_KEY, order_ref=order.ref, items=_items_summary(order)), build_order_tracking(order).cancel_dialog_money_line
    late = " O valor volta na fatura no prazo do seu banco." if "estorn" in money else ""  # no cartão, quando ele volta depende do banco
    return "\n\n".join(filter(None, (f"Pedido {order.ref}, no total de {_brl(effective_total_q(order))}.", money + late, ask)))


def why_not(order) -> str:
    """Por que este pedido não se cancela por aqui, pela mesma leitura que decide."""
    from shopman.orderman.models import Order

    from shopman.shop.services import ifood_cancellation

    if ifood_cancellation.requires_remote_decision(order):
        return "Este pedido foi feito pelo iFood, e é por lá que ele se cancela."
    if order.status not in (Order.Status.NEW, Order.Status.ACCEPTED):
        return "O preparo deste pedido já começou, e por isso ele não se cancela mais por aqui. Quem resolve é a equipe."
    return "Não consegui conferir o pagamento deste pedido agora, e sem isso não o cancelo. Quem resolve é a equipe."


# ── A conversa ────────────────────────────────────────────────────────


def pending(conversation) -> dict | None:
    value = (conversation.flags or {}).get(PENDING_FLAG)
    return value if isinstance(value, dict) and value.get("order_ref") else None


def _set_pending(conversation, value: dict | None) -> None:
    flags = dict(conversation.flags or {})
    if value is None:
        flags.pop(PENDING_FLAG, None)
    else:
        flags[PENDING_FLAG] = value
    conversation.flags = flags
    conversation.save(update_fields=["flags", "updated_at"])


def ask(conversation, order, customer_text: str) -> Outcome:
    """A pergunta de uma linha antes de cancelar."""
    _set_pending(
        conversation,
        {
            "order_ref": order.ref,
            "asked_at": timezone.now().isoformat(),
            # A fala do cliente vai para o histórico do pedido se ele disser "sim".
            "request": " ".join(str(customer_text or "").split())[:300],
        },
    )
    return Outcome("asked", _copy(CONFIRM_COPY_KEY, order_ref=order.ref, items=_items_summary(order)), order.ref)


def answer_kind(text: str) -> str:
    """``yes``, ``no`` ou ``""`` (outra coisa)."""
    folded = _fold(text)
    if folded in _YES:
        return "yes"
    if folded in _NO:
        return "no"
    return ""


def _expired(state: dict) -> bool:
    asked_at = parse_datetime(str(state.get("asked_at") or ""))
    return asked_at is None or timezone.now() - asked_at > PENDING_TTL


def resolve_pending(conversation, customer_text: str) -> Outcome | None:
    """A resposta à pergunta pendente; ``None`` quando a fala é outra coisa.

    Qualquer outra fala desfaz a pergunta: um "sim" de daqui a pouco, sobre outro
    assunto, nunca cancela pedido.
    """
    state = pending(conversation)
    if state is None:
        return None
    kind = answer_kind(customer_text)
    if _expired(state) or not kind:
        _set_pending(conversation, None)
        return None
    _set_pending(conversation, None)
    if kind == "no":
        return Outcome("kept", _copy(KEPT_COPY_KEY, order_ref=state["order_ref"]), state["order_ref"])
    return _execute(conversation, state)


def _execute(conversation, state: dict) -> Outcome:
    from shopman.shop.models import ConversationMessage
    from shopman.shop.services import customer_orders
    from shopman.shop.services import payment as payment_service

    from .effect_authority import lock_turn_authority
    from .service import assert_turn_authority
    from .tools import CART_LEVEL

    # Sem posse, nem a leitura do pedido segue; a conferência que vale é a do bloco abaixo.
    assert_turn_authority(conversation, for_mutation=CART_LEVEL)
    order = self_cancellable(conversation, order_ref=state["order_ref"])
    if order is None:
        # Mudou de etapa entre a pergunta e o "sim" (o preparo começou):
        # agora é com a equipe (R4).
        return Outcome("refused", order_ref=state["order_ref"])

    had_intent = bool(((order.data or {}).get("payment") or {}).get("intent_ref"))
    status_before = (payment_service.get_payment_status(order) or "").lower()
    captured_before = int(payment_service.captured_balance_q(order) or 0)

    request = str(state.get("request") or "").strip()
    note = "Cancelado pela Concierge a pedido do cliente"
    # O cancelamento e o registro dele são um gesto só: sem o registro, não cancela.
    # O lifecycle (estorno, estoque, nota, aviso) roda no commit deste bloco.
    with transaction.atomic():
        # Reconferida com a conversa travada, na transação que cancela: se a equipe
        # assumiu depois da conferência acima, o pedido segue como está (#2625).
        lock_turn_authority(conversation, level=CART_LEVEL)
        if state.get("shown"):  # o pedido travado ainda é o que ele leu? Um Pix que caiu agora muda o que acontece com o dinheiro
            type(order).objects.select_for_update().get(pk=order.pk)
            order.refresh_from_db()
            payment_service.lock_order_payment(order)
            if not customer_orders.can_cancel(order) or question(order) != state["shown"]:
                return Outcome("stale", order_ref=order.ref)
        if not customer_orders.cancel(order, actor=ACTOR):
            return Outcome("refused", order_ref=order.ref)
        order.emit_event(
            event_type="concierge_cancelled",
            actor=ACTOR,
            payload={
                "note": f"{note}: \"{request}\"" if request else note,
                "conversation_id": conversation.pk,
            },
        )
        ConversationMessage.objects.create(
            conversation=conversation,
            role=ConversationMessage.Role.ASSISTANT,
            kind=ConversationMessage.Kind.NOTE,
            text=f"{note} (pedido {order.ref}).",
            envelope={"version": 3, "order_ref": order.ref, "turn_fence": conversation.turn_fence},
        )
    order.refresh_from_db()
    payment_line = _payment_line(
        order,
        had_intent=had_intent,
        status_before=status_before,
        captured_before=captured_before,
        status_after=(payment_service.get_payment_status(order) or "").lower(),
    )
    text = _copy(DONE_COPY_KEY, order_ref=order.ref)
    if payment_line:
        text = f"{text} {payment_line}"
    return Outcome("cancelled", text, order.ref)


def _payment_line(order, *, had_intent: bool, status_before: str, captured_before: int, status_after: str) -> str:
    """O que aconteceu com o pagamento, lido do sistema (R6: só o que foi feito)."""
    from shopman.utils.monetary import format_money

    if captured_before > 0:
        amount = f"R$ {format_money(captured_before)}"
        if status_after == "refunded":
            return f"O valor pago, {amount}, foi estornado pelo mesmo meio de pagamento."
        return f"O estorno do valor pago, {amount}, foi pedido ao meio de pagamento."
    if not had_intent:
        return ""
    method = str(((order.data or {}).get("payment") or {}).get("method") or "")
    if method == "card" and status_before == "authorized" and status_after == "cancelled":
        return "A reserva no cartão foi desfeita, e nada foi cobrado."
    if status_after == "cancelled":
        return "O pagamento pendente foi cancelado, e nada foi cobrado."
    return "Nada foi cobrado."
