"""A reimpressão do papel não se chama "via".

"Via" nomeia a audiência de um documento (Via Cozinha, Via Pedido), não a segunda
cópia. O dono decidiu que a segunda impressão sai marcada "REIMPRESSÃO" (issue
#2432, registrado em `receipt_escpos.py` desde o #898).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

REPO = Path(__file__).resolve().parents[3]
BACKSTAGE = REPO / "shopman" / "backstage"


def _e_carimbo_de_via(texto: str) -> bool:
    """O carimbo da segunda cópia, literal ou pedaço de f-string.

    "*** VIA COZINHA ***" é o nome de uma audiência e não é segunda impressão.
    """
    normalizado = texto.casefold()
    return "***" in normalizado and ("2a via" in normalizado or "ª via" in normalizado)


def marcadores_de_segunda_via() -> list[tuple[str, int, str]]:
    """Todo literal de papel que ainda carimba "VIA" na segunda impressão do backstage."""
    achados: set[tuple[str, int, str]] = set()
    for path in sorted(BACKSTAGE.rglob("*.py")):
        if "tests" in path.parts or "migrations" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            texto = ""
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                texto = node.value
            elif isinstance(node, ast.JoinedStr):
                texto = "".join(
                    part.value for part in node.values
                    if isinstance(part, ast.Constant) and isinstance(part.value, str)
                )
            if texto and _e_carimbo_de_via(texto):
                achados.add((path.relative_to(REPO).as_posix(), node.lineno, texto))
    return sorted(achados)


def test_o_carimbo_de_audiencia_nao_se_confunde_com_segunda_via() -> None:
    assert not _e_carimbo_de_via("*** VIA COZINHA ***")
    assert _e_carimbo_de_via("*** 2a VIA ***")
    assert _e_carimbo_de_via("*** ª VIA ***")


def test_o_papel_reimpresso_nao_se_chama_via() -> None:
    assert marcadores_de_segunda_via() == []
