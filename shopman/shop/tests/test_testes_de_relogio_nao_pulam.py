"""Os testes que pulavam conforme a hora rodam sempre (#5730, DEV-2026-1551).

Nenhum `pytest.skip` nem `skipif` resta nos três arquivos, e a declaração de pulados não cita mais a #5730.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
FILES = [
    "shopman/backstage/tests/test_hub_queue.py",
    "shopman/shop/tests/test_ride_plan.py",
    "shopman/storefront/tests/web/test_identity_strength_fences.py",
]


@pytest.mark.parametrize("relative", FILES)
def test_nenhum_skip_resta_nos_arquivos_que_dependiam_da_hora(relative):
    tree = ast.parse((ROOT / relative).read_text(encoding="utf-8"))
    lines = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in {"skip", "skipif"}]
    assert not lines, f"{relative} ainda pula (linhas {lines}): fixe o relógio em vez de pular"


def test_a_declaracao_de_pulados_nao_cita_mais_a_5730():
    text = (ROOT / "scripts/declared-skips.json").read_text(encoding="utf-8")
    assert "#5730" not in text


def test_o_relogio_do_balcao_nao_escreve_data_nem_le_o_relogio_na_importacao():
    """22/12 escrito reprovou toda PR a partir de 23/12; o dia lido na importação erra na sessão que vira a noite."""
    tree = ast.parse((ROOT / FILES[2]).read_text(encoding="utf-8"))
    nome = lambda f: getattr(f, "id", getattr(f, "attr", ""))  # noqa: E731
    escrita = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and nome(n.func) in {"date", "datetime"}
               and n.args and isinstance(n.args[0], ast.Constant)]
    na_importacao = [n.lineno for st in tree.body if not isinstance(st, ast.FunctionDef) for n in ast.walk(st)
                     if isinstance(n, ast.Call) and nome(n.func) in {"now", "today", "localdate"}]
    assert not escrita and not na_importacao, f"data escrita nas linhas {escrita}, relógio lido na importação em {na_importacao}"

