"""O vigia perpétuo do maintenance_worker (DEV-2026-265). Topic: flow_watch.maintenance_worker.

Roda no ``process_directives``, que o maintenance_worker não controla: se o maintenance_worker
para, quem avisa é este vigia. Confere (``flow_watch.check_maintenance_worker``) e, sempre,
volta à fila em ``WATCH_EVERY`` com ``attempts`` zerado, também quando a conferência levanta:
um vigia perpétuo nunca esgota tentativas nem morre por um erro. Duplicata (outra viva com
``pk`` menor) conclui sem conferir, no molde do ``ProductionLateCheckHandler``.
"""

from __future__ import annotations

import logging

from django.utils import timezone

from shopman.shop.directives import FLOW_WATCH_MAINTENANCE_WORKER

logger = logging.getLogger("shopman.operational")


class MaintenanceWorkerWatchHandler:
    topic = FLOW_WATCH_MAINTENANCE_WORKER

    def handle(self, *, message, ctx: dict) -> None:
        from shopman.orderman.models import Directive

        from shopman.shop.services import flow_watch

        if Directive.objects.filter(
            topic=self.topic, status__in=("queued", "running"), pk__lt=message.pk
        ).exists():
            return  # duplicata: o worker marca done; a mais antiga segue viva

        try:
            flow_watch.check_maintenance_worker()
        except Exception:
            logger.exception(
                "flow_watch.check_failed",
                extra={"event": "flow_watch.check_failed", "flow": flow_watch.WORKER_FLOW},
            )

        message.status = "queued"
        message.attempts = 0
        message.available_at = timezone.now() + flow_watch.WATCH_EVERY
        message.save(update_fields=["status", "attempts", "available_at", "updated_at"])
