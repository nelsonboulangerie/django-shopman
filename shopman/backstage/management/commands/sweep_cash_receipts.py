"""O comprovante de caixa sem resposta do balcão vira alerta (#5652): ``cash_paper.sweep_unanswered``.

Roda no passo rápido do ``maintenance_worker``.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Alerta o comprovante de caixa sem resposta do balcão."

    def handle(self, *args, **options):
        from shopman.backstage.services.cash_paper import sweep_unanswered

        alerted = sweep_unanswered()
        if alerted:
            self.stdout.write(f"{alerted} comprovante(s) de caixa sem resposta viraram alerta.")
