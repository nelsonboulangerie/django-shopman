"""DEV-2026-1415: toda jornada da suíte de operador do Gestor roda numa CI.

As jornadas de ``surfaces/orders-nuxt/tests/operator`` nasceram sem harness de um comando nem
workflow (#5482). Esta trava é a irmã da do PDV (``test_jornadas_do_pdv_na_ci.py``, de quem usa
as regras do Playwright e do ``paths:``): "roda" quer dizer que um passo de um job chama o
harness ``scripts/run_gestor_operator_live.sh``, que o filtro dele seleciona o arquivo (sem
filtro, a pasta inteira) e que o workflow roda no PR que muda a jornada e todo dia no ``main``.
Jornada é ``<letras><número>-<nome>.spec.ts``; o aceite pendente (``pendente_*``) não é. Sem
Django: roda com ``-p no:django``.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import yaml
from test_jornadas_do_pdv_na_ci import _triggers, playwright_selects, pr_triggers_on

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-225).
EXERCISES = (".github/workflows/*.y*ml", "surfaces/orders-nuxt/tests/operator/*.spec.ts")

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


def runs_in_ci() -> dict[str, list[str]]:
    """Jornada → workflows que a rodam pelo harness no PR que a muda e todo dia no `main`."""
    found: dict[str, list[str]] = {}
    for wf_path in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
        on = _triggers(yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {})
        if "schedule" not in on or "pull_request" not in on:
            continue
        for job in (yaml.safe_load(wf_path.read_text(encoding="utf-8")).get("jobs") or {}).values():
            for step in job.get("steps") or []:
                filters = harness_filters(str(step.get("run", "")))
                for journey in journeys() if filters is not None else []:
                    if pr_triggers_on(journey, on.get("pull_request")) and playwright_selects(filters, journey):
                        found.setdefault(journey, []).append(wf_path.name)
    return found


def test_as_jornadas_existem():
    """A trava não passa por não achar nada."""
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
