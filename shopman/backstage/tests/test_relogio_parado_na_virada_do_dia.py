"""Aceite: os testes que a virada do dia derrubou na fila rodam com o relógio parado (DEV-2026-1781)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
FILES = (
    "shopman/shop/tests/test_manychat_cliente_pendente_volta_a_tentar.py",
    "shopman/backstage/tests/test_day_closing_reconciliation.py",
    "shopman/backstage/tests/test_e_a_mesma_massa.py",
)


@pytest.mark.parametrize("path", FILES)
def test_o_arquivo_para_o_relogio_antes_de_cada_teste(path):
    """Uma fixture automática crava ``timezone.now``, e ninguém lê o dia por fora dele."""
    source = (ROOT / path).read_text(encoding="utf-8")
    functions = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)]
    frozen = [
        node.name
        for node in functions
        if any("autouse=True" in ast.unparse(deco) for deco in node.decorator_list)
        and "monkeypatch.setattr(timezone, 'now'" in ast.unparse(node)
    ]
    assert frozen, f"{path} lê o relógio da máquina: a rodada que cruza a meia-noite vê dois dias"
    assert "date.today()" not in source, f"{path} lê o dia por fora do timezone.now"
