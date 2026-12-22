"""Aceite da DEV-2026-1536: a volta que morreu sem gravar não custa o dia inteiro.

Em 22/12/2026 a reserva do dia (``cache.add``, 26 h) foi feita às 10h30 e a volta morreu sem
gravar ``FantasmaAlphaRun`` (o worker foi trocado por deploy). A reserva ficou de pé: nenhum
ciclo seguinte tentou de novo, e o Watchman só avisou três horas depois. A reserva agora é
curta; "já rodou hoje" é a linha durável.
"""

from __future__ import annotations

import time

import pytest

from shopman.backstage.models import FantasmaAlphaRun
from shopman.backstage.tests.test_fantasma_alpha import (  # noqa: F401  (fixtures autouse)
    TERCA_11,
    _sonda,
    alpha,
    sem_rede,
)

pytestmark = pytest.mark.django_db


def test_volta_que_morreu_sem_gravar_e_refeita_no_ciclo_seguinte(monkeypatch):
    sonda = _sonda()
    # A volta reserva o dia e morre antes de gravar: o portão passou e nada mais aconteceu.
    assert sonda._gate(TERCA_11, force=False) == ""
    assert not FantasmaAlphaRun.objects.exists()

    # Enquanto a reserva vale, outro ciclo não sobrepõe a volta que talvez ainda ande.
    assert sonda.run(now=TERCA_11)["skipped"] == "cadence"

    # Passada a reserva, o ciclo seguinte refaz a volta e ela grava.
    agora = time.time()
    monkeypatch.setattr(time, "time", lambda: agora + 3600)
    from shopman.orderman import worker_heartbeat

    worker_heartbeat.beat("maintenance_worker")  # o relógio andou; o worker do teste segue vivo
    resultado = sonda.run(now=TERCA_11)
    assert resultado["ran"] is True
    assert FantasmaAlphaRun.objects.filter(ok=True).count() == 1


def test_com_a_volta_gravada_o_dia_nao_repete_mesmo_sem_reserva():
    sonda = _sonda()
    assert sonda.run(now=TERCA_11)["ran"] is True
    from django.core.cache import cache

    cache.clear()  # reserva perdida (cache reiniciado): a linha durável segura o dia
    assert sonda.run(now=TERCA_11)["skipped"] == "cadence"
