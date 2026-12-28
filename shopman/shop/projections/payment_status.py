"""Payment status — read-side polling flags (surface-agnostic).

Depois da fusão PAYMENT-TRACKING-MERGE, o pagamento é um degrau do próprio
acompanhamento (``shop.projections.order_tracking``): não há mais tela de
pagamento nem máquina de estados de pagamento à parte — o bloco de Pix/cartão
viaja como dado na promessa do acompanhamento.

O que sobra aqui é o mínimo que o PDV (operador) consome para saber se o Pix no
balcão já caiu: os flags terminais pago/cancelado/expirado. A regra de política
(captura suficiente, prazo vencido) continua em ``shop.services.payment_status``;
este módulo só a projeta como dado de polling.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from shopman.shop.services import payment_status as payment_policy

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PaymentStatusData:
    """Flags terminais do pagamento por pedido — dado, sem tela."""

    order_ref: str
    order_status: str
    is_paid: bool
    is_cancelled: bool
    is_expired: bool
    is_terminal: bool
    #: Cancelado depois de alguma cobrança ter entrado: a tela não pode dizer "nada foi cobrado".
    cancelled_after_payment: bool = False


def build_payment_status(order) -> PaymentStatusData:
    """Flags de polling do pagamento (o PDV usa para ver o Pix cair no balcão).

    Vencido não é o fim quando o prazo ainda vai cancelar o pedido: entre os dois, o
    worker pergunta ao banco se o dinheiro entrou. Quem acompanha espera o desfecho.
    """
    from shopman.shop.services.pos_sale_recovery import money_ever_moved

    payment = (order.data or {}).get("payment") or {}
    is_paid, is_cancelled, is_expired = _payment_flags(
        order=order,
        expires_at_str=payment.get("expires_at"),
    )
    return PaymentStatusData(
        order_ref=order.ref,
        order_status=str(getattr(order, "status", "") or ""),
        is_paid=is_paid,
        is_cancelled=is_cancelled,
        is_expired=is_expired,
        is_terminal=is_paid or is_cancelled or (is_expired and not _deadline_cancels(order)),
        cancelled_after_payment=is_cancelled and (is_paid or money_ever_moved(order)),
    )


def _payment_flags(*, order, expires_at_str: str | None) -> tuple[bool, bool, bool]:
    is_paid = payment_policy.has_sufficient_captured_payment(order)
    is_cancelled = order.status == "cancelled"
    # A regra da expiração mora em services.payment_status — a mesma que o
    # acompanhamento usa. Duas cópias eram o que fazia as telas discordarem.
    is_expired = payment_policy.deadline_passed(order, expires_at_str)
    return is_paid, is_cancelled, is_expired


def _deadline_cancels(order) -> bool:
    """O prazo vencido sem pagamento cancela este pedido (a janela do ``PaymentTimeoutHandler``)?

    Não cancela o que a Cozinha já começou, nem a encomenda com o Pix do balcão: os dois
    seguem de pé, com o valor em aberto.
    """
    from shopman.shop.services import counter_pix
    from shopman.shop.services.payment import get_payment_status

    return (
        order.status in ("new", "accepted")
        and not counter_pix.governs(order)
        and get_payment_status(order) != "unknown"  # cobrança ilegível: o prazo não cancela
    )


__all__ = [
    "PaymentStatusData",
    "build_payment_status",
]
