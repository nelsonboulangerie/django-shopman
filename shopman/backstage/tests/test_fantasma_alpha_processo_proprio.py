"""A volta do fantasma não derruba o worker nem deixa o processo sujo (#5705, #5508).

De 22 a 28/12/2026 a volta rodou num fork do ``maintenance_worker``, e o contêiner caiu 2 s depois do fork em cinco
dos seis dias. Agora ela é o último passo do ciclo, no próprio processo, e o worker se troca por um novo no fim: o
gravador que um adaptador guardou no meio da volta (#5647) morre com o processo antigo.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import FantasmaAlphaRun
from shopman.backstage.tests.test_fantasma_alpha import (  # noqa: F401  (fixtures autouse)
    DOMINGO_11,
    TERCA_11,
    alpha,
    sem_rede,
)
from shopman.shop.management.commands import maintenance_worker

pytestmark = pytest.mark.django_db(transaction=True)


class Trocou(BaseException):
    """``os.execv`` não volta: o programa antigo acaba ali."""


class Dormiu(BaseException):
    """O worker foi dormir até o ciclo seguinte, no mesmo processo."""


@pytest.fixture
def um_ciclo(monkeypatch):
    """Um ciclo do laço de verdade; dos passos, só a volta roda, os outros ficam anotados."""

    def _um_ciclo(agora):
        passos, forks, trocas = [], [], []

        def passo(nome, *args, **kwargs):
            passos.append(nome)
            if nome == "fantasma_alpha":
                call_command(nome, *args, **kwargs)

        def execv(programa, argv):
            trocas.append((programa, argv))
            raise Trocou

        def dorme(segundos):
            raise Dormiu

        monkeypatch.setattr(timezone, "now", lambda: agora)
        monkeypatch.setattr(maintenance_worker, "call_command", passo)
        monkeypatch.setattr(os, "fork", lambda: forks.append(1) or 12345)
        monkeypatch.setattr(os, "waitpid", lambda pid, opcoes: (pid, 0))
        monkeypatch.setattr(os, "execv", execv)
        monkeypatch.setattr(time, "sleep", dorme)
        monkeypatch.delenv("SHOPMAN_MAINTENANCE_WORKER_RENEWED", raising=False)
        with pytest.raises((Trocou, Dormiu)):
            call_command("maintenance_worker")
        os.environ.pop("SHOPMAN_MAINTENANCE_WORKER_RENEWED", None)
        return passos, forks, trocas

    return _um_ciclo


def test_a_volta_roda_sem_fork_por_ultimo_e_o_worker_se_troca_com_o_ciclo_feito(um_ciclo):
    passos, forks, trocas = um_ciclo(TERCA_11)

    assert forks == [], "a volta abriu um fork do worker: o contêiner de 512 MB cai com ele"
    assert FantasmaAlphaRun.objects.get().ok is True
    assert passos[-1] == "fantasma_alpha", "a volta que derruba o processo leva as rotinas que vinham depois"
    assert trocas == [(sys.executable, sys.orig_argv)], "o processo que rodou a volta seguiu trabalhando com os gravadores"


def test_a_volta_que_estoura_o_prazo_tambem_troca_o_processo_e_deixa_o_fato(um_ciclo, monkeypatch):
    from shopman.backstage.services import fantasma_alpha

    def estoura(now, created):
        raise maintenance_worker.CommandTimedOut(300)

    monkeypatch.setattr(fantasma_alpha, "_operador_venda_balcao", estoura)
    _passos, forks, trocas = um_ciclo(TERCA_11)

    assert forks == [] and len(trocas) == 1
    assert FantasmaAlphaRun.objects.get().error == f"{fantasma_alpha.INTERROMPIDA} (CommandTimedOut)"


def test_ciclo_sem_volta_nao_troca_o_processo(um_ciclo):
    passos, forks, trocas = um_ciclo(DOMINGO_11)

    assert "fantasma_alpha" in passos
    assert (forks, trocas) == ([], []), "sem volta, o worker abriu filho ou se trocou à toa"


VIDAS = """
import os
import django
django.setup()
from django.core.management import call_command
from shopman.shop.management.commands import maintenance_worker as worker
partidas = []
def passos(self, comandos):
    partidas.extend(comandos)
def ciclo(self):
    if os.environ.get("VIDA") == "2":
        print("vida 2", os.getpid(), partidas, flush=True)
        os._exit(0)
    os.environ["VIDA"] = "2"
    print("vida 1", os.getpid(), partidas, flush=True)
    worker.renew_after_cycle("teste")
worker.Command._run_commands = passos
worker.Command._run_cycle = ciclo
worker.Command._nap_until = lambda self, prazo: os._exit(0)  # dormiu em vez de se trocar
call_command("maintenance_worker")
"""


def test_a_troca_de_verdade_recomeca_no_mesmo_processo_sem_contar_como_queda():
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings_test", "DATABASE_URL": ""}
    feito = subprocess.run([sys.executable, "-c", VIDAS], env=env, capture_output=True, text=True, timeout=120)
    vidas = [linha.split(" ", 3) for linha in feito.stdout.splitlines() if linha.startswith("vida ")]
    assert [vida[1] for vida in vidas] == ["1", "2"], feito.stderr[-2000:]
    assert vidas[0][2] == vidas[1][2], "a troca abriu outro processo em vez de recomeçar neste"
    assert [vida[3] for vida in vidas] == ["['record_server_start']", "[]"], "a renovação foi contada como partida"
