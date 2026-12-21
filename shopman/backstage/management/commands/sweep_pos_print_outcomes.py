"""O papel do balcão que foi composto e nunca teve resposta vira alerta.

A tela do PDV conta o que o agente respondeu (``POSPrintOutcomeView``). Quando
ela não conta (aba fechada, agente pendurado, espera interrompida), o pedido
que pediu "imprimir nota" ficava sem papel e sem aviso. Este comando é a rede:
abre ``pos_print_failed`` para cada um. Roda no ``maintenance_worker``; o dedupe
do alerta segura a repetição.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Alerta o papel do balcão composto e sem resposta da impressora."

    def handle(self, *args, **options):
        from shopman.backstage.services.pos_print_outcome import sweep_unanswered

        alerted = sweep_unanswered()
        if alerted:
            self.stdout.write(f"{alerted} papel(éis) do balcão sem resposta viraram alerta.")
