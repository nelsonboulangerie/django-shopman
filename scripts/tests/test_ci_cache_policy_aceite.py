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


def test_a_politica_executa_o_contrato():
    try:
        from scripts.ci_cache_cleanup import Cache, plan_cleanup
    except ImportError:
        raise AssertionError("a política do cache ainda não existe no main (#4791)") from None

    mb = 1_000_000
    caches = [
        Cache(1, "refs/heads/main", 2000 * mb, "2026-12-14T00:00:00Z"),
        Cache(2, "refs/heads/gh-readonly-queue/main/pr-1", 2000 * mb, "2026-12-14T00:00:00Z"),
        Cache(3, "refs/pull/10/merge", 3000 * mb, "2026-12-10T00:00:00Z"),
        Cache(4, "refs/pull/11/merge", 3000 * mb, "2026-12-11T00:00:00Z"),
        Cache(5, "refs/heads/gh-readonly-queue/main/pr-2", 100 * mb, "2026-12-14T00:00:00Z"),
        Cache(6, "refs/pull/99/merge", 100 * mb, "2026-12-14T00:00:00Z"),
    ]

    delete, _, after, over_limit = plan_cleanup(
        caches,
        {10, 11},
        {"refs/heads/gh-readonly-queue/main/pr-1"},
        limit_bytes=9000 * mb,
        target_bytes=8000 * mb,
    )

    assert {cache.id for cache in delete} == {3, 5, 6}
    assert after == 7000 * mb
    assert over_limit is True
