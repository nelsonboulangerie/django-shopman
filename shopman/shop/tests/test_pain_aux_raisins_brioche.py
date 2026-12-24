"""O Pain aux Raisins da casa é brioche, e nenhum texto do banco novo o chama de folhado (DEV-2026-1613)."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SEED = ast.parse((ROOT / "config/management/commands/seed.py").read_text(encoding="utf-8"))
PROPOSAL = ROOT / "shopman/storefront/concierge/keywords_proposal.json"


def assigned(name: str) -> ast.expr:
    return next(
        node.value for node in ast.walk(SEED)
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name
    )


def test_a_descricao_curta_diz_brioche():
    row = next(row for row in assigned("products_data").elts if row.elts[0].value == "BRRSN")

    assert row.elts[2].value == "Brioche em espiral com creme e passas"


def test_as_palavras_de_busca_dizem_brioche():
    words = ast.literal_eval(assigned("keywords_map"))["BRRSN"]
    proposed = json.loads(PROPOSAL.read_text(encoding="utf-8"))["products"]["BRRSN"]["add"]

    assert "brioche" in words
    assert [word for word in (*words, *proposed) if "folhado" in word] == []
