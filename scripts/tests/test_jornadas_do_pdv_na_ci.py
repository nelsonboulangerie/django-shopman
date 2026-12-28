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

E rodar não é pular (#5483): a jornada que a CI roda não tem ``test.skip``/``test.fixme`` que
a rodada da CI não satisfaça. Pulo guardado por variável de ambiente passa só se um passo que
roda a jornada dá a variável (o ``env:`` do passo, do job ou do workflow, ou o que o harness
exporta); a rodada (``const inRound = (...r) => (r.includes(X) ? test : test.skip)``, com
``X = process.env.VAR``) passa só se cada chamada nomeia um valor que algum passo dá a ``VAR``.
Pulo sem variável é dívida declarada em ``PULO_DECLARADO``, com a issue, e só encolhe.

Jornada é o que o README da pasta chama assim, pelo nome: ``operador.live.spec.ts`` (a
fumaça J0) e ``j<...><número>-<nome>.live.spec.ts``. Sonda (texto cortado, latência, Pix
vencido, crachá) não é jornada e roda à parte. Sem Django: roda com ``-p no:django``.
"""

from __future__ import annotations

import ast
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
NOT_YET: dict[str, str] = {}

#: Dívida declarada: jornada que a CI roda e que ainda pula sem variável que a CI dê, com a issue. Só encolhe.
PULO_DECLARADO: dict[str, str] = {}

#: Opções do Playwright que levam valor: nem a opção nem o valor são filtro de arquivo.
VALUE_OPTIONS = set(
    "-g --grep --grep-invert --output --project -c --config --reporter -j --workers --retries --timeout "
    "--repeat-each --max-failures --shard --trace".split()
)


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
        takes_value = False
        for token in shlex.split(found.group(1), comments=True):
            if token in ("|", "||", "&&", ";", "&") or re.match(r"^\d*[<>]", token):
                break
            if takes_value:
                takes_value = False
            elif token.startswith("-"):
                takes_value = token in VALUE_OPTIONS
            else:
                args.append(token)
        # `${VAR}` vazio (o filtro do disparo manual) não filtra nada na rodada da madrugada nem no PR.
        return [a for a in args if not re.fullmatch(r"\$\{?\w+\}?", a)]
    return None


def harness_exports(root: Path) -> set[str]:
    """As variáveis que o harness exporta ao Playwright (o valor é da pilha, não do workflow)."""
    return set(re.findall(r"^export (\w+)=", (root / HARNESS).read_text(encoding="utf-8"), re.MULTILINE))


def _runs_on_pr_and_schedule(scope: dict) -> bool:
    """O `if:` do passo ou do job deixa rodar no PR e na madrugada, com os passos de antes verdes.

    Avalia a expressão com o que se sabe nas duas rodadas: `success()`/`always()` verdadeiros,
    `failure()`/`cancelled()` falsos, `inputs.*` vazio (só o disparo manual os preenche) e
    `github.event_name`. Átomo que a trava não conhece conta como não rodar: ela não prova que roda."""
    cond = str(scope.get("if", "true")).strip()
    cond = re.sub(r"^\$\{\{\s*|\s*\}\}$", "", cond)
    for event in ("pull_request", "schedule"):
        expr = cond
        atoms = {r"\bsuccess\(\)": "True", r"\balways\(\)": "True", r"\bfailure\(\)": "False"}
        atoms |= {r"\bcancelled\(\)": "False", r"\binputs\.\w+": "''", r"\bgithub\.event_name\b": repr(event)}
        atoms |= {r"\btrue\b": "True", r"\bfalse\b": "False", r"&&": " and ", r"\|\|": " or ", r"!(?!=)": " not "}
        for atom, value in atoms.items():
            expr = re.sub(atom, value, expr)
        try:
            if not _truth(ast.parse(expr.strip(), mode="eval").body):
                return False
        except (SyntaxError, ValueError):
            return False
    return True


def _truth(node: ast.AST):
    """O valor de uma expressão só de booleano e texto, `and`/`or`/`not` e `==`/`!=` entre textos.

    Outra coisa (número, comparação que o GitHub faria com coerção de tipo) é ValueError: não prova que roda."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (bool, str)):
        return node.value
    if isinstance(node, ast.BoolOp):
        values = [_truth(v) for v in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _truth(node.operand)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
        left, right = _truth(node.left), _truth(node.comparators[0])
        if not (isinstance(left, str) and isinstance(right, str)):
            raise ValueError(ast.dump(node))
        same = left == right
        return same if isinstance(node.ops[0], ast.Eq) else not same
    raise ValueError(ast.dump(node))


def harness_steps(root: Path) -> list[tuple[str, list[str], dict[str, str | None]]]:
    """(workflow, filtro, ambiente) de cada passo que chama o harness num workflow que roda no PR e todo dia.

    O ambiente junta o `env:` do workflow, do job e do passo (valor literal; expressão `${{ }}` vale None, valor
    que só a rodada sabe) e o que o harness exporta (None)."""
    default = harness_default_filter(root)
    exported = dict.fromkeys(harness_exports(root))
    steps = []
    for wf_path in sorted((root / ".github/workflows").glob("*.y*ml")):
        workflow = yaml.safe_load(wf_path.read_text(encoding="utf-8")) or {}
        on = _triggers(workflow)
        if "schedule" not in on or "pull_request" not in on:
            continue
        for job in (workflow.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                args = _harness_args(str(step.get("run", "")))
                if args is None or not (_runs_on_pr_and_schedule(job) and _runs_on_pr_and_schedule(step)):
                    continue
                env: dict[str, str | None] = dict(exported)
                for scope in (workflow, job, step):
                    for name, value in (scope.get("env") or {}).items():
                        env[name] = None if "${{" in str(value) else str(value)
                steps.append((wf_path.name, args or default, env))
    return steps


def runs_in_ci(root: Path) -> dict[str, list[str]]:
    """Jornada → workflows que a rodam no PR que a muda e todo dia no `main`."""
    found: dict[str, list[str]] = {}
    for wf_name, filters, _env in harness_steps(root):
        workflow = yaml.safe_load((root / ".github/workflows" / wf_name).read_text(encoding="utf-8")) or {}
        pull_request = _triggers(workflow).get("pull_request")
        for journey in journeys(root):
            if pr_triggers_on(journey, pull_request) and playwright_selects(filters, journey):
                found.setdefault(journey, []).append(wf_name)
    return found


SKIP_SITE = re.compile(r"\btest(?:\.describe)?\.(?:skip|fixme)\b")
ENV_ALIAS = re.compile(r"\bconst\s+(\w+)\s*=\s*process\.env\.(\w+)")
ROUND_GATE = re.compile(
    r"\bconst\s+(\w+)\s*=\s*\(\.\.\.(\w+)[^)]*\)\s*=>\s*\(\s*\2\.includes\((\w+)\)\s*\?\s*test\s*:\s*test\.skip\s*\)"
)


ABSENT = r"!\s*(?:process\.env\.(\w+)|(\w+))"


def _skips_only_without(rest: str, aliases: dict[str, str]) -> set[str]:
    """As variáveis de `test.skip(!A || !B, ...)`: o único pulo que a CI satisfaz dando as variáveis.

    Qualquer outra forma (sem argumento, título de teste, condição que não é só a falta da variável)
    devolve vazio: a trava não prova que a CI a satisfaz."""
    if not rest.startswith("("):
        return set()
    depth, end = 0, len(rest)
    for i, ch in enumerate(rest):
        depth += ch in "([{"
        depth -= ch in ")]}"
        if (ch == "," and depth == 1) or depth == 0:
            end = i
            break
    cond = rest[1:end].strip()
    if not re.fullmatch(rf"{ABSENT}(?:\s*\|\|\s*{ABSENT})*", cond):
        return set()
    names = set()
    for env, alias in re.findall(ABSENT, cond):
        if not env and alias not in aliases:
            return set()
        names.add(env or aliases[alias])
    return names


def unmet_skips(root: Path, journey: str) -> list[str]:
    """Os pulos da jornada que nenhum passo da CI que a roda satisfaz, cada um com o porquê."""
    text = re.sub(r"^[ \t]*//.*$", "", (root / journey).read_text(encoding="utf-8"), flags=re.MULTILINE)
    aliases = dict(ENV_ALIAS.findall(text))
    steps = [env for _wf, filters, env in harness_steps(root) if playwright_selects(filters, journey)]
    unmet = []
    gates = {m.start(): m for m in ROUND_GATE.finditer(text)}
    for site in SKIP_SITE.finditer(text):
        gate = next((g for g in gates.values() if g.start() <= site.start() < g.end()), None)
        if gate:
            name, var = gate.group(1), aliases.get(gate.group(3), "")
            given = {env.get(var) for env in steps if env.get(var)}
            for call in re.finditer(rf"\b{name}\(([^)]*)\)", text):
                if call.start() == gate.start() + gate.group(0).index(name):
                    continue
                rounds = set(re.findall(r"[\"']([^\"']+)[\"']", call.group(1)))
                if not var or not rounds & given:
                    line = text.count("\n", 0, call.start()) + 1
                    unmet.append(
                        f"linha {line}: a rodada {sorted(rounds)} pede {var}, e a CI dá {sorted(given) or 'nada'}"
                    )
            continue
        needed = _skips_only_without(text[site.end() :].lstrip(), aliases)
        line = text.count("\n", 0, site.start()) + 1
        if not needed:
            unmet.append(f"linha {line}: pula sem ser só pela falta de uma variável que a CI possa dar")
        elif not any(all(v in env for v in needed) for env in steps):
            unmet.append(f"linha {line}: pula sem {sorted(needed)}, que nenhum passo da CI que a roda dá")
    return unmet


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


SONDA_DE_TEXTO_CORTADO = f"{JOURNEYS_DIR}/copy-overflow.live.spec.ts"


def test_a_sonda_de_texto_cortado_roda_numa_ci():
    """DEV-2026-1417 (#5489): a sonda viva de texto cortado não é jornada, mas apodreceu do mesmo jeito sem CI
    que a rodasse (entrava com senha de fora e montava a encomenda pelos diálogos de antes do assistente). Ela
    vale no Linux, onde o balcão corta o que o Mac não corta (#5487): roda no PR que a muda e todo dia no main."""
    workflows = [
        wf_name
        for wf_name, filters, _env in harness_steps(ROOT)
        if playwright_selects(filters, SONDA_DE_TEXTO_CORTADO)
        and pr_triggers_on(
            SONDA_DE_TEXTO_CORTADO,
            _triggers(yaml.safe_load((ROOT / ".github/workflows" / wf_name).read_text(encoding="utf-8")) or {}).get(
                "pull_request"
            ),
        )
    ]
    assert workflows, (
        f"nenhum workflow roda {SONDA_DE_TEXTO_CORTADO} pelo {HARNESS} no PR que a muda e todo dia no main: "
        "ligue-a num passo de .github/workflows/pdv-journeys.yml com o filtro copy-overflow."
    )


def test_a_divida_so_encolhe():
    """Jornada da dívida que já roda, ou que não existe mais, sai da lista."""
    wired = runs_in_ci(ROOT)
    names = {Path(j).name: j for j in journeys(ROOT)}
    stale = [n for n in NOT_YET if n not in names or names[n] in wired]
    assert not stale, f"tire de NOT_YET (já roda na CI ou não existe mais): {stale}"


def test_nenhuma_jornada_pula_na_ci():
    """Jornada que a CI roda não pula: o pulo guardado por variável tem a variável (e a rodada, o valor) num passo que a roda."""
    wired = runs_in_ci(ROOT)
    unmet = {
        Path(j).name: reasons
        for j in journeys(ROOT)
        if j in wired and Path(j).name not in PULO_DECLARADO and (reasons := unmet_skips(ROOT, j))
    }
    assert not unmet, (
        f"jornada do PDV que pula na rodada da CI: {unmet}. Um teste que pula não protege o balcão: "
        "prepare o estado na jornada, dê a variável ou a rodada no passo do workflow, ou declare em PULO_DECLARADO com a issue."
    )


def test_o_pulo_declarado_so_encolhe():
    """Jornada do PULO_DECLARADO que já não pula na CI, ou que não existe mais, sai da lista."""
    names = {Path(j).name: j for j in journeys(ROOT)}
    stale = [n for n in PULO_DECLARADO if n not in names or not unmet_skips(ROOT, names[n])]
    assert not stale, f"tire de PULO_DECLARADO (já não pula na CI ou não existe mais): {stale}"


def test_a_trava_do_pulo_le_os_tres_jeitos(tmp_path):
    """O leitor de pulo acha o pulo sem variável, o guardado por variável e a rodada, e aceita o que a CI dá."""
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / "scripts").mkdir()
    (tmp_path / JOURNEYS_DIR).mkdir(parents=True)
    (tmp_path / HARNESS).write_text(
        'export PDV_LIVE_URL="x"\nif [[ $# -eq 0 ]]; then\n  set -- "/j[0-9]+-[^/]*\\.live"\nfi\n', encoding="utf-8"
    )
    step = {"run": f"bash {HARNESS}", "env": {"PDV_LIVE_J6_PIX": "pago"}}
    workflow = {"on": {"pull_request": None, "schedule": [{"cron": "5 7 * * *"}]}, "jobs": {"j": {"steps": [step]}}}
    (tmp_path / ".github/workflows/w.yml").write_text(yaml.safe_dump(workflow), encoding="utf-8")
    spec = tmp_path / JOURNEYS_DIR / "j1-x.live.spec.ts"
    journey = f"{JOURNEYS_DIR}/j1-x.live.spec.ts"

    spec.write_text('test.skip(!process.env.PDV_LIVE_USER, "a mão");\n', encoding="utf-8")
    assert unmet_skips(tmp_path, journey)
    spec.write_text('test.skip(!process.env.PDV_LIVE_URL, "a pilha");\n', encoding="utf-8")
    assert not unmet_skips(tmp_path, journey)
    spec.write_text('test("a", () => { test.skip(true, "sem motivo"); });\n', encoding="utf-8")
    assert unmet_skips(tmp_path, journey)
    rounds = (
        'const PIX_ROUND = process.env.PDV_LIVE_J6_PIX || "";\n'
        "const inRound = (...rounds: string[]) => (rounds.includes(PIX_ROUND) ? test : test.skip);\n"
        'inRound("pago")("a", async () => {});\n'
    )
    spec.write_text(rounds, encoding="utf-8")
    assert not unmet_skips(tmp_path, journey)
    spec.write_text(rounds + 'inRound("nao-chega")("b", async () => {});\n', encoding="utf-8")
    assert unmet_skips(tmp_path, journey) == [
        "linha 4: a rodada ['nao-chega'] pede PDV_LIVE_J6_PIX, e a CI dá ['pago']"
    ]
    spec.write_text("// test.skip num comentário não é pulo\n", encoding="utf-8")
    assert not unmet_skips(tmp_path, journey)
    # Só a FALTA da variável é pulo que a CI satisfaz dando-a; condição que segue verdadeira com ela, não.
    spec.write_text('test.skip(process.env.PDV_LIVE_URL === process.env.PDV_LIVE_URL, "sempre");\n', encoding="utf-8")
    assert unmet_skips(tmp_path, journey)
    spec.write_text(
        'const U = process.env.PDV_LIVE_URL || "";\ntest.skip(!U || !process.env.PDV_LIVE_URL, "pilha");\n',
        encoding="utf-8",
    )
    assert not unmet_skips(tmp_path, journey)
    spec.write_text('test.skip("um teste pulado", async () => {});\n', encoding="utf-8")
    assert unmet_skips(tmp_path, journey)
    # Passo com `if:` falso por escrito nunca roda: a variável dele não vale.
    off = {**step, "if": False, "env": {"PDV_LIVE_USER": "x"}}
    workflow["jobs"]["j"]["steps"] = [off]
    (tmp_path / ".github/workflows/w.yml").write_text(yaml.safe_dump(workflow), encoding="utf-8")
    spec.write_text('test.skip(!process.env.PDV_LIVE_USER, "a mão");\n', encoding="utf-8")
    assert journey not in runs_in_ci(tmp_path)
    for cond in (
        "${{ false && true }}",
        "1 == 2",
        "github.event_name == 'workflow_dispatch'",
        "hashFiles('x') != ''",
        "inputs.args != 0",
    ):
        workflow["jobs"]["j"]["steps"] = [{**off, "if": cond}]
        (tmp_path / ".github/workflows/w.yml").write_text(yaml.safe_dump(workflow), encoding="utf-8")
        assert journey not in runs_in_ci(tmp_path), cond
    workflow["jobs"]["j"]["steps"] = [{**off, "if": "(success() || failure()) && inputs.args == ''"}]
    (tmp_path / ".github/workflows/w.yml").write_text(yaml.safe_dump(workflow), encoding="utf-8")
    assert not unmet_skips(tmp_path, journey)
    spec.write_text('test.skip (!process.env.PDV_LIVE_USER, "espaço antes do parêntese");\n', encoding="utf-8")
    assert not unmet_skips(tmp_path, journey)
    workflow["jobs"]["j"]["steps"] = [{**off, "if": "${{ false }}"}, step]
    (tmp_path / ".github/workflows/w.yml").write_text(yaml.safe_dump(workflow), encoding="utf-8")
    assert unmet_skips(tmp_path, journey)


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
    assert _harness_args('bash scripts/run_pos_e2e_live.sh j6-receber --grep "Pix no saldo" --output r 2>&1') == [
        "j6-receber"
    ]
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
    """O PR que muda o que a pilha sobe (o PDV, a Cozinha, a Produção, a layer, o harness) roda as jornadas, não só o que muda a spec."""
    # A pasta inteira de cada app da pilha: um arquivo na raiz e um fundo, com nome que nenhum padrão estreito acerta.
    stack = tuple(
        f"surfaces/{app}/{tail}"
        for app in ("pos-nuxt", "kds-nuxt", "production-nuxt", "operator-kit")
        for tail in ("package.json", "zz-qualquer/pasta/funda/arquivo-novo.vue")
    ) + (HARNESS,)
    workflows = set().union(*runs_in_ci(ROOT).values())
    assert workflows, "nenhum workflow roda as jornadas do PDV"
    for name in sorted(workflows):
        on = _triggers(yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8")))
        missing = [f for f in stack if not pr_triggers_on(f, on.get("pull_request"))]
        assert not missing, f"{name}: o PR que muda {missing} não roda as jornadas do PDV"


PDV_JOURNEYS = ".github/workflows/pdv-journeys.yml"


def _pdv_jobs() -> dict[str, dict]:
    return yaml.safe_load((ROOT / PDV_JOURNEYS).read_text(encoding="utf-8"))["jobs"]


def _harness_jobs() -> dict[str, list[dict]]:
    """Trabalho do Jornadas do PDV → os passos dele que sobem a pilha, na ordem."""
    found = {
        name: [s for s in job.get("steps") or [] if _harness_args(str(s.get("run", ""))) is not None]
        for name, job in _pdv_jobs().items()
    }
    return {name: steps for name, steps in found.items() if steps}


def test_as_jornadas_rodam_em_metades_paralelas():
    """DEV-2026-1796: num trabalho só, as três pilhas em série levavam de 43 a 54 min. Nenhuma metade espera a outra."""
    halves = _harness_jobs()
    assert len(halves) >= 2, f"{PDV_JOURNEYS}: as pilhas voltaram a rodar em série num trabalho só: {sorted(halves)}"
    waiting = {name: _pdv_jobs()[name]["needs"] for name in halves if _pdv_jobs()[name].get("needs")}
    assert not waiting, f"{PDV_JOURNEYS}: metade que espera outro trabalho não roda em paralelo: {waiting}"


def test_cada_metade_compila_a_propria_pilha():
    """O build não passa de uma máquina para outra: o primeiro passo de cada metade que sobe a pilha compila."""
    for name, steps in _harness_jobs().items():
        env = {**(_pdv_jobs()[name].get("env") or {}), **(steps[0].get("env") or {})}
        assert "PDV_LIVE_SKIP_BUILD" not in env, (
            f"{PDV_JOURNEYS}, {name}: {steps[0]['name']!r} é o primeiro a subir a pilha e pula o build: não há .output."
        )


def test_cada_metade_guarda_o_proprio_artefato():
    """Dois trabalhos com o mesmo nome de artefato: o segundo a terminar falha no envio e perde as capturas."""
    names = []
    for job in _harness_jobs():
        uploads = [
            s for s in _pdv_jobs()[job]["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact@")
        ]
        assert uploads, f"{PDV_JOURNEYS}, {job}: não guarda as capturas e os logs"
        names += [s["with"]["name"] for s in uploads]
    assert len(names) == len(set(names)), f"{PDV_JOURNEYS}: artefatos com o mesmo nome: {names}"


def test_um_trabalho_so_avisa_pelas_metades():
    """A madrugada abre uma issue só, por um trabalho que espera todas as metades e roda mesmo se uma foi cortada."""
    writers = {
        name: job
        for name, job in _pdv_jobs().items()
        if any(re.search(r"gh issue (create|comment|close)", str(s.get("run", ""))) for s in job.get("steps") or [])
    }
    assert len(writers) == 1, f"{PDV_JOURNEYS}: a issue da madrugada sai de {sorted(writers)}, e tem de sair de um só"
    [(name, job)] = writers.items()
    assert set(_harness_jobs()) <= set(job.get("needs") or []), f"{PDV_JOURNEYS}, {name}: não espera todas as metades"
    assert job.get("if") == "always() && github.event_name == 'schedule'", f"{PDV_JOURNEYS}, {name}: {job.get('if')!r}"
