"""DEV-2026-2031 (#6407): a E2 vai do PDV às Entregas do Gestor e volta à mesma comanda.

A pilha só a serve se o PDV souber o endereço do Gestor e o Gestor o do PDV (o padrão das duas telas são as portas
do desenvolvimento), e só protege a ida e a volta se o PR que muda a saída do PDV também a rodar. Sem Django.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from test_jornadas_do_gestor_na_ci import ROOT, journeys, runs_in_ci
from test_jornadas_do_pdv_na_ci import _triggers, pr_triggers_on

JOURNEY = "surfaces/orders-nuxt/tests/operator/e2-entregas-e-volta-ao-pdv.spec.ts"
EXITS = ("surfaces/pos-nuxt/app/composables/usePosDeliveries.ts", "surfaces/pos-nuxt/app/presentation/crossAppLinks.ts")
EXERCISES = (
    ".github/workflows/gestor-journeys.yml",
    "scripts/run_gestor_operator_live.sh",
    "surfaces/orders-nuxt/tests/operator/e2-entregas-e-volta-ao-pdv.spec.ts",
)


def test_a_e2_roda_na_ci_do_gestor():
    assert JOURNEY in journeys()
    assert runs_in_ci().get(JOURNEY) == ["gestor-journeys.yml"]


def test_na_pilha_o_pdv_e_o_gestor_se_conhecem():
    harness = Path(ROOT, "scripts/run_gestor_operator_live.sh").read_text(encoding="utf-8")
    assert 'NUXT_PUBLIC_ORDERS_URL="${GESTOR_URL}/"' in harness, "o PDV não sabe onde o Gestor da pilha está"
    assert 'NUXT_PUBLIC_POS_URL="${POS_URL}/"' in harness, "o Gestor não sabe onde o PDV da pilha está"


def test_o_pr_que_muda_a_saida_do_pdv_roda_a_e2():
    on = _triggers(yaml.safe_load(Path(ROOT, ".github/workflows/gestor-journeys.yml").read_text(encoding="utf-8")))
    missing = [path for path in EXITS if not pr_triggers_on(path, on.get("pull_request"))]
    assert not missing, f"o PR que muda {missing} não roda a E2"
