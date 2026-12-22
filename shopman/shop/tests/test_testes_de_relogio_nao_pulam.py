"""Os quatro testes que pulavam conforme a hora rodam sempre (#5730, DEV-2026-1551).

Teste que pula perto da meia-noite ou fora do expediente é teste que, na maior parte do dia, não prova nada e que
a fila de pulados (#5723) só aceitava por estar declarado. Aqui o arquivo de cada um é lido pela árvore do código:
nenhum `pytest.skip` nem `skipif` pode restar, e a declaração de pulados não cita mais a #5730.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
FILES = [
    "shopman/backstage/tests/test_hub_queue.py",
    "shopman/shop/tests/test_ride_plan.py",
    "shopman/storefront/tests/web/test_identity_strength_fences.py",
]


def _skips(source: str) -> list[int]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in {"skip", "skipif"}:
            found.append(node.lineno)
    return found


@pytest.mark.parametrize("relative", FILES)
def test_nenhum_skip_resta_nos_arquivos_que_dependiam_da_hora(relative):
    lines = _skips((ROOT / relative).read_text(encoding="utf-8"))
    assert not lines, f"{relative} ainda pula (linhas {lines}): fixe o relógio em vez de pular"


def test_a_declaracao_de_pulados_nao_cita_mais_a_5730():
    declared = json.loads((ROOT / "scripts/declared-skips.json").read_text(encoding="utf-8"))
    citing = [key for key, reason in _entries(declared) if "#5730" in reason]
    assert not citing, f"declarados como pulados pelo relógio: {citing}"


def _entries(declared):
    items = declared.items() if isinstance(declared, dict) else []
    for key, value in items:
        if isinstance(value, dict):
            yield from _entries(value)
        else:
            yield key, str(value)
