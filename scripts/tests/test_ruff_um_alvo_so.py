"""Aceite DEV-2026-1601: o ruff da CI, do `make lint` e do `make ready` é um alvo só.

O `make lint` olhava três pastas e o `make ready` não rodava ruff; a CI roda o repositório inteiro. Erro em
`scripts/` só aparecia no job `Quality + deploy contract`, depois do APROVA (L237, #5824).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import local_ci  # noqa: E402

_ENV = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MAKELEVEL", "MFLAGS")}


def _comandos(alvo: str) -> list[str]:
    """O que o `make <alvo>` executaria, sem executar."""
    saida = subprocess.run(["make", "-n", alvo], cwd=ROOT, env=_ENV, capture_output=True, text=True, check=True).stdout
    return [linha.strip() for linha in saida.splitlines() if "ruff check" in linha]


def test_a_ci_e_o_make_lint_rodam_o_mesmo_alvo():
    chamadas = [
        step["run"].strip()
        for arquivo in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
        for job in yaml.safe_load(arquivo.read_text())["jobs"].values()
        for step in job.get("steps", [])
        if "ruff" in step.get("run", "").split() or "make ruff" in step.get("run", "")
    ]
    assert chamadas == ["make ruff"], f"a CI chama o ruff por fora do alvo do Makefile: {chamadas}"
    assert [c.split(" -m ")[1] for c in _comandos("ruff")] == ["ruff check ."], "o alvo recortou o alcance da CI"
    assert _comandos("lint") == _comandos("ruff"), "o `make lint` tem uma lista de caminhos só dele"


def test_o_make_ready_recusa_erro_de_ruff_em_scripts(monkeypatch, tmp_path):
    for nome in ("Makefile", "pyproject.toml"):
        shutil.copy(ROOT / nome, tmp_path / nome)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ruim.py").write_text("import os\n")
    passos = [p for p in local_ci.travas_do_ready(tmp_path, ["scripts/ruim.py"]) if p.cmd == "make ruff"]
    assert passos, "o `ready` não roda o ruff antes de enfileirar"
    ambiente = {**_ENV, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    monkeypatch.setattr(local_ci, "base_env", lambda root, py, workers: ambiente)
    monkeypatch.setattr(local_ci, "machine_slot", lambda kind, slots: contextlib.nullcontext({"seconds": 0}))
    problemas = local_ci.rodar_travas(tmp_path, Path(sys.executable), passos)
    assert len(problemas) == 1 and "ruim.py" in problemas[0] and "F401" in problemas[0], problemas
