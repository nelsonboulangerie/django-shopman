"""A venda em dinheiro sem a gaveta provada fechada vira alerta (#5697): ``cash_drawer_gate.sweep_unproven``.

Roda no ciclo do ``maintenance_worker``.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Alerta a venda em dinheiro cuja linha do livro não prova a gaveta fechada."

    def handle(self, *args, **options):
        from shopman.backstage.services.cash_drawer_gate import sweep_unproven

        alerted = sweep_unproven()
        if alerted:
            self.stdout.write(f"{alerted} caixa(s) com venda em dinheiro sem a gaveta provada fechada viraram alerta.")
