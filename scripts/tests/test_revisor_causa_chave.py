"""A causa `chave` do revisor só casa código HTTP (DEV-2026-1126, #4548): `-403` de caminho não é credencial caída.
Sem rede e sem Django: roda com ``-p no:django``."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402


def test_numero_de_caminho_com_401_ou_403_nao_vira_chave():
    caminho = "codex: [Errno 13] Permission denied: '/tmp/pytest-of-u/pytest-403/test_x0/dsh' (/var/run-401/x) '/tmp/http401/results' /tmp/status403"
    assert revisor.causa_do_motivo(caminho) == "fora"


def test_codigo_http_401_ou_403_continua_chave():
    for motivo in ("deepseek saiu com 1: HTTP 401", "opus: status 403", "codex saiu com 1: 401 Unauthorized", "opus: API Error: 403 Forbidden"):
        assert revisor.causa_do_motivo(motivo) == "chave", motivo
