"""Aceite da DEV-2026-1502 (#5647): a volta do fantasma não deixa nada trocado no worker.

Com a Focus como emissor (o alpha), a volta importa ``fiscal_focusnfe`` pela primeira vez, e o
``from urllib.request import urlopen`` dele guardava o gravador da sonda dentro do worker até o
reinício. Nos testes do passo, o filho é um dublê sem fork; os do fork de verdade ficam no fim.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import time
import urllib.request

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from shopman.backstage.tests.test_fantasma_alpha import alpha, sem_rede  # noqa: F401  (fixtures autouse)

pytestmark = pytest.mark.django_db

FOCUS = "shopman.shop.adapters.fiscal_focusnfe"
FOCUS_BACKEND = f"{FOCUS}.FocusNFeBackend"
COMANDO = "shopman.backstage.management.commands.fantasma_alpha"
WORKER_LOGGER = "shopman.shop.management.commands.maintenance_worker"


@pytest.fixture
def filho(monkeypatch):
    """O filho: anota a chamada e devolve o código pedido, sem fork e sem rodar a volta."""
    chamadas: list[object] = []
    estado = {"codigo": 0}

    def em_processo_proprio(alvo):
        chamadas.append(alvo)
        return estado["codigo"]

    monkeypatch.setattr(f"{COMANDO}.em_processo_proprio", em_processo_proprio, raising=False)
    # O pai consulta a cadência antes do fork: aqui valem só os portões de ambiente e go-live
    # (o ``force``), porque o relógio de quem roda o teste não é o assunto.
    from shopman.backstage.services import fantasma_alpha

    real = fantasma_alpha.skip_reason
    monkeypatch.setattr(fantasma_alpha, "skip_reason", lambda now, *, force: real(now, force=True))
    return chamadas, estado


@pytest.fixture
def focus_ainda_nao_importado(monkeypatch, settings):
    """O alpha emite pela Focus, e o worker ainda não importou o adaptador dela."""
    from shopman.backstage.services import fantasma_alpha

    settings.SHOPMAN_FISCAL_ADAPTER = FOCUS_BACKEND
    monkeypatch.delitem(sys.modules, FOCUS, raising=False)
    # A volta roda a qualquer hora do teste: o portão de cadência não é o assunto aqui.
    monkeypatch.setattr(fantasma_alpha, "_gate", lambda now, force: "")


def _no_processo_proprio(*args) -> None:
    """O comando com ``--processo-proprio``; sem a opção, o contrato cai por asserção."""
    from django.core.management import get_commands, load_command_class

    comando = load_command_class(get_commands()["fantasma_alpha"], "fantasma_alpha")
    opcoes = {acao.dest for acao in comando.create_parser("manage.py", "fantasma_alpha")._actions}
    assert "processo_proprio" in opcoes, "contrato: fantasma_alpha --processo-proprio"
    call_command("fantasma_alpha", *args, processo_proprio=True)


def _passo_do_worker() -> None:
    from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS, Command

    entradas = [e for e in MAINTENANCE_COMMANDS if (e if isinstance(e, str) else e[0]) == "fantasma_alpha"]
    assert len(entradas) == 1, "o ciclo do worker tem um passo fantasma_alpha"
    worker = Command()
    worker._alive = lambda *args, **kwargs: None
    worker._run_commands(entradas)


def test_depois_do_passo_do_worker_o_adaptador_fiscal_sai_pelo_urlopen_de_verdade(
    filho, focus_ainda_nao_importado
):
    _passo_do_worker()

    focus = importlib.import_module(FOCUS)
    assert focus.urlopen is urllib.request.urlopen, (
        "o adaptador da Focus ficou com o gravador da sonda no lugar do urlopen: a NFC-e pedida "
        "por este processo viraria anotação"
    )
    assert len(filho[0]) == 1, "a volta roda num processo próprio"

    from shopman.shop.models import Channel

    assert Channel.objects.filter(ref="pdv").exists(), "o processo do worker segue consultando o banco"


def test_filho_que_falha_vira_falha_registrada_e_o_ciclo_segue(filho, caplog):
    filho[1]["codigo"] = 3
    with pytest.raises(CommandError, match="saiu com código 3"):
        _no_processo_proprio()

    # O logger ``shopman`` não propaga em settings: o handler do caplog entra direto.
    worker_logger = logging.getLogger(WORKER_LOGGER)
    worker_logger.addHandler(caplog.handler)
    try:
        _passo_do_worker()
    finally:
        worker_logger.removeHandler(caplog.handler)
    assert any(r.name == WORKER_LOGGER and "fantasma_alpha falhou" in r.getMessage() for r in caplog.records), (
        "a volta que falhou no processo próprio sumiu calada no ciclo"
    )


def test_force_segue_para_o_filho(filho, monkeypatch):
    from shopman.backstage.services import fantasma_alpha

    pedidos = []
    monkeypatch.setattr(fantasma_alpha, "run", lambda force: pedidos.append(force) or {"ran": False})
    _no_processo_proprio("--force")
    (alvo,) = filho[0]
    alvo()
    assert pedidos == [True]


def test_fora_do_alpha_nem_abre_o_processo(filho):
    with override_settings(SHOPMAN_ENVIRONMENT="production"):
        _no_processo_proprio()
    assert filho[0] == []


# ── O fork de verdade ────────────────────────────────────────────────────
# O pai fecha as conexões antes do fork: fora da transação do teste, como no worker.


def _em_processo_proprio():
    comando = importlib.import_module(COMANDO)
    assert hasattr(comando, "em_processo_proprio"), "contrato: em_processo_proprio(alvo) roda o alvo num filho"
    return comando.em_processo_proprio


@pytest.mark.django_db(transaction=True)
def test_o_que_o_filho_troca_nao_volta_ao_pai_e_o_pai_segue_no_banco():
    from shopman.shop.models import Channel

    em_processo_proprio = _em_processo_proprio()

    original = urllib.request.urlopen

    def alvo():
        assert Channel.objects.filter(ref="pdv").exists()  # o filho abre a conexão dele
        urllib.request.urlopen = lambda *args, **kwargs: None

    assert em_processo_proprio(alvo) == 0
    assert urllib.request.urlopen is original
    assert Channel.objects.filter(ref="pdv").exists(), "o pai segue consultando o banco depois do filho"


@pytest.mark.django_db(transaction=True)
def test_o_filho_que_levanta_sai_com_codigo_diferente_de_zero():
    em_processo_proprio = _em_processo_proprio()

    def alvo():
        raise RuntimeError("a volta quebrou")

    assert em_processo_proprio(alvo) == 1


@pytest.mark.django_db(transaction=True)
def test_o_prazo_do_worker_mata_o_filho(monkeypatch):
    from shopman.shop.management.commands.maintenance_worker import CommandTimedOut, _time_limit

    em_processo_proprio = _em_processo_proprio()
    pids = []
    real_fork = os.fork

    def fork():
        pid = real_fork()
        pids.append(pid)
        return pid

    monkeypatch.setattr(os, "fork", fork)
    with pytest.raises(CommandTimedOut), _time_limit(1):
        em_processo_proprio(lambda: time.sleep(30))
    with pytest.raises(ChildProcessError):
        os.waitpid(pids[0], os.WNOHANG)  # já colhido: o filho não ficou órfão rodando


@pytest.mark.django_db(transaction=True)
def test_o_filho_sai_mesmo_se_o_flush_final_falhar(monkeypatch):
    em_processo_proprio, saidas = _em_processo_proprio(), []
    comando = importlib.import_module(COMANDO)

    def quebra():
        raise BrokenPipeError("o coletor de logs fechou o pipe")

    monkeypatch.setattr(comando, "_antes_de_sair", quebra)
    monkeypatch.setattr(os, "fork", lambda: 0)  # este processo faz o papel do filho
    monkeypatch.setattr(os, "_exit", saidas.append)
    with pytest.raises(BrokenPipeError):
        em_processo_proprio(lambda: None)
    assert saidas == [0], "o filho voltaria ao ciclo do worker como um segundo worker"
