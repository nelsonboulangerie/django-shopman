"""Confere o fluxo que parou (DEV-2026-265, #3960).

Roda no ciclo do maintenance-worker. Arma o vigia perpétuo do próprio maintenance_worker
(``flow_watch.ensure_maintenance_watch``, rodado pelo ``process_directives``) e confere o
silêncio de cada webhook de entrada (``flow_watch.check_webhooks``): sem entrega aceita há
tantas horas de loja aberta, nasce o ``webhook_failed`` crítico e o sino do gerente.

Uso:
    python manage.py check_stopped_flows
"""

from __future__ import annotations

import logging

from django.core.management.base import BaseCommand

logger = logging.getLogger("shopman.operational")


class Command(BaseCommand):
    help = "Avisa quando um webhook de entrada se cala e arma o vigia do maintenance_worker."

    def handle(self, *args, **options):
        from shopman.shop.services import flow_watch

        try:
            armed = flow_watch.ensure_maintenance_watch()
        except Exception:
            logger.exception("flow_watch.arm_failed", extra={"event": "flow_watch.arm_failed"})
            armed = False
        created = flow_watch.check_webhooks()
        self.stdout.write(f"check_stopped_flows: vigia armado agora={armed}, avisos novos={created}")
