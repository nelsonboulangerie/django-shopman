"""DEV-2026-1049 (#4783): o aceite do espelho GHCR rejeita a condição em disjunção."""

from __future__ import annotations

import importlib.util
from pathlib import Path

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (".github/workflows/surfaces-gate.yml", "scripts/tests/test_playwright_espelho_do_so.py")

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / ".github" / "workflows" / "surfaces-gate.yml"
ACEITE = ROOT / "scripts" / "tests" / "test_playwright_espelho_do_so.py"
CONDICAO = ("steps.playwright.outputs.key && steps.playwright-cache.outputs.cache-hit != 'true' "
            "&& runner.os == 'Linux' && steps.playwright.outputs.mirror_ok == 'true'")


def _aceite_do_espelho():
    spec = importlib.util.spec_from_file_location("aceite_do_espelho", ACEITE)
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_o_aceite_rejeita_a_desjuncao_no_passo_do_espelho(tmp_path):
    """Com `||`, a condição segue verdadeira no cache errado e o espelho do Ubuntu 24.04 roda no 26.04."""
    texto = GATE.read_text(encoding="utf-8")
    assert CONDICAO in texto
    mutante = tmp_path / "surfaces-gate.yml"
    mutante.write_text(
        texto.replace(CONDICAO, f"{CONDICAO} || steps.playwright.outputs.mirror_ok == 'true'"),
        encoding="utf-8",
    )
    aceite = _aceite_do_espelho()
    aceite.GATE = mutante
    try:
        aceite.test_o_passo_do_espelho_so_roda_com_o_espelho_valido()
    except AssertionError as exc:
        assert "||" in str(exc), f"o aceite reprovou por outro motivo: {exc}"
        return
    raise AssertionError("o aceite aceitou a condição com ||: o espelho rodaria no cache errado")
