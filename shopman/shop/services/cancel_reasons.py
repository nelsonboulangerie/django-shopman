"""Os motivos de cancelar um pedido: a lista única, com o texto que o cliente lê.

Cada motivo tem uma chave estável em inglês (gravada em
``order.data["cancellation_reason_key"]``), o rótulo que o operador escolhe e o
texto revisado que o cliente lê na notificação ``order_cancelled`` e na página do
pedido. O texto livre do operador NÃO vai ao cliente: é a observação interna
(``order.data["cancellation_internal_note"]``).

A lista mora aqui e só aqui. As telas (Gestor, PDV) a recebem pela projeção do
pedido (``cancel_reasons``), nunca a duplicam.

Os cancelamentos automáticos (Pix vencido, cliente que cancela sozinho, desfazer
do balcão, recusa por item que falta) gravam um código de máquina em ``cancellation_reason``;
:func:`reason_key_for` traduz esse código numa chave desta lista, para que o
cliente sempre leia um texto revisado e nunca o código.

Texto ao cliente: voz da concierge, frase inteira com ponto final (entra no
``{status_note}`` do template aprovado, entre "foi cancelado." e "Qualquer
dúvida…"), sem travessão, sem culpar o cliente.
"""

from __future__ import annotations

from dataclasses import dataclass

from shopman.shop.policies import no_show_reason

OTHER = "other"


@dataclass(frozen=True)
class CancelReason:
    key: str
    label: str
    customer_text: str


#: A lista do operador é UMA só, para recusar e para cancelar, em qualquer canal
#: (dono, 07/11/2026): nada configurável no Admin. A ordem é a da tela.
OPERATOR_CANCEL_REASONS: tuple[CancelReason, ...] = (
    CancelReason(
        key="out_of_stock",
        label="Acabou um item",
        customer_text="Um dos itens não está disponível agora, e não conseguimos preparar o pedido completo.",
    ),
    CancelReason(
        key="cannot_deliver",
        label="Não dá para entregar",
        customer_text="Não conseguimos fazer a entrega no endereço e no horário do pedido.",
    ),
    CancelReason(
        key="high_demand",
        label="Muitos pedidos agora",
        customer_text="Estamos com muitos pedidos agora e não conseguiríamos preparar o seu no horário.",
    ),
    CancelReason(
        key="duplicate_order",
        label="Pedido repetido",
        customer_text="Recebemos este mesmo pedido duas vezes e seguimos só com o outro.",
    ),
    CancelReason(
        key="customer_request",
        label="O cliente pediu",
        customer_text="Conforme sua solicitação.",
    ),
    CancelReason(
        key="payment_not_confirmed",
        label="Pagamento não confirmado",
        customer_text="Não recebemos a confirmação do pagamento a tempo.",
    ),
    CancelReason(
        key="store_closing",
        label="A loja vai fechar",
        customer_text="Precisamos encerrar o atendimento antes do horário do seu pedido.",
    ),
    CancelReason(
        key=OTHER,
        label="Outro motivo",
        customer_text="Sentimos muito pelo imprevisto.",
    ),
)

#: Motivos que só o sistema grava: não aparecem na lista do operador, mas o
#: cliente lê o texto revisado deles como lê o de qualquer outro.
AUTOMATIC_CANCEL_REASONS: tuple[CancelReason, ...] = (
    # Loja online paga ao pedir (decisão do dono, 14/10/2026): o prazo de aceite
    # venceu sem ninguém aceitar. O dinheiro volta no aviso próprio do estorno.
    CancelReason(
        key="store_did_not_confirm",
        label="A loja não aceitou a tempo",
        customer_text="Não conseguimos confirmar seu pedido dentro do prazo.",
    ),
    # O prazo do pagamento digital venceu sem pagamento (``payment.timeout``). É o
    # ÚNICO aviso que o cliente recebe nesse caso (P1-9, 14/10/2026): diz o que
    # aconteceu com o dinheiro (nada foi cobrado) e o que fazer se ainda quiser.
    # O "nada foi cobrado" é sempre verdade aqui: o handler só cancela depois de o
    # gateway responder "não pago".
    CancelReason(
        key="pix_expired",
        label="O Pix venceu",
        customer_text=(
            "O Pix venceu e nada foi cobrado. "
            "Se ainda quiser, é só fazer um novo pedido."
        ),
    ),
    CancelReason(
        key="payment_deadline_passed",
        label="O prazo do pagamento acabou",
        customer_text=(
            "O prazo para pagar acabou e nada foi cobrado. "
            "Se ainda quiser, é só fazer um novo pedido."
        ),
    ),
    # O operador escolhe "Pagamento não confirmado", mas o que houve foi a
    # cobrança do cartão autorizado recusada no aceite (``payment.capture_failure``).
    # "Não recebemos a confirmação do pagamento a tempo" punha a culpa no cliente
    # e calava a reserva no cartão (beta 06/11). O texto diz o que aconteceu com
    # o dinheiro: nada foi cobrado e a reserva foi desfeita no cancelamento.
    CancelReason(
        key="card_capture_failed",
        label="A cobrança do cartão foi recusada",
        customer_text=(
            "Não conseguimos concluir a cobrança no seu cartão. "
            "Nada foi cobrado, e a reserva do valor no cartão foi desfeita."
        ),
    ),
    # A mesma situação quando a anulação da autorização no Stripe falhou no
    # cancelamento (``payment.hold_release_failed_at``): a reserva ainda existe,
    # e quem a libera é a loja, pelo alerta crítico. Sem prazo que não controlamos.
    CancelReason(
        key="card_capture_failed_hold_pending",
        label="A cobrança do cartão foi recusada",
        customer_text=(
            "Não conseguimos concluir a cobrança no seu cartão. "
            "Nada foi cobrado, e a loja vai liberar a reserva do valor no seu cartão."
        ),
    ),
)

