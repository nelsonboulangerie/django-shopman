"""Baixa a NCM do Siscomex e a entrega ao fiscalman; do CONFAZ (CEST), só mede se responde.

Roda no ``maintenance_worker`` e carrega a própria cadência: uma vez por semana por fonte, de 6 em 6 horas
enquanto ela não responde. A NCM nova passa a valer sem deploy; diferença grande demais fica retida. Não grava
produto. Quem avisa são as sondas ``ncm_ingest`` e ``fiscal_codes`` do Watchman.

    python manage.py check_fiscal_sources
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from shopman.shop.services import fiscal_sources


class Command(BaseCommand):
    help = "Baixa a NCM oficial e a põe em uso quando a diferença é normal; do CEST, só mede o acesso."

    def handle(self, *args, **options):
        for name, result in fiscal_sources.check().items():
            detail = (f"{result['bytes']} bytes em {result['seconds']} s, sha256 {result['sha256']}"
                      if result["reached"] else f"não respondeu: {result['reason']}")
            if outcome := result.get("outcome"):
                detail += f"; {outcome} {result.get('changes') or result.get('reason') or ''}".rstrip()
            self.stdout.write(f"check_fiscal_sources: {name} ({result['host']}) {detail}")
