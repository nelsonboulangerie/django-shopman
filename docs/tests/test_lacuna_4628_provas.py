"""Aceite do reparo da lacuna #4628 na ficha DEV-2026-277.

O PR #4624 acrescentou `stockman.Hold.expires_at` a `FUTURO_POR_NATUREZA` e sustentou a mudança num
preflight externo ("12 holds reprovaram o teste sem a linha"). As seis provas da ficha eram greps
estáticos: nenhuma rodava o seed nem o `test_seed_sem_futuro.py`, então a isenção não se reproduzia.
No main de antes este aceite falha por AssertionError; no PR a prova 7 roda o teste com a linha
removida e cobra a falha pelo rótulo do campo.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-277.md"
RUNNER = re.compile(r"(?:python3?|\.venv/bin/python) -m pytest")


def _provas() -> list[dict]:
    """Só o array `provas` do cabeçalho JSON, sem a prosa que também cita o teste e o campo."""
    linhas = FICHA.read_text(encoding="utf-8").splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))["provas"]


def test_a_prova_do_hold_executa_o_teste_do_seed():
    provas = _provas()
    comandos = "\n".join(p["comando"] for p in provas)
    assert "test_seed_sem_futuro" in comandos or "stockman.Hold" in comandos, (
        "a ficha afirma que stockman.Hold.expires_at reprovou o teste sem a linha, "
        "mas nenhuma das provas roda o seed nem test_seed_sem_futuro.py"
    )
    assert RUNNER.search(comandos), "a prova que sustenta a isenção não roda o teste do seed por pytest"
