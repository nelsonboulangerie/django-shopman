"""Aceite da lacuna #4764: a ficha DEV-2026-299 registra e exercita a premissa amd64 do espelho.

A auditoria da árvore `8a3d783583cd` do PR #4761 viu que a ficha mandava o ARM64 ao CDN porque o espelho é
construído só para `linux/amd64`, mas nenhuma das provas daquela árvore registrava ou exercitava a premissa.
O PR #4761 acrescentou a prova que registra o amd64 antes do merge; este aceite trava as duas metades: a
premissa registrada e o passo do gate rodando com `RUNNER_ARCH=ARM64` e recusando o espelho. Falha por
`AssertionError` no main de antes, que não tem a prova do exercício. Não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-299.md"
TESTE_DO_GATE = RAIZ / "scripts/tests/test_playwright_espelho_do_so.py"
ACEITE = "docs/tests/test_lacuna_4764.py"


def _provas() -> list[dict]:
    texto = FICHA.read_text(encoding="utf-8")
    partes = texto.split("---", 2)
    assert len(partes) == 3, "a ficha não tem cabeçalho JSON fechado"
    return json.loads(partes[1])["provas"]


def test_a_ficha_registra_que_o_espelho_e_so_amd64():
    assert any("linux/amd64" in prova["afirma"] and "linux/amd64" in prova["comando"] for prova in _provas()), (
        "nenhuma prova registra que o espelho é construído só para linux/amd64"
    )


def test_a_ficha_exercita_o_arm64_recusando_o_espelho():
    assert any(
        "RUNNER_ARCH=ARM64" in prova["comando"]
        and "mirror_ok=false" in prova["comando"]
        and "ARM64" in prova["afirma"]
        for prova in _provas()
    ), "nenhuma prova roda o passo da chave com RUNNER_ARCH=ARM64 e cobra mirror_ok=false"


def test_o_gate_tem_o_caso_arm64_na_suite():
    texto = TESTE_DO_GATE.read_text(encoding="utf-8")
    assert "def test_runner_ubuntu_24_arm64_nao_usa_o_espelho_amd64(" in texto, "o caso ARM64 saiu da suíte"
    corpo = texto.split("def test_runner_ubuntu_24_arm64_nao_usa_o_espelho_amd64(")[1].split("\ndef ")[0]
    assert 'arch="ARM64"' in corpo, "o caso ARM64 não roda o passo com ARM64"
    assert 'saida.get("mirror_ok") == "false"' in corpo, "o caso ARM64 não cobra mirror_ok=false"
