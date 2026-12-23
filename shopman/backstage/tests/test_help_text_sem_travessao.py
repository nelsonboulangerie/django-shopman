"""O `help_text` e o `verbose_name` dos models falam sem travessão.

O Admin/Unfold mostra esse texto ao operador. O travessão é do texto de
programador; a tela usa ponto, vírgula, dois-pontos ou parênteses. Vale para os
models de `shopman/` e para os de `packages/` (Core), cujo texto de estado exige
`AlterField` em cada app (DEV-2026-1005, #4892).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

REPO = Path(__file__).resolve().parents[3]
MODELOS = (
    REPO / "shopman" / "shop" / "models",
    REPO / "shopman" / "backstage" / "models",
)
ARQUIVOS = [
    *sorted(path for pasta in MODELOS for path in pasta.rglob("*.py")),
    *sorted(
        path
        for path in (REPO / "packages").rglob("*.py")
        if not {"migrations", "tests"} & set(path.parts)
        and ("models" in path.parts or path.name.startswith("models"))
    ),
]
CAMPOS = {"help_text", "verbose_name", "verbose_name_plural"}


def _e_campo(node: ast.Call) -> bool:
    func = node.func
    nome = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    return nome.endswith("Field") or nome == "ForeignKey"


def _travessoes_no_meta(tree: ast.AST) -> list[tuple[int, str, str]]:
    """(linha, campo, texto) dos verbose_name declarados na `class Meta`."""
    achados: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.ClassDef) and node.name == "Meta"):
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                alvos, valor = stmt.targets, stmt.value
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                alvos, valor = [stmt.target], stmt.value
            else:
                continue
            for alvo in alvos:
                if not (isinstance(alvo, ast.Name) and alvo.id in CAMPOS):
                    continue
                for filho in ast.walk(valor):
                    if (
                        isinstance(filho, ast.Constant)
                        and isinstance(filho.value, str)
                        and "—" in filho.value
                    ):
                        achados.append((filho.lineno, alvo.id, filho.value))
    return achados


def travessoes_em_modelo(path: Path) -> list[tuple[int, str, str]]:
    """(linha, campo, texto) de todo help_text/verbose_name com travessão."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    achados = _travessoes_no_meta(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not _e_campo(node):
            continue
        valores: list[tuple[str, ast.AST]] = [
            (keyword.arg, keyword.value)
            for keyword in node.keywords
            if keyword.arg in CAMPOS
        ]
        if node.args:
            valores.append(("verbose_name", node.args[0]))
        for campo, valor in valores:
            for filho in ast.walk(valor):
                if (
                    isinstance(filho, ast.Constant)
                    and isinstance(filho.value, str)
                    and "—" in filho.value
                ):
                    achados.append((filho.lineno, campo, filho.value))
    return achados


def test_help_text_e_verbose_name_sem_travessao() -> None:
    achados: list[tuple[str, int, str, str]] = []
    for path in ARQUIVOS:
        for linha, campo, texto in travessoes_em_modelo(path):
            achados.append((path.relative_to(REPO).as_posix(), linha, campo, texto))
    assert achados == []
