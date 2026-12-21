"""DEV-2026-1415 (#5482): toda jornada de ``surfaces/orders-nuxt/tests/operator`` roda numa CI.

Irmã da trava do PDV, de quem usa as regras do Playwright e do ``paths:``. "Roda": um passo que roda no PR e na
madrugada chama o harness (que existe), o filtro dele seleciona o arquivo, e o workflow roda no PR que muda a jornada
e todo dia no ``main``. Jornada é ``<letras><número>-<nome>.spec.ts`` (o ``pendente_*`` não). Sem Django.
"""

from __future__ import annotations

import re
import shlex
import sys
from pathlib import Path

import yaml
from test_jornadas_do_pdv_na_ci import _triggers, playwright_selects, pr_triggers_on

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-225).
EXERCISES = (".github/workflows/*.y*ml", "scripts/run_gestor_operator_live.sh", "surfaces/orders-nuxt/tests/operator/*.spec.ts")

ROOT = Path(__file__).resolve().parents[2]
HARNESS = "scripts/run_gestor_operator_live.sh"
FOLDER = "surfaces/orders-nuxt/tests/operator"
JOURNEY_NAME = re.compile(r"^[a-z]+\d+-.+\.spec\.ts$")
#: O que a pilha sobe e o PR pode mudar: o PR que muda qualquer um roda as jornadas.
STACK = ("surfaces/orders-nuxt", "surfaces/operator-kit")


def journeys() -> list[str]:
    return sorted(f"{FOLDER}/{p.name}" for p in (ROOT / FOLDER).glob("*.spec.ts") if JOURNEY_NAME.match(p.name))


def harness_filters(run: str) -> list[str] | None:
    """Os filtros de arquivo que a linha dá ao harness (opção não é filtro); None se não o chama."""
    found = re.search(rf"(?:^|\s){re.escape(HARNESS)}(.*)$", run.replace("\\\n", " "), re.MULTILINE)
    if not found:
        return None
    args: list[str] = []
    for token in shlex.split(found.group(1), comments=True):
        if token in ("|", "||", "&&", ";", "&") or re.match(r"^\d*[<>]", token):
            break
        if not token.startswith("-") and not re.fullmatch(r"\$\{?\w+\}?", token):
            args.append(token)
    return args


def runs_on_pr_and_schedule(node: dict) -> bool:
    """O `if:` deixa rodar no PR e na madrugada (passos de antes verdes, `inputs.*` vazio); o que não entende, não."""
    cond = re.sub(r"^\$\{\{\s*|\s*\}\}$", "", str(node.get("if", "true")).strip())
    for event in ("pull_request", "schedule"):
        expr = re.sub(r"\binputs\.\w+", "''", cond.replace("github.event_name", repr(event)))
        for atom, value in (("success()", "True"), ("always()", "True"), ("failure()", "False"), ("cancelled()", "False")):
            expr = expr.replace(atom, value)
        expr = re.sub(r"!(?!=)", " not ", expr.replace("&&", " and ").replace("||", " or ")).replace("true", "True")
        try:
            if not eval(expr, {"__builtins__": {}}, {}):  # noqa: S307 (só literais, sem nomes)
                return False
        except Exception:  # noqa: BLE001 (expressão desconhecida: não prova que roda)
            return False
    return True


def runs_in_ci() -> dict[str, list[str]]:
    """Jornada → workflows que a rodam pelo harness (que existe) no PR que a muda e todo dia no `main`."""
    found: dict[str, list[str]] = {}
    for wf_path in sorted((ROOT / ".github/workflows").glob("*.y*ml")) if (ROOT / HARNESS).is_file() else []:
        workflow = yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {}
        on = _triggers(workflow)
        daily = any(str(c.get("cron", "")).split()[2:] == ["*", "*", "*"] for c in on.get("schedule") or [])
        if not daily or "pull_request" not in on:
            continue
        for job in (workflow.get("jobs") or {}).values():
            for step in (job.get("steps") or []) if runs_on_pr_and_schedule(job) else []:
                # O harness com outra suíte (GESTOR_LIVE_SUITE, a J-P1 da Produção) não roda esta pasta.
                env = {**(job.get("env") or {}), **(step.get("env") or {})}
                if str(env.get("GESTOR_LIVE_SUITE") or "orders-nuxt") != "orders-nuxt":
                    continue
                filters = harness_filters(str(step.get("run", ""))) if runs_on_pr_and_schedule(step) else None
                for journey in journeys() if filters is not None else []:
                    if pr_triggers_on(journey, on.get("pull_request")) and playwright_selects(filters, journey):
                        found.setdefault(journey, []).append(wf_path.name)
    return found


