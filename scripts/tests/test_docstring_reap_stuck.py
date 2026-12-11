"""Aceite da DEV-2026-305 (#4701): a docstring do reaper cita o CAS que existe.

Lê o `process_directives.py` do Core por `ast` (sem importar Django) e isola a docstring de
`_reap_stuck_directives`: ela cita `save_if_claimed`, o CAS vigente desde o #2091, e não cita mais `_claim_matches`.
Também cobra a linha de import de `save_if_claimed`: sem ela o módulo quebra e a docstring sozinha não vê (lacuna 5
da auditoria #4804, reparo DEV-2026-1053).
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARQUIVO = "packages/orderman/shopman/orderman/management/commands/process_directives.py"
# O que o teste lê do checkout sem importar (DEV-2026-210).
EXERCISES = ("packages/orderman/shopman/orderman/management/commands/process_directives.py",)
IMPORT = "from shopman.orderman.claims import save_if_claimed"


def _importa(arvore: ast.Module) -> bool:
    """O módulo importa `save_if_claimed` de `shopman.orderman.claims` com esse nome: não vale comentário nem alias."""
    return any(
        isinstance(no, ast.ImportFrom)
        and no.module == "shopman.orderman.claims"
        and any(alias.name == "save_if_claimed" and alias.asname in (None, "save_if_claimed") for alias in no.names)
        for no in arvore.body
    )


def _erros(texto: str) -> list[str]:
    """As violações do contrato no texto dado; vazio no estado certo.

    Recebe o texto para o aceite da lacuna 5 aplicar a mutação e ver a guarda recusar.
    """
    arvore = ast.parse(texto)
    funcao = next(n for n in ast.walk(arvore) if isinstance(n, ast.FunctionDef) and n.name == "_reap_stuck_directives")
    docstring = ast.get_docstring(funcao) or ""
    erros = []
    if "save_if_claimed" not in docstring:
        erros.append("a docstring não cita save_if_claimed")
    if "_claim_matches" in docstring:
        erros.append("a docstring ainda cita _claim_matches")
    if not _importa(arvore):
        erros.append(f"o módulo não tem `{IMPORT}` como import de verdade")
    return erros


def test_a_docstring_do_reaper_cita_o_cas_vigente():
    assert _erros((ROOT / ARQUIVO).read_text(encoding="utf-8")) == []
