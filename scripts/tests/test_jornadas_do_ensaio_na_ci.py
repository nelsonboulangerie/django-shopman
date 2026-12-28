"""DEV-2026-1766: toda jornada de ``surfaces/orders-nuxt/tests/operator/ensaio`` roda na CI, cada uma na própria pilha.

Irmã das travas do PDV e do Gestor. As jornadas do ensaio não cabem numa pilha só (uma vira o dia, outra o fecha,
três disputam a mesma maquininha), então a lista delas mora na matriz do workflow; aqui ela não fica para trás. Sem Django.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from test_jornadas_do_pdv_na_ci import _triggers, pr_triggers_on

EXERCISES = (
    ".github/workflows/ensaio-journeys.yml",
    "scripts/run_gestor_operator_live.sh",
    "surfaces/orders-nuxt/playwright.operator.config.ts",
    "surfaces/orders-nuxt/tests/operator/ensaio/*.spec.ts",
)

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/ensaio-journeys.yml"
FOLDER = "surfaces/orders-nuxt/tests/operator/ensaio"

#: Passo do roteiro do ensaio e o número da jornada que o percorre (#6098).
STEPS = {
    "o pão sem PIN": "x0",
    "o caixa de ontem, a trava da gaveta e a venda em dinheiro": "x1",
    "o fim do dia": "x9",
    "cartão, nota com CPF e cancelamento": "x2",
    "o lanche alterado com a Cozinha já preparando": "x3",
    "sem internet e com dois terminais": "x6",
    "o Pix da venda": "x8",
    "a entrega da casa com a maquininha": "x4",
    "a entrega com dinheiro na porta e troco": "x5",
    "a encomenda paga antes": "x7",
    "a entrega pela central": "x10",
    "trocar de comanda na pressa": "x11",
    "a alergia que chega depois do envio": "x12",
    "juntar comandas com observação": "x13",
    "o cartão na porta até a conferência do dono": "x14",
    "o cartão na retirada até a conferência do dono": "x15",
    "duas entregas numa saída até o caixa bater": "x16",
}


def journeys() -> list[str]:
    return sorted(p.name.removesuffix(".spec.ts") for p in (ROOT / FOLDER).glob("*.spec.ts"))


def imported_by_the_journeys() -> list[str]:
    """Tudo que as jornadas do ensaio importam por caminho relativo, de arquivo em arquivo."""
    pending, seen = list((ROOT / FOLDER).glob("*.spec.ts")), set()
    while pending:
        source = pending.pop()
        for target in re.findall(r"""from ["'](\.[^"']+)["']""", source.read_text(encoding="utf-8")):
            found = (source.parent / target).with_suffix(".ts").resolve()
            assert found.is_file(), f"{source.name} importa {target}, que não achei"
            if found not in seen:
                seen.add(found)
                pending.append(found)
    return sorted(str(p.relative_to(ROOT)) for p in seen)


def test_toda_jornada_do_ensaio_tem_a_propria_pilha_na_madrugada():
    assert WORKFLOW.is_file(), "nenhum workflow roda as jornadas do ensaio"
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["journeys"]
    assert journeys() and sorted(job["strategy"]["matrix"]["journey"]) == journeys()
    assert "if" not in job, "a rodada da madrugada não pula jornada"
    crons = [str(c.get("cron", "")).split()[2:] for c in _triggers(workflow)["schedule"]]
    assert ["*", "*", "*"] in crons, "as jornadas do ensaio rodam todo dia no main"
    step = next(s for s in job["steps"] if "run_gestor_operator_live.sh" in str(s.get("run", "")))
    assert "if" not in step and step["env"]["OPERATOR_ENSAIO"] == "1" and '"${JOURNEY}"' in step["run"]
    assert step["env"]["JOURNEY"] == "${{ matrix.journey }}", "cada pilha roda a jornada dela, e não a mesma"


def test_o_pr_que_muda_uma_jornada_do_ensaio_a_roda():
    on = _triggers(yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))) if WORKFLOW.is_file() else {}
    for changed in (
        f"{FOLDER}/x0-novo.spec.ts",
        ".github/workflows/ensaio-journeys.yml",
        "scripts/run_gestor_operator_live.sh",
        "surfaces/orders-nuxt/playwright.operator.config.ts",
        *imported_by_the_journeys(),
    ):
        assert pr_triggers_on(changed, on.get("pull_request")), changed


def test_a_suite_do_gestor_nao_arrasta_o_ensaio():
    """Sem ``OPERATOR_ENSAIO`` a rodada do Gestor pula a pasta: numa pilha só as jornadas se atropelam."""
    config = (ROOT / "surfaces/orders-nuxt/playwright.operator.config.ts").read_text(encoding="utf-8")
    chosen = re.findall(r"^  testMatch: process\.env\.OPERATOR_ENSAIO \? \"([^\"]+)\" : /(.+)/,$", config, re.M)
    assert chosen == [("**/ensaio/*.spec.ts", r"\/operator\/[^/]+\.spec\.ts$")], "a escolha mora no testMatch da config"
    assert config.count("testMatch:") == 1, "um segundo testMatch anularia a escolha"


def test_cada_passo_do_roteiro_tem_a_sua_jornada():
    found = {name.split("-")[0] for name in journeys()}
    assert not [step for step, number in STEPS.items() if number not in found], "passo do roteiro sem jornada"
    assert found == set(STEPS.values()), "jornada fora do roteiro"
    # O que o workflow e o README mandam rodar existe: nome de jornada que não veio não fica para trás.
    guide = (ROOT / "surfaces/orders-nuxt/tests/operator/README.md").read_text(encoding="utf-8")
    named = re.findall(r"\bx\d+(?=-)", WORKFLOW.read_text(encoding="utf-8") + guide)
    assert not sorted(set(named) - found), "jornada citada e ausente"
