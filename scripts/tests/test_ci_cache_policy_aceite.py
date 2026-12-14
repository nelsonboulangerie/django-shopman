"""Aceite do #4791: PR não grava cache npm e a limpeza protege o main.

Falha por assertion no `main` de antes (o `surfaces-gate.yml` ainda tem o
`Save npm cache` em todo PR, e a limpeza não tem política de limite).
"""

from __future__ import annotations

from pathlib import Path

import yaml

SURFACES = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "surfaces-gate.yml"
CLEANUP = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "cache-cleanup.yml"


def _steps(path: Path):
    for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
        yield from job.get("steps", [])


def test_surfaces_gate_nao_grava_cache_npm_no_pr():
    saves = [step for step in _steps(SURFACES) if str(step.get("uses", "")).startswith("actions/cache/save")]

    assert saves == [], "o cache npm do PR enche a cota e expulsa a chave do Playwright do main (#4791)"


def test_limpeza_tem_limite_e_apaga_pr_quando_passa():
    passos = [
        step for step in _steps(CLEANUP)
        if "ci_cache_cleanup.py" in str(step.get("run", ""))
    ]

    assert passos, "a limpeza precisa decidir pelo limite, não só apagar fila morta"
    run = str(passos[0]["run"])
    env = passos[0].get("env", {})
    assert "LIMIT_MB" in env and "TARGET_MB" in env
    assert "--limit-mb" in run and "--target-mb" in run
    assert "::warning::" in run