_BY_KEY = {
    reason.key: reason
    for reason in (
        *OPERATOR_CANCEL_REASONS,
        *AUTOMATIC_CANCEL_REASONS,
        # "Não retirado" (WP-G11): fora das duas listas de propósito. Não é motivo
        # que o operador escolhe em "Cancelar pedido" nem cancelamento automático;
        # é gesto próprio, assinado por um Gerente (``policies/no_show_reason``).
        CancelReason(
            key=no_show_reason.KEY, label=no_show_reason.LABEL, customer_text=no_show_reason.BASE_TEXT,
        ),
    )
}
_OPERATOR_KEYS = frozenset(reason.key for reason in OPERATOR_CANCEL_REASONS)

# Códigos de máquina dos cancelamentos automáticos → chave da lista.
_MACHINE_REASON_KEYS = {
    "payment_timeout": "payment_deadline_passed",
    "pix_timeout": "pix_expired",
    "card_timeout": "payment_deadline_passed",
    "customer_requested": "customer_request",
    "confirmation_timeout": "store_did_not_confirm",
    # Recusa automática do commit (``lifecycle._check_availability`` e
    # ``_verify_holds``): ao cliente, um item que falta "não está disponível agora".
    "auto_reject_unavailable": "out_of_stock",
    "auto_reject_oos": "out_of_stock",
}

MISSING_REASON_MESSAGE = "Escolha o motivo do cancelamento."
UNKNOWN_REASON_MESSAGE = "Escolha um dos motivos da lista."


def cancel_reason(key: str) -> CancelReason | None:
    return _BY_KEY.get(str(key or "").strip())


def validation_message(key: str, *, channel_ref: str = "") -> str:
    """A frase de erro para uma chave inválida, ou vazio quando a chave é da lista."""
    key = str(key or "").strip()
    if not key:
        return MISSING_REASON_MESSAGE
    from shopman.shop.policies.ifood_cancel_reasons import offered_on_ifood

    if key not in _OPERATOR_KEYS or (channel_ref == "ifood" and not offered_on_ifood(key)):
        return UNKNOWN_REASON_MESSAGE
    return ""


def reason_key_for(machine_reason: str) -> str:
    """A chave da lista para um código de máquina; o que não tem par vira ``other``."""
    return _MACHINE_REASON_KEYS.get(str(machine_reason or "").strip(), OTHER)


def reason_key_of(order_data: dict | None) -> str:
    """A chave do motivo do pedido: a gravada, ou a do código de máquina.

    "Pagamento não confirmado" num pedido cuja cobrança do cartão foi recusada
    vira ``card_capture_failed``: o pagamento não faltou, a cobrança é que não
    passou, e o cliente lê a frase certa.
    """
    data = order_data or {}
    reason = cancel_reason(data.get("cancellation_reason_key"))
    key = reason.key if reason else reason_key_for(data.get("cancellation_reason"))
    payment = data.get("payment") or {}
    if (
        key == "payment_not_confirmed"
        and isinstance(payment, dict)
        and isinstance(payment.get("capture_failure"), dict)
        and not payment.get("transaction_id")
    ):
        # "Desfeita" só quando o Stripe anulou de fato.
        return "card_capture_failed_hold_pending" if payment.get("hold_release_failed_at") else "card_capture_failed"
    return key


def payment_deadline_reason_key(method: str) -> str:
    """A chave do prazo de pagamento vencido: o Pix tem frase própria."""
    return "pix_expired" if str(method or "").strip().lower() == "pix" else "payment_deadline_passed"


def customer_text(order_data: dict | None, *, receipt_hint: bool = True) -> str:
    """O texto que o cliente lê sobre o motivo do cancelamento deste pedido.

    ``receipt_hint=False`` é da página do pedido, que mostra o recibo do valor
    retido em vez de apontar para ele.
    """
    key = reason_key_of(order_data)
    if key == no_show_reason.KEY:
        # O "Não retirado" completa a frase com o destino do dinheiro.
        return no_show_reason.customer_text((order_data or {}).get("no_show"), receipt_hint=receipt_hint)
    return _BY_KEY[key].customer_text


__all__ = [
    "AUTOMATIC_CANCEL_REASONS",
    "OPERATOR_CANCEL_REASONS",
    "OTHER",
    "CancelReason",
    "cancel_reason",
    "customer_text",
    "payment_deadline_reason_key",
    "reason_key_for",
    "reason_key_of",
    "validation_message",
]
