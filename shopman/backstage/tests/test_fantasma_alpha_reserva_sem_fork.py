"""Aceite da DEV-2026-1589 (#5705): com a reserva do dia tomada, o worker não paga nada pela volta.

Em 23/12 a volta das 13:35Z morreu e deixou a reserva de 20 min viva; os ciclos seguintes abriam um fork que só batia
nela, e um desses levou o worker às 13:47:09Z. Sem fork (DEV-2026-1958), o preço à toa seria a troca do processo.
"""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import FantasmaAlphaRun
from shopman.backstage.tests.test_fantasma_alpha import (  # noqa: F401  (fixtures autouse)
    TERCA_11,
    _sonda,
    alpha,
    sem_rede,
)
from shopman.shop.management.commands import maintenance_worker

pytestmark = pytest.mark.django_db


def test_reserva_tomada_nao_troca_o_processo_e_vencida_a_volta_roda(monkeypatch):
    pedidos: list[str] = []
    monkeypatch.setattr(maintenance_worker, "renew_after_cycle", pedidos.append)
    monkeypatch.setattr(timezone, "now", lambda: TERCA_11)
    sonda, dia = _sonda(), timezone.localdate(TERCA_11)
    # A volta das 13:35Z: gravou o começo e morreu; a reserva dela segue viva.
    FantasmaAlphaRun.objects.create(day=dia, ran_at=TERCA_11, ok=False, error=sonda.INTERROMPIDA)
    assert cache.add(sonda.cadence_key(dia), 1, sonda.CADENCE_TTL_SECONDS)

    call_command("fantasma_alpha")
    assert pedidos == [], "com a reserva tomada não há volta, e o worker se trocaria à toa a cada ciclo"

    cache.delete(sonda.cadence_key(dia))  # a reserva venceu: a segunda volta do dia roda
    call_command("fantasma_alpha")
    assert pedidos == ["fantasma_alpha"]
    assert FantasmaAlphaRun.objects.filter(day=dia, ok=True).count() == 1
