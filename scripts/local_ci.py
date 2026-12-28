#!/usr/bin/env python3
"""CI local-first: o que a CI vai reprovar, visto ANTES do push.

Plano DEV-2026-098 (docs/plans/CI-DX-LOCAL-FIRST-PLAN.md). Quatro níveis, a
mesma classificação de escopo da CI (``scripts/ci_scope.py``) e os mesmos
comandos dos workflows, lidos do YAML, sem lista copiada:

``fast``       a cada edição: origem dos imports, ruff nos arquivos tocados,
               colisão de número de migração, os testes do que mudou e o unit
               dos apps Nuxt tocados.
``impact``     paridade com o PR: tudo o que o ``pull_request`` roda para este
               diff (jobs "Quality + deploy contract", "Gate da meia-correção",
               "Versões das superfícies", "Contrato canônico", Admin/Unfold,
               ``test-cores``/``test-storefront``/``test-counter-agent`` e o leve
               de cada app tocado).
``preflight``  antes de promover o PR: ``impact`` + o pesado da fila que este
               diff alcança (shop/backstage por domínio, as fases de navegador
               dos apps tocados, os testes que leem o repositório inteiro ou a
               documentação). Diff só de ferramenta de CI (``QUEUE_NEUTRAL``)
               não paga as suítes da fila, que não mudam de resultado com ele:
               prova só que a invocação resolve (``make -n``) e deixa a fila
               rodá-las. Grava a evidência que ``ready`` exige.
``full``       ``make ci-local``: tudo o que é executável nesta máquina, como
               se o diff fosse de infraestrutura.

Vagas da máquina: ``preflight``/``full`` disputam as vagas ``cpu`` (2 nesta
máquina); ``fast``/``impact`` têm a vaga ``quick`` própria, com metade dos
workers, para a iteração não esperar atrás de um passo de 17 min. A evidência
separa a espera por vaga (``wait_seconds``) da execução (``seconds``).

O que só a CI executa (retrato de pixel preso ao navegador da CI, PostgreSQL +
Redis reais, imagem Docker, E2E da loja, Browser QA, cobertura agregada) sai
listado como ``remoto`` — nunca como verde.

Garantias que a CI não pode dar e esta ferramenta dá:

* **origem dos imports** — numa worktree, a ``.venv`` da raiz resolve
  ``shopman.*`` para a árvore principal; o executor põe a worktree no
  ``PYTHONPATH`` e reprova se qualquer pacote vier de fora dela;
* **isolamento** — ``DATABASE_URL``/``REDIS_URL`` vazios (SQLite em memória por
  worker, como no job de testes da CI); portas e navegador sob trava global;
* **CPU** — trava de máquina (``flock``) com N vagas e ``-n`` por vaga, para
  duas worktrees não brigarem por 8 núcleos;
* **evidência pelo conteúdo** — a chave é o hash da ÁRVORE testada (inclui o
  que ainda não foi commitado). Depois do commit, ``HEAD^{tree}`` bate com ela;
  qualquer byte a mais invalida.

    python3 scripts/local_ci.py plan
    python3 scripts/local_ci.py run fast|impact|preflight|full
    python3 scripts/local_ci.py ready <PR> [--sem-preflight "motivo"]
    python3 scripts/local_ci.py evidence <commit|tree>
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import datetime as dt
import fcntl
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Collection
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import NamedTuple

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import check_commitments  # noqa: E402  (os registros derivados: a mesma função do escopo da T3)
import revisor  # noqa: E402  (a T4: o mesmo cheque da fila)
from ci_scope import classify, is_doc  # noqa: E402  (a MESMA classificação da CI)

LEVELS = ("fast", "impact", "preflight", "full")
#: Níveis que contam como evidência para promover o PR.
PROMOTABLE = {"preflight", "full"}
QUICK_LEVELS = {"fast", "impact"}  # vaga própria ("quick"), fora da disputa do preflight


# ── Ambiente ──────────────────────────────────────────────────────────────


def git(*args: str, cwd: Path | None = None, env: dict | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def repo_root() -> Path:
    return Path(git("rev-parse", "--show-toplevel"))


def main_root(root: Path) -> Path:
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=root))
    return common.parent


def venv_python(root: Path) -> Path:
    for candidate in (root / ".venv/bin/python", main_root(root) / ".venv/bin/python"):
        if candidate.exists():
            return candidate
    raise SystemExit("Sem .venv nesta worktree nem na raiz: rode `make install` no checkout principal.")


def package_paths(root: Path) -> list[Path]:
    return sorted(p for p in (root / "packages").iterdir() if (p / "pyproject.toml").exists())


def state_dir() -> Path:
    base = Path(os.environ.get("SHOPMAN_LOCAL_CI_HOME") or Path.home() / "Library/Caches/shopman-local-ci")
    (base / "evidence").mkdir(parents=True, exist_ok=True)
    (base / "locks").mkdir(parents=True, exist_ok=True)
    return base


def machine_budget() -> tuple[int, int]:
    """(vagas, workers por vaga). 8 núcleos e 8 GB → 2 vagas de 4."""
    cpus = os.cpu_count() or 4
    try:
        mem_gb = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout) // 2**30
    except ValueError:
        mem_gb = 8
    slots = int(os.environ.get("SHOPMAN_LOCAL_CI_SLOTS") or max(1, min(cpus // 4, mem_gb // 4)))
    workers = int(os.environ.get("SHOPMAN_LOCAL_CI_WORKERS") or max(1, cpus // slots))
    return slots, workers


@contextlib.contextmanager
def machine_slot(kind: str, slots: int):
    """Vaga de máquina compartilhada por TODAS as worktrees (``flock``)."""
    if kind == "none":
        yield {"seconds": 0.0}
        return
    locks = state_dir() / "locks"
    count = slots if kind == "cpu" else 1
    handles = [open(locks / f"{kind}-{i}.lock", "w") for i in range(count)]
    wait = {"seconds": 0.0}
    try:
        waited = time.monotonic()
        announced = False
        while True:
            for handle in handles:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                wait["seconds"] = round(time.monotonic() - waited, 1)
                if announced:
                    print(f"   vaga {kind} liberada após {wait['seconds']:.0f}s", flush=True)
                handle.write(f"{os.getpid()} {repo_root()}\n")
                handle.flush()
                try:
                    yield wait
                finally:
                    fcntl.flock(handle, fcntl.LOCK_UN)
                return
            if not announced:
                print(f"   ⏳ esperando vaga {kind} (outras worktrees usando a máquina)", flush=True)
                announced = True
            time.sleep(2)
    finally:
        for handle in handles:
            handle.close()


# ── O que mudou ───────────────────────────────────────────────────────────


@dataclass
class Diff:
    base_ref: str
    merge_base: str
    files: list[str]
    deleted: list[str]
    tree: str
    status: dict[str, str] = field(default_factory=dict)  # `A`/`M`/`D` por arquivo (`--name-status`)


def working_tree_hash(root: Path) -> str:
    """Hash da árvore como ela está no disco (tracked + não ignorados).

    Índice temporário: não toca o índice, o stash nem refs de ninguém.
    """
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git("read-tree", "HEAD", cwd=root, env=env)
        git("add", "-A", ".", cwd=root, env=env)
        return git("write-tree", cwd=root, env=env)


def compute_diff(root: Path, base_ref: str) -> Diff:
    merge_base = git("merge-base", "HEAD", base_ref, cwd=root)
    files: set[str] = set()
    deleted: set[str] = set()
    gesto: dict[str, str] = {}
    # Contra a base comum, incluindo o que ainda não foi commitado.
    for line in git("diff", "--name-status", "-M", merge_base, cwd=root).splitlines():
        status, *paths = line.split("\t")
        files.update(paths)  # renomeação: os DOIS lados
        gesto[paths[0]] = "D" if status[0] in "DR" else status[0]
        if status[0] == "R":
            gesto[paths[1]] = "A"
        if status.startswith("D"):
            deleted.update(paths)
        if status.startswith("R"):
            deleted.add(paths[0])
    novos = git("ls-files", "--others", "--exclude-standard", cwd=root).splitlines()
    files.update(novos)
    gesto.update((f, "A") for f in novos if f)
    return Diff(base_ref, merge_base, sorted(f for f in files if f), sorted(deleted), working_tree_hash(root), gesto)


# ── Passos ────────────────────────────────────────────────────────────────


@dataclass
class Step:
    name: str
    cmd: str
    cwd: str = "."
    slot: str = "none"  # none | cpu | browser
    env: dict = field(default_factory=dict)
    origin: str = ""  # de onde veio (workflow/job ou regra local)


@dataclass
class Plan:
    level: str
    scope: dict
    steps: list[Step]
    remote: list[str]
    notes: list[str]


def load_workflow(root: Path, name: str) -> dict:
    import yaml  # só existe na .venv; o executor roda nela (ver main)

    return yaml.safe_load((root / ".github/workflows" / name).read_text())


SKIP_STEP_NAMES = {"Create virtualenv", "Install dependencies"}


def mirror_job(root: Path, py: Path, workflow: str, job_id: str, remote: list[str]) -> list[Step]:
    """Os passos ``run:`` do job, como a CI os escreve, adaptados à máquina.

    Adaptação mínima e declarada: ``.venv/bin/`` e ``python`` viram a .venv
    canônica; ``make`` recebe ``PYTHON=``; ``pip install`` some (a .venv já
    tem); ``$GITHUB_STEP_SUMMARY`` vai para /dev/null. Passo com ``if:`` de
    evento ou expressão ``${{ }}`` não é imitável aqui e sai como remoto.
    """
    doc = load_workflow(root, workflow)
    job = doc["jobs"][job_id]
    job_name = job.get("name", job_id)
    # Como o Actions: workflow → job → passo, o mais interno vence.
    inherited = {k: str(v) for k, v in {**(doc.get("env") or {}), **(job.get("env") or {})}.items()}
    inherited = {k: v for k, v in inherited.items() if "${{" not in v}
    venv_bin = py.parent
    steps: list[Step] = []
    for raw in job.get("steps", []):
        run = raw.get("run")
        name = raw.get("name") or (run.splitlines()[0][:60] if run else raw.get("uses", "?"))
        if not run or name in SKIP_STEP_NAMES:
            continue
        env = {**inherited, **{k: str(v) for k, v in (raw.get("env") or {}).items()}}
        cond = str(raw.get("if", ""))
        if "${{" in run or any("${{" in v for v in env.values()) or (cond and "always()" not in cond):
            remote.append(f"{job_name} › {name} (depende do evento/contexto da CI)")
            continue
        if any(v.startswith(("postgres://", "redis://")) for v in env.values()):
            remote.append(f"{job_name} › {name} (PostgreSQL/Redis reais)")
            continue
        lines = []
        for line in run.splitlines():
            if re.search(r"\bpip install\b", line):
                continue
            # `fetch --depth` numa clonagem COMPLETA a deixa rasa — e o .git é
            # o mesmo de todas as worktrees. Busca inteira, que é inofensiva.
            line = re.sub(r"\s--depth[= ]\d+", "", line)
            line = line.replace(".venv/bin/", f"{venv_bin}/")
            line = re.sub(r"(^|\s|&&\s*)python3?\s", lambda m: f"{m.group(1)}{py} ", line)
            line = re.sub(r"(^|\s)make\s", lambda m: f"{m.group(1)}make PYTHON={py} ", line)
            lines.append(line)
        cmd = "set -eo pipefail\n" + "\n".join(lines)
        slot = "cpu" if "pytest" in cmd or "make " in cmd else "none"
        steps.append(Step(f"{job_name} › {name}", cmd, slot=slot, env=env, origin=f"{workflow}#{job_id}"))
    return steps


def surface_matrix(root: Path, heavy: bool, surfaces: str) -> list[dict]:
    env = {**os.environ, "CI_HEAVY": "true" if heavy else "false", "CI_SURFACES": surfaces}
    out = subprocess.run(
        ["node", "scripts/surface_contract.mjs", "matrix", "quality"],
        cwd=root, env=env, check=True, capture_output=True, text=True,
    ).stdout
    return json.loads(out)["include"]


LIGHT_PHASES = ("unit", "component", "lint", "typecheck")
BROWSER_PHASES = ("geometry", "browser", "a11y", "security", "visual", "browserSuite")


#: Carimbo que o ``npm ci`` do local_ci grava: o sha256 do lock que ele instalou.
LOCK_STAMP = ".shopman-lock-sha256"


def deps_current(app_dir: Path) -> bool:
    """``node_modules`` instalado a partir DESTE ``package-lock.json``?"""
    try:
        stamp = (app_dir / "node_modules" / LOCK_STAMP).read_text().strip()
        return stamp == hashlib.sha256((app_dir / "package-lock.json").read_bytes()).hexdigest()
    except OSError:
        return False


def pinned_visual(root: Path, app_id: str) -> str:
    """O runner do retrato de pixel do app (`visualRunner`): só nele o retrato vale. Vazio: o visual roda em qualquer máquina."""
    contract = root / "surfaces" / "contracts.json"
    surfaces = json.loads(contract.read_text(encoding="utf-8"))["surfaces"] if contract.exists() else {}
    return surfaces.get(app_id, {}).get("visualRunner", "")


def surface_steps(
    root: Path, entries: list[dict], phases: tuple[str, ...], remote: list[str],
    touched: set[str], install: bool,
) -> list[Step]:
    """Fases do contrato para cada app da matriz.

    App que o diff TOCOU e não tem ``node_modules`` ganha ``npm ci`` (como na
    CI); app que só entrou por escopo incerto (diff de infraestrutura) e não
    tem dependências instaladas fica para a CI, declarado. ``install=True``
    (``full``) instala todos.
    """
    steps: list[Step] = []
    skipped: list[str] = []
    installed: set[str] = set()
    browsers: set[str] = set()

    def npm_ci(directory: str) -> None:
        if directory in installed or deps_current(root / "surfaces" / directory):
            return
        installed.add(directory)
        steps.append(Step(
            f"{directory} › npm ci",
            f"npm ci --no-audit --no-fund && shasum -a 256 package-lock.json | cut -d' ' -f1 > node_modules/{LOCK_STAMP}",
            cwd=f"surfaces/{directory}", slot="cpu", origin="surfaces-gate.yml#quality",
        ))

    for e in entries:
        if e.get("skip"):
            continue
        app_dir = root / "surfaces" / e["dir"]
        if not deps_current(app_dir) and e["dir"] not in installed:
            # Sem node_modules e fora do diff: fica para a CI. COM node_modules mas de
            # outro lock (main trazido, bump), reinstala: testar contra dependência
            # velha dava verde e vermelho falsos (28/11, #3690).
            if not (app_dir / "node_modules").exists() and not (install or e["dir"] in touched):
                skipped.append(e["dir"])
                continue
            if e.get("install_layer") and e["dir"] != "operator-kit":
                npm_ci("operator-kit")
            npm_ci(e["dir"])
        first = len(steps)
        # `concurrentPhases` (contracts.json) NÃO vale aqui: cada fase é um passo, em
        # série. Na fila elas rodam juntas para encurtar o relógio de um runner só
        # delas; nesta máquina (8 GB, dividida com o preflight de outras sessões) as
        # duas `nuxt build` + Chromium juntas estouravam os 240 s do webServer do PDV
        # (#3804: 3 reprovações em 30/11, 2 no #3809; o PDV sozinho passa em 2,7 min).
        # O resultado é o mesmo: a fase é a mesma, só não disputa memória com a irmã.
        for phase in phases:
            enabled = {
                "unit": True, "lint": True, "typecheck": True,
                "component": e.get("component"),
                "geometry": e.get("geometry"),
                "browser": e.get("browser") and not e.get("browser_suite"),
                "a11y": e.get("a11y") and not e.get("browser_suite"),
                "security": e.get("security"),
                "visual": e.get("visual") and not e.get("browser_suite"),
                "browserSuite": e.get("browser_suite"),
            }[phase]
            if not enabled:
                continue
            slot = "browser" if phase in BROWSER_PHASES else "cpu"
            steps.append(Step(
                f"{e['dir']} › {phase}",
                f"node ../../scripts/surface_contract.mjs run {shlex.quote(e['id'])} {phase}",
                cwd=f"surfaces/{e['dir']}", slot=slot, origin="surfaces-gate.yml#quality",
            ))
        browser_at = next((i for i in range(first, len(steps)) if steps[i].slot == "browser"), None)
        if browser_at is not None and e["dir"] not in browsers:
            # O passo de instalação do workflow tem `${{ }}` e o espelho o pula: sem
            # isto, o motor que o contrato declara e a máquina não tem (WebKit da
            # Produção, medido 26/11 no F08) reprovava como defeito. Idempotente:
            # com o motor já instalado, termina em segundos. `--with-deps` vem do
            # contrato (`browserWithDeps`), a mesma opção da fila: sem as bibliotecas do
            # sistema o WebKit não abre no runner Linux da nuvem (#3900, #3920). No Mac
            # o instalador a ignora.
            browsers.add(e["dir"])
            engines = e.get("browser_engines") or "chromium"
            deps = " --with-deps" if e.get("browser_with_deps") else ""
            steps.insert(browser_at, Step(
                f"{e['dir']} › navegadores do Playwright ({engines})",
                f"node ../../scripts/install_playwright_browsers.mjs {shlex.quote(engines)}{deps}",
                cwd=f"surfaces/{e['dir']}", origin="surfaces-gate.yml#quality (Instalar navegadores)",
            ))
        if "visual" in phases and (runner := pinned_visual(root, e["id"])):
            remote.append(f"{e['dir']} › visual (retrato só vale no navegador do {runner}, onde foi gravado)")
    if skipped:
        remote.append(f"superfícies sem node_modules nesta worktree, fora do diff: {', '.join(skipped)}")
    return steps


def tests_reading(root: Path, pattern: str) -> list[str]:
    """Arquivos de teste do framework que casam ``pattern`` (lê o repo/docs)."""
    hits = subprocess.run(
        ["git", "grep", "-l", "-E", pattern, "--", "shopman/*/tests/*.py", "shopman/*/tests/**/*.py"],
        cwd=root, capture_output=True, text=True,
    ).stdout.split()
    return sorted(h for h in hits if Path(h).name.startswith("test_"))


def docs_readers(root: Path, app: str) -> list[str]:
    """Testes de ``shopman/<app>/tests`` que leem ``docs/`` ou percorrem o repositório.

    É o que um grupo da fila só de ``docs/`` roda no lugar da suíte inteira do app
    (DEV-2026-182, docs/reference/ci-escopo.md): o resto não enxerga mudança em ``docs/``.
    """
    hits = (
        tests_reading(root, r"docs/|[\"']docs[\"']")  # `docs/...` e `REPO_ROOT / "docs" / ...`
        + tests_reading(root, r"rglob\(|os\.walk\(|git ls-files")
    )
    return sorted({h for h in hits if h.startswith(f"shopman/{app}/")})


class Exercised(NamedTuple):
    files: frozenset[str]
    patterns: tuple[str, ...]
    heavy: str


def _module_constant(tree: ast.Module, name: str, default, rel: str):
    """O ``EXERCISES`` (tupla de texto) ou o ``HEAVY`` (texto com o motivo) do nível de módulo de `rel`.

    Declaração é a atribuição do nível de módulo (encadeada ou anotada também). Valor de outro tipo, ``HEAVY`` sem
    motivo ou o nome declarado duas vezes levantam ``ValueError`` que começa por ``<rel>: <nome>`` (#4224): a tupla
    tomada por verdadeira tiraria o teste do ``check-fast`` com uma instrução inválida."""
    found = [node.value for node in tree.body
             if (isinstance(node, ast.Assign) and name in [getattr(t, "id", None) for t in node.targets])
             or (isinstance(node, ast.AnnAssign) and node.value and getattr(node.target, "id", None) == name)]
    if not found:
        return default
    if len(found) > 1:  # antes do valor: a primeira declaração pode nem ser literal (#4340)
        raise ValueError(f"{rel}: {name} declarado {len(found)} vezes; declare uma vez só")
    value = ast.literal_eval(found[0])
    if isinstance(default, str):
        ok = isinstance(value, str) and value.strip() != ""
    else:
        ok = isinstance(value, tuple) and all(isinstance(v, str) for v in value)
    if not ok:
        raise ValueError(f"{rel}: {name} = {value!r}; o contrato pede "
                         f"{'o motivo em texto' if isinstance(default, str) else 'uma tupla de textos'}")
    return value


def _imported_files(root: Path, rel: str, tree: ast.Module) -> set[str]:
    """Arquivos do repositório que `rel` importa (sem seguir), resolvidos pelo nome como o Python resolve.

    Cada nome vira o módulo (o pacote antes do arquivo) e o ``__init__.py`` de cada pacote pai, que o Python
    também roda (#4214). Cada componente escolhe as bases (#4407): o pacote regular ou o módulo da primeira base vence
    a porção namespace de qualquer base; sem nenhum, o nome se procura em todas as porções, na ordem. O import
    relativo parte da pasta de quem importa (o Python o resolve também no pacote namespace, sem ``__init__.py``).
    O nome absoluto ``shopman.<...>`` se procura também em cada pasta de ``packages/``, depois da raiz: o instalador
    editável põe ``shopman.<core>`` em ``packages/<core>/shopman/<core>`` (#4274)."""
    here = Path(rel).parent
    path = (Path("scripts/tests"), Path("scripts"), Path("."))  # o sys.path do processo do teste, para todo arquivo
    cores = (*path, *sorted(p.relative_to(root) for p in (root / "packages").glob("*") if p.is_dir()))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bases, names = path, [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            bases, names = path, [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
        elif isinstance(node, ast.ImportFrom) and node.level - 2 < len(here.parents):
            prefix = f"{node.module}." if node.module else ""
            bases = (here.parents[node.level - 2] if node.level > 1 else here,)
            names = [*([node.module] if node.module else []), *(f"{prefix}{a.name}" for a in node.names)]
        else:
            continue
        for name in names:
            parts = name.split(".")
            where = cores if bases is path and parts[0] == "shopman" else bases
            regular = next((b for b in where if (root / b / parts[0] / "__init__.py").is_file()
                            or (root / b / f"{parts[0]}.py").is_file()), None)
            search = (regular,) if regular is not None else where
            for i in range(2, len(parts)):  # cada componente: o pacote regular ou o módulo da 1ª base que o tem vence
                inner = next((b for b in search if (root / b.joinpath(*parts[:i]) / "__init__.py").is_file()
                              or (root / b.joinpath(*parts[:i])).with_suffix(".py").is_file()), None)
                search = (inner,) if inner is not None else search
            module = {b: (b.joinpath(*parts, "__init__.py"), b.joinpath(*parts[:-1], f"{parts[-1]}.py")) for b in search}
            hit = next(((b, c) for b in search for c in module[b] if (root / c).is_file()), None)
            # Sem arquivo, entram todos os candidatos: o módulo apagado ainda escolhe quem o importa.
            for b in [hit[0]] if hit else search:
                found.update(b.joinpath(*parts[:i], "__init__.py").as_posix() for i in range(1, len(parts)))
                found.update(b.joinpath(*parts[:i]).with_suffix(".py").as_posix() for i in range(2, len(parts)))
                found.update(c.as_posix() for c in ([hit[1]] if hit else module[b]))
    return found


def _conftest_reach(root: Path, conftests: tuple[str, ...], tests: dict[str, ast.Module]) -> dict[str, set[str]]:
    """O que os ``conftests`` dão a cada teste de `tests` (#4214). A todos: cada conftest (o pytest o carrega antes
    de coletar; o apagado ainda escolhe todos) e o que ele importa fora das fixtures pedidas pelo nome (o nível de
    módulo, os ganchos ``pytest_*``, a fixture ``autouse`` e a de ``name=`` que só se sabe rodando). A quem pede uma
    fixture pelo nome (argumento ou texto, como no ``usefixtures``): o que ela importa, e o mesmo para cada fixture
    que ela pede, de qualquer dos conftests, até o fim da cadeia (#4290). A função do nível de módulo que não é
    fixture nem gancho é auxiliar: o que ela importa vai com quem a cita pelo nome, até o fim da cadeia (#4350). A
    fixture pede outra também pelo texto com o nome dela, como no ``request.getfixturevalue`` (#4331)."""
    everyone: set[str] = set()
    fixtures: dict[str, list[tuple[str, ast.stmt]]] = {}
    helpers: dict[str, list[tuple[str, ast.stmt]]] = {}
    commons: list[tuple[str, ast.Module]] = []
    for conftest in conftests:
        everyone.add(conftest)
        if not (root / conftest).is_file():
            continue
        body = ast.parse((root / conftest).read_bytes(), filename=conftest).body
        aliases = {"fixture"} | {a.asname for n in body if isinstance(n, ast.ImportFrom) and n.module == "pytest"
                                 for a in n.names if a.name == "fixture" and a.asname}  # from pytest import fixture as fx
        common: list[ast.stmt] = []
        for node in body:
            named, fixture = None, False
            for deco in getattr(node, "decorator_list", []):
                func = deco.func if isinstance(deco, ast.Call) else deco
                if getattr(func, "attr", None) == "fixture" or getattr(func, "id", None) in aliases:
                    fixture = True
                    kw = {k.arg: k.value for k in getattr(deco, "keywords", [])}
                    value = getattr(kw.get("name", ast.Constant(node.name)), "value", None)  # o nome que o pytest registra
                    autouse = getattr(kw.get("autouse", ast.Constant(False)), "value", None) is not False  # #4284
                    named = value if isinstance(value, str) and not autouse else None
            if named:
                fixtures.setdefault(named, []).append((conftest, node))
            elif (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not fixture
                  and not node.name.startswith("pytest_")):
                helpers.setdefault(node.name, []).append((conftest, node))
            elif isinstance(node, ast.Assign) and [getattr(x, "id", None) for x in node.targets] == ["pytest_plugins"]:
                plugins = ast.literal_eval(node.value)  # os módulos que o pytest importa para todos
                common.append(ast.Import(names=[ast.alias(m) for m in ([plugins] if isinstance(plugins, str) else plugins)]))
            else:
                common.append(node)
        commons.append((conftest, ast.Module(body=common, type_ignores=[])))

    def cited(nodes: list) -> set[str]:  # o que importam as auxiliares que `nodes` citam, até o fim da cadeia (#4350)
        names, todo = set(), list(nodes)
        while todo:
            for n in ast.walk(todo.pop()):
                if isinstance(n, ast.Name) and n.id in helpers and n.id not in names:
                    names.add(n.id)
                    todo += [d for _, d in helpers[n.id]]
        return set().union(*(_imported_files(root, c, ast.Module(body=[d], type_ignores=[]))
                             for name in names for c, d in helpers[name]))

    for conftest, common in commons:
        everyone |= _imported_files(root, conftest, common) | cited([common])
    gives: dict[str, set[str]] = {}
    for name, defs in fixtures.items():
        gives[name] = set().union(*(_imported_files(root, c, ast.Module(body=[n], type_ignores=[])) for c, n in defs))
        gives[name] |= cited([n for _, n in defs])
    out = {}
    for rel, tree in tests.items():
        nodes = list(ast.walk(tree))
        asked = {getattr(n, "arg", None) or getattr(n, "value", None) for n in nodes if isinstance(n, (ast.arg, ast.Constant))}
        todo = [name for name in fixtures if name in asked]
        while todo:  # a fixture que pede outra pelo argumento (#4290) ou pelo texto (#4331)
            for _, node in fixtures[todo.pop()]:
                for n in ast.walk(node):  # os argumentos e os textos dela, o getfixturevalue (#4331): sobra, não falta
                    name = n.arg if isinstance(n, ast.arg) else n.value if isinstance(n, ast.Constant) else None
                    if name in fixtures and name not in asked:
                        asked.add(name)
                        todo.append(name)
        names = [n for n in nodes if isinstance(n, ast.Name) and n.id in helpers]  # o teste que chama a auxiliar
        out[rel] = everyone.union(*(gives[name] for name in fixtures if name in asked)) | cited(names)
    return out


def scripts_tests_exercising(root: Path) -> dict[str, Exercised]:
    """O que cada ``scripts/tests/test_*.py`` exercita (#4195, DEV-2026-210).

    Arquivos: o próprio teste, o ``scripts/<s>.py`` do nome (``test_<s>*``) e o que ele alcança por import
    estático, seguindo pelos módulos de ``scripts/``, de ``shopman/`` e de ``packages/`` (o de fora entra e não se
    segue), e o que os ``conftest.py`` lhe dão (``_conftest_reach``). Padrões: o ``EXERCISES`` do teste, o que ele
    lê do checkout sem importar. Pesado: o ``HEAVY`` do teste, o motivo de o ``check-fast`` só o nomear."""
    trees: dict[str, ast.Module] = {}
    imports: dict[str, set[str]] = {}

    def tree(rel: str) -> ast.Module:
        if rel not in trees:
            trees[rel] = ast.parse((root / rel).read_bytes(), filename=rel)
        return trees[rel]

    def imported(rel: str) -> set[str]:
        if rel not in imports:
            imports[rel] = _imported_files(root, rel, tree(rel))
        return imports[rel]

    stems = [p.stem for p in (root / "scripts").glob("*.py")]
    found = sorted((root / "scripts" / "tests").glob("test_*.py"))
    tests = {rel: tree(rel) for rel in (t.relative_to(root).as_posix() for t in found)}
    # Os conftest.py que o pytest carrega para um teste de scripts/tests: o da pasta e o de cada pasta acima.
    conftests = _conftest_reach(root, ("scripts/tests/conftest.py", "scripts/conftest.py", "conftest.py"), tests)
    out: dict[str, Exercised] = {}
    for rel in tests:
        seen = {rel} | {f"scripts/{s}.py" for s in stems if Path(rel).stem.startswith(f"test_{s}")}
        seen |= conftests[rel]
        todo = sorted(seen)
        while todo:
            current = todo.pop()  # o conftest não se segue: o que ele dá a este teste já está em `seen`
            if current == rel or (current.startswith(("scripts/", "shopman/", "packages/")) and Path(current).name != "conftest.py"
                                  and (root / current).is_file()):
                new = imported(current) - seen
                seen |= new
                todo += sorted(new)
        out[rel] = Exercised(frozenset(seen), _module_constant(tree(rel), "EXERCISES", (), rel),
                             _module_constant(tree(rel), "HEAVY", "", rel))
    return out


def focused_tests(root: Path, files: list[str]) -> dict[str, list[str]]:
    """Testes do que mudou. Devolve {diretório de execução: [alvos]}.

    * pacote do Core (``packages/<pkg>``): a suíte INTEIRA do pacote, rodada de
      dentro dele (cada um tem settings próprio). É barata (a de ``utils`` leva
      menos de 1 s) e o nome não diz quem testa o quê: medido em 25/11, quebrar
      ``utils.monetary.format_money`` só reprova em ``test_money_field.py``;
    * ``shopman/``, ``tools/``, ``config/``: o próprio arquivo de teste, os
      ``test_<módulo>*`` do app e os testes que importam o módulo pelo nome
      pontilhado;
    * ``scripts/tests``: os testes que exercitam um caminho do diff, exista ou não
      (``scripts_tests_exercising``: o nome, o import estático e o ``EXERCISES``).
    """
    out: dict[str, set[str]] = {}
    for path in files:
        p = Path(path)
        if p.suffix != ".py" or not (root / p).exists():
            continue
        if p.parts[0] == "packages" and len(p.parts) > 2:
            out.setdefault(f"packages/{p.parts[1]}", set()).add(".")
            continue
        if p.parts[0] not in ("shopman", "tools", "config", "scripts"):
            continue
        if p.name.startswith("test_"):
            out.setdefault(".", set()).add(str(p))
            continue
        if p.parts[0] == "scripts" or p.name in ("__init__.py", "apps.py", "conftest.py") or "migrations" in p.parts:
            continue
        if p.parts[0] == "shopman" and len(p.parts) > 2:
            top = root / "shopman" / p.parts[1]
        else:
            top = root / p.parts[0]
        hits = {str(t.relative_to(root)) for t in top.rglob(f"test_{p.stem}*.py")}
        if p.parts[0] == "shopman":
            dotted = ".".join(p.with_suffix("").parts)
            grep = subprocess.run(
                ["git", "grep", "-l", "-F", dotted, "--", "shopman/*test_*.py"],
                cwd=root, capture_output=True, text=True,
            ).stdout.split()
            hits.update(g for g in grep if (root / g).exists())
        out.setdefault(".", set()).update(hits)
    if files:
        for test, ex in scripts_tests_exercising(root).items():
            if any(f in ex.files or check_commitments.matches_scope(f, list(ex.patterns)) for f in files):
                out.setdefault(".", set()).add(test)
    return {k: sorted(v) for k, v in out.items() if v}


#: O que não muda o resultado das suítes Python da fila (backstage, shop): workflow,
#: scripts de CI, Makefile, registro/contratos das superfícies, deploy e documentação.
#: O PR trata isso como alcance desconhecido e roda todo o leve; o preflight não
#: precisa pagar ~26 min das suítes da fila por isso (medido 26/11, #3635).
QUEUE_NEUTRAL = (".github/", "scripts/", "surfaces/", ".do/", ".claude/", ".codex/", "Dockerfile", "Makefile")


def queue_neutral(path: str) -> bool:
    return is_doc(path) or path.startswith(QUEUE_NEUTRAL)


def queue_domains(level: str, files: list[str]) -> set[str]:
    """Quais suítes da fila o diff alcança. Arquivo desconhecido liga as duas."""
    if level == "full":
        return {"shop", "backstage"}
    domains: set[str] = set()
    for f in files:
        if f.startswith("shopman/backstage/"):
            domains.add("backstage")
        elif f.startswith(("shopman/storefront/", "tools/")) or queue_neutral(f):
            continue  # storefront tem suíte própria no PR; o neutro não muda o resultado
        else:  # shop, packages, config, locale, manage.py, constraints, pyproject, conftest…
            domains.update({"shop", "backstage"})
    return domains


# A suíte que roda o script do portão inteiro: com ela no plano, o script à parte repete o trabalho (#4213).
SUITE_DO_PORTAO = {"orchestrator-governance": "scripts/tests/test_check_orchestrator_units.py"}


def portoes_derivados(root: Path, py: Path, diff: Diff, rodando: Collection[str] = ()) -> list[Step]:
    """DEV-2026-185 t3: o script do portão (sem a suíte dele) quando o diff toca a fonte ou o registro dele.
    Só o portão da família tocada: a fonte vem de `check_commitments.registros_derivados`, o registro, do próprio diff.
    O portão cuja suíte (`SUITE_DO_PORTAO`) está em `rodando` fica com ela, que roda o script inteiro (#4213)."""
    manifesto = root / check_commitments.UNITS_MANIFESTO
    citados = check_commitments.citados_no_manifesto(root, diff.merge_base)
    if manifesto.exists():
        try:  # manifesto inválido é do portão reportar, não deste plano
            citados |= frozenset(t.split("::")[0] for u in json.loads(manifesto.read_text(encoding="utf-8")).get("units", [])
                                 for t in u.get("tests", []))
        except (ValueError, AttributeError, TypeError):
            pass
    derivados = check_commitments.registros_derivados(diff.files, ["**"], diff.status or None, citados)
    tocados = {d.portao for d in derivados}
    tocados |= {"orchestrator-governance" for f in diff.files if f in check_commitments.REGISTROS_ORQUESTRADOR}
    tocados |= {"test-cost" for f in diff.files if f in check_commitments.REGISTROS_CUSTO}
    scripts = {"orchestrator-governance": "check_orchestrator_units.py", "test-cost": "check_test_cost.py"}
    return [Step(f"portão {portao} (script)", f"{shlex.quote(str(py))} scripts/{scripts[portao]}", origin=f"Makefile#{portao}")
            for portao in sorted(tocados) if SUITE_DO_PORTAO.get(portao) not in rodando]


#: Os guardas que varrem a árvore inteira ficam fora do ``check-fast`` (DEV-2026-248, #4212): somaram cerca de 22 s
#: numa rodada local (07/12), a cada iteração, e o ``quality`` do PR e o ``make check-impact`` já os rodam. O
#: ``check-fast`` os nomeia.
GUARDAS_DA_ARVORE = ("guardas que varrem a árvore inteira (porta de IA, experimentos, config da loja, Constituição): "
                     "rodam no quality do PR e no make check-impact")


def build_plan(root: Path, py: Path, level: str, diff: Diff, workers: int) -> Plan:
    files = diff.files
    pr = classify("pull_request", files)
    full = level == "full" or pr["full"] == "true"
    python = full or pr["python"] == "true"
    code = full or pr["code"] == "true"
    surfaces = "all" if full else pr["surfaces"]
    steps: list[Step] = []
    remote: list[str] = []
    notes: list[str] = []
    q = shlex.quote
    touched = {f.split("/")[1] for f in files if f.startswith("surfaces/") and f.count("/") > 1}
    if touched:
        touched.add("operator-kit")  # os guardrails do kit leem os apps irmãos (ci_scope)

    steps.append(Step("pinos da .venv = constraints.txt", f"{q(str(py))} {q(str(SCRIPTS / 'local_ci.py'))} pins", origin="Makefile#install"))
    steps.append(Step("origem dos imports", f"{q(str(py))} {q(str(SCRIPTS / 'local_ci.py'))} origin", origin="local"))
    steps.append(Step("colisão de número de migração", f"{q(str(py))} {q(str(SCRIPTS / 'local_ci.py'))} migrations", origin="CLAUDE.md"))

    if level == "fast":
        py_files = [f for f in files if f.endswith(".py") and (root / f).exists()]
        if py_files:
            steps.append(Step("ruff (arquivos tocados)", f"{q(str(py.parent / 'ruff'))} check " + " ".join(map(q, py_files)), origin="runtime-gate.yml#quality"))
        rodando: list[str] = []  # os alvos leves de scripts/ que o plano roda (#4213)
        for cwd, targets in focused_tests(root, files).items():
            pytest = f"{q(str(py))} -m pytest -q -p no:cacheprovider"
            scripts_only = [t for t in targets if t.startswith("scripts/")]
            others = [t for t in targets if not t.startswith("scripts/")]
            light = []
            for t in scripts_only:  # o pesado sai nomeado, com a linha que o roda à mão (#4195)
                heavy = _module_constant(ast.parse((root / t).read_bytes(), filename=t), "HEAVY", "", t)
                if heavy:
                    remote.append(f"{t} exercita o que mudou e é pesado ({heavy}); à mão: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "
                                  f".venv/bin/python -m pytest -p no:django {t}")
                else:
                    light.append(t)
            if light:
                rodando += light
                xdist = " -p xdist -n auto" if len(light) > 3 else ""
                steps.append(Step(
                    "testes do que mudou (scripts)",
                    f"PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 {pytest} -p no:django{xdist} -W ignore::pytest.PytestConfigWarning " + " ".join(map(q, light)),
                    slot="cpu", origin="local",
                ))
            if others:
                xdist = " -n auto" if cwd == "." and len(others) > 3 else ""
                steps.append(Step(f"testes do que mudou ({cwd})", f"{pytest}{xdist} " + " ".join(map(q, others)), cwd=cwd, slot="cpu", origin="local"))
        steps += portoes_derivados(root, py, diff, rodando)
        if any(f.endswith(".md") for f in files):
            # Plano novo sem índice, link morto, ADR fora do padrão: reprovam no
            # `quality` e custam segundos aqui (25/11: o plano desta frente).
            steps.append(Step(
                "governança documental (ADR, links, índice de planos, dado de negócio)",
                f"{q(str(py))} scripts/check_adr_governance.py && {q(str(py))} scripts/check_docs_governance.py"
                f" && {q(str(py))} scripts/check_business_data_in_docs.py",
                origin="runtime-gate.yml#quality",
            ))
        if touched:
            entries = surface_matrix(root, heavy=False, surfaces=json.dumps(sorted(touched)))
            steps += surface_steps(root, entries, ("unit",), remote, touched, install=False)
        if code and files:
            remote.append(GUARDAS_DA_ARVORE)
        if not files:
            notes.append("nenhuma mudança contra a base: nada focado para rodar")
        return Plan(level, pr, steps, remote, notes)

    # ── impact: paridade com o pull_request ──────────────────────────────
    steps += mirror_job(root, py, "runtime-gate.yml", "quality", remote)
    steps += mirror_job(root, py, "runtime-gate.yml", "silent-swallow-gate", remote)
    steps.append(Step("Contrato canônico das superfícies › validar", "node scripts/surface_contract.mjs validate", origin="surfaces-gate.yml#surface-contract"))
    steps += mirror_job(root, py, "surfaces-gate.yml", "surface-versions", remote)
    remote.append("Ficou de fora declarado / Compromissos (corpo do PR): conferidos no `make ready`")
    if python:
        steps += mirror_job(root, py, "runtime-gate.yml", "admin-gate", remote)
        for suite in ("test-cores", "test-storefront", "test-counter-agent"):
            steps.append(Step(f"Testes ({suite})", f"make PYTHON={q(str(py))} {suite}", slot="cpu", origin="runtime-gate.yml#tests"))
    if code:
        remote.append("Production Contract, Security Gate (CodeQL): rodam na CI")
    if surfaces != "[]":
        entries = surface_matrix(root, heavy=False, surfaces=surfaces)
        steps += surface_steps(root, entries, LIGHT_PHASES, remote, touched, install=level == "full")

    if level == "impact":
        steps += surface_readers_step(root, py, steps, pr["surface_readers"] == "true")
        return Plan(level, pr, steps, remote, notes)

    # ── preflight/full: o pesado da fila que este diff alcança ──────────
    domains = queue_domains(level, files)
    for d in sorted(domains):
        steps.append(Step(f"Testes (test-{d}) — fila", f"make PYTHON={q(str(py))} test-{d}", slot="cpu", origin="runtime-gate.yml#tests-*-shards"))
    if full and level != "full" and domains != {"shop", "backstage"}:
        # Diff de ferramenta de CI: o PR roda todo o leve (escopo desconhecido), mas as
        # suítes da fila não mudam de resultado; a fila as roda de qualquer forma. Aqui
        # fica só a prova de que a invocação delas ainda resolve.
        skipped = sorted({"shop", "backstage"} - domains)
        steps.append(Step(
            "invocação das suítes da fila (make -n)",
            "make -n " + " ".join(f"test-{d}" for d in skipped) + " >/dev/null",
            origin="local: diff de ferramenta de CI",
        ))
        notes.append(
            "suítes da fila " + ", ".join(f"test-{d}" for d in skipped) + " ficam para a fila: o diff só "
            "toca ferramenta de CI (" + ", ".join(sorted({f for f in files if queue_neutral(f)})[:4]) + "…)"
        )
    covered = {f"shopman/{d}/" for d in domains} | {"shopman/storefront/"} if python else {f"shopman/{d}/" for d in domains}
    readers: list[str] = []
    if code:
        readers += tests_reading(root, r"rglob\(|os\.walk\(|git ls-files")
    if any(is_doc(f) for f in files):
        readers += tests_reading(root, r"docs/")
    readers = sorted({r for r in readers if not r.startswith(tuple(covered))})
    if readers:
        steps.append(Step(
            "testes que leem o repositório/documentação",
            f"{q(str(py))} -m pytest -q -n auto " + " ".join(map(q, readers)),
            slot="cpu", origin="ci-escopo.md › teste que lê documentação",
        ))
    if surfaces != "[]":
        entries = surface_matrix(root, heavy=True, surfaces=surfaces)
        steps += surface_steps(root, entries, BROWSER_PHASES, remote, touched, install=level == "full")
    steps += surface_readers_step(root, py, steps, pr["surface_readers"] == "true")
    if python:
        remote += [
            "PostgreSQL + Redis runtime stress gate (`make up` + `make test-runtime` reproduz)",
            "Docker deploy image",
            "Browser QA / Storefront E2E (`make storefront-e2e` reproduz, pesado)",
            "Coverage Gate (agrega seis artefatos de cobertura da CI)",
        ]
    remote.append("PWA e Supply chain das superfícies: rodam na fila")
    return Plan(level, pr, once_per_install(steps), remote, notes)


def once_per_install(steps: list[Step]) -> list[Step]:
    """Um ``npm ci`` por diretório: as fases leves e as de navegador montam a matriz
    separadas, e o do operator-kit entrava duas vezes (medido 28/11, #3357)."""
    seen: set[str] = set()
    out = []
    for step in steps:
        if step.name.endswith("› npm ci"):
            if step.cwd in seen:
                continue
            seen.add(step.cwd)
        out.append(step)
    return out


# ── Evidência por passo ───────────────────────────────────────────────────
# Um re-preflight depois de consertar UM app não precisa refazer o que não mudou
# (#3635, 26/11). Cada passo caro tem uma chave: o comando, o ambiente dele e o
# hash das ENTRADAS que ele lê, tirado da árvore exata da rodada (o write-tree que
# já inclui o que não foi commitado). Passo verde com a mesma chave é reaproveitado.
#
# Entradas, medidas e não supostas:
# - passo de superfície: a pasta do app, o operator-kit, os arquivos da raiz de
#   surfaces/, o surface_contract.mjs e o major do Node (o kit lê os irmãos: surfaces/ inteiro);
# - suíte Python ("Testes (test-*)"): a árvore SEM surfaces/, mais o que o código de
#   produção lê de lá (PY_SURFACE_READERS: contratos gerados, registry, documentos
#   legais). Os 32 testes que leem surfaces/ por caminho (~135 s de CPU) viram o
#   passo SURFACE_READERS, que roda sempre que alguma suíte foi reaproveitada;
# - qualquer outro passo caro: a árvore inteira (reaproveita só re-rodada idêntica).
# Passo barato (slot "none") e `npm ci` (estado de disco, não de árvore) sempre rodam.

SURFACE_READERS = "testes Python que leem as superfícies"
#: Como um arquivo Python lê ``surfaces/`` (caminho entre aspas): o mesmo padrão acha
#: os testes do passo SURFACE_READERS e o código de produção que a chave cobre.
SURFACE_PATH_RE = r"""["']surfaces["'/]"""
#: Código de produção que lê surfaces/, e o que ele lê (entra na chave das suítes
#: Python). O teste ``test_leitores_de_surfaces_em_producao_estao_na_chave`` reprova
#: leitor novo que não esteja aqui: sem isso a suíte seria reaproveitada sem ter visto
#: a mudança que lê.
PY_SURFACE_READERS = {
    "config/management/commands/apply_material_skus.py": "surfaces/purchase-nuxt/tests/purchase.test.ts",
    "shopman/backstage/management/commands/export_bi_schema.py": "surfaces/bi-nuxt/app/generated",
    "shopman/backstage/management/commands/export_kds_schema.py": "surfaces/kds-nuxt/app/generated",
    "shopman/backstage/management/commands/export_marketing_client.py": "surfaces/marketing-nuxt/app/generated",
    "shopman/backstage/management/commands/export_orders_schema.py": "surfaces/orders-nuxt/app/generated",
    "shopman/backstage/management/commands/export_production_schema.py": "surfaces/production-nuxt/app/generated",
    "shopman/backstage/management/commands/export_recipe_book_schema.py": "surfaces/production-nuxt/app/generated",
    "shopman/shop/checks.py": "surfaces/registry.json",
    "shopman/shop/management/commands/export_pos_schema.py": "surfaces/pos-nuxt/app/generated",
    "shopman/shop/services/data_retention.py": "surfaces/storefront-nuxt/public/documentos-legais",
}


def surface_readers_step(root: Path, py: Path, steps: list, no_pr: bool = False) -> list:
    if not no_pr and not any(s.name.startswith("Testes (test-") for s in steps):
        return []
    readers = tests_reading(root, SURFACE_PATH_RE)
    if not readers:
        return []
    return [Step(
        SURFACE_READERS,
        f"{shlex.quote(str(py))} -m pytest -q -n auto " + " ".join(map(shlex.quote, readers)),
        slot="cpu", origin="local: evidência por passo (roda se alguma suíte foi reaproveitada)",
    )]


def _object(root: Path, tree: str, path: str) -> str:
    out = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{tree}:{path}"], cwd=root, capture_output=True, text=True)
    return out.stdout.strip() or "ausente"


def _blobs_at(root: Path, tree: str, path: str) -> list[str]:
    """Os arquivos (não as pastas) direto em ``path``, com hash: a raiz de surfaces/."""
    out = subprocess.run(["git", "ls-tree", f"{tree}:{path}"], cwd=root, capture_output=True, text=True).stdout
    return sorted(line for line in out.splitlines() if " blob " in line)


def _tree_without(root: Path, tree: str, top: str) -> list[str]:
    out = subprocess.run(["git", "ls-tree", tree], cwd=root, capture_output=True, text=True).stdout
    return sorted(line for line in out.splitlines() if not line.endswith(f"\t{top}"))


def step_key(root: Path, step: Step, tree: str, node: str, py: Path) -> str | None:
    """A chave das entradas do passo, ou None para o que sempre roda."""
    if step.slot not in ("cpu", "browser") or step.name.endswith("npm ci"):
        return None
    if step.cwd.startswith("surfaces/"):
        app = step.cwd.split("/")[1]
        if app == "operator-kit":
            inputs = [_object(root, tree, "surfaces")]
        else:
            inputs = [
                _object(root, tree, f"surfaces/{app}"),
                _object(root, tree, "surfaces/operator-kit"),
                *_blobs_at(root, tree, "surfaces"),
                _object(root, tree, "scripts/surface_contract.mjs"),
            ]
        inputs.append(f"node {node}")
    elif step.name.startswith("Testes (test-"):
        inputs = [
            *_tree_without(root, tree, "surfaces"),
            *_blobs_at(root, tree, "surfaces"),  # registry.json, contracts.json
            *(f"{path} {_object(root, tree, path)}" for path in sorted(set(PY_SURFACE_READERS.values()))),
        ]
    else:
        inputs = [tree]
    material = json.dumps(
        {"name": step.name, "cmd": step.cmd, "cwd": step.cwd, "env": sorted(step.env.items()), "python": str(py), "inputs": inputs},
        sort_keys=True,
    )
    return hashlib.sha256(material.encode()).hexdigest()


def reusable(key: str | None) -> dict | None:
    if not key:
        return None
    path = state_dir() / "steps" / f"{key}.json"
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return record if record.get("status") == "pass" else None


def remember(key: str, record: dict) -> None:
    folder = state_dir() / "steps"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.json").write_text(json.dumps(record, ensure_ascii=False))


# ── Node da CI ────────────────────────────────────────────────────────────
# A CI roda as superfícies no Node do `setup-node` (22); a máquina pode ter outro
# no PATH (26, medido em 26/11, sem `localStorage` global: o `usePwaInstall` da loja
# reprovava no preflight de todos e empurrava sessões para o `sem_preflight`).
# O preflight usa o MESMO major da CI, achado nos gerenciadores comuns; sem ele,
# falha dizendo o que instalar, em vez de reprovar teste por diferença de runtime.

NODE_HOMES = (
    "/opt/homebrew/opt/node@{m}/bin",
    "/usr/local/opt/node@{m}/bin",
    "~/.nvm/versions/node/v{m}.*/bin",
    "~/.volta/tools/image/node/{m}.*/bin",
    "~/.local/share/fnm/node-versions/v{m}.*/installation/bin",
    "~/Library/Application Support/fnm/node-versions/v{m}.*/installation/bin",
)


def ci_node_major(root: Path) -> str:
    """O major do `node-version` dos workflows; mais de um é erro de configuração."""
    majors = {
        m for wf in sorted((root / ".github" / "workflows").glob("*.y*ml"))
        for m in re.findall(r"node-version:\s*[\"']?(\d+)", wf.read_text())
    }
    if len(majors) != 1:
        raise SystemExit(f"❌ os workflows pedem Node {sorted(majors) or 'nenhum'}: deveria ser um major só")
    return majors.pop()


def node_major(bindir: Path) -> str | None:
    try:
        out = subprocess.run([str(bindir / "node"), "-v"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.", out.strip())
    return m.group(1) if m else None


def find_ci_node(major: str, path: str, homes: tuple[str, ...] = NODE_HOMES) -> Path | None:
    """O diretório de um `node` do major pedido: o do PATH se já servir, senão o primeiro instalado."""
    on_path = shutil.which("node", path=path)
    candidates = [Path(on_path).parent] if on_path else []
    for pattern in homes:
        expanded = os.path.expanduser(pattern.format(m=major))
        candidates += [Path(p) for p in sorted(glob.glob(expanded), reverse=True)]
    return next((c for c in candidates if node_major(c) == major), None)


# ── Execução e evidência ─────────────────────────────────────────────────


def base_env(root: Path, py: Path, workers: int) -> dict:
    pythonpath = ":".join([str(root), *map(str, package_paths(root))])
    env = {
        **os.environ,
        "PYTHONPATH": pythonpath,
        # CI: o job de testes não tem banco nem Redis → SQLite em memória por
        # worker. Aqui isso é também o isolamento entre worktrees: um `.env`
        # apontando para Postgres faria duas worktrees dividirem test_shopman.
        "DATABASE_URL": "",
        "REDIS_URL": "",
        "PYTEST_XDIST_AUTO_NUM_WORKERS": str(workers),
        "GITHUB_STEP_SUMMARY": "/dev/null",
        "SHOPMAN_LOCAL_CI": "1",
        "PATH": f"{py.parent}:{os.environ.get('PATH', '')}",
    }
    node = find_ci_node(ci_node_major(root), env["PATH"])
    if node:
        env["PATH"] = f"{py.parent}:{node}:{os.environ.get('PATH', '')}"
    return env


def run_plan(root: Path, py: Path, plan: Plan, diff: Diff, keep_going: bool) -> dict:
    slots, workers = machine_budget()
    env = base_env(root, py, workers)
    logs = Path(git("rev-parse", "--absolute-git-dir", cwd=root)) / "shopman-local-ci"
    logs.mkdir(parents=True, exist_ok=True)
    results = []
    started = dt.datetime.now(dt.UTC)
    print(f"▶ {plan.level} · {len(diff.files)} arquivo(s) · árvore {diff.tree[:12]} · base {diff.base_ref}@{diff.merge_base[:9]}")
    print(f"  escopo {plan.scope} · máquina: {slots} vaga(s) × {workers} workers")
    failed = False
    waited_total = 0.0
    ran_suite = reused_suite = False
    tree_intact = True
    major = ci_node_major(root)
    node_ok = node_major(Path(shutil.which("node", path=env["PATH"]) or "/nonexistent").parent) == major
    def needs_node(step: Step) -> bool:
        return step.cwd.startswith("surfaces") or "surface_contract" in step.cmd

    if not node_ok and any(needs_node(s) for s in plan.steps):
        print(f"❌ a CI roda as superfícies no Node {major} e esta máquina não tem um Node {major} instalado.")
        print(f"   Instale (`brew install node@{major}`, ou pelo nvm/volta/fnm) e rode de novo: o preflight acha sozinho.")
        print("   Rodar com outro Node reprova teste por diferença de runtime, não por defeito.")
        failed = True
    for i, step in enumerate(plan.steps, 1):
        if (failed and not keep_going) or (not node_ok and needs_node(step)):
            results.append({**asdict(step), "status": "not-run", "seconds": 0})
            continue
        if step.name == SURFACE_READERS and ran_suite and not reused_suite:
            # Toda suíte rodou de novo nesta árvore: esses testes já rodaram dentro dela. Sem suíte nenhuma (o PR
            # só de tela), nada os cobre: o passo roda (#6114).
            results.append({**asdict(step), "status": "covered", "seconds": 0})
            print(f"[{i}/{len(plan.steps)}] {step.name}\n   ↳ coberto: as suítes rodaram inteiras", flush=True)
            continue
        key = step_key(root, step, diff.tree, major, py)
        previous = reusable(key)
        if previous:
            results.append({**asdict(step), "status": "reused", "seconds": 0, "reused_from": previous})
            reused_suite = reused_suite or step.name.startswith("Testes (test-")
            print(f"[{i}/{len(plan.steps)}] {step.name}\n   ↺ reaproveitado: mesmas entradas verdes em "
                  f"{previous['at']} ({previous['seconds']:.0f}s poupados)", flush=True)
            continue
        ran_suite = ran_suite or step.name.startswith("Testes (test-")
        print(f"[{i}/{len(plan.steps)}] {step.name}", flush=True)
        log = logs / f"{i:02d}-{re.sub(r'[^a-zA-Z0-9]+', '-', step.name)[:60]}.log"
        # A faixa rápida (fast/impact) não espera atrás de um passo de 17 min de
        # preflight: tem vaga própria, com metade dos workers (#3635, 26/11).
        slot = "quick" if plan.level in QUICK_LEVELS and step.slot == "cpu" else step.slot
        step_env = {**env, **step.env}
        if slot == "quick":
            step_env["PYTEST_XDIST_AUTO_NUM_WORKERS"] = str(max(1, workers // 2))
        with machine_slot(slot, slots) as wait, open(log, "w") as fh:
            t0 = time.monotonic()
            proc = subprocess.run(
                ["bash", "-c", step.cmd], cwd=root / step.cwd, env=step_env,
                stdout=fh, stderr=subprocess.STDOUT,
            )
        seconds = round(time.monotonic() - t0, 1)
        waited_total += wait["seconds"]
        status = "pass" if proc.returncode == 0 else "fail"
        mark = "✓" if status == "pass" else "✗"
        print(f"   {mark} {seconds}s" + ("" if status == "pass" else f" — log: {log}"), flush=True)
        if status == "fail":
            failed = True
            tail = log.read_text(errors="replace").splitlines()[-25:]
            print("     " + "\n     ".join(tail))
        results.append({**asdict(step), "status": status, "seconds": seconds, "wait_seconds": wait["seconds"], "log": str(log)})
        # Grava o verde NA HORA, não no fim: rodada interrompida (pkill de outra
        # sessão, reinício da máquina; medido 28/11 no #3701, morto no passo 36/38)
        # não perde o que já passou. Só enquanto a árvore for a da rodada: mudou
        # uma vez, o verde seguinte pode ser de outro conteúdo, e nada mais grava.
        if status == "pass" and key and tree_intact:
            tree_intact = working_tree_hash(root) == diff.tree
            if tree_intact:
                remember(key, {"status": "pass", "seconds": seconds, "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                               "tree": diff.tree, "worktree": str(root), "log": str(log)})
    finished = dt.datetime.now(dt.UTC)
    current_tree = working_tree_hash(root)
    evidence = {
        "level": plan.level,
        "status": "fail" if failed else "pass",
        "tree": diff.tree,
        "tree_changed_during_run": current_tree != diff.tree,
        "head": git("rev-parse", "HEAD", cwd=root),
        "base_ref": diff.base_ref,
        "merge_base": diff.merge_base,
        "files": diff.files,
        "scope": plan.scope,
        "steps": results,
        "remote_only": plan.remote,
        "notes": plan.notes,
        "worktree": str(root),
        "python": str(py),
        "wait_seconds": round(waited_total, 1),
        "machine": {"slots": slots, "workers": workers, "node": major if node_ok else "ausente"},
        "started_at": started.isoformat(timespec="seconds"),
        "seconds": round((finished - started).total_seconds(), 1),
    }
    if evidence["tree_changed_during_run"]:
        evidence["status"] = "stale"
    saved = sum(r.get("reused_from", {}).get("seconds", 0) for r in results)
    evidence["reused_seconds"] = round(saved, 1)
    path = state_dir() / "evidence" / f"{diff.tree}.json"
    previous = json.loads(path.read_text()) if path.exists() else None
    # Evidência mais forte não é rebaixada por uma rodada mais fraca da mesma árvore.
    if not (previous and previous["status"] == "pass" and LEVELS.index(previous["level"]) > LEVELS.index(plan.level)):
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=1))
    (logs / "last.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=1))
    total = sum(r["seconds"] for r in results)
    print(f"\n{'✅' if evidence['status'] == 'pass' else '❌'} {plan.level}: {evidence['status']} em {evidence['seconds']}s (passos somam {total:.0f}s; espera por vaga {waited_total:.0f}s; reaproveitado {saved:.0f}s)")
    if evidence["status"] == "stale":
        print("   ⚠️ a árvore mudou durante a rodada: a evidência não vale para o que está no disco agora")
    if plan.remote:
        print("   Só a CI executa:\n   - " + "\n   - ".join(dict.fromkeys(plan.remote)))
    for note in dict.fromkeys(plan.notes):
        print(f"   ℹ️ {note}")
    return evidence


# ── Subcomandos ───────────────────────────────────────────────────────────


def cmd_origin(root: Path) -> int:
    """Reprova se algum pacote ``shopman*`` vier de fora desta worktree."""
    import importlib

    names = ["config", "shopman.shop", "shopman.storefront", "shopman.backstage", "conversational_commerce"]
    for pkg in package_paths(root):
        for init in (pkg / "shopman").glob("*/__init__.py"):
            names.append(f"shopman.{init.parent.name}")
    bad = []
    for name in sorted(set(names)):
        try:
            mod = importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 — relatar e seguir
            bad.append(f"{name}: não importa ({exc.__class__.__name__}: {exc})")
            continue
        where = Path(getattr(mod, "__file__", None) or list(mod.__path__)[0]).resolve()
        if root.resolve() not in where.parents:
            bad.append(f"{name} → {where}")
    if bad:
        print("✗ código de FORA desta worktree seria testado:\n  " + "\n  ".join(bad))
        print("  Rode pelo `make check-*`/`make preflight` (põe a worktree no PYTHONPATH).")
        return 1
    print(f"✓ {len(set(names))} pacotes importam desta worktree ({root})")
    return 0


def cmd_migrations(root: Path) -> int:
    """Duas migrações com o mesmo número no mesmo app (CLAUDE.md)."""
    bad = []
    for mig in root.glob("**/migrations"):
        if "node_modules" in mig.parts or ".venv" in mig.parts:
            continue
        nums = [p.name.split("_")[0] for p in mig.glob("[0-9][0-9][0-9][0-9]_*.py")]
        dups = sorted({n for n in nums if nums.count(n) > 1})
        if dups:
            bad.append(f"{mig.relative_to(root)}: {', '.join(dups)}")
    if bad:
        print("✗ numeração de migração repetida:\n  " + "\n  ".join(bad))
        return 1
    print("✓ nenhuma numeração de migração repetida")
    return 0


def main_constraints(root: Path) -> str | None:
    """O ``constraints.txt`` do ``origin/main`` (busca antes); None se não der para ler."""
    fetch_main(root)
    out = subprocess.run(["git", "show", "origin/main:constraints.txt"], cwd=root, capture_output=True, text=True)
    return out.stdout if out.returncode == 0 else None


def shared_venv_refusal(root: Path, venv_prefix: Path, main_text: str | None) -> str | None:
    """Motivo para NÃO alinhar a .venv, ou None.

    A .venv da raiz é uma só para todas as worktrees e sessões. Alinhá-la aos pinos
    de uma árvore diferente do main rebaixa (ou sobe) o ambiente de todo mundo: em
    29/11 um venv-sync de worktree velha pôs Unfold 0.107 e Stripe 15 na .venv de
    todas as sessões. Árvore com pinos próprios usa .venv própria na worktree.
    """
    shared = (main_root(root) / ".venv").resolve()
    if venv_prefix.resolve() != shared or main_text is None:
        return None
    if (root / "constraints.txt").read_text() == main_text:
        return None
    return (
        "✗ não alinho a .venv COMPARTILHADA a esta árvore: o constraints.txt daqui difere do\n"
        "  origin/main, e a .venv da raiz serve todas as worktrees e sessões.\n"
        "  - árvore velha: traga o main (git merge origin/main) e rode de novo;\n"
        "  - árvore que muda dependência: .venv própria nesta worktree\n"
        "    (python3.12 -m venv .venv && make install PYTHON=$PWD/.venv/bin/python);\n"
        "    o local_ci e o Makefile passam a usá-la sozinhos.\n"
        "  Forçar mesmo assim (sabendo que afeta todos): SHOPMAN_VENV_SYNC_FORCE=1 make venv-sync"
    )


def cmd_pins(root: Path, fix: bool = False) -> int:
    """A .venv local instala o que o ``constraints.txt`` fixa (paridade com a CI).

    ``--fix`` instala SÓ os pinos divergentes, sob trava de máquina (a .venv é
    uma para todas as worktrees): nada de reinstalar a suíte inteira.
    """
    from importlib import metadata

    def norm(name: str) -> str:
        return re.sub(r"[-_.]+", "-", name).lower()

    installed = {norm(d.metadata["Name"]): d.version for d in metadata.distributions()}
    bad: list[str] = []
    wanted: list[str] = []
    for line in (root / "constraints.txt").read_text().splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)(\[[^\]]*\])?==([^\s;#]+)", line.strip())
        if not m:
            continue
        name, want = norm(m.group(1)), m.group(3)
        have = installed.get(name)
        if have is not None and have != want:
            bad.append(f"{name}: .venv tem {have}, constraints fixa {want}")
            wanted.append(f"{name}=={want}")
    if bad and fix:
        refusal = shared_venv_refusal(root, Path(sys.prefix), main_constraints(root))
        if refusal and not os.environ.get("SHOPMAN_VENV_SYNC_FORCE"):
            print(refusal)
            return 2
        with machine_slot("venv", 1):
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-c", str(root / "constraints.txt"), *wanted], check=True)
        print(f"✓ {len(wanted)} pino(s) alinhado(s) na .venv: {', '.join(wanted)}")
        return cmd_pins(root, fix=False)
    if bad:
        print("✗ a .venv divergiu dos pinos (o local testaria outro conjunto que a CI):\n  " + "\n  ".join(bad))
        print("  Conserte: `make venv-sync` (instala só os pinos divergentes, com trava de máquina).")
        return 1
    print("✓ .venv nos pinos do constraints.txt")
    return 0


def fetch_main(root: Path) -> None:
    """``git fetch origin main`` com nova tentativa: outra worktree buscando ao mesmo
    tempo trava o ref por um instante ("cannot lock ref"), e o `ready` abortava (26/11)."""
    for attempt in range(4):
        try:
            git("fetch", "-q", "origin", "main", cwd=root)
            return
        except subprocess.CalledProcessError:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout.strip()


def find_evidence(tree: str) -> dict | None:
    """Evidência da árvore exata: o arquivo tem o hash no nome e a árvore declarada dentro.

    O `cloud_evidence` já recusava artefato de outra árvore; o mesmo vale para o lado local
    (#4235): arquivo trocado de nome, ou sem `tree`, não promove.
    """
    path = state_dir() / "evidence" / f"{tree}.json"
    if not path.exists():
        return None
    evidence = json.loads(path.read_text())
    return evidence if evidence.get("tree") == tree else None


def promotable(evidence: dict | None) -> bool:
    return bool(evidence) and evidence["status"] == "pass" and evidence["level"] in PROMOTABLE


def cloud_evidence(head: str, tree: str) -> dict | None:
    """Evidência do `preflight-nuvem.yml` para o HEAD exato: run verde do commit, artefato
    `preflight-<head>`, JSON cuja árvore e nível batem. Sem rede ou sem run, ``None``."""
    import tempfile
    try:
        # Sem filtro da API (``--status success`` nem ``--commit``): os dois índices deixaram de listar o
        # run verde do commit (#3907, run 46917762165; #3924, run 46931904354; 02/12/2026). O run verde
        # do HEAD se escolhe aqui, pelo ``headSha`` e pela ``conclusion`` que o próprio gh devolve.
        runs = json.loads(gh("run", "list", "-R", revisor.repo_slug(), "--workflow", "preflight-nuvem.yml",
                             "--json", "databaseId,headSha,conclusion,createdAt", "--limit", "50"))
        do_head = [run for run in runs if run.get("headSha") == head]
        if not do_head:
            return None
        # Dois runs do mesmo head: o mais recente decide; no empate, a falha vence (mesma régua da esteira).
        chave = lambda run: (run.get("createdAt") or "", int(run.get("databaseId") or 0))  # noqa: E731
        recente = max(chave(run) for run in do_head)
        empate = [run for run in do_head if chave(run) == recente]
        green = next((run for run in empate if run.get("conclusion") not in (None, "", "success", "cancelled")), empate[0])
        if green.get("conclusion") != "success":
            return None
        with tempfile.TemporaryDirectory() as tmp:
            gh("run", "download", str(green["databaseId"]), "-R", revisor.repo_slug(), "-n", f"preflight-{head}", "-D", tmp)
            for path in Path(tmp).rglob(f"{tree}.json"):
                data = json.loads(path.read_text())
                if data.get("tree") == tree:
                    data["cloud_run"] = green["databaseId"]
                    return data
    except (subprocess.CalledProcessError, OSError, ValueError):
        return None
    return None


def evidence_line(evidence: dict | None, tree: str) -> str:
    """O que a evidência É. Com a exceção declarada, nunca "verde" se não for (26/11:
    a mensagem antiga dizia "verde" para um preflight 44/45)."""
    if evidence and evidence["level"] == "trilho-rapido":
        return f"🚄 trilho rápido para a árvore {tree[:12]}: a fila roda a bateria pesada"
    if evidence and evidence["status"] == "pass" and evidence["level"] in PROMOTABLE:
        return f"✓ evidência {evidence['level']} verde para a árvore {tree[:12]} ({evidence['seconds']}s, {evidence['started_at']})"
    if evidence:
        return (f"ℹ️ evidência registrada para a árvore {tree[:12]}: {evidence['level']}/{evidence['status']} "
                f"({evidence['started_at']}); promovido pela exceção declarada")
    return f"ℹ️ nenhuma evidência para a árvore {tree[:12]}; promovido pela exceção declarada"


def veredito_problem(pr: int) -> str | None:
    """T4 (DEV-2026-165, passo I4): sem status `revisor` success com a árvore exata do head, o PR
    não enfileira. O mesmo cheque roda na fila (`queue-guard.yml`); as isenções moram em
    `check_commitments.isencao`."""
    return revisor.t4(pr, gh)


def trilho_rapido_do_pr(root: Path, head: str, body: str, files: list[str]) -> str | None:
    """A frente de trilho rápido que o PR cita e traz no diff (DEV-2026-308), ou None; sempre None com a tag go-live-v1.
    Nesse PR o `ready` não pede preflight: a fila roda a bateria pesada na árvore exata que pousa."""
    if not check_commitments.trilho_rapido_vigente(root):
        return None
    for ref in sorted(check_commitments.refs_citadas(body)):
        caminho = check_commitments.ficha_de(ref)
        if caminho not in files:
            continue
        show = subprocess.run(["git", "show", f"{head}:{caminho}"], cwd=root, capture_output=True, text=True)
        try:
            if show.returncode == 0 and check_commitments.cabecalho(show.stdout).get("trilho") == "rapido":
                return ref
        except ValueError:
            continue
    return None


# ── As travas que varrem o repositório (DEV-2026-1580, #5120) ─────────────
# Só rodavam na fila e derrubaram PR lá: de 14 a 23/12, 18 saídas (mais 9 em cascata) por trava que varre o
# repositório e 10 por teste funcional. O dono não as quis na CI do PR; o grave era depender de alguém lembrar
# de rodá-las. O `ready` as roda sozinho, na árvore exata do HEAD, e diz o comando que reproduz.


def travas_do_ready(tree: Path, files: list[str]) -> list[Step]:
    """(0) ``make ruff``, o mesmo alvo da CI (DEV-2026-1601); (a) ``make varredura``; (b) os guardrails do operator-kit e das superfícies que o diff toca.

    Os guardrails do kit leem os apps irmãos (``ci_scope``): superfície tocada leva o kit junto. App sem
    ``node_modules`` deste lock ganha ``npm ci`` antes, como no ``check-fast``; testar com dependência velha
    dava verde falso (#3690).
    """
    steps = [Step("ruff (o alvo que a CI roda)", "make ruff", origin="Makefile#ruff"),
             Step("varredura (pytest -m varredura)", "make varredura", slot="cpu", origin="Makefile#varredura")]
    tocadas = {f.split("/")[1] for f in files if f.startswith("surfaces/") and f.count("/") > 1}
    if tocadas:
        tocadas.add("operator-kit")
    for app in sorted(tocadas, key=lambda d: (d != "operator-kit", d)):  # o kit primeiro: os apps o estendem
        app_dir = tree / "surfaces" / app
        try:
            teste = (json.loads((app_dir / "package.json").read_text()).get("scripts") or {}).get("test", "")
        except (OSError, ValueError):
            continue  # app apagado pelo diff, ou pasta sem pacote
        if not teste.startswith("vitest") or not any((app_dir / "tests").glob("*guardrail*")):
            continue
        cmd = "node_modules/.bin/vitest run guardrail"
        if not deps_current(app_dir):
            cmd = f"npm ci --no-audit --no-fund && shasum -a 256 package-lock.json | cut -d' ' -f1 > node_modules/{LOCK_STAMP} && {cmd}"
        steps.append(Step(f"guardrails de {app}", cmd, cwd=f"surfaces/{app}", slot="cpu", origin="surfaces/*/tests/*guardrail*"))
    return steps


def rodar_travas(tree: Path, py: Path, steps: list[Step], recriar: str = "") -> list[str]:
    """Roda cada trava sob a vaga de máquina e devolve, por reprovação, a cauda da saída e o comando que reproduz.

    ``recriar``: o comando que refaz a árvore do PR quando ela foi uma worktree descartável (PR de outra sessão);
    sem ele, o comando da trava rodado aqui testaria outro código."""
    slots, workers = machine_budget()
    env = base_env(tree, py, workers)
    problemas = []
    for step in steps:
        inicio = time.monotonic()
        with machine_slot(step.slot, slots):
            proc = subprocess.run(step.cmd, shell=True, cwd=tree / step.cwd, env=env, capture_output=True, text=True)
        print(f"{'✓' if proc.returncode == 0 else '✗'} {step.name} ({time.monotonic() - inicio:.0f}s)", flush=True)
        if proc.returncode:
            cauda = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
            onde = recriar + ("" if step.cwd == "." else f"cd {step.cwd} && ")
            problemas.append(f"{step.name} reprova; reproduza com `{onde}{step.cmd}`:\n    " + cauda.replace("\n", "\n    "))
    return problemas


@contextlib.contextmanager
def arvore_do_pr(root: Path, head: str, pr: int, aqui: bool):
    """A árvore exata do HEAD: esta worktree quando está nele; senão (PR de outra sessão, Dependabot), uma
    worktree descartável no HEAD do PR, apagada no fim."""
    if aqui:
        yield root
        return
    destino = main_root(root) / ".claude" / "worktrees" / f"ready-{pr}-{head[:9]}"
    subprocess.run(["git", "worktree", "remove", "--force", str(destino)], cwd=root, capture_output=True)  # sobra de um `ready` cortado
    git("worktree", "add", "--detach", "-f", str(destino), head, cwd=root)
    try:
        yield destino
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(destino)], cwd=root, capture_output=True)


def cmd_ready(root: Path, py: Path, pr: int, sem_preflight: str | None, dry_run: bool) -> int:
    """Promove o PR à fila só com evidência para o HEAD exato."""
    fetch_main(root)  # antes de qualquer gh/git: o ledger e a base que se conferem são os do main de agora
    problems: list[str] = []
    info = json.loads(gh("pr", "view", str(pr), "-R", revisor.repo_slug(), "--json", "headRefOid,headRefName,isDraft,state,baseRefName,body,mergeable,author,createdAt,files"))
    head = info["headRefOid"]
    local_head = git("rev-parse", "HEAD", cwd=root)
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=root, capture_output=True, text=True).stdout.strip()
    aqui = local_head == head
    arvore_usavel = True  # suja ou sem push, as travas testariam outra árvore: o problema já barra
    if aqui:
        status = git("status", "--porcelain", cwd=root)
        if status:
            arvore_usavel = False
            problems.append("árvore suja (commite ou descarte antes):\n    " + status.replace("\n", "\n    "))
    elif branch == info["headRefName"]:
        arvore_usavel = False
        problems.append(f"o PR #{pr} aponta para {head[:9]}, esta worktree está em {local_head[:9]} (falta push?)")
    else:
        # PR de outra sessão (ou do Dependabot): a evidência é da ÁRVORE e mora na
        # máquina, então vale de qualquer worktree. Busca o HEAD do PR para achá-la.
        subprocess.run(["git", "fetch", "-q", "origin", f"pull/{pr}/head"], cwd=root)
        print(f"ℹ️ PR #{pr} não está nesta worktree: confiro o HEAD dele ({head[:9]}) pela evidência guardada na máquina")
    tree = git("rev-parse", f"{head}^{{tree}}", cwd=root)
    if info["isDraft"]:
        problems.append(f"o PR #{pr} é draft: `gh pr ready {pr}` primeiro")
    if info["mergeable"] == "CONFLICTING":
        problems.append(f"o PR #{pr} conflita com {info['baseRefName']}: atualize o branch")
    evidence = find_evidence(tree)
    if not sem_preflight and (rapida := trilho_rapido_do_pr(root, head, info["body"] or "", [f["path"] for f in info.get("files") or []])):
        print(f"🚄 trilho rápido ({rapida}): sem preflight, a fila roda a bateria pesada; a prova vermelho-verde é da CI do PR")
        evidence = {"level": "trilho-rapido", "status": "pass", "seconds": 0, "started_at": "-"}
    elif not sem_preflight and not promotable(evidence):
        # Um `check-fast` local da mesma árvore (nível que não promove) não pode esconder
        # o preflight verde da nuvem.
        cloud = cloud_evidence(head, tree)
        if cloud:
            evidence = cloud
            print(f"☁️ evidência do preflight na nuvem (run {evidence['cloud_run']})")
    if sem_preflight:
        print(f"⚠️ promovendo SEM preflight, por decisão explícita: {sem_preflight}")
    elif evidence and evidence["level"] == "trilho-rapido":
        pass
    elif not evidence:
        problems.append(f"sem evidência para a árvore {tree[:12]}: rode `make preflight` nesta worktree")
    elif evidence["status"] != "pass" or evidence["level"] not in PROMOTABLE:
        problems.append(f"a evidência da árvore {tree[:12]} é {evidence['level']}/{evidence['status']}: rode `make preflight` até ficar verde")
    # O que só o corpo do PR decide, e que derrubava PR na fila (#3354), e as travas que varrem o repositório
    # (DEV-2026-1580): tudo na árvore exata do HEAD.
    with arvore_do_pr(root, head, pr, aqui or not arvore_usavel) as arvore:
        env = {**os.environ, "PR_BODY": info["body"] or ""}
        if arvore_usavel:
            # Com a base, como na CI do PR, o gate lista os arquivos do PR e confere o teto da tarefa (T2).
            env["PR_BASE_SHA"] = git("merge-base", head, "origin/main", cwd=arvore)
        reproduz_corpo = (f'PR_BODY="$(gh pr view {pr} --json body -q .body)" PR_BASE_SHA="$(git merge-base origin/main HEAD)" '
                          ".venv/bin/python scripts/check_commitments.py --pr-body-env --no-fail-overdue --with-issues")
        for name, cmd, reproduz in (
            ("Ficou de fora declarado", [str(py), "scripts/check_ficou_de_fora.py", "--pr", str(pr)],
             f".venv/bin/python scripts/check_ficou_de_fora.py --pr {pr}"),
            # A decisão de camada (dono, 30/11/2026): onde o problema mora e por que não é remendo.
            ("Camada declarada", [str(py), "scripts/check_camada.py", "--pr", str(pr)], f".venv/bin/python scripts/check_camada.py --pr {pr}"),
            # Os mesmos argumentos da CI (runtime-gate.yml): sem autor e data, o PR do
            # Dependabot, que a CI isenta, era barrado aqui (28/11, #3357).
            ("Compromissos", [str(py), "scripts/check_commitments.py", "--pr-body-env", "--no-fail-overdue", "--with-issues",
                              "--pr-created", info.get("createdAt") or "", "--author", (info.get("author") or {}).get("login", "")],
             reproduz_corpo),
        ):
            proc = subprocess.run(cmd, cwd=arvore, env=env, capture_output=True, text=True)
            if proc.returncode:
                problems.append(f"{name} reprova o corpo do PR; reproduza com `{reproduz}`:\n    "
                                + (proc.stdout + proc.stderr).strip().replace("\n", "\n    "))
        if arvore_usavel:
            files = git("diff", "--name-only", env["PR_BASE_SHA"], head, cwd=arvore).splitlines()
            # PR de outra sessão: a árvore descartável some no fim, então a recusa diz o HEAD e como refazê-la.
            recriar = "" if aqui else (f"git fetch origin pull/{pr}/head && git worktree add --detach ../ready-{pr} {head}"
                                       f" && cd ../ready-{pr} && ")
            problems += rodar_travas(arvore, py, travas_do_ready(arvore, files), recriar)
    recusa = veredito_problem(pr)
    if recusa:
        problems.append(recusa)
    behind = int(git("rev-list", "--count", f"{head}..origin/main", cwd=root) or 0)
    if behind:
        mine = set(git("diff", "--name-only", f"{git('merge-base', head, 'origin/main', cwd=root)}", head, cwd=root).splitlines())
        theirs = set(git("diff", "--name-only", f"{head}...origin/main", cwd=root).splitlines())
        overlap = sorted(mine & theirs)
        msg = f"o main andou {behind} commit(s) desde a sua base"
        print(f"ℹ️ {msg}" + (f"; e mexeu nos MESMOS arquivos: {', '.join(overlap[:8])} — considere atualizar e rodar o preflight de novo" if overlap else " (sem arquivo em comum)"))
    if problems:
        print(f"✗ PR #{pr} não vai para a fila:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print(evidence_line(evidence, tree))
    # Sem flag de estratégia: com fila obrigatória, a fila é dona (esteira-stop-hook).
    # --match-head-commit: se alguém empurrar depois desta conferência, o GitHub recusa.
    cmd = ["gh", "pr", "merge", str(pr), "-R", revisor.repo_slug(), "--auto", "--match-head-commit", head]
    if dry_run:
        print("(dry-run) " + " ".join(cmd))
        return 0
    subprocess.run(cmd, check=True)
    if sem_preflight:  # só o que de fato foi promovido entra no registro das exceções
        override = {"pr": pr, "head": head, "tree": tree, "reason": sem_preflight, "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "worktree": str(root)}
        with open(state_dir() / "overrides.jsonl", "a") as fh:
            fh.write(json.dumps(override, ensure_ascii=False) + "\n")
    print(f"✓ PR #{pr} com auto-merge no HEAD {head[:9]}; a fila testa a árvore candidata inteira.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        p = sub.add_parser(name)
        p.add_argument("level", nargs="?" if name == "plan" else None, choices=LEVELS, default="preflight")
        p.add_argument("--base", default="origin/main")
        p.add_argument("--keep-going", action="store_true", help="não para na primeira falha")
        p.add_argument("--json", action="store_true")
    sub.add_parser("origin")
    p = sub.add_parser("readers", help="testes do app que leem docs/ (grupo da fila só de docs), ou os que leem surfaces/")
    p.add_argument("app", choices=("shop", "backstage", "storefront", "surfaces"))
    sub.add_parser("migrations")
    p = sub.add_parser("pins")
    p.add_argument("--fix", action="store_true")
    p = sub.add_parser("ready")
    p.add_argument("pr", type=int)
    p.add_argument("--sem-preflight", metavar="MOTIVO")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("evidence")
    p.add_argument("ref", nargs="?", default="HEAD")
    args = parser.parse_args()

    root = repo_root()
    py = venv_python(root)
    # Tudo o que importa Django/yaml roda na .venv canônica, com a worktree na frente.
    if Path(sys.executable).resolve() != py.resolve() and args.command in ("plan", "run", "origin", "pins"):
        env = base_env(root, py, machine_budget()[1])
        os.execve(str(py), [str(py), __file__, *sys.argv[1:]], env)

    if args.command == "origin":
        return cmd_origin(root)
    if args.command == "readers":
        files = tests_reading(root, SURFACE_PATH_RE) if args.app == "surfaces" else docs_readers(root, args.app)
        print("\n".join(files))
        return 0 if files else 1
    if args.command == "migrations":
        return cmd_migrations(root)
    if args.command == "pins":
        return cmd_pins(root, fix=args.fix)
    if args.command == "evidence":
        ref = args.ref
        tree = ref if re.fullmatch(r"[0-9a-f]{40}", ref) and find_evidence(ref) else git("rev-parse", f"{ref}^{{tree}}", cwd=root)
        ev = find_evidence(tree)
        print(json.dumps(ev, ensure_ascii=False, indent=1) if ev else f"sem evidência para a árvore {tree}")
        return 0 if ev and ev["status"] == "pass" else 1
    if args.command == "ready":
        return cmd_ready(root, py, args.pr, args.sem_preflight, args.dry_run)

    if args.level != "fast":  # o rápido usa o origin/main que já está aqui
        subprocess.run(["git", "fetch", "-q", "origin", "main"], cwd=root)
    diff = compute_diff(root, args.base)
    _, workers = machine_budget()
    plan = build_plan(root, py, args.level, diff, workers)
    if args.command == "plan":
        if args.json:
            print(json.dumps({"diff": asdict(diff), **asdict(plan)}, ensure_ascii=False, indent=1))
        else:
            print(f"{args.level}: {len(diff.files)} arquivo(s), escopo {plan.scope}")
            for s in plan.steps:
                print(f"  - [{s.slot}] {s.name}  ({s.origin})")
            for r in dict.fromkeys(plan.remote):
                print(f"  · remoto: {r}")
            for n in dict.fromkeys(plan.notes):
                print(f"  ℹ️ {n}")
        return 0
    evidence = run_plan(root, py, plan, diff, keep_going=args.keep_going or args.level in ("preflight", "full"))
    return 0 if evidence["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
