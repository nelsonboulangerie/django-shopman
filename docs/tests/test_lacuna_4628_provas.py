"""Aceite do reparo da lacuna #4628 na ficha DEV-2026-277.

O PR #4624 acrescentou `stockman.Hold.expires_at` a `FUTURO_POR_NATUREZA` e sustentou a mudança num
preflight externo ("12 holds reprovaram o teste sem a linha"). As seis provas da ficha eram greps
estáticos: nenhuma rodava o seed nem o `test_seed_sem_futuro.py`, então a isenção não se reproduzia.
No main de antes este aceite falha por AssertionError (a ficha não tem a prova 7); no PR ele acha a
prova, confere que ela roda pytest e exige `AssertionError`, e a executa até o fim.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-277.md"
RUNNER = re.compile(r'(?:python3?|\.venv/bin/python|\$PY"?)\s+-m\s+pytest')


def _provas() -> list[dict]:
    """Só o array `provas` do cabeçalho JSON, sem a prosa que também cita o teste e o campo."""
    linhas = FICHA.read_text(encoding="utf-8").splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))["provas"]


def test_a_prova_do_hold_executa_o_teste_do_seed():
    provas = _provas()
    assert len(provas) > 6, "a ficha não tem a prova 7 que roda o test_seed_sem_futuro.py"
    comando = provas[6]["comando"]
    assert "test_seed_sem_futuro" in comando, "a prova 7 não roda o test_seed_sem_futuro.py"
    assert "stockman.Hold" in comando, "a prova 7 não cita o campo stockman.Hold"
    assert RUNNER.search(comando), "a prova 7 não roda o teste do seed por pytest"
    assert "AssertionError" in comando, "a prova 7 aceita qualquer falha, não só a falha por assertion"
    proc = subprocess.run(["bash", "-c", comando], capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, "a prova 7 não reproduziu a falha esperada:\n" + (proc.stdout + proc.stderr)[-2000:]
