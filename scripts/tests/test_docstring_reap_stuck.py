"""Aceite da DEV-2026-305 (#4701): a docstring do reaper cita o CAS que existe.

Lê o `process_directives.py` do Core por `ast` (sem importar Django) e isola a docstring de
`_reap_stuck_directives`: ela cita `save_if_claimed`, o CAS vigente desde o #2091, e não cita mais `_claim_matches`.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARQUIVO = "packages/orderman/shopman/orderman/management/commands/process_directives.py"
# O que o teste lê do checkout sem importar (DEV-2026-210).
EXERCISES = ("packages/orderman/shopman/orderman/management/commands/process_directives.py",)


def _docstring() -> str:
    arvore = ast.parse((ROOT / ARQUIVO).read_text(encoding="utf-8"))
    funcao = next(n for n in ast.walk(arvore) if isinstance(n, ast.FunctionDef) and n.name == "_reap_stuck_directives")
    return ast.get_docstring(funcao) or ""


def test_a_docstring_do_reaper_cita_o_cas_vigente():
    texto = _docstring()
    assert "save_if_claimed" in texto
    assert "_claim_matches" not in texto
