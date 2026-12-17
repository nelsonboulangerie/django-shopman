"""DEV-2026-1410 e DEV-2026-1415: toda jornada de operador do PDV e do Gestor roda numa CI.

As jornadas de operador do PDV (``surfaces/pos-nuxt/tests/e2e-live``) nasceram e cresceram
sem workflow que as rodasse: a J4 da Cozinha achou a comanda trocada no envio, e uma
regressão assim entraria sem ninguém ver. As do Gestor (``surfaces/orders-nuxt/tests/operator``)
também (#5482). Esta trava lê os workflows e reprova a jornada que nenhum deles roda, suíte
por suíte (``SUITES``): cada uma tem o seu harness, a sua pasta e o seu nome de jornada.

"Roda" quer dizer as três coisas juntas:

- um passo de um job chama o harness da suíte (``scripts/run_pos_e2e_live.sh`` no PDV,
  ``scripts/run_gestor_operator_live.sh`` no Gestor: a pilha de verdade);
- o filtro que o passo dá ao Playwright, ou o filtro padrão do harness quando não dá
  nenhum, seleciona o arquivo da jornada, com a regra do Playwright para filtro de arquivo
  na linha de comando (cada argumento é uma expressão regular, sem caixa, buscada no
  caminho do arquivo);
- o workflow roda no PR que muda a jornada (``pull_request`` cujo ``paths:`` a pega, ou
  sem ``paths:``) e todo dia no ``main`` (``schedule``).

Jornada é o que o README da pasta chama assim, pelo nome. No PDV: ``operador.live.spec.ts``
(a fumaça J0) e ``j<...><número>-<nome>.live.spec.ts``; sonda (texto cortado, latência, Pix
vencido, crachá) não é jornada e roda à parte. No Gestor: ``<letras><número>-<nome>.spec.ts``
(J1, C1, F1, G07, JP4, ...); o aceite pendente (``pendente_*``) não é. Sem Django: roda com
``-p no:django``.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-225).
EXERCISES = (
    ".github/workflows/*.y*ml",
    "scripts/run_pos_e2e_live.sh",
    "scripts/run_gestor_operator_live.sh",
    "surfaces/pos-nuxt/tests/e2e-live/*.live.spec.ts",
    "surfaces/orders-nuxt/tests/operator/*.spec.ts",
)

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Suite:
    """Uma suíte de jornadas de operador ao vivo: quem a sobe, onde mora e o que a pilha compila."""

    name: str
    harness: str
    folder: str
    journey: re.Pattern[str]
    #: O que o PR muda e a pilha sobe: o PR que muda qualquer um roda as jornadas.
    stack: tuple[str, ...]
    #: Dívida declarada: jornada que a CI ainda não roda, com a issue que a liga. Só encolhe.
    not_yet: dict[str, str] = field(default_factory=dict)


SUITES = (
    Suite(
        name="PDV",
        harness="scripts/run_pos_e2e_live.sh",
        folder="surfaces/pos-nuxt/tests/e2e-live",
        journey=re.compile(r"^(?:operador|j[a-z]*\d+-.+)\.live\.spec\.ts$"),
        stack=("surfaces/pos-nuxt", "surfaces/kds-nuxt", "surfaces/operator-kit"),
        not_yet={"jp5-pedido-a-producao.live.spec.ts": "#5481: pede a Produção na pilha, e o harness não a sobe"},
    ),
    Suite(
        name="Gestor",
        harness="scripts/run_gestor_operator_live.sh",
        folder="surfaces/orders-nuxt/tests/operator",
        journey=re.compile(r"^[a-z]+\d+-.+\.spec\.ts$"),
        stack=("surfaces/orders-nuxt", "surfaces/operator-kit"),
    ),
)
PDV, GESTOR = SUITES
by_suite = pytest.mark.parametrize("suite", SUITES, ids=[s.name for s in SUITES])


def journeys(root: Path, suite: Suite) -> list[str]:
    """Os caminhos (relativos à raiz) das jornadas da suíte."""
    folder = root / suite.folder
    return sorted(f"{suite.folder}/{p.name}" for p in folder.glob("*.spec.ts") if suite.journey.match(p.name))


def harness_default_filter(root: Path, suite: Suite) -> list[str]:
    """O filtro que o harness dá ao Playwright quando ninguém dá nenhum (`set --` dentro de `if [[ $# -eq 0 ]]`).

    Sem esse bloco o harness passa adiante o que recebe, e sem argumento o Playwright roda a pasta inteira."""
    harness = root / suite.harness
    text = harness.read_text(encoding="utf-8") if harness.is_file() else ""
    block = re.search(r"if \[\[ \$# -eq 0 \]\]; then\n\s*set -- (.+)\n\s*fi", text)
    return shlex.split(block.group(1)) if block else []


def playwright_selects(filters: list[str], path: str) -> bool:
    """A regra do Playwright para filtro de arquivo na linha de comando: sem filtro, tudo; com filtro, basta um casar.

    Cada argumento vira `new RegExp(arg, "gi")` (ou `/corpo/flags`) e é buscado no caminho absoluto do arquivo.
    """
    if not filters:
        return True
    absolute = str(ROOT / path)
    for arg in filters:
        literal = re.fullmatch(r"/(.*)/([gi]*)", arg)
        pattern, flags = (
            (literal.group(1), re.IGNORECASE if "i" in literal.group(2) else 0) if literal else (arg, re.IGNORECASE)
        )
        if re.search(pattern, absolute, flags):
            return True
    return False


def path_filter_matches(path: str, pattern: str) -> bool:
    """O `paths:` do GitHub: `**` atravessa pastas, `*` e `?` não passam de `/` (o `fnmatch` deixaria passar)."""
    regex, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            regex, i = regex + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            regex, i = regex + ".*", i + 2
        elif pattern[i] == "*":
            regex, i = regex + "[^/]*", i + 1
        elif pattern[i] == "?":
            regex, i = regex + "[^/]", i + 1
        else:
            regex, i = regex + re.escape(pattern[i]), i + 1
    return re.fullmatch(regex, path) is not None


def pr_triggers_on(path: str, pull_request: dict | None) -> bool:
    """O PR que muda só `path` dispara o workflow: `paths:` em ordem (`!padrão` exclui o que veio antes) e
    `paths-ignore:` que o casa barra. Sem filtro, todo PR dispara."""
    pull_request = pull_request or {}
    if any(path_filter_matches(path, p) for p in pull_request.get("paths-ignore") or []):
        return False
    paths = pull_request.get("paths")
    if paths is None:
        return True
    hit = False
    for pattern in paths:
        if pattern.startswith("!"):
            hit = hit and not path_filter_matches(path, pattern[1:])
        elif path_filter_matches(path, pattern):
            hit = True
    return hit


def _triggers(workflow: dict) -> dict:
    on = workflow.get("on", workflow.get(True))  # o YAML lê `on:` sem aspas como True
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return dict.fromkeys(on)
    return on or {}


def _harness_args(run: str, harness: str = PDV.harness) -> list[str] | None:
    """Os argumentos que a linha dá ao harness, até o fim do comando; None se a linha não o chama."""
    for line in run.replace("\\\n", " ").splitlines():
        found = re.search(rf"(?:^|\s){re.escape(harness)}(.*)$", line)
        if not found:
            continue
        args: list[str] = []
        for token in shlex.split(found.group(1), comments=True):
            if token in ("|", "||", "&&", ";", "&") or re.match(r"^\d*[<>]", token):
                break
            args.append(token)
        # `${VAR}` vazio (o filtro do disparo manual) não filtra nada na rodada da madrugada nem no PR.
        return [a for a in args if not re.fullmatch(r"\$\{?\w+\}?", a)]
    return None


def runs_in_ci(root: Path, suite: Suite) -> dict[str, list[str]]:
    """Jornada da suíte → workflows que a rodam, pelo harness dela, no PR que a muda e todo dia no `main`."""
    default = harness_default_filter(root, suite)
    found: dict[str, list[str]] = {}
    for wf_path in sorted((root / ".github/workflows").glob("*.y*ml")):
        workflow = yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {}
        on = _triggers(workflow)
        if "schedule" not in on or "pull_request" not in on:
            continue
        pull_request = on.get("pull_request")
        for job in (workflow.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                args = _harness_args(str(step.get("run", "")), suite.harness)
                if args is None:
                    continue
                filters = args or default
                for journey in journeys(root, suite):
                    pr_sees_it = pr_triggers_on(journey, pull_request)
                    if pr_sees_it and playwright_selects(filters, journey):
                        found.setdefault(journey, []).append(wf_path.name)
    return found


@pytest.mark.parametrize(
    ("suite", "smoke", "at_least"), [(PDV, "operador.live.spec.ts", 10), (GESTOR, "j1-pedido-de-hoje.spec.ts", 15)],
    ids=["PDV", "Gestor"],
)
def test_as_jornadas_existem(suite, smoke, at_least):
    """A trava não passa por não achar nada: a pasta tem a primeira jornada e as outras."""
    names = [Path(p).name for p in journeys(ROOT, suite)]
    assert smoke in names
    assert len(names) >= at_least, names


@by_suite
def test_toda_jornada_roda_numa_ci(suite):
    wired = runs_in_ci(ROOT, suite)
    missing = [j for j in journeys(ROOT, suite) if j not in wired and Path(j).name not in suite.not_yet]
    assert not missing, (
        f"jornada do {suite.name} que nenhum workflow roda (no PR que a muda e todo dia no main, pelo "
        f"{suite.harness}): {missing}. Ligue-a num workflow que chame o harness, ou no filtro padrão dele."
    )


@by_suite
def test_a_divida_so_encolhe(suite):
    """Jornada da dívida que já roda, ou que não existe mais, sai da lista."""
    wired = runs_in_ci(ROOT, suite)
    names = {Path(j).name: j for j in journeys(ROOT, suite)}
    stale = [n for n in suite.not_yet if n not in names or names[n] in wired]
    assert not stale, f"tire do not_yet do {suite.name} (já roda na CI ou não existe mais): {stale}"


def test_o_filtro_segue_a_regra_do_playwright():
    """O emulador do filtro casa com o que o Playwright casa: busca sem caixa no caminho, `/corpo/` literal."""
    j3 = f"{PDV.folder}/j3-desconto-com-gerente.live.spec.ts"
    assert playwright_selects([], j3)
    assert playwright_selects(["J3"], j3)
    assert playwright_selects([r"/j[0-9]+-[^/]*\.live"], j3)
    assert not playwright_selects(["operador"], j3)
    assert _harness_args('bash scripts/run_pos_e2e_live.sh ${JOURNEY_ARGS} 2>&1 | tee "$X"') == []
    assert _harness_args("scripts/run_pos_e2e_live.sh j3 | tee x") == ["j3"]
    assert _harness_args("echo nada") is None
    assert _harness_args("bash scripts/run_gestor_operator_live.sh l1 | tee x", GESTOR.harness) == ["l1"]
    assert _harness_args("bash scripts/run_pos_e2e_live.sh l1", GESTOR.harness) is None
    assert harness_default_filter(ROOT / "nao-existe", GESTOR) == []
    spec = f"{PDV.folder}/j3-desconto-com-gerente.live.spec.ts"
    assert not pr_triggers_on(spec, {"paths": ["surfaces/pos-nuxt/**", f"!{PDV.folder}/**"]})
    assert pr_triggers_on(spec, {"paths": ["!surfaces/x/**", "surfaces/pos-nuxt/**"]})
    assert not pr_triggers_on(spec, {"paths-ignore": ["surfaces/pos-nuxt/tests/**"]})
    assert pr_triggers_on(spec, None)
    assert path_filter_matches("surfaces/kds-nuxt/app/pages/index.vue", "surfaces/kds-nuxt/**")
    assert not path_filter_matches("surfaces/kds-nuxt/app/pages/index.vue", "surfaces/kds-nuxt/*")
    assert path_filter_matches("shopman/shop/services/pos.py", "shopman/**/pos*")
    assert not path_filter_matches("shopman/shop/services/x/y.py", "shopman/**/pos*")


@by_suite
def test_o_pr_que_muda_a_pilha_roda_as_jornadas(suite):
    """O PR que muda o que a pilha sobe (o app, a layer, o harness) roda as jornadas, não só o que muda a spec."""
    # A pasta inteira de cada app da pilha: um arquivo na raiz e um fundo, com nome que nenhum padrão estreito acerta.
    stack = tuple(
        f"{app}/{tail}" for app in suite.stack for tail in ("package.json", "zz-qualquer/pasta/funda/arquivo-novo.vue")
    ) + (suite.harness,)
    wired = runs_in_ci(ROOT, suite).values()
    workflows = set().union(*wired) if wired else set()
    assert workflows, f"nenhum workflow roda as jornadas do {suite.name}"
    for name in sorted(workflows):
        on = _triggers(yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8")))
        missing = [f for f in stack if not pr_triggers_on(f, on.get("pull_request"))]
        assert not missing, f"{name}: o PR que muda {missing} não roda as jornadas do {suite.name}"
