"""Bordas do contrato da DEV-2026-301, fora do aceite curto.

O aceite `test_fantasma_alpha_resultado.py` reproduz o defeito e cobre o caminho principal.
Aqui ficam as bordas que o teto do aceite não abriga: falha do cache, consulta sem registro,
`--dia` inválido ou sozinho, `resultado` com dia inválido e a ausência de prazo do resultado.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from shopman.backstage.tests.test_fantasma_alpha_resultado import (  # noqa: F401
    DIA,
    TERCA_11,
    _resultado,
    _sonda,
    alpha,
    sem_rede,
)

pytestmark = pytest.mark.django_db
TERCA_10 = TERCA_11 - timedelta(hours=1)
QUARTA_11 = TERCA_11 + timedelta(days=1)


def _comando_erro(*args) -> str:
    with pytest.raises(CommandError) as erro:
        call_command("fantasma_alpha", *args)
    return str(erro.value)


def test_o_comando_sem_resultado_diz_que_nao_ha(capsys):
    call_command("fantasma_alpha", "--resultado")
    assert "nenhum resultado" in capsys.readouterr().out


def test_o_comando_recusa_dia_sozinho_e_data_invalida():
    assert "só vale" in _comando_erro("--dia", "2026-12-08")
    assert "inválido" in _comando_erro("--resultado", "--dia", "2026-02-30")


def test_resultado_recusa_dia_invalido():
    with pytest.raises(ValueError):
        _resultado("2026-02-30")
    with pytest.raises(TypeError):
        _resultado(object())


def test_resultado_aceita_datetime_e_usa_o_dia_local():
    _sonda().run(now=QUARTA_11)

    de_utc = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)
    assert _resultado(de_utc)[-1]["day"] == "2026-12-09"
    assert _resultado(datetime(2026, 12, 9, 23, 30))[-1]["day"] == "2026-12-09"


def test_pular_pela_cadencia_nao_apaga_o_resultado_do_dia():
    sonda = _sonda()
    sonda.run(now=TERCA_11)
    antes = _resultado()

    assert sonda.run(now=TERCA_11)["skipped"] == "cadence"
    assert _resultado() == antes


def test_duas_voltas_no_mesmo_dia_ficam_guardadas(monkeypatch):
    from shopman.shop.services import pos

    sonda = _sonda()

    def quebra(*args, **kwargs):
        raise RuntimeError("caixa emperrado")

    with monkeypatch.context() as contexto:
        contexto.setattr(pos, "close_sale", quebra)
        sonda.run(now=TERCA_10, force=True)
    sonda.run(now=TERCA_11, force=True)

    guardadas = _resultado(DIA)
    assert [r["ran_at"][11:16] for r in guardadas] == ["10:00", "11:00"]
    assert [r["ok"] for r in guardadas] == [False, True]
    assert _resultado() == guardadas[-1]


@override_settings(FANTASMA_ALPHA_ALLOW_COMMIT=True)
def test_volta_commitada_tambem_grava_o_resultado():
    assert _sonda().run(now=TERCA_11, rollback=False)["ran"] is True
    assert _resultado()["ok"] is True
