"""Aceite da DEV-2026-1565: a volta do fantasma que morre no meio deixa o fato, e o dia tem teto.

O pai, que sobrevive, decide não abrir o fork e grava o sinal; o filho grava a linha antes de começar.
"""

from __future__ import annotations

import os
import signal
import time
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from shopman.backstage.models import FantasmaAlphaRun
from shopman.backstage.tests.test_fantasma_alpha import (  # noqa: F401  (fixtures autouse)
    TERCA_11,
    _sonda,
    alpha,
    sem_rede,
)

pytestmark = pytest.mark.django_db


class ProcessoMorreu(BaseException):
    """O processo some no meio da volta: nada depois dele roda, nem o ``except Exception``."""


def _morre(now, created):
    raise ProcessoMorreu


def test_duas_voltas_mortas_no_dia_ficam_gravadas_e_a_terceira_nao_abre(monkeypatch):
    sonda = _sonda()
    monkeypatch.setattr(sonda, "_operador_venda_balcao", _morre)
    dia = timezone.localdate(TERCA_11)

    with pytest.raises(ProcessoMorreu):
        sonda.run(now=TERCA_11)
    voltas = FantasmaAlphaRun.objects.filter(day=dia)
    assert voltas.count() == 1, "a volta que morreu no meio não deixou fato nenhum no dia"
    assert voltas.get().ok is False

    cache.delete(sonda.cadence_key(dia))  # a reserva de 20 min venceu: a segunda volta abre
    with pytest.raises(ProcessoMorreu):
        sonda.run(now=TERCA_11 + timedelta(minutes=25))
    assert FantasmaAlphaRun.objects.filter(day=dia).count() == 2

    cache.delete(sonda.cadence_key(dia))
    resultado = sonda.run(now=TERCA_11 + timedelta(minutes=50))
    assert resultado["ran"] is False, "a terceira volta abriu: o fork se repetiria o dia inteiro"
    assert resultado["skipped"] == "cadence"

    from shopman.backstage.watchman_checks import FantasmaAlphaCheck

    monkeypatch.setattr(timezone, "now", lambda: TERCA_11 + timedelta(hours=2))
    result = FantasmaAlphaCheck().run(context=None)
    assert result.status.value == "fail"
    assert result.evidence["rounds"] == 2
    assert result.evidence["last_error"].startswith(sonda.INTERROMPIDA)


@pytest.mark.django_db(transaction=True)
def test_filho_morto_por_sinal_deixa_o_sinal_na_linha_do_dia(monkeypatch):
    sonda = _sonda()

    def volta_que_o_kernel_mata(*, force):
        # A volta começa (e grava o começo); a falta de memória a mata com SIGKILL.
        getattr(sonda, "_comeca", lambda now: None)(timezone.now())
        os.kill(os.getpid(), signal.SIGKILL)

    monkeypatch.setattr(sonda, "run", volta_que_o_kernel_mata)
    monkeypatch.setattr(sonda, "skip_reason", lambda now, *, force: "", raising=False)  # o relógio não é o assunto
    with pytest.raises(CommandError):
        call_command("fantasma_alpha", processo_proprio=True)

    voltas = FantasmaAlphaRun.objects.filter(day=timezone.localdate())
    assert voltas.filter(ok=False, error__contains="SIGKILL").count() == 1, (
        "o filho morto pelo sinal sumiu sem o fato: ninguém saberia que foi o kernel"
    )


# ── Rodada 2 do revisor (#5758): quem decide e quem registra é o pai, que sobrevive ──────────


def test_dia_no_teto_nao_abre_o_fork(monkeypatch):
    from shopman.backstage.management.commands import fantasma_alpha as comando

    sonda = _sonda()
    monkeypatch.setattr(timezone, "now", lambda: TERCA_11)
    for _ in range(getattr(sonda, "VOLTAS_POR_DIA", 2)):
        FantasmaAlphaRun.objects.create(
            day=timezone.localdate(TERCA_11), ran_at=TERCA_11, ok=False,
            error=getattr(sonda, "INTERROMPIDA", "interrompida"),
        )
    chamadas = []
    monkeypatch.setattr(comando, "em_processo_proprio", lambda alvo: chamadas.append(alvo) or 0)
    call_command("fantasma_alpha", processo_proprio=True)
    assert chamadas == [], "o dia já perdeu as voltas que aceita: o pai não pode abrir o fork"


@pytest.mark.django_db(transaction=True)
def test_o_prazo_do_worker_que_mata_o_filho_deixa_o_sinal_na_linha():
    from shopman.backstage.management.commands import fantasma_alpha as comando
    from shopman.shop.management.commands.maintenance_worker import CommandTimedOut, _time_limit

    sonda = _sonda()
    agora = timezone.now()
    FantasmaAlphaRun.objects.create(
        day=timezone.localdate(agora), ran_at=agora, ok=False, error=getattr(sonda, "INTERROMPIDA", "interrompida")
    )
    with pytest.raises(CommandTimedOut), _time_limit(1):
        comando.em_processo_proprio(lambda: time.sleep(30))
    volta = FantasmaAlphaRun.objects.order_by("-ran_at", "-pk").first()
    assert "SIGKILL" in volta.error, f"o filho morto pelo prazo ficou sem o sinal: {volta.error!r}"
