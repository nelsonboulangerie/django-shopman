"""Payment policy facade — write-side, surface-agnostic.

The thin policy seam over Payman used by the spine (lifecycle, handlers,
cancellation) and by the read-side projections. It answers *policy* questions
only — captured-payment sufficiency, live status, cancellability — never shapes
a payment page. The payment page read-model lives in
``shop.projections.payment_status`` (data) and ``storefront.presentation.payment``
(appearance).
"""

from __future__ import annotations

import logging
from enum import StrEnum

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from shopman.shop.services import payment as payment_service

logger = logging.getLogger(__name__)


def get_payment_status(order) -> str | None:
    """Return payment status from Payman via the payment service."""
    return payment_service.get_payment_status(order)


def has_sufficient_captured_payment(order) -> bool:
    """Return whether captured funds still cover the order total."""
    return payment_service.has_sufficient_captured_payment(order) is True


def can_cancel(order) -> bool:
    return payment_service.can_cancel(order)


__all__ = [
    "Charge",
    "can_cancel",
    "charge_deadline",
    "charge_state",
    "charge_timer",
    "deadline_reason_key",
    "charge_was_tried",
    "get_payment_status",
    "has_sufficient_captured_payment",
]


def deadline_passed(order, expires_at_str: str | None) -> bool:
    """True quando o prazo informado venceu sem pagamento suficiente.

    Fonte ÚNICA da expiração de pagamento. Vive aqui, na camada de política,
    porque as duas projections que dependem dela (``order_tracking`` e
    ``payment_status``) já consomem este módulo — e porque a regra é de
    domínio, não de apresentação.

    Prazo malformado degrada para "não expirado": recusar o pagamento por
    causa de um parse ruim é pior do que deixar o cliente tentar.
    """
    if not expires_at_str:
        return False
    if has_sufficient_captured_payment(order):
        return False
    if getattr(order, "status", "") == "cancelled":
        return False
    try:
        expires_at = parse_datetime(str(expires_at_str))
    except Exception:
        logger.warning(
            "payment_deadline_parse_failed order=%s", getattr(order, "ref", "?"), exc_info=True
        )
        return False
    return bool(expires_at and timezone.now() > expires_at)


def payment_deadline_passed(order) -> bool:
    """Atalho para o prazo canônico do pagamento (``data.payment.expires_at``)."""
    raw = ((order.data or {}).get("payment") or {}).get("expires_at")
    return deadline_passed(order, raw)


class Charge(StrEnum):
    """Em que pé está a cobrança online do pedido."""

    NONE = "none"  #: o pedido não se paga online (na retirada, no balcão)
    UNBORN = "unborn"  #: ninguém cobrou ainda (a fila da fornada, o Pix de depois do aceite)
    WAITING = "waiting"  #: a cobrança existe e espera o cliente
    EXPIRED = "expired"  #: a cobrança existiu e o prazo dela acabou
    FAILED = "failed"  #: a cobrança falhou, e o cliente ficou sem código ou link que valha
    PAID = "paid"  #: autorizada, ou capturada no valor do pedido


def charge_state(order) -> Charge:
    """A resposta única a "o que aconteceu com este pagamento?", pelo que a cobrança registrou.

    Prazo, frase e formas oferecidas derivam daqui. O ``intent_ref`` sozinho não responde: a
    cobrança pode ganhá-lo e cair antes do código ou do link (DEV-2026-1862).
    """
    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method != "pix" and method not in payment_service.HOSTED_CHECKOUT_METHODS:
        return Charge.NONE
    if has_sufficient_captured_payment(order) or get_payment_status(order) == "authorized":
        return Charge.PAID
    payable = payment.get("checkout_url") if method != "pix" else payment.get("copy_paste") or payment.get("qr_code")
    if payment.get("error") and not payable:
        return Charge.FAILED
    if payment_deadline_passed(order):
        return Charge.EXPIRED
    if payment.get("error"):
        return Charge.FAILED
    return Charge.WAITING if payment.get("intent_ref") else Charge.UNBORN


def charge_was_tried(order) -> bool:
    """A cobrança deste pedido já foi tentada, tenha nascido ou falhado?

    Separa "o Pix falhou" (o cliente ainda deve) de "ainda não é hora de cobrar" (a
    fila da fornada, o Pix de depois do aceite), que também não tem ``intent_ref``.
    """
    return charge_state(order) not in {Charge.NONE, Charge.UNBORN}


def charge_timer(order):
    """O ``payment.timeout`` vivo que cancela ESTE pedido: o da cobrança dele, ou o da que não nasceu."""
    from django.db.models import Q
    from shopman.orderman.models import Directive

    from shopman.shop.directives import PAYMENT_TIMEOUT
    from shopman.shop.services.pos_sale_recovery import CHARGE_DEADLINE_REASON

    mine = Q(payload__reason=CHARGE_DEADLINE_REASON)
    intent_ref = ((order.data or {}).get("payment") or {}).get("intent_ref")
    if intent_ref:
        mine |= Q(payload__intent_ref=intent_ref)
    return (
        Directive.objects.filter(
            mine,
            topic=PAYMENT_TIMEOUT,
            payload__order_ref=order.ref,
            status__in=[Directive.Status.QUEUED, Directive.Status.RUNNING],
        )
        .order_by("available_at", "id")
        .first()
    )


def charge_deadline(order) -> str | None:
    """Até quando o pedido espera o pagamento: o prazo da cobrança; sem ela, o de quem segura a reserva."""
    expires_at = ((order.data or {}).get("payment") or {}).get("expires_at")
    if expires_at:
        return expires_at
    timer = charge_timer(order)
    return timer.available_at.isoformat() if timer else None


def deadline_reason_key(order) -> str:
    """A frase do prazo vencido: "O Pix venceu" só do Pix que existiu."""
    from shopman.shop.services import cancel_reasons

    existed = charge_state(order) in {Charge.WAITING, Charge.EXPIRED, Charge.PAID}
    return cancel_reasons.payment_deadline_reason_key(order.data["payment"]["method"] if existed else "")
