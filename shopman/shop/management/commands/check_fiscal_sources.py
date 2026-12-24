"""Confere se o CONFAZ (CEST) e o Siscomex (NCM) respondem de onde a produção roda.

Roda no ``maintenance_worker`` e carrega a própria cadência: uma vez por semana por fonte, de 6 em 6 horas
enquanto ela não responde. Só mede e registra; não lê a tabela, não grava produto e não avisa ninguém.

    python manage.py check_fiscal_sources
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from shopman.shop.services import fiscal_sources


class Command(BaseCommand):
    help = "Mede o acesso às fontes oficiais de CEST e NCM: respondeu, quantos bytes e o digest."

    def handle(self, *args, **options):
        for name, result in fiscal_sources.check().items():
            detail = (f"{result['bytes']} bytes em {result['seconds']} s, sha256 {result['sha256']}"
                      if result["reached"] else f"não respondeu: {result['reason']}")
            self.stdout.write(f"check_fiscal_sources: {name} ({result['host']}) {detail}")
