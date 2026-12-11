"""Aceite do reparo das lacunas da auditoria #4622 na ficha DEV-2026-280.

Cada teste reproduz uma lacuna como a auditoria a mediu: falha por assertion no main de antes e
passa neste PR. Lê a ficha real porque ela é o produto do reparo; não toca código, banco, rede
nem browser.
"""

import re
from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-280.md"


def _texto() -> str:
    return FICHA.read_text(encoding="utf-8")


def _tarefa_1() -> str:
    return _texto().split("### Tarefa 1", 1)[1].split("### Tarefa 2", 1)[0]


def test_lacuna_1_o_portao_de_commit_entra_no_aceite():
    assert "FANTASMA_ALPHA_ALLOW_COMMIT" in _tarefa_1()


def test_lacuna_2_o_go_live_pula_sem_escrever():
    assert re.search(r"go_live[^\n]{0,200}sem escrever", _tarefa_1())


def test_lacuna_3_o_worker_parado_explica_o_aviso_ja_aberto():
    trecho = _texto().split("`watchman_worker_parado`", 1)[1].split("- Portas", 1)[0]
    assert "retorna 1" in trecho and "aviso real aberto" in trecho and "duplicado" in trecho


def test_lacuna_4_o_aceite_nao_grava_batimento_nem_cache_de_webhook():
    assert "não chama `record_webhook_delivery`" in _tarefa_1() and "não grava batimento" in _tarefa_1() and "nem o renova" in _tarefa_1()


def test_lacuna_5_o_aceite_falha_por_assertion():
    assert "AssertionError" in _tarefa_1()
