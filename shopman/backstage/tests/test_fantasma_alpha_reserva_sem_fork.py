"""Aceite da DEV-2026-1589 (#5705): com a reserva do dia tomada, o pai não abre o fork da volta.

Em 23/12 a volta das 13:35Z morreu e deixou a reserva de 20 min viva. Nos ciclos seguintes o pai abria o
filho, que só batia na reserva e saía; um desses forks levou o worker junto às 13:47:09Z.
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

pytestmark = pytest.mark.django_db


@pytest.fixture
def forks(monkeypatch):
    """Cada fork que o pai abriria, sem fork de verdade."""
    from shopman.backstage.management.commands import fantasma_alpha as comando

    abertos: list[object] = []
    monkeypatch.setattr(comando, "em_processo_proprio", lambda alvo: abertos.append(alvo) or 0)
    monkeypatch.setattr(timezone, "now", lambda: TERCA_11)
    dia = timezone.localdate(TERCA_11)
    cache.delete(_sonda().cadence_key(dia))
    yield abertos, dia
    cache.delete(_sonda().cadence_key(dia))


def test_reserva_tomada_nao_abre_o_fork_e_vencida_abre(forks):
    abertos, dia = forks
    sonda = _sonda()
    # A volta das 13:35Z: gravou o começo e morreu; a reserva dela segue viva.
    FantasmaAlphaRun.objects.create(day=dia, ran_at=TERCA_11, ok=False, error=sonda.INTERROMPIDA)
    assert cache.add(sonda.cadence_key(dia), 1, sonda.CADENCE_TTL_SECONDS)

    call_command("fantasma_alpha", processo_proprio=True)
    assert abertos == [], (
        "com a reserva do dia tomada o pai abriu o fork: o filho só bateria nela, e o fork pode levar o worker junto"
    )

    cache.delete(sonda.cadence_key(dia))  # a reserva venceu: a segunda volta do dia abre
    call_command("fantasma_alpha", processo_proprio=True)
    assert len(abertos) == 1, "com a reserva vencida e o dia abaixo do teto, a segunda volta tem de abrir"
