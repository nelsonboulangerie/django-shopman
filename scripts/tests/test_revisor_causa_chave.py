"""A causa `chave` do revisor só casa código HTTP (DEV-2026-1126, #4548): número de caminho não é credencial caída.

Contrato, em lista nominal (sem distinguir maiúsculas; antes do casamento saem do motivo os tokens com `/` ou `\\`):
- viram `chave`: `HTTP 401`, `HTTP/1.1 401` (qualquer versão), `status 401`, `status=403`, `status: 403`,
  `401 Unauthorized`, `403 Forbidden`;
- não viram `chave`: `pytest-403`, `/tmp/http401/results`, `/tmp/http 401/results`, `C:\\x\\status 403\\y`, `abc401`.
Sem rede e sem Django: roda com ``-p no:django``."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import revisor  # noqa: E402

VALIDAS = ["HTTP 401", "HTTP/1.1 401", "HTTP/2 403", "http/1.0 401", "status 401", "status=403", "status: 403",
           "401 Unauthorized", "403 Forbidden", "codex saiu com 1: Status 403", "opus: API Error: 403 Forbidden"]
NAO_VALIDAS = ["pytest-403", "/tmp/http401/results", "/tmp/http 401/results", "C:\\x\\status 403\\y", "abc401",
               "Permission denied: '/tmp/pytest-of-u/pytest-403/test_x0/dsh'"]


@pytest.mark.parametrize("motivo", VALIDAS)
def test_codigo_http_vira_chave(motivo):
    assert revisor.causa_do_motivo(motivo) == "chave"


@pytest.mark.parametrize("motivo", NAO_VALIDAS)
def test_numero_de_caminho_nao_vira_chave(motivo):
    assert revisor.causa_do_motivo(motivo) == "fora"
