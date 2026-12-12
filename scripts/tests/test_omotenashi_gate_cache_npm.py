"""#2803: o Omotenashi Gate não grava cache npm no ref da fila de merge (mesma regra do Surfaces Gate)."""

from __future__ import annotations

from pathlib import Path

import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/omotenashi-gate.yml",)

GATE = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "omotenashi-gate.yml"


def _passos():
    for job in yaml.safe_load(GATE.read_text())["jobs"].values():
        yield from job.get("steps", [])


def test_nenhum_setup_node_grava_cache_npm():
    gravam = [p for p in _passos() if str(p.get("uses", "")).startswith("actions/setup-node") and "cache" in p.get("with", {})]
    assert gravam == []


def test_todo_save_do_cache_npm_fica_fora_do_merge_group():
    saves = [p for p in _passos() if str(p.get("uses", "")).startswith("actions/cache/save")]
    assert len(saves) == 2
    assert all("github.event_name != 'merge_group'" in p.get("if", "") for p in saves)
