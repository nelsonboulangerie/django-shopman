"""O teste da janela da lista de espera roda sempre (#5731, DEV-2026-1561).

Ele pulava sempre que o pedido respondia 404, e a CI nunca o rodava. Aqui nenhum `pytest.skip` resta no arquivo
dele e a declaração de pulados não cita mais a #5731.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def test_o_arquivo_da_lista_de_espera_nao_pula_mais():
    path = ROOT / "shopman/storefront/tests/web/test_waitlist_tracking.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr in {"skip", "skipif"}]
    assert not lines, f"o teste ainda pula (linhas {lines}): monte a sessão do cliente em vez de pular no 404"


def test_a_declaracao_de_pulados_nao_cita_mais_a_5731():
    text = (ROOT / "scripts/declared-skips.json").read_text(encoding="utf-8")
    assert "#5731" not in text
