"""
Preorder handler — dispara o trabalho físico da encomenda NA data dela.

O lifecycle adia KDS e baixa de estoque de pedidos com ``delivery_date``
futura (``_on_accepted``/``_on_paid`` agendam ``preorder.activate`` com
``available_at`` na meia-noite da data). Este handler é o despertador:
na manhã da data, cria os tickets e baixa o que já materializou —
``lifecycle.activate_preorder`` faz exatamente o que a confirmação teria
feito se a data fosse hoje.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from shopman.orderman.models import Directive

from shopman.shop.directives import PREORDER_ACTIVATE

logger = logging.getLogger(__name__)

#: A encomenda chegou à hora e o despertador esgotou as tentativas: ela segue aceita,
#: sem ticket na Cozinha, e só gente resolve.
PREORDER_ACTIVATION_FAILED = "preorder_activation_failed"


class PreorderActivateHandler:
    """Ativa encomenda na data. Topic: preorder.activate"""

    topic = PREORDER_ACTIVATE
    # Uma queda curta do banco (troca de servidor, alguns minutos) passa dentro desta
    # janela, de ~8 minutos; a régua padrão desistia em 30 segundos. Mais que isso e a
    # Cozinha perde a hora sem saber: aí o aviso.
    retry_delays_seconds = (5, 15, 60, 120, 300)

    def on_terminal_failure(self, *, message: Directive) -> None:
        """Esgotou as tentativas com a encomenda ainda fora da Cozinha: o Gestor fica sabendo.

        Pedido que alguém já iniciou, entregou ou cancelou, ou que não existe, não avisa.
        """
        from shopman.orderman.models import Order

        from shopman.shop.handlers import alert_resolution
        from shopman.shop.services.observability import create_operator_alert

        order_ref = str((message.payload or {}).get("order_ref") or "")
        if not self._still_outside_the_kitchen(order_ref):
            return
        create_operator_alert(
            type=PREORDER_ACTIVATION_FAILED, severity="critical", order_ref=order_ref,
            message=(
                f"A encomenda {order_ref} chegou à hora do preparo e não foi para a Cozinha: o envio automático "
                "falhou. Abra o pedido, toque em Iniciar preparo e confirme com a Cozinha que ele chegou."
            ),
            dedupe_key=f"{PREORDER_ACTIVATION_FAILED}:{order_ref}",
            technical_detail=f"preorder.activate #{message.pk} ({message.attempts} tentativas): {message.last_error or ''}",
        )
        if Order.objects.filter(ref=order_ref).values_list("status", flat=True).first() != Order.Status.ACCEPTED:
            # Iniciada entre a leitura e o aviso: a resolução da mudança de estado já passou.
            alert_resolution.resolve(order_ref, (PREORDER_ACTIVATION_FAILED,), actor="preorder.activate")

    @staticmethod
    def _still_outside_the_kitchen(order_ref: str) -> bool:
        from shopman.orderman.models import Order

        from shopman.shop.lifecycle import KITCHEN_RELEASED_AT_KEY

        order = Order.objects.filter(ref=order_ref).only("status", "data").first()
        return (
            order is not None
            and order.status == Order.Status.ACCEPTED
            and not (order.data or {}).get(KITCHEN_RELEASED_AT_KEY)
        )

    @transaction.atomic
    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.orderman.models import Order

        from shopman.shop.lifecycle import activate_preorder, awaits_kitchen_release, preorder_activation_at
        from shopman.shop.services import ifood_cancellation, ifood_schedule

        order_ref = message.payload.get("order_ref")
        if not order_ref:
            return

        try:
            order = Order.objects.select_for_update().get(ref=order_ref)
        except Order.DoesNotExist:
            logger.info("preorder.activate: order %s não existe mais", order_ref)
            return

        if ifood_schedule.is_scheduled(order) and ifood_cancellation.is_pending(order):
            # Waiting for the remote decision is not a failed attempt. Both
            # dispatchers preserve a handler's explicit queued state.
            message.status = "queued"
            message.available_at = timezone.now() + timedelta(minutes=1)
            message.attempts = max(0, message.attempts - 1)
            message.save(update_fields=["status", "available_at", "attempts", "updated_at"])
            return

        if awaits_kitchen_release(order):
            # Tocou antes da hora (fuso, relógio, ou uma data trocada por fora do
            # ``services.reschedule``). Terminar aqui deixaria a encomenda sem
            # despertador: ela nunca iria para a cozinha. A própria directive
            # volta para a fila na hora certa — sem criar outra.
            available_at, target = preorder_activation_at(order)
            if available_at is not None and available_at > timezone.now():
                payload = dict(message.payload or {})
                payload["delivery_date"] = target.isoformat()
                message.payload = payload
                message.status = "queued"
                message.available_at = available_at
                message.attempts = max(0, message.attempts - 1)
                message.save(update_fields=["payload", "status", "available_at", "attempts", "updated_at"])
                logger.info(
                    "preorder.activate: cedo demais order=%s — re-enfileirado para %s",
                    order_ref, available_at.isoformat(),
                )
                return

        activate_preorder(order)
