"""Aceite do reparo das lacunas da auditoria #4797. O contrato do reparo fica na ficha DEV-2026-1051; a
DEV-2026-301 guarda a história da primeira versão.

A auditoria mediu dez lacunas na primeira versão da ficha. As de contrato e de
aceite que o main já resolveu ficam travadas pelos testes existentes; aqui ficam
as que ainda valiam no `origin/main`: a gravação parcial, as duas voltas
sobrepostas, o término fora de ordem e o limite do cache. O teste de
comportamento falha por asserção no main de antes e passa neste PR; o de contrato
lê a ficha real.
"""

from __future__ import annotations

import multiprocessing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.management import call_command

from shopman.backstage.services import fantasma_alpha as sonda
from shopman.backstage.tests.support import banco_de_teste_para_processo

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-1051.md"
NOVA_FICHA = FICHA
TZ = ZoneInfo(django_settings.TIME_ZONE)
DIA = date(2026, 12, 8)
AGORA = datetime(2026, 12, 8, 11, 0, tzinfo=TZ)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def sem_cache_antigo():
    cache.clear()
    yield
    cache.clear()


def _model():
    import shopman.backstage.models as models

    assert hasattr(models, "FantasmaAlphaRun"), "contrato: FantasmaAlphaRun"
    return models.FantasmaAlphaRun


def _volta() -> dict:
    return {"checks": [{"name": "conferencia", "ok": True, "detail": None}], "external_calls": []}


def test_a_gravacao_e_atomica_uma_volta_que_nao_grava_nao_deixa_meia(monkeypatch):
    """Se o banco não grava a segunda volta, a primeira fica inteira: nem lista nova com último velho."""
    sonda._record(AGORA, _volta())
    model = _model()

    def falha(*args, **kwargs):
        raise ConnectionError("o banco não gravou")

    monkeypatch.setattr(model.objects, "create", falha)
    sonda._record(AGORA + timedelta(hours=1), _volta())

    assert [registro["ran_at"][11:16] for registro in sonda.resultado(DIA)] == ["11:00"]
    assert sonda.resultado()["ran_at"].startswith("2026-12-08T11:00")


@pytest.mark.django_db(transaction=True)
def test_duas_voltas_sobrepostas_guardam_as_duas(tmp_path):
    """Duas gravações concorrentes em processos distintos viram duas linhas, sem a última apagar a primeira."""
    from django.db import connections

    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("a concorrência entre processos usa fork; a CI roda em Linux")

    with banco_de_teste_para_processo(tmp_path):
        contexto = multiprocessing.get_context("fork")
        barreira = contexto.Barrier(2, timeout=30)
        erros = contexto.Queue()

        def grava(hora: datetime) -> None:
            connections.close_all()  # a conexão herdada é do pai; o filho abre a dele
            try:
                barreira.wait()
                sonda._record(hora, _volta())
            except BaseException as exc:  # noqa: BLE001 - a falha do processo vira asserção
                erros.put(f"{type(exc).__name__}: {exc}")

        connections.close_all()  # o pai não segura conexão enquanto os filhos gravam
        processos = [contexto.Process(target=grava, args=(hora,)) for hora in (AGORA, AGORA + timedelta(hours=1))]
        for processo in processos:
            processo.start()
        for processo in processos:
            processo.join(60)

        assert all(not processo.is_alive() for processo in processos), "um processo de gravação não terminou"
        assert [processo.exitcode for processo in processos] == [0, 0]
        falhas = []
        while not erros.empty():
            falhas.append(erros.get())
        assert falhas == []

        guardadas = sonda.resultado(DIA)
        assert guardadas is not None, "a volta não deixou resultado durável"
        assert len(guardadas) == 2
        assert {registro["ran_at"][11:16] for registro in guardadas} == {"11:00", "12:00"}
        assert sonda.resultado() == guardadas[-1]


def test_termino_fora_de_ordem_preserva_ordem_cronologica():
    """Se a volta das 12h termina antes da das 11h, a lista e o último seguem por ran_at."""
    sonda._record(AGORA + timedelta(hours=1), _volta())
    sonda._record(AGORA, _volta())

    guardadas = sonda.resultado(DIA)
    assert [registro["ran_at"][11:16] for registro in guardadas] == ["11:00", "12:00"]
    assert sonda.resultado()["ran_at"][11:16] == "12:00"


def test_sem_resultado_no_banco_a_consulta_diz_que_nao_ha(capsys):
    """Sem linha no banco, a consulta diz que não há resultado."""
    assert sonda.resultado() is None
    assert sonda.resultado(DIA) is None
    call_command("fantasma_alpha", "--resultado")
    assert "nenhum resultado" in capsys.readouterr().out


def test_rollback_false_sem_a_setting_recusa_antes_de_rodar():
    """A borda do main: rollback=False só roda com FANTASMA_ALPHA_ALLOW_COMMIT=True."""
    with pytest.raises(ValueError):
        sonda.run(rollback=False)


def test_resultado_recusa_tipo_que_nao_e_data():
    """A borda do main: outro tipo levanta TypeError, não coage."""
    with pytest.raises(TypeError):
        sonda.resultado(object())


def test_resultado_usa_o_dia_local_do_datetime_com_fuso():
    """A borda do main: 10/12 01:00 em UTC ainda é 09/12 em São Paulo."""
    sonda._record(datetime(2026, 12, 9, 22, 0, tzinfo=TZ), _volta())
    consulta = datetime(2026, 12, 10, 1, 0, tzinfo=UTC)
    assert sonda.resultado(consulta)[-1]["day"] == "2026-12-09"


def test_a_ficha_do_reparo_existe():
    assert NOVA_FICHA.exists(), "falta docs/frentes/DEV-2026-1051.md"


def _texto_ficha() -> str:
    assert FICHA.exists(), "falta docs/frentes/DEV-2026-1051.md"
    return FICHA.read_text(encoding="utf-8")


def test_a_ficha_decide_o_modelo_e_a_migracao():
    texto = _texto_ficha()
    assert "FantasmaAlphaRun" in texto
    assert "migração" in texto
    assert "uma linha por volta" in texto or "cada volta vira uma linha" in texto


def test_a_ficha_declara_o_limite_do_cache():
    texto = _texto_ficha()
    assert "cache não é o armazenamento" in texto
    assert "sobrepõem" in texto
    assert "banco" in texto
