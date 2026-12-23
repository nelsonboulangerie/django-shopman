"""O fork da volta não desfaz o copy-on-write do pai, e o filho registra o próprio pico (DEV-2026-1584).

A coleta de lixo no filho escreve no cabeçalho de todo objeto herdado e copia as páginas do pai; o
contêiner do worker tem 0,5 GB. ``gc.freeze()`` antes do fork é o que a documentação do ``gc`` pede.
Entrada real: ``fantasma_alpha --processo-proprio``, com ``os.fork`` substituído (sem fork de verdade).
"""

from __future__ import annotations

import gc
import logging
import os

import pytest
from django.core.management import call_command

from shopman.backstage.services import fantasma_alpha

pytestmark = pytest.mark.django_db(transaction=True)


class _Saiu(BaseException):
    pass


@pytest.fixture(autouse=True)
def _volta_de_mentira(monkeypatch):
    monkeypatch.setattr(fantasma_alpha, "skip_reason", lambda *a, **k: None)
    monkeypatch.setattr(fantasma_alpha, "run", lambda **k: {"ran": False})
    # Sem coleta no meio: no Python 3.12 a coleta manda objeto imortal à geração permanente, e a
    # contagem deixaria de dizer quem congelou.
    ligada = gc.isenabled()
    gc.disable()
    gc.unfreeze()
    yield
    gc.unfreeze()
    if ligada:
        gc.enable()


def _volta():
    call_command("fantasma_alpha", processo_proprio=True, force=True)


def test_o_heap_do_pai_esta_congelado_no_fork_e_descongelado_depois(monkeypatch):
    no_fork = []

    def fork():
        no_fork.append(gc.get_freeze_count())
        return 12345  # o lado do pai

    monkeypatch.setattr(os, "fork", fork)
    monkeypatch.setattr(os, "waitpid", lambda pid, opcoes: (pid, 0))

    _volta()

    assert no_fork[0] > 0, "o heap do pai precisa estar congelado no momento do fork"
    assert gc.get_freeze_count() == 0, "depois da volta o pai volta a coletar tudo"


def test_o_fork_que_falha_nao_deixa_o_pai_congelado(monkeypatch):
    def fork():
        raise OSError("sem memória para o fork")

    monkeypatch.setattr(os, "fork", fork)

    with pytest.raises(OSError):
        _volta()

    assert gc.get_freeze_count() == 0


def test_o_filho_fica_congelado_e_registra_o_proprio_pico(monkeypatch, caplog):
    na_saida = []

    def sair(codigo):
        na_saida.append((codigo, gc.get_freeze_count()))
        raise _Saiu

    monkeypatch.setattr(os, "fork", lambda: 0)  # este processo faz o papel do filho
    monkeypatch.setattr(os, "_exit", sair)

    operacional = logging.getLogger("shopman.operational")  # não propaga à raiz
    operacional.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="shopman.operational"), pytest.raises(_Saiu):
            _volta()
    finally:
        operacional.removeHandler(caplog.handler)

    picos = [r for r in caplog.records if getattr(r, "event", None) == "fantasma_alpha.child_rss_peak"]
    assert len(picos) == 1 and picos[0].peak_mb > 0, "o filho registra o pico de RSS no fim da volta"
    assert na_saida[0][0] == 0 and na_saida[0][1] > 0, "o filho não descongela"
