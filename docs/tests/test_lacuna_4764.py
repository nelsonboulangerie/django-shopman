"""Aceite da lacuna #4764: a ficha DEV-2026-299 registra e exercita a premissa amd64 do espelho.

A auditoria da árvore `8a3d783583cd` do PR #4761 viu que a ficha mandava o ARM64 ao CDN porque o espelho é
construído só para `linux/amd64`, mas nenhuma das provas daquela árvore registrava ou exercitava a premissa.
O PR #4761 acrescentou a prova que registra o amd64 antes do merge; este aceite trava as duas metades: a
premissa registrada e o passo do gate rodando com `RUNNER_ARCH=ARM64` e recusando o espelho. Falha por
`AssertionError` no main de antes, que não tem a prova do exercício. Não toca rede, banco nem browser.

`SHOPMAN_FICHA_299` aponta para uma cópia da ficha: a prova vermelho-verde do próprio aceite usa uma cópia
sem a prova nova para mostrar o `AssertionError` sem precisar de git na cópia do `provar`.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = Path(os.environ.get("SHOPMAN_FICHA_299", RAIZ / "docs/frentes/DEV-2026-299.md"))
TESTE_DO_GATE = RAIZ / "scripts/tests/test_playwright_espelho_do_so.py"
ACEITE = "docs/tests/test_lacuna_4764.py"
PASSO = "Resolve Playwright cache key"


def _provas() -> list[dict]:
    texto = FICHA.read_text(encoding="utf-8")
    partes = texto.split("---", 2)
    assert len(partes) == 3, "a ficha não tem cabeçalho JSON fechado"
    return json.loads(partes[1])["provas"]


def _exercita_o_arm64(prova: dict) -> bool:
    """A prova precisa extrair o passo real do workflow e rodá-lo com ARM64, não só nomear as strings."""
    comando = prova["comando"]
    return (
        "RUNNER_ARCH=ARM64" in comando
        and "ImageOS=ubuntu24" in comando
        and "key=playwright-ubuntu24-ARM64" in comando
        and "mirror_ok=false" in comando
        and f"awk '/- name: {PASSO}/" in comando
        and ".github/workflows/surfaces-gate.yml" in comando
        and 'bash -e "$D/run.sh"' in comando
        and "::notice::" in comando
    )


def test_a_ficha_registra_que_o_espelho_e_so_amd64():
    assert any("linux/amd64" in prova["afirma"] and "linux/amd64" in prova["comando"] for prova in _provas()), (
        "nenhuma prova registra que o espelho é construído só para linux/amd64"
    )


def test_a_ficha_exercita_o_arm64_recusando_o_espelho():
    assert any("ARM64" in prova["afirma"] and _exercita_o_arm64(prova) for prova in _provas()), (
        "nenhuma prova roda o passo da chave com RUNNER_ARCH=ARM64, lê o surfaces-gate.yml e cobra mirror_ok=false"
    )


def test_a_prova_do_arm64_roda_e_passa():
    provas = [prova for prova in _provas() if _exercita_o_arm64(prova)]
    assert provas, "a prova do ARM64 não existe"
    proc = subprocess.run(provas[0]["comando"], shell=True, cwd=RAIZ, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr[-500:]


def _corpo_da_funcao(texto: str, nome: str) -> str:
    for node in ast.walk(ast.parse(texto)):
        if isinstance(node, ast.FunctionDef) and node.name == nome:
            return ast.get_source_segment(texto, node) or ""
    return ""


def test_o_gate_tem_o_caso_arm64_na_suite():
    texto = TESTE_DO_GATE.read_text(encoding="utf-8")
    corpo = _corpo_da_funcao(texto, "test_runner_ubuntu_24_arm64_nao_usa_o_espelho_amd64")
    assert corpo, "o caso ARM64 saiu da suíte"
    assert 'arch="ARM64"' in corpo, "o caso ARM64 não roda o passo com ARM64"
    assert 'saida.get("mirror_ok") == "false"' in corpo, "o caso ARM64 não cobra mirror_ok=false"
