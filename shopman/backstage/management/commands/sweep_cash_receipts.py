"""O comprovante de caixa que o balcão nunca respondeu vira alerta (#5652).

A tela do PDV conta ao livro o que aconteceu com o papel da saída ou entrada de
caixa (``receipt_result``). Quando ela não conta (aba fechada, rede caída, agente
pendurado), o lançamento ficava sem resultado e sem aviso. Este comando é a rede:
abre ``cash_receipt_unanswered``, um por lançamento. Roda no ``maintenance_worker``.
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
