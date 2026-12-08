"""Backstage status presentation.

Resolves the semantic enums the data Projection carries — order status, payment
method — into the operator-facing display strings.

Copy is authoritative in the orchestrator (``OMOTENASHI_DEFAULTS``); this module
only *places* it via :func:`build_copy`, passing the raw key as a last-resort
fallback.
"""

from __future__ import annotations

from shopman.shop.projections.copy import build_copy

#: O estado do pedido na voz do OPERADOR (G24 da auditoria v4). O ``OmotenashiCopy``
#: é a copy do CLIENTE, editável pela loja ("Em Preparo" com P maiúsculo, por
#: exemplo); a tela de operador tem rótulo próprio e fixo, no vocabulário da suíte.
OPERATOR_ORDER_STATUS_LABELS = {
    "new": "Novo",
    "accepted": "Aceito",
    "preparing": "Em preparo",
    "ready": "Pronto",
    "dispatched": "Saiu para entrega",
    "delivered": "Entregue",
    "completed": "Concluído",
    "cancelled": "Cancelado",
    "returned": "Devolvido",
}


def order_status_label(status: str | None, fallback: str | None = None) -> str:
    """Resolve an order-status key to its operator-facing label.

    ``fallback`` defaults to the raw status (or ``""`` for an empty status). Um
    estado novo, ainda sem rótulo de operador, cai na copy da casa antes do cru.
    """
    fb = (status or "") if fallback is None else fallback
    if not status:
        return fb
    if status in OPERATOR_ORDER_STATUS_LABELS:
        return OPERATOR_ORDER_STATUS_LABELS[status]
    return build_copy("ORDER_STATUS").title(f"ORDER_STATUS_{status.upper()}", fb)


def payment_method_label(method: str) -> str:
    """Resolve a payment-method ref to its display label."""
    return build_copy("PAYMENT_METHOD").title(f"PAYMENT_METHOD_{method.upper()}", method)


#: O que o operador lê no lugar do status cru do Payman. O gestor mostrava
#: "pending" em inglês ao lado de "Link de pagamento" — vocabulário de máquina
#: numa tela de balcão. A chave desconhecida devolve o próprio valor, para
#: nunca esconder um estado novo atrás de um rótulo vazio.
#: O dinheiro que o gateway devolveu é "Estornado", a mesma palavra do resumo do
#: cancelado e da linha do tempo ("Pagamento estornado"): "Reembolsado" ao lado
#: delas eram duas palavras para um fato só.
_PAYMENT_STATUS_LABELS = {
    "": "",
    "pending": "Aguardando pagamento",
    "authorized": "Autorizado",
    "captured": "Pago",
    "failed": "Falhou",
    "cancelled": "Cancelado",
    "refunded": "Estornado",
    "unknown": "Não confirmado",
}


def payment_status_label(status: str | None) -> str:
    """Rótulo em português do status de pagamento do Payman."""
    key = str(status or "").strip().lower()
    return _PAYMENT_STATUS_LABELS.get(key, key)
