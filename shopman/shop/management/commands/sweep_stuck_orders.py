"""Re-despacha fases de lifecycle perdidas por crash pós-commit.

O lifecycle registra conclusão por fase; fases operacionais tardias têm Directive
atômica com a transição e recuperação pelo worker de Directives. Este sweeper
cobre apenas as fases síncronas anteriores; não infere trabalho tardio devido
em pedidos históricos pela ausência de marcadores.
Não deduz conclusão só do status nem transforma resultado externo desconhecido
em autorização para repetir o envio.

Um dispatch completo grava ``order.data["lifecycle"][fase] = "done"``
(``DURABLE_PHASES`` em shopman/shop/lifecycle.py). Este sweeper acha pedidos
parados além do limiar SEM o marcador da fase do seu status e re-despacha — os
handlers são idempotentes (hold via presença de hold_ids, fulfill via state
machine do Hold, tickets KDS por delta de line_id, notificação via dedupe de
directive, pagamento via intent/captured_at, alerta ao operador via causa
aberta do mesmo tipo no pedido):

  * NEW sem on_commit           → dispatch("on_commit")
  * ACCEPTED sem on_accepted  → dispatch("on_accepted")
  * NEW/CONFIRMED pagos (captured_at ou Payman suficiente) sem on_paid
                                → dispatch("on_paid")
  * CANCELLED sem on_cancelled  → dispatch("on_cancelled")

Cada pedido é re-despachado para NO MÁXIMO uma fase por ciclo (na ordem do
lifecycle); o marcador gravado no re-dispatch garante que pedidos saudáveis
(inclusive os anteriores a este marcador) são varridos uma única vez.

Uso:
    python manage.py sweep_stuck_orders                 # limiar padrão 15 min
    python manage.py sweep_stuck_orders --minutes 30
    python manage.py sweep_stuck_orders --dry-run
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Re-despacha fases de lifecycle incompletas (crash pós-commit)."

    def add_arguments(self, parser):
        parser.add_argument("--minutes", type=int, default=15, help="Idade mínima parado (default 15).")
        parser.add_argument("--dry-run", action="store_true", help="Só reporta, não re-despacha.")

    def handle(self, *args, **options):
        from shopman.orderman.models import Order

        cutoff = timezone.now() - timedelta(minutes=max(1, int(options["minutes"])))
        self._dry_run = bool(options["dry_run"])
        self._recovered = 0
        self._swept_refs: set[str] = set()

        # NEW sem on_commit: created_at é o instante da fase perdida.
        self._sweep_phase(
            Order.objects.filter(status=Order.Status.NEW, created_at__lt=cutoff),
            phase="on_commit",
        )

        # CONFIRMED sem on_accepted: updated_at cobre a transição (evita varrer
        # pedido recém-confirmado cujo dispatch ainda está rodando).
        self._sweep_phase(
            Order.objects.filter(status=Order.Status.ACCEPTED, updated_at__lt=cutoff),
            phase="on_accepted",
        )

        # Pagos sem on_paid: o carimbo durável (payment.captured_at, gravado
        # ANTES do dispatch em todos os caminhos de captura) ou o Payman
        # (intent capturada — caminho Stripe) provam que a fase deveria ter
        # rodado. Fora de NEW/CONFIRMED o trabalho do on_paid já aconteceu por
        # outra fase.
        self._sweep_phase(
            Order.objects.filter(
                status__in=(Order.Status.NEW, Order.Status.ACCEPTED),
                updated_at__lt=cutoff,
            ),
            phase="on_paid",
            extra_guard=self._payment_captured,
        )

        # CANCELLED sem on_cancelled: estoque preso, estorno e aviso pendentes.
        self._sweep_phase(
            Order.objects.filter(status=Order.Status.CANCELLED, updated_at__lt=cutoff),
            phase="on_cancelled",
        )

        # Late phases are recorded atomically with their transition as Directives.
        # Their worker owns recovery. Missing markers on historical orders are
        # not evidence of pending work and must never authorize retroactive effects.

        # A "etapa travada" que o próprio domínio já superou (pedido de teste, preparo
        # que chegou com o pedido fechado, etapa concluída depois) fecha sozinha, com o
        # motivo. Retroativo: vale para o alerta antigo também (#3029).
        if not self._dry_run:
            from shopman.shop.handlers.alert_resolution import resolve_superseded_phase_alerts

            closed = resolve_superseded_phase_alerts()
            if closed:
                self.stdout.write(f"sweep_stuck_orders: {closed} etapa(s) travada(s) já superada(s), fechada(s).")

            # Aviso que um fato já encerrou (pedido de teste ou do seed, pedido entregue
            # ou desfeito, lote do seed ou já encerrado, tipo aposentado) fecha, com o
            # motivo (#3079, #3080).
            from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact

            ended = resolve_alerts_ended_by_fact()
            if ended:
                self.stdout.write(f"sweep_stuck_orders: {ended} aviso(s) já encerrado(s) por fato, fechado(s).")

            # O 500 que não voltou depois de uma versão nova no ar fecha, com a versão no
            # motivo; o mesmo erro que volta abre aviso novo (#5330).
            from shopman.shop.handlers.alert_resolution import resolve_unhandled_exceptions_gone

            gone = resolve_unhandled_exceptions_gone()
            if gone:
                self.stdout.write(f"sweep_stuck_orders: {gone} erro(s) 500 que não voltaram na versão nova, fechado(s).")

        if self._recovered:
            self.stdout.write(
                self.style.WARNING(
                    f"sweep_stuck_orders: {self._recovered} fase(s) incompleta(s) "
                    f"{'detectada(s)' if self._dry_run else 're-despachada(s)'}."
                )
            )

    def _sweep_phase(self, queryset, *, phase: str, extra_guard=None) -> None:
        from shopman.shop.lifecycle import QUEUED_PHASES, dispatch, enqueue_phase, phase_complete, settle_counter_accept

        for order in queryset.iterator():
            if order.ref in self._swept_refs:
                continue  # já re-despachado numa fase anterior neste ciclo
            if phase_complete(order, phase):
                continue
            if extra_guard is not None and not extra_guard(order):
                continue

            logger.warning(
                "sweep_stuck_orders: pedido %s com fase %s incompleta (status=%s)",
                order.ref,
                phase,
                order.status,
            )
            self._swept_refs.add(order.ref)
            if self._dry_run:
                self._recovered += 1
                continue

            try:
                if phase in QUEUED_PHASES:
                    enqueue_phase(order, phase)
                    from shopman.orderman.models import Directive

                    from shopman.shop.directives import ORDER_LIFECYCLE_PHASE

                    if Directive.objects.filter(topic=ORDER_LIFECYCLE_PHASE, dedupe_key=f"lifecycle.phase:{order.ref}:{phase}", status="failed").exists():
                        self._alert(order, phase)
                elif phase != "on_accepted" or not settle_counter_accept(order):
                    dispatch(order, phase)
                self._recovered += 1
            except Exception:
                logger.exception(
                    "sweep_stuck_orders: re-dispatch de %s falhou para %s", phase, order.ref
                )
                self._alert(order, phase)

    def _payment_captured(self, order) -> bool:
        """True quando há captura de gateway suficiente registrada para o pedido.

        Dinheiro e cobrança externa (``cash``/``external``) têm intent
        capturado no Payman desde a venda (ADR-022), mas ninguém dispara
        ``on_paid`` para eles: não há webhook a perder. Tratar essa captura
        como "fase devida" faria o sweeper re-despachar ``on_paid`` em toda
        venda de balcão parada em ``accepted``, com aviso de "pagamento
        confirmado" cinco minutos depois. Fora do escopo.
        """
        payment = (order.data or {}).get("payment") or {}
        if payment.get("captured_at"):
            return True
        if not payment.get("intent_ref"):
            return False
        try:
            from shopman.shop.services import payment as payment_service

            if payment_service.settles_without_gateway(payment.get("method")):
                return False
            return payment_service.has_sufficient_captured_payment(order) is True
        except Exception:
            logger.warning(
                "sweep_stuck_orders: consulta de pagamento falhou order=%s", order.ref, exc_info=True
            )
            return False

    def _alert(self, order, phase: str) -> None:
        from shopman.shop.lifecycle import phase_stuck_message, phase_superseded
        from shopman.shop.services.observability import create_operator_alert

        # Fase superada (o pedido fechou antes, ou é de teste) não é travamento (#3029).
        if phase_superseded(order, phase):
            return

        create_operator_alert(
            type="lifecycle_phase_stuck",
            severity="critical",
            message=phase_stuck_message(order.ref, phase),
            order_ref=order.ref,
            dedupe_key=f"lifecycle_phase_stuck:{order.ref}:{phase}",
        )
