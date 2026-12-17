"""DEV-2026-1410: toda jornada do PDV roda numa CI.

As jornadas de operador do PDV (``surfaces/pos-nuxt/tests/e2e-live``) nasceram e cresceram
sem workflow que as rodasse: a J4 da Cozinha achou a comanda trocada no envio, e uma
regressão assim entraria sem ninguém ver. Esta trava lê os workflows e reprova a jornada
que nenhum deles roda.

"Roda" quer dizer as três coisas juntas:

- um passo de um job chama o harness ``scripts/run_pos_e2e_live.sh`` (a pilha de verdade);
- o filtro que o passo dá ao Playwright, ou o filtro padrão do harness quando não dá
  nenhum, seleciona o arquivo da jornada, com a regra do Playwright para filtro de arquivo
  na linha de comando (cada argumento é uma expressão regular, sem caixa, buscada no
  caminho do arquivo);
- o workflow roda no PR que muda a jornada (``pull_request`` cujo ``paths:`` a pega, ou
  sem ``paths:``) e todo dia no ``main`` (``schedule``).

Jornada é o que o README da pasta chama assim, pelo nome: ``operador.live.spec.ts`` (a
fumaça J0) e ``j<...><número>-<nome>.live.spec.ts``. Sonda (texto cortado, latência, Pix
vencido, crachá) não é jornada e roda à parte. Sem Django: roda com ``-p no:django``.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import yaml

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-225).
EXERCISES = (
    ".github/workflows/*.y*ml",
    "scripts/run_pos_e2e_live.sh",
    "surfaces/pos-nuxt/tests/e2e-live/*.live.spec.ts",
)

ROOT = Path(__file__).resolve().parents[2]
HARNESS = "scripts/run_pos_e2e_live.sh"
JOURNEYS_DIR = "surfaces/pos-nuxt/tests/e2e-live"
JOURNEY_NAME = re.compile(r"^(?:operador|j[a-z]*\d+-.+)\.live\.spec\.ts$")

#: Dívida declarada: jornada que a CI ainda não roda, com a issue que a liga. Só encolhe.
NOT_YET = {
    "jp5-pedido-a-producao.live.spec.ts": "#5481: pede a Produção na pilha, e o harness não a sobe",
}


def journeys(root: Path) -> list[str]:
    """Os caminhos (relativos à raiz) das jornadas do PDV."""
    folder = root / JOURNEYS_DIR
    return sorted(f"{JOURNEYS_DIR}/{p.name}" for p in folder.glob("*.live.spec.ts") if JOURNEY_NAME.match(p.name))


def harness_default_filter(root: Path) -> list[str]:
    """O filtro que o harness dá ao Playwright quando ninguém dá nenhum (`set --` dentro de `if [[ $# -eq 0 ]]`)."""
    text = (root / HARNESS).read_text(encoding="utf-8")
    block = re.search(r"if \[\[ \$# -eq 0 \]\]; then\n\s*set -- (.+)\n\s*fi", text)
    assert block, f"{HARNESS}: o filtro padrão das jornadas (`set -- ...` sem argumento) sumiu"
    return shlex.split(block.group(1))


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


def _harness_args(run: str) -> list[str] | None:
    """Os argumentos que a linha dá ao harness, até o fim do comando; None se a linha não o chama."""
    for line in run.replace("\\\n", " ").splitlines():
        found = re.search(rf"(?:^|\s){re.escape(HARNESS)}(.*)$", line)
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


def runs_in_ci(root: Path) -> dict[str, list[str]]:
    """Jornada → workflows que a rodam no PR que a muda e todo dia no `main`."""
    default = harness_default_filter(root)
    found: dict[str, list[str]] = {}
    for wf_path in sorted((root / ".github/workflows").glob("*.y*ml")):
        workflow = yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {}
        on = _triggers(workflow)
        if "schedule" not in on or "pull_request" not in on:
            continue
        pull_request = on.get("pull_request")
        for job in (workflow.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                args = _harness_args(str(step.get("run", "")))
                if args is None:
                    continue
                filters = args or default
                for journey in journeys(root):
                    pr_sees_it = pr_triggers_on(journey, pull_request)
                    if pr_sees_it and playwright_selects(filters, journey):
                        found.setdefault(journey, []).append(wf_path.name)
    return found


def test_as_jornadas_existem():
    """A trava não passa por não achar nada: a pasta tem a fumaça e as jornadas."""
    names = [Path(p).name for p in journeys(ROOT)]
    assert "operador.live.spec.ts" in names
    assert len(names) >= 10, names


def test_toda_jornada_do_pdv_roda_numa_ci():
    wired = runs_in_ci(ROOT)
    missing = [j for j in journeys(ROOT) if j not in wired and Path(j).name not in NOT_YET]
    assert not missing, (
        "jornada do PDV que nenhum workflow roda (no PR que a muda e todo dia no main, pelo "
        f"{HARNESS}): {missing}. Ligue-a em .github/workflows/pdv-journeys.yml ou no filtro padrão do harness."
    )


def test_a_divida_so_encolhe():
    """Jornada da dívida que já roda, ou que não existe mais, sai da lista."""
    wired = runs_in_ci(ROOT)
    names = {Path(j).name: j for j in journeys(ROOT)}
    stale = [n for n in NOT_YET if n not in names or names[n] in wired]
    assert not stale, f"tire de NOT_YET (já roda na CI ou não existe mais): {stale}"


def test_o_filtro_segue_a_regra_do_playwright():
    """O emulador do filtro casa com o que o Playwright casa: busca sem caixa no caminho, `/corpo/` literal."""
    j3 = f"{JOURNEYS_DIR}/j3-desconto-com-gerente.live.spec.ts"
    assert playwright_selects([], j3)
    assert playwright_selects(["J3"], j3)
    assert playwright_selects([r"/j[0-9]+-[^/]*\.live"], j3)
    assert not playwright_selects(["operador"], j3)
    assert _harness_args('bash scripts/run_pos_e2e_live.sh ${JOURNEY_ARGS} 2>&1 | tee "$X"') == []
    assert _harness_args("scripts/run_pos_e2e_live.sh j3 | tee x") == ["j3"]
    assert _harness_args("echo nada") is None
    spec = f"{JOURNEYS_DIR}/j3-desconto-com-gerente.live.spec.ts"
    assert not pr_triggers_on(spec, {"paths": ["surfaces/pos-nuxt/**", f"!{JOURNEYS_DIR}/**"]})
    assert pr_triggers_on(spec, {"paths": ["!surfaces/x/**", "surfaces/pos-nuxt/**"]})
    assert not pr_triggers_on(spec, {"paths-ignore": ["surfaces/pos-nuxt/tests/**"]})
    assert pr_triggers_on(spec, None)
    assert path_filter_matches("surfaces/kds-nuxt/app/pages/index.vue", "surfaces/kds-nuxt/**")
    assert not path_filter_matches("surfaces/kds-nuxt/app/pages/index.vue", "surfaces/kds-nuxt/*")
    assert path_filter_matches("shopman/shop/services/pos.py", "shopman/**/pos*")
    assert not path_filter_matches("shopman/shop/services/x/y.py", "shopman/**/pos*")


def test_o_pr_que_muda_a_pilha_roda_as_jornadas():
    """O PR que muda o que a pilha sobe (o PDV, a Cozinha, a layer, o harness) roda as jornadas, não só o que muda a spec."""
    # A pasta inteira de cada app da pilha: um arquivo na raiz e um fundo, com nome que nenhum padrão estreito acerta.
    stack = tuple(
        f"surfaces/{app}/{tail}"
        for app in ("pos-nuxt", "kds-nuxt", "operator-kit")
        for tail in ("package.json", "zz-qualquer/pasta/funda/arquivo-novo.vue")
    ) + (HARNESS,)
    workflows = set().union(*runs_in_ci(ROOT).values())
    assert workflows, "nenhum workflow roda as jornadas do PDV"
    for name in sorted(workflows):
        on = _triggers(yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8")))
        missing = [f for f in stack if not pr_triggers_on(f, on.get("pull_request"))]
        assert not missing, f"{name}: o PR que muda {missing} não roda as jornadas do PDV"
