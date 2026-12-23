"""Os testes que pulavam conforme a hora rodam sempre (#5730, DEV-2026-1551).

Nenhum `pytest.skip` nem `skipif` resta nos três arquivos, e a declaração de pulados não cita mais a #5730.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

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
