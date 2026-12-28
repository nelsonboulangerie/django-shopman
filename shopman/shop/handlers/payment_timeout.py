"""Payment timeout handler — cancels unpaid digital orders (PIX, card, link) at the payment deadline."""

from __future__ import annotations

import logging
from datetime import datetime

from django.utils import timezone
from shopman.orderman.models import Directive

from shopman.shop.directives import PAYMENT_TIMEOUT

logger = logging.getLogger(__name__)

_UNCERTAIN_STATUSES = {"unknown"}


class PaymentTimeoutHandler:
    """Resolve unpaid PIX/card/link orders once the displayed payment timer expires."""

    topic = PAYMENT_TIMEOUT

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.orderman.models import Order

        from shopman.shop.services import payment as payment_service
        from shopman.shop.services.cancellation import cancel

        payload = message.payload or {}
        expires_at = _parse_deadline(payload.get("expires_at"))
        if expires_at and timezone.now() < expires_at:
            message.status = "queued"
            message.available_at = expires_at
            message.save(update_fields=["status", "available_at", "updated_at"])
            return

        try:
            order = Order.objects.get(ref=payload["order_ref"])
        except (KeyError, Order.DoesNotExist):
            # O prazo do pagamento vence sem pedido: a cobrança não é cancelada por ninguém.
            logger.warning("payment_timeout.order_missing order=%s", payload.get("order_ref"))
            return

        # ⚠️ A janela para em ACCEPTED DE PROPÓSITO, e isso foi decidido junto com
        # o gate de expedição (``shop/services/payment_gate.py``), não esquecido:
        #
        # - com o gate fechado, um pedido de link/pix sem captura não CHEGA mais a
        #   PREPARING/READY por ação de operador — as duas portas (Gestor e
        #   Saída do KDS) consultam a mesma régua antes de avançar;
        # - alargar a janela cancelaria automaticamente um pedido que a cozinha já
        #   fez. Cancelar em READY não traz a farinha de volta: troca um problema
        #   de dinheiro por um de desperdício, sem recuperar o dinheiro;
        # - o formato certo para o pedido preso além de ACCEPTED não é "cancele
        #   sozinho" e sim "chame o operador" (alerta + decisão humana: cobrar,
        #   cancelar ou absorver) — WP próprio, porque toca pedido vivo;
        # - e há directives de ``payment.timeout`` JÁ agendadas em produção com a
        #   semântica atual: mudar o handler muda o que elas fazem com pedidos que
        #   estão no ar agora.
        if order.status not in {Order.Status.NEW, Order.Status.ACCEPTED}:
            return

        payment_data = (order.data or {}).get("payment") or {}
        if payload.get("intent_ref") and payment_data.get("intent_ref") != payload["intent_ref"]:
            return
        if payload.get("reason") == "charge_not_created":
            from shopman.shop.services import pos_sale_recovery

            if str(payment_data.get("method") or "").lower() not in {"pix", "card", "link"}:
                # O pedido passou a ser pago de outra forma (na retirada, no balcão):
                # não espera mais cobrança nenhuma.
                return
            if pos_sale_recovery._artifact_ok(order, str(payment_data.get("method") or "").lower()):
                # O prazo da cobrança do balcão que não nasceu: ela nasceu depois
                # ("Gerar de novo"), e o prazo que vale é o do QR ou do link, com a
                # directive dele.
                return
            # Uma tentativa em voo, ou uma cobrança viva no Payman (pendente, dentro
            # do prazo, com ou sem link), achada pelo pedido e não só pelo
            # ponteiro: o cliente ainda pode vir a pagar. O prazo passa a ser o
            # dela; vencida, cancela pelo caminho de sempre. A directive de uma
            # cobrança (``intent_ref``) já vence no prazo dela e segue como era.
            live = _live_intent(order.ref)
            requeue_at = pos_sale_recovery.attempt_in_flight_until(order.ref) or (live and live.expires_at)
            if requeue_at:
                message.status = "queued"
                message.available_at = requeue_at
                message.save(update_fields=["status", "available_at", "updated_at"])
                return

        from shopman.shop.services import counter_pix

        if counter_pix.governs(order):
            # O Pix cobrado no balcão (#2897): o cliente está na frente do caixa, e
            # o Pix que venceu sem pagar não cancela a encomenda. O operador gera
            # outro ou recebe de outra forma, que cancela este antes.
            return
        method = str(payment_data.get("method") or "").lower()
        # O Pix que não chegou a nascer não "venceu": a frase é a do prazo.
        never_charged = payload.get("reason") == "charge_not_created" and not payment_data.get("intent_ref")
        status = (payment_service.get_payment_status(order) or "").lower()
        if payment_service.has_sufficient_captured_payment(order) is True:
            return
        if method == "card" and status == "authorized":
            # Cartão autorizado esperando aceite não vence aqui: o prazo é o do
            # Stripe (7 dias), e quem o vigia é ``payment.card_authorization_watch``
            # (avisa antes; vencido, cancela sem cobrança).
            return
        if status in _UNCERTAIN_STATUSES:
            return

        # Última linha contra webhook perdido: perguntar ao gateway antes de
        # cancelar um pedido digital possivelmente pago (PIX e cartão).
        from shopman.orderman.exceptions import DirectiveTransientError

        gateway_state = payment_service.settle_from_gateway(order)
        if gateway_state in {"paid", "authorized"}:
            # ``authorized`` é o cartão em ``requires_capture``: o dinheiro está
            # reservado para a loja e a captura é do lifecycle. Cancelar aqui
            # seria devolver "não deu certo" a quem pagou.
            return
        if gateway_state == "indeterminate":
            raise DirectiveTransientError(
                "gateway indisponível para verificar pagamento antes do cancel"
            )

        from shopman.shop.services import cancel_reasons

        # O PEDIDO cancela primeiro, e a cobrança morre depois, no
        # ``on_cancelled`` (``_settle_cancelled_payment``, com o mesmo motivo).
        # A ordem inversa abria uma janela sem dono (beta 06/11, PIXEXP-01): a
        # cobrança já cancelada e o pedido ainda vivo. O Pix que caía ali ia para
        # o ramo "pedido vivo, cobrança morta", que abre alerta mandando devolver
        # pelo gateway, e o cancelamento logo em seguida estornava sozinho o
        # mesmo dinheiro. Nesta ordem, os dois desfechos têm dono: o Pix que
        # chega antes do cancelamento captura a cobrança viva e salva o pedido
        # (o ``cancel`` abaixo confere a captura sob o lock e desiste); o que
        # chega depois encontra o pedido cancelado e segue o ramo canônico
        # (``on_paid``: estorno + alerta ``payment_after_cancel``).
        # Um aviso só ao cliente: o ``order_cancelled`` que o lifecycle manda no
        # cancelamento, com a frase do prazo vencido no ``status_note`` (o que
        # aconteceu, nada foi cobrado, como pedir de novo). O registro operacional
        # fica no pedido (``cancellation_reason``, ``payment_timeout_at``) e na
        # trilha do cancelamento.
        cancel(
            order,
            reason="payment_timeout",
            actor="payment.timeout",
            extra_data={
                "payment_timeout_at": timezone.now().isoformat(),
                "cancellation_reason_key": cancel_reasons.payment_deadline_reason_key("" if never_charged else method),
            },
            expected_unpaid_intent_ref=str(payment_data.get("intent_ref") or ""),
        )


def _live_intent(order_ref: str):
    from shopman.payman import PaymentService

    return (
        PaymentService.get_by_order(order_ref)
        .filter(status="pending", expires_at__gt=timezone.now())
        .order_by("-expires_at")
        .first()
    )


def _parse_deadline(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value))
        except ValueError:
            # Prazo ilegível vale como vencido: o pedido é conferido agora, antes da hora.
            logger.warning("payment_timeout.deadline_unreadable raw=%r", value)
            return None
    if not timezone.is_aware(dt):
        return timezone.make_aware(dt)
    return dt


__all__ = ["PaymentTimeoutHandler"]
