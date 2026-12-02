"""Congela o expediente praticado nos dias que já terminaram.

O horário da loja é configuração viva: muda quando a casa decide, e feriados
entram e saem do calendário. Sem congelar, a métrica de ontem mudaria de valor
porque alguém mexeu no cadastro hoje — e um feriado em que a casa nem abriu
contaria como expediente cheio.

Idempotente. Só olha para trás: o dia de hoje ainda não terminou. Dia já
carimbado fica como está; ``--force`` recarimba os dias da janela com o
calendário de agora (correção deliberada de um dia passado).
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from shopman.backstage.services.business_day import stamp_recent_days


class Command(BaseCommand):
    help = "Congela o expediente dos últimos dias no contexto do dia."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7)
        parser.add_argument(
            "--force",
            action="store_true",
            help="Recarimba dias já carimbados com o calendário de agora.",
        )

    def handle(self, *args, **options):
        stamped = stamp_recent_days(days=options["days"], force=options["force"])
        self.stdout.write(f"expediente carimbado em {stamped} dias")
