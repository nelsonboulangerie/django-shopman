"""Aceite da DEV-2026-1565: a volta do fantasma que morre no meio deixa o fato, e o dia tem teto.

Em 22/12/2026 a volta das 10h30 morreu sem gravar nada, e o worker reiniciou às 10h40 (#5705). Depois
do #5711 a volta morta se refaz a cada 20 min; se o que a mata é a memória, o fork se repetia o dia
inteiro, cada vez arriscando o worker. Agora a volta grava a linha antes de começar, o pai que vê o
filho morto por sinal escreve o sinal nela, e o dia aceita duas voltas interrompidas.
"""

from __future__ import annotations

import os
import signal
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


def test_a_volta_que_termina_troca_a_linha_e_nao_soma_outra():
    sonda = _sonda()
    assert sonda.run(now=TERCA_11)["ran"] is True
    voltas = FantasmaAlphaRun.objects.filter(day=timezone.localdate(TERCA_11))
    assert voltas.count() == 1
    assert voltas.get().ok is True
    assert voltas.get().error == ""


@pytest.mark.django_db(transaction=True)
def test_filho_morto_por_sinal_deixa_o_sinal_na_linha_do_dia(monkeypatch):
    sonda = _sonda()

    def volta_que_o_kernel_mata(*, force):
        # A volta começa (e grava o começo); a falta de memória a mata com SIGKILL.
        getattr(sonda, "_comeca", lambda now: None)(timezone.now())
        os.kill(os.getpid(), signal.SIGKILL)

    monkeypatch.setattr(sonda, "run", volta_que_o_kernel_mata)
    with pytest.raises(CommandError):
        call_command("fantasma_alpha", processo_proprio=True)

    voltas = FantasmaAlphaRun.objects.filter(day=timezone.localdate())
    assert voltas.filter(ok=False, error__contains="SIGKILL").count() == 1, (
        "o filho morto pelo sinal sumiu sem o fato: ninguém saberia que foi o kernel"
    )
