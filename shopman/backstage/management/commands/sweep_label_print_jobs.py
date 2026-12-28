"""Etiqueta de preparo que não saiu vira aviso (``services/label_print_alerts.py``)."""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Avisa a etiqueta de preparo que não saiu da impressora."

    def handle(self, *args, **options):
        from shopman.backstage.services.label_print_alerts import sweep_stale_jobs

        sweep_stale_jobs()
