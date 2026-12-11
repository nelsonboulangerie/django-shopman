"""Aceite da prova executável da ficha 1052 (DEV-2026-1074, #4964).

No main de antes a ficha 1052 não tem prova que execute o vitest do aceite de
composable; no PR ela tem, e o fallback sem node_modules prende o hash do arquivo.
"""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FICHA = ROOT / "docs/frentes/DEV-2026-1052.md"
ACEITE = ROOT / "surfaces/operator-kit/tests/guardrails.pendingAction.menuSelect.composable.test.ts"


def prova() -> dict:
    assert FICHA.is_file(), "falta a ficha 1052"
    cabecalho = json.loads(FICHA.read_text(encoding="utf-8").split("---")[1])
    provas = cabecalho.get("provas") or []
    achadas = [
        prova
        for prova in provas
        if "vitest run tests/guardrails.pendingAction.menuSelect.composable.test.ts"
        in prova["comando"]
    ]
    assert achadas, "nenhuma prova da ficha 1052 executa o vitest do composable"
    return achadas[0]


def test_a_ficha_1052_executa_o_vitest_do_composable():
    assert prova()["saida"] == 0


def test_o_fallback_prende_o_hash_do_arquivo():
    assert ACEITE.is_file(), "falta o aceite de composable"
    esperado = hashlib.sha256(ACEITE.read_bytes()).hexdigest()
    assert esperado in prova()["comando"], "o fallback não prende o hash do aceite"
