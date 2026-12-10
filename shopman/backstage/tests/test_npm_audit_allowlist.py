"""O advisory retirado do picomatch não fica na allowlist do npm audit (#2640).

O GHSA-fc5q-39xc-vjpf foi retirado (Withdrawn Advisory) e o `npm audit` não o
reporta mais. A entrada datada de 17/12/2026 só esconderia a próxima ocorrência.
O aceite falha no main de antes porque a entrada ainda está no arquivo.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ALLOWLIST = ROOT / "surfaces" / "npm-audit-allowlist.json"
GHSA = "GHSA-fc5q-39xc-vjpf"


def test_advisory_retirado_do_picomatch_nao_esta_na_allowlist():
    data = json.loads(ALLOWLIST.read_text(encoding="utf-8"))

    entradas = [item for item in data["allowedAdvisories"] if item["ghsa"] == GHSA]

    assert entradas == [], f"{GHSA} ainda está na allowlist: {entradas}"
