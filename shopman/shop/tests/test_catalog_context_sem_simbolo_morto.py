"""A projeção do catálogo não guarda leitura sem chamador (issue #2363).

`primary_collection_id_by_sku` devolvia só o id da coleção primária e nasceu sem
chamador; quem lê coleção primária é `primary_collection_by_sku` (o objeto
`Collection` inteiro). O teste lê o módulo por AST, então não depende de banco.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

MODULO = Path(__file__).resolve().parents[2] / "shop" / "projections" / "catalog_context.py"


def _funcoes_do_topo() -> set[str]:
    arvore = ast.parse(MODULO.read_text(encoding="utf-8"))
    return {
        no.name
        for no in arvore.body
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def test_primary_collection_id_by_sku_saiu_e_a_leitura_viva_fica() -> None:
    funcoes = _funcoes_do_topo()

    assert "primary_collection_id_by_sku" not in funcoes
    assert "primary_collection_by_sku" in funcoes
