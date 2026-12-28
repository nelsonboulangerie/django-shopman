"""A meia-noite que cai no meio da rodada não muda o dia destes testes (#5963, DEV-2026-1848).

Cada caso roda um teste da casa com o relógio às 23h55 e a virada do dia no meio dele, na ordem em
que o pytest rodaria: primeiro o relógio que o arquivo declara, depois o teste.
"""

import inspect
import time
from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from shopman.backstage.tests import (
    test_bi_change,
    test_bi_production,
)
from shopman.backstage.tests import (
    test_confirmacao_resiste_a_releitura as confirmacao,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def noite(monkeypatch):
    """O relógio às 23h55 de hoje; chamar ``noite()`` o leva para 0h05 de amanhã."""
    hora = [timezone.localtime().replace(hour=23, minute=55, second=0, microsecond=0)]
    monkeypatch.setattr(timezone, "now", lambda: hora[0])
    monkeypatch.setattr(time, "time", lambda: hora[0].timestamp())
    return lambda: hora.__setitem__(0, hora[0] + timedelta(minutes=10))


def _relogio_do_arquivo(modulo, monkeypatch):
    fixture = getattr(modulo, "dez_da_manha", None)
    if fixture is not None:
        inspect.unwrap(fixture)(monkeypatch)


@pytest.mark.parametrize("porta", confirmacao.PORTAS)
def test_dez_minutos_de_espera_nao_mudam_o_dia_da_confirmacao(noite, client, monkeypatch, porta):
    relogio = inspect.unwrap(confirmacao.relogio)(monkeypatch)
    casa = inspect.unwrap(confirmacao.casa)(client)
    confirmacao.test_o_painel_rele_e_a_confirmacao_passa(casa, relogio, porta, 590)


def test_o_lote_fechado_antes_da_virada_segue_no_ultimo_dia_do_relatorio(noite, monkeypatch):
    _relogio_do_arquivo(test_bi_production, monkeypatch)
    fecha = test_bi_production._finished_wo
    monkeypatch.setattr(test_bi_production, "_finished_wo", lambda *a, **k: (fecha(*a, **k), noite())[0])
    ficha = inspect.unwrap(test_bi_production.recipe)(None, inspect.unwrap(test_bi_production.position)(None))
    test_bi_production.test_daily_series_yield_loss_and_quality_mix(ficha)


def test_a_virada_no_meio_do_historico_nao_grava_o_mesmo_dia_duas_vezes(noite, monkeypatch):
    _relogio_do_arquivo(test_bi_change, monkeypatch)
    vende, dias = test_bi_change._sold, []

    def vende_e_vira(day, **mais):
        vende(day, **mais)
        dias.append(day)
        if len(dias) == 5:
            noite()

    monkeypatch.setattr(test_bi_change, "_sold", vende_e_vira)
    try:
        test_bi_change.test_a_fatia_de_dinheiro_vem_dos_dias_parecidos(inspect.unwrap(test_bi_change.wednesday)())
    except IntegrityError as repetida:
        raise AssertionError("a virada gravou de novo o dia que já estava gravado") from repetida
