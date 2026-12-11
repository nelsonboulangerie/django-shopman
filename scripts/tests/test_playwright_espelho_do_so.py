"""DEV-2026-299 (#4752): o espelho GHCR dos navegadores é do Ubuntu 24.04 e só entra em runner dessa série."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/surfaces-gate.yml",)

GATE = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "surfaces-gate.yml"
CLAUSULAS_DO_ESPELHO = (
    "steps.playwright.outputs.key",
    "steps.playwright-cache.outputs.cache-hit != 'true'",
    "runner.os == 'Linux'",
    "steps.playwright.outputs.mirror_ok == 'true'",
)


def _passos() -> dict[str, dict]:
    jobs = yaml.safe_load(GATE.read_text(encoding="utf-8"))["jobs"]
    return {p["name"]: p for p in jobs["app-quality"]["steps"] if "name" in p}


def _saida_do_passo_da_chave(tmp_path: Path, image_os: str | None, arch: str = "X64") -> dict[str, str]:
    """Roda o `run` do passo que resolve a chave do cache, com um `npx` falso, e devolve o GITHUB_OUTPUT."""
    npx = tmp_path / "bin" / "npx"
    npx.parent.mkdir()
    npx.write_text("#!/bin/sh\necho 'Version 1.63.0'\n", encoding="utf-8")
    npx.chmod(0o755)
    saida = tmp_path / "saida"
    env = {
        "PATH": f"{npx.parent}:{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(saida),
        "RUNNER_OS": "Linux",
        "RUNNER_ARCH": arch,
        "ENGINES": "chromium webkit",
        "WITH_DEPS": "true",
    }
    if image_os:
        env["ImageOS"] = image_os
    run = _passos()["Resolve Playwright cache key"]["run"]
    proc = subprocess.run(["bash", "-e", "-c", run], env=env, check=True, capture_output=True, text=True)
    saidas = dict(linha.split("=", 1) for linha in saida.read_text(encoding="utf-8").splitlines())
    saidas["stdout"] = proc.stdout
    return saidas


def test_runner_ubuntu_26_nao_usa_o_espelho_noble(tmp_path):
    saida = _saida_do_passo_da_chave(tmp_path, "ubuntu26")
    assert saida["key"] == "playwright-ubuntu26-X64-1.63.0-chromium-webkit-deps"
    assert saida.get("version") == "1.63.0"
    assert saida.get("mirror_ok") == "false"
    assert all(trecho in saida["stdout"] for trecho in ("::notice::", "ubuntu26", "24.04", "baixa"))


def test_runner_sem_serie_conhecida_nao_usa_o_espelho(tmp_path):
    saida = _saida_do_passo_da_chave(tmp_path, None)
    assert saida.get("mirror_ok") == "false"
    assert "::notice::" in saida["stdout"] and "Linux" in saida["stdout"]


def test_runner_ubuntu_24_usa_o_espelho(tmp_path):
    saida = _saida_do_passo_da_chave(tmp_path, "ubuntu24")
    assert saida.get("mirror_ok") == "true"
    assert saida.get("version") == "1.63.0"
    assert "::notice::" not in saida["stdout"]


def test_runner_ubuntu_24_arm64_nao_usa_o_espelho_amd64(tmp_path):
    saida = _saida_do_passo_da_chave(tmp_path, "ubuntu24", arch="ARM64")
    assert saida.get("mirror_ok") == "false"
    assert "::notice::" in saida["stdout"]


def test_o_passo_do_espelho_so_roda_com_o_espelho_valido():
    se = _passos()["Navegadores do espelho do repositório (GHCR)"]["if"]
    assert tuple(clausula.strip() for clausula in se.split("&&")) == CLAUSULAS_DO_ESPELHO, se