def test_as_jornadas_existem():
    names = [Path(p).name for p in journeys()]
    assert "j1-pedido-de-hoje.spec.ts" in names and len(names) >= 15, names


def test_toda_jornada_do_gestor_roda_numa_ci():
    missing = [j for j in journeys() if j not in runs_in_ci()]
    assert not missing, f"jornada do Gestor que nenhum workflow roda pelo {HARNESS}: {missing}"


def test_o_pr_que_muda_a_pilha_roda_as_jornadas():
    """O PR que muda o Gestor, a layer ou o harness roda as jornadas, não só o que muda a spec."""
    stack = tuple(f"{app}/{tail}" for app in STACK for tail in ("package.json", "zz/funda/arquivo-novo.vue")) + (HARNESS,)
    workflows = set().union(set(), *runs_in_ci().values())
    assert workflows, "nenhum workflow roda as jornadas do Gestor"
    for name in sorted(workflows):
        on = _triggers(yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8")))
        missing = [f for f in stack if not pr_triggers_on(f, on.get("pull_request"))]
        assert not missing, f"{name}: o PR que muda {missing} não roda as jornadas do Gestor"


def test_o_filtro_do_passo():
    assert harness_filters(f'bash {HARNESS} ${{JOURNEY_ARGS}} 2>&1 | tee "$X"') == []
    assert harness_filters(f"bash {HARNESS} \\\n  l1-loja-fechada --output=x | tee y") == ["l1-loja-fechada"]
    assert harness_filters("bash scripts/run_pos_e2e_live.sh j3") is None
    l1 = "${{ !cancelled() && (github.event_name != 'workflow_dispatch' || inputs.args == '') }}"
    assert runs_on_pr_and_schedule({"if": l1}) and runs_on_pr_and_schedule({})
    assert not runs_on_pr_and_schedule({"if": "github.event_name == 'workflow_dispatch'"})
    assert not runs_on_pr_and_schedule({"if": "failure() && github.event_name == 'schedule'"})
    assert not runs_on_pr_and_schedule({"if": "contains(github.ref, 'x')"})


def test_sem_harness_ou_sem_rodada_diaria_nada_roda(tmp_path, monkeypatch):
    """Workflow que só cita o harness (sem o arquivo) ou que roda uma vez por semana não cobre jornada."""
    (tmp_path / FOLDER).mkdir(parents=True)
    (tmp_path / FOLDER / "j1-caso.spec.ts").write_text("", encoding="utf-8")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    on = {"pull_request": None, "schedule": [{"cron": "0 0 * * 0"}]}
    wf = {"on": on, "jobs": {"j": {"steps": [{"run": f"bash {HARNESS}"}]}}}
    (tmp_path / ".github/workflows/x.yml").write_text(yaml.safe_dump(wf), encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    assert runs_in_ci() == {}  # sem o harness
    (tmp_path / "scripts").mkdir()
    (tmp_path / HARNESS).write_text("", encoding="utf-8")
    assert runs_in_ci() == {}  # só aos domingos
    on["schedule"] = [{"cron": "35 7 * * *"}]
    (tmp_path / ".github/workflows/x.yml").write_text(yaml.safe_dump(wf), encoding="utf-8")
    assert list(runs_in_ci()) == [f"{FOLDER}/j1-caso.spec.ts"]
