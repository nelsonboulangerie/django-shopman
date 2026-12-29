"""Cada parte do Backstage rest cabe no teto que a vigia da fila já cobra (DEV-2026-2017).

A conta usa os pesos versionados e o relógio medido no run 52461048723 (29/12/2026): 1326 s de
teste levaram 13,7 min com 4 processos (1,6 s de teste por segundo de relógio), mais 1,5 min de
preparo do trabalho. Reprovou: aumente `BACKSTAGE_REST_PARTS`, não o teto.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import check_test_cost  # noqa: E402
import test_shards  # noqa: E402

TESTE_POR_SEGUNDO_DE_RELOGIO = 1.6
PREPARO_MIN = 1.5


def test_cada_parte_do_backstage_rest_cabe_no_teto_da_fila():
    teto = json.loads((ROOT / "scripts/ci-time-budget.json").read_text())["jobs"]["Runtime Gate › Backstage rest-*"]
    _, entradas, fora, partes = next(s for s in check_test_cost.shard_specs() if s[0] == "backstage-rest")
    pesos = test_shards.load_weights(test_shards.WEIGHTS)
    for k, parte in enumerate(test_shards.partition(test_shards.expand(entradas, fora), partes, pesos), 1):
        minutos = PREPARO_MIN + sum(pesos.get(f, 0) for f in parte) / TESTE_POR_SEGUNDO_DE_RELOGIO / 60
        assert minutos <= teto, f"rest-{k} leva {minutos:.1f} min, acima do teto de {teto}"
