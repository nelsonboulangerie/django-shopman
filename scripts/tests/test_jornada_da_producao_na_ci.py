"""DEV-2026-1463 (#5074): a J-P1 da Produção roda numa CI, na pilha que o harness do Gestor sobe.

"Roda": um passo do PR e da madrugada chama o harness com ``GESTOR_LIVE_SUITE=production-nuxt`` e o filtro
seleciona a J-P1, no PR que muda a suíte ou o harness e todo dia no ``main``. Irmã das travas do PDV e do Gestor.
"""

from __future__ import annotations

import sys
from pathlib import Path

import test_jornadas_do_gestor_na_ci as gestor
import yaml
from test_jornadas_do_gestor_na_ci import HARNESS, harness_filters, runs_on_pr_and_schedule
from test_jornadas_do_pdv_na_ci import _triggers, playwright_selects, pr_triggers_on

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-225).
EXERCISES = (".github/workflows/*.y*ml", "scripts/run_gestor_operator_live.sh")

ROOT = Path(__file__).resolve().parents[2]
SUITE = "production-nuxt"
JP1 = "surfaces/production-nuxt/tests/operator/jp1-a-madrugada.spec.ts"
#: O que a jornada exercita e o PR pode mudar: o PR que muda qualquer um roda a J-P1.
STACK = (
    JP1,
    "surfaces/production-nuxt/tests/operator/support/clock.ts",
    "surfaces/production-nuxt/playwright.operator.config.ts",
    HARNESS,
)


def _suite(job: dict, step: dict) -> str:
    """A suíte que o harness roda neste passo: a do Gestor, se ninguém disse outra."""
    env = {**(job.get("env") or {}), **(step.get("env") or {})}
    return str(env.get("GESTOR_LIVE_SUITE") or "orders-nuxt")


def production_runs_in_ci(root: Path = ROOT) -> dict[str, list[str]]:
    """Jornada da Produção → workflows que a rodam pelo harness no PR que a muda e todo dia no `main`."""
    found: dict[str, list[str]] = {}
    if not (root / HARNESS).is_file() or not (root / JP1).is_file():
        return found
    for wf_path in sorted((root / ".github/workflows").glob("*.y*ml")):
        workflow = yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {}
        on = _triggers(workflow)
        daily = any(str(c.get("cron", "")).split()[2:] == ["*", "*", "*"] for c in on.get("schedule") or [])
        if not daily or "pull_request" not in on:
            continue
        for job in (workflow.get("jobs") or {}).values():
            for step in (job.get("steps") or []) if runs_on_pr_and_schedule(job) else []:
                if _suite(job, step) != SUITE or not runs_on_pr_and_schedule(step):
                    continue
                filters = harness_filters(str(step.get("run", "")))
                if filters is not None and pr_triggers_on(JP1, on.get("pull_request")) and playwright_selects(filters, JP1):
                    found.setdefault(JP1, []).append(wf_path.name)
    return found


def test_a_jp1_roda_numa_ci():
    assert JP1 in production_runs_in_ci(), f"nenhum workflow roda a J-P1 pelo {HARNESS} com GESTOR_LIVE_SUITE={SUITE}"


def test_o_pr_que_muda_a_suite_ou_o_harness_roda_a_jp1():
    workflows = production_runs_in_ci().get(JP1, [])
    assert workflows, "nenhum workflow roda a J-P1"
    for name in workflows:
        on = _triggers(yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8")))
        missing = [f for f in STACK if not pr_triggers_on(f, on.get("pull_request"))]
        assert not missing, f"{name}: o PR que muda {missing} não roda a J-P1"


def _workflow(tmp_path: Path, steps: list[dict]) -> None:
    (tmp_path / JP1).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / JP1).write_text("", encoding="utf-8")
    (tmp_path / "scripts").mkdir(exist_ok=True)
    (tmp_path / HARNESS).write_text("", encoding="utf-8")
    (tmp_path / gestor.FOLDER).mkdir(parents=True, exist_ok=True)
    (tmp_path / gestor.FOLDER / "j1-caso.spec.ts").write_text("", encoding="utf-8")
    (tmp_path / ".github/workflows").mkdir(parents=True, exist_ok=True)
    wf = {"on": {"pull_request": None, "schedule": [{"cron": "35 7 * * *"}]}, "jobs": {"j": {"steps": steps}}}
    (tmp_path / ".github/workflows/x.yml").write_text(yaml.safe_dump(wf), encoding="utf-8")


def test_o_passo_da_producao_nao_conta_como_jornada_do_gestor(tmp_path, monkeypatch):
    """O harness com GESTOR_LIVE_SUITE=production-nuxt roda a pasta da Produção, não a do Gestor."""
    _workflow(tmp_path, [{"run": f"bash {HARNESS}", "env": {"GESTOR_LIVE_SUITE": SUITE}}])
    monkeypatch.setattr(sys.modules[gestor.__name__], "ROOT", tmp_path)
    assert gestor.runs_in_ci() == {}


def test_o_passo_sem_suite_roda_o_gestor_e_nao_a_jp1(tmp_path):
    _workflow(tmp_path, [{"run": f"bash {HARNESS} jp1-a-madrugada"}])
    assert production_runs_in_ci(tmp_path) == {}
    _workflow(tmp_path, [{"run": f"bash {HARNESS} jp1-a-madrugada", "env": {"GESTOR_LIVE_SUITE": SUITE}}])
    assert list(production_runs_in_ci(tmp_path)) == [JP1]
