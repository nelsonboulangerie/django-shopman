"""CI local-first (DEV-2026-098): o executor imita a CI sem inventar lista.

Sem Django: roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import ci_baseline  # noqa: E402
import local_ci  # noqa: E402

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda (DEV-2026-210).
EXERCISES = (
    ".*",  # qualquer arquivo de versão na raiz (.nvmrc, .node-version, .tool-versions)
    ".github/workflows/*.y*ml",
    ".github/required-status-checks.json",
    "docs/architecture/orchestrator-units.json",
    "docs/plans/CI-DX-LOCAL-FIRST-PLAN.md",
    "scripts/surface_contract.mjs",
    "scripts/install_playwright_browsers.mjs",
)

yaml = pytest.importorskip("yaml")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "old.py").write_text("y = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def test_diff_pega_o_que_nao_foi_commitado_e_os_dois_lados_da_renomeacao(repo, monkeypatch):
    _git(repo, "checkout", "-qb", "frente")
    _git(repo, "mv", "old.py", "new.py")
    (repo / "a.py").write_text("x = 2\n")  # sujo, sem commit
    (repo / "novo.py").write_text("z = 1\n")  # não rastreado
    diff = local_ci.compute_diff(repo, "main")
    assert {"a.py", "old.py", "new.py", "novo.py"} <= set(diff.files)
    assert "old.py" in diff.deleted


def test_hash_da_arvore_e_o_do_commit_que_contem_exatamente_o_testado(repo):
    (repo / "a.py").write_text("x = 3\n")
    (repo / "b.py").write_text("b = 1\n")
    tested = local_ci.working_tree_hash(repo)
    assert _git(repo, "status", "--porcelain")  # índice real intocado
    _git(repo, "add", "a.py", "b.py")
    _git(repo, "commit", "-qm", "frente")
    assert _git(repo, "rev-parse", "HEAD^{tree}") == tested
    (repo / "c.py").write_text("c = 1\n")  # qualquer byte a mais invalida
    assert local_ci.working_tree_hash(repo) != tested


def test_espelho_do_workflow_adapta_sem_inventar(tmp_path):
    wf = tmp_path / ".github/workflows"
    wf.mkdir(parents=True)
    (wf / "x.yml").write_text(
        yaml.safe_dump(
            {
                "jobs": {
                    "q": {
                        "name": "Quality",
                        "steps": [
                            {"uses": "actions/checkout@v7"},
                            {"name": "Create virtualenv", "run": "python -m venv .venv"},
                            {"name": "Lint", "run": ".venv/bin/ruff check ."},
                            {"name": "Tag", "run": "git fetch --force --depth=1 origin tag go-live-v1 || true"},
                            {"name": "Guard", "run": "python -m pip install --quiet pyyaml\npython scripts/g.py"},
                            {"name": "Make", "run": "make test-migrations"},
                            {"name": "So no PR", "if": "github.event_name == 'pull_request'", "run": "echo"},
                            {"name": "Expr", "run": 'echo "${{ github.sha }}"'},
                            {"name": "PG", "env": {"DATABASE_URL": "postgres://x"}, "run": "manage.py check"},
                        ],
                    }
                }
            }
        )
    )
    py = Path("/v/bin/python")
    remote: list[str] = []
    steps = {s.name.split(" › ")[1]: s for s in local_ci.mirror_job(tmp_path, py, "x.yml", "q", remote)}
    assert set(steps) == {"Lint", "Tag", "Guard", "Make"}
    assert "/v/bin/ruff check ." in steps["Lint"].cmd
    assert "--depth" not in steps["Tag"].cmd  # o .git é de todas as worktrees
    assert "pip install" not in steps["Guard"].cmd and "/v/bin/python scripts/g.py" in steps["Guard"].cmd
    assert "make PYTHON=/v/bin/python test-migrations" in steps["Make"].cmd
    assert any("So no PR" in r for r in remote)
    assert any("Expr" in r for r in remote)
    assert any("PG" in r and "PostgreSQL" in r for r in remote)


def test_espelho_le_os_jobs_reais_que_o_executor_usa():
    py = Path("/v/bin/python")
    for workflow, job in (
        ("runtime-gate.yml", "quality"),
        ("runtime-gate.yml", "silent-swallow-gate"),
        ("runtime-gate.yml", "admin-gate"),
        ("surfaces-gate.yml", "surface-versions"),
    ):
        steps = local_ci.mirror_job(ROOT, py, workflow, job, [])
        assert steps, f"{workflow}#{job} sumiu ou mudou de forma: o executor local perderia paridade"


def test_testes_focados_por_modulo_e_por_pacote():
    found = local_ci.focused_tests(ROOT, ["scripts/ci_scope.py", "packages/utils/shopman/utils/monetary.py"])
    assert "scripts/tests/test_ci_scope.py" in found["."]
    # Core: a suíte inteira do pacote — quem testa format_money é test_money_field.py
    assert found["packages/utils"] == ["."]


def test_testes_focados_incluem_quem_importa_o_modulo():
    found = local_ci.focused_tests(ROOT, ["shopman/shop/lifecycle.py"])
    hits = found["."]
    assert any(h.endswith("test_lifecycle.py") or "lifecycle" in h for h in hits)
    assert all(h.startswith(("shopman/", "scripts/tests/")) for h in hits)


def test_plano_doc_so_e_leve_e_nao_roda_suite_python(monkeypatch):
    diff = local_ci.Diff("origin/main", "0" * 40, ["docs/x.md"], [], "t" * 40)
    plan = local_ci.build_plan(ROOT, Path("/v/bin/python"), "impact", diff, 4)
    names = [s.name for s in plan.steps]
    assert not any(n.startswith("Testes (") for n in names)
    assert any(n.startswith("Quality + deploy contract") for n in names)


def test_preflight_de_core_alcanca_shop_e_backstage():
    diff = local_ci.Diff("origin/main", "0" * 40, ["packages/refs/shopman/refs/registry.py"], [], "t" * 40)
    plan = local_ci.build_plan(ROOT, Path("/v/bin/python"), "preflight", diff, 4)
    names = [s.name for s in plan.steps]
    assert "Testes (test-shop) — fila" in names and "Testes (test-backstage) — fila" in names
    assert any("Coverage Gate" in r for r in plan.remote)


def test_migracao_com_numero_repetido_reprova(tmp_path, capsys):
    mig = tmp_path / "app/migrations"
    mig.mkdir(parents=True)
    (mig / "0002_a.py").write_text("")
    (mig / "0002_b.py").write_text("")
    assert local_ci.cmd_migrations(tmp_path) == 1
    assert "0002" in capsys.readouterr().out


def test_baseline_da_fila_mede_o_grupo_pelo_ultimo_gate():
    def run(name, created, updated, conclusion="success"):
        return {"name": name, "head_branch": "gh-readonly-queue/main/pr-1-x", "head_sha": "s", "status": "completed",
                "conclusion": conclusion, "created_at": created, "updated_at": updated, "run_started_at": created}

    rep = ci_baseline.analyse_queue([
        run("Runtime Gate", "2026-11-25T10:00:00Z", "2026-11-25T10:20:00Z"),
        run("Surfaces Gate", "2026-11-25T10:00:00Z", "2026-11-25T10:16:00Z"),
        run("Cache do main (Playwright e npm)", "2026-11-25T10:00:00Z", "2026-11-25T11:00:00Z"),
    ])
    assert rep["outcome"] == {"success": 1}
    assert rep["success_wall"]["p50_min"] == 20.0
    assert rep["critical_path_last_to_finish"] == {"Runtime Gate": 1}
    json.dumps(rep)  # serializável para o --json


# ── Hook de promoção (scripts/preflight_merge_guard.py) ──────────────────

import preflight_merge_guard as guard  # noqa: E402


@pytest.fixture
def evidence_home(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOPMAN_LOCAL_CI_HOME", str(tmp_path))
    (tmp_path / "evidence").mkdir()

    def fake_gh(*args):
        if args[:2] == ("pr", "view"):
            return json.dumps({"number": 7, "headRefOid": "c" * 40, "isDraft": False})
        if args[0] == "api":
            return "t" * 40
        raise AssertionError(args)

    monkeypatch.setattr(guard, "gh", fake_gh)
    return tmp_path


@pytest.mark.parametrize("cmd", ["git status", "gh pr view 7", "gh pr merge 7 --disable-auto", "gh pr merge 7 -R outro/repo --auto"])
def test_hook_ignora_o_que_nao_promove(cmd, evidence_home):
    assert guard.decide(cmd)[0]


def test_hook_barra_merge_sem_evidencia_e_ensina_o_caminho(evidence_home):
    ok, msg = guard.decide("gh pr merge 7 --auto --merge")
    assert not ok and "make preflight && make ready pr=7" in msg and "SHOPMAN_SEM_PREFLIGHT" in msg


def test_hook_deixa_passar_com_preflight_verde_da_arvore(evidence_home):
    (evidence_home / "evidence" / ("t" * 40 + ".json")).write_text(json.dumps({"level": "preflight", "status": "pass"}))
    assert guard.decide("cd x && gh pr merge 7 --auto --merge")[0]


@pytest.mark.parametrize("level,status", [("impact", "pass"), ("preflight", "fail"), ("preflight", "stale")])
def test_hook_nao_aceita_evidencia_fraca(evidence_home, level, status):
    (evidence_home / "evidence" / ("t" * 40 + ".json")).write_text(json.dumps({"level": level, "status": status}))
    assert not guard.decide("gh pr merge 7 --auto")[0]


def test_hook_registra_o_motivo_de_quem_promove_sem_preflight(evidence_home):
    assert guard.decide('SHOPMAN_SEM_PREFLIGHT="hotfix do caixa" gh pr merge 7 --auto')[0]
    line = json.loads((evidence_home / "overrides.jsonl").read_text().splitlines()[-1])
    assert line["reason"] == "hotfix do caixa" and line["pr"] == "7"


def test_hook_falha_aberto_sem_gh(evidence_home, monkeypatch):
    def boom(*args):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(guard, "gh", boom)
    assert guard.decide("gh pr merge 7 --auto")[0]


def test_comparacao_de_runner_agrupa_o_benchmark_pelo_alvo(monkeypatch):
    def run(i, name):
        return {"id": i, "name": name, "status": "completed"}

    jobs = {
        1: [
            {"name": "test-backstage-rest · ubuntu-latest · 1", "conclusion": "success", "labels": ["ubuntu-latest"],
             "started_at": "2026-11-25T10:00:00Z", "completed_at": "2026-11-25T10:14:00Z"},
            {"name": "test-backstage-rest · ubicloud-standard-8 · 1", "conclusion": "success", "labels": ["ubicloud-standard-8"],
             "started_at": "2026-11-25T10:00:00Z", "completed_at": "2026-11-25T10:07:00Z"},
            {"name": "test-shop-rest · ubuntu-latest · 1", "conclusion": "failure", "labels": ["ubuntu-latest"],
             "started_at": "2026-11-25T10:00:00Z", "completed_at": "2026-11-25T10:09:00Z"},
        ]
    }
    monkeypatch.setattr(ci_baseline, "jobs_for_run", lambda cache, rid: jobs[rid])
    rows = ci_baseline.compare_runners(None, [run(1, "Benchmark de runner")])
    assert len(rows) == 1  # job vermelho e job em um runner só não entram
    row = rows[0]
    assert row["job"] == "test-backstage-rest" and row["reference"] == "ubuntu-latest"
    assert row["runners"]["ubicloud-standard-8"]["speedup"] == 2.0


# ── Shards por peso e trava do custo (DEV-2026-098: "não deixar a sacada se perder") ──

import check_test_cost  # noqa: E402
import test_shards  # noqa: E402


def test_particao_cobre_cada_arquivo_uma_vez_e_e_deterministica():
    files = [f"t/test_{i:03d}.py" for i in range(40)]
    weights = {f: float((i * 37) % 11 + 1) for i, f in enumerate(files)}
    for n in (1, 2, 3, 5):
        parts = test_shards.partition(files, n, weights)
        flat = [f for p in parts for f in p]
        assert sorted(flat) == files and len(flat) == len(set(flat))
        assert parts == test_shards.partition(list(reversed(files)), n, weights)


def test_particao_equilibra_pelo_peso_e_arquivo_novo_entra_com_a_mediana():
    weights = {"a.py": 100.0, "b.py": 60.0, "c.py": 40.0}
    parts = test_shards.partition(["a.py", "b.py", "c.py", "novo.py"], 2, weights)
    loads = [sum(weights.get(f, 60.0) for f in p) for p in parts]
    assert max(loads) - min(loads) <= 60.0
    assert any("novo.py" in p for p in parts)


def test_arquivo_listado_que_nao_existe_reprova_alto():
    with pytest.raises(SystemExit, match="não existe"):
        test_shards.expand(["shopman/backstage/tests/test_que_nao_existe.py"], [])


def _cost(monkeypatch, tmp_path, calls, baseline, seed_list=(), heavy_list=()):
    base = tmp_path / "baseline.json"
    base.write_text(json.dumps({"seed_calls": baseline}))
    monkeypatch.setattr(check_test_cost, "BASELINE", base)
    monkeypatch.setattr(check_test_cost, "seed_calls", lambda: calls)
    lists = {"BACKSTAGE_SEED_TESTS": list(seed_list), "BACKSTAGE_HEAVY_TESTS": list(heavy_list)}
    monkeypatch.setattr(check_test_cost, "make_list", lambda var: lists[var])
    monkeypatch.setattr(check_test_cost, "shard_specs", lambda: [])
    monkeypatch.setattr(check_test_cost, "load_weights", lambda path: {})
    monkeypatch.setattr(sys, "argv", ["check_test_cost.py"])
    return check_test_cost.main()


def test_trava_reprova_teste_novo_que_paga_o_seed_completo(monkeypatch, tmp_path, capsys):
    f = "shopman/shop/tests/test_novo.py"
    assert _cost(monkeypatch, tmp_path, {f: 1}, {}) == 1
    out = capsys.readouterr().out
    assert f in out and "--update" in out


def test_trava_reprova_quem_semeia_no_rest_do_backstage(monkeypatch, tmp_path, capsys):
    f = "shopman/backstage/tests/test_x.py"
    assert _cost(monkeypatch, tmp_path, {f: 1}, {f: 1}) == 1
    assert "BACKSTAGE_SEED_TESTS" in capsys.readouterr().out
    assert _cost(monkeypatch, tmp_path, {f: 1}, {f: 1}, seed_list=[f]) == 0


def test_trava_deixa_diminuir_e_pede_update(monkeypatch, tmp_path, capsys):
    f = "shopman/shop/tests/test_y.py"
    assert _cost(monkeypatch, tmp_path, {}, {f: 2}) == 0
    assert "--update" in capsys.readouterr().out


def test_trava_real_do_repositorio_passa():
    proc = subprocess.run([sys.executable, str(SCRIPTS / "check_test_cost.py")], cwd=ROOT, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_partes_concordam_entre_makefile_matriz_e_coverage_gate():
    """Mudar o número de partes num lugar só deixaria shard sem rodar ou cobertura faltando."""
    seed_parts = int(check_test_cost.make_list("BACKSTAGE_SEED_PARTS")[0])
    rest_parts = int(check_test_cost.make_list("BACKSTAGE_REST_PARTS")[0])
    heavy_parts = int(check_test_cost.make_list("BACKSTAGE_HEAVY_PARTS")[0])
    expected = (
        {f"seed-{k}" for k in range(1, seed_parts + 1)}
        | {f"rest-{k}" for k in range(1, rest_parts + 1)}
        | {f"heavy-{k}" for k in range(1, heavy_parts + 1)}
    )
    wf = yaml.safe_load((ROOT / ".github/workflows/runtime-gate.yml").read_text())
    assert set(wf["jobs"]["tests-backstage-shards"]["strategy"]["matrix"]["shard"]) == expected
    gate = next(s for s in wf["jobs"]["coverage-gate"]["steps"] if "COVERAGE_SHARDS" in (s.get("env") or {}))
    listed = set(gate["env"]["COVERAGE_SHARDS"].split())
    assert {f"backstage-{s}" for s in expected} <= listed
    shop_parts = int(check_test_cost.make_list("SHOP_REST_PARTS")[0])
    shop = {f"rest-{k}" for k in range(1, shop_parts + 1)} | {"heavy"}
    assert set(wf["jobs"]["tests-shop-shards"]["strategy"]["matrix"]["shard"]) == shop
    assert {f"shop-{s}" for s in shop} <= listed
    # nada além dos shards que existem: cobertura velha esperada travaria o gate
    assert listed == {"test-storefront"} | {f"backstage-{s}" for s in expected} | {f"shop-{s}" for s in shop}


# ── Piloto da Ubicloud: seletor dos jobs de navegador com teto (scripts/ci_browser_runner.py) ──

import ci_browser_runner as browser  # noqa: E402

PILOT = {"EVENT": "merge_group", "CI_BROWSER_RUNNER": "ubicloud-standard-4", "CI_BROWSER_SINCE": "2026-11-26T12:00:00Z"}


@pytest.mark.parametrize("env", [
    {**PILOT, "EVENT": "pull_request"},
    {**PILOT, "CI_BROWSER_RUNNER": ""},
    {**PILOT, "CI_BROWSER_SINCE": ""},
])
def test_seletor_fica_no_gratis_fora_da_fila_ou_sem_piloto(env, monkeypatch):
    monkeypatch.delenv("CI_LINUX_RUNNER", raising=False)
    runner, _ = browser.choose(env, lambda since: pytest.fail("não deve nem consultar a API"))
    assert runner == "ubuntu-latest"


def test_seletor_usa_o_piloto_dentro_do_orcamento():
    runner, reason = browser.choose({**PILOT, "CI_BROWSER_BUDGET_USD": "8"}, lambda since: 10)
    assert runner == "ubicloud-standard-4" and "US$ 1.50 de US$ 8.00" in reason  # 10 × 0,15 medido


def test_seletor_volta_ao_gratis_ao_esgotar_o_orcamento(monkeypatch):
    monkeypatch.delenv("CI_LINUX_RUNNER", raising=False)
    # 54 grupos × 0,15 = 8,10 ≥ 8: grátis ANTES do corte de 10 da Ubicloud (que travaria a fila)
    runner, reason = browser.choose({**PILOT, "CI_BROWSER_BUDGET_USD": "8"}, lambda since: 54)
    assert runner == "ubuntu-latest" and "esgotado" in reason


def test_orcamento_conta_so_o_mes_corrente():
    """Virou o mês, a conta recomeça (o mesmo ciclo do corte da Ubicloud); antes, nunca reabria (29/11)."""
    import datetime as dt
    asked = []

    def count(since):
        asked.append(since)
        return 0

    browser.choose(PILOT, count, now=dt.datetime(2026, 11, 28, 15, tzinfo=dt.UTC))
    browser.choose(PILOT, count, now=dt.datetime(2026, 12, 3, 9, tzinfo=dt.UTC))
    assert asked == ["2026-11-26T12:00:00Z", "2026-12-01T00:00:00Z"]


def test_seletor_erro_de_api_vira_gratis(monkeypatch):
    monkeypatch.delenv("CI_LINUX_RUNNER", raising=False)

    def boom(since):
        raise TimeoutError("api")

    runner, reason = browser.choose(PILOT, boom)
    assert runner == "ubuntu-latest" and "erro" in reason


def test_jobs_do_piloto_nunca_pulam_check_obrigatorio():
    """`needs: scope` + `!cancelled()`: scope que falha não pode PULAR check obrigatório (contaria verde)."""
    wf = yaml.safe_load((ROOT / ".github/workflows/omotenashi-gate.yml").read_text())
    for job in ("omotenashi-browser-qa", "storefront-e2e"):
        assert "!cancelled()" in wf["jobs"][job]["if"]
        assert "|| vars.CI_LINUX_RUNNER || 'ubuntu-latest'" in wf["jobs"][job]["runs-on"]


class _FakeGh:
    def __init__(self, issues=()):
        self.issues, self.calls = list(issues), []

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] != ("issue", "list"):
            return ""
        assert "--jq" not in args  # o falso não aplica jq: devolve o JSON que o gh devolveria
        campos = args[args.index("--json") + 1].split(",")
        return json.dumps([{c: issue[c] for c in campos} for issue in self.issues])


PARECIDAS = [  # a busca do GitHub casa o título que contém a frase: as parecidas vêm na frente
    {"number": 3813, "title": "Recalibrar o custo por grupo do piloto da Ubicloud com a fatura de novembro"},
    {"number": 3900, "title": f"{browser.ISSUE_TITLE} em novembro"},
]


def test_queda_nao_pedida_abre_uma_issue_so():
    env = {**PILOT, "ALERT": "true", "REASON": "orçamento do piloto esgotado: …", "RUN_URL": "u"}
    gh = _FakeGh()
    assert browser.notify(env, gh) == "issue aberta"
    assert any(c[:2] == ("issue", "create") for c in gh.calls)
    gh2 = _FakeGh(issues=[{"number": 77, "title": browser.ISSUE_TITLE}])  # já existe: não duplica nem comenta a cada grupo
    assert browser.notify(env, gh2) == "estado já registrado: nada a fazer"
    assert not any(c[:2] in {("issue", "create"), ("issue", "comment")} for c in gh2.calls)


def test_queda_chega_ao_dono_atribuida():
    env = {**PILOT, "ALERT": "true", "RUN_URL": "u", "ASSIGNEE": "dono"}
    gh = _FakeGh()
    assert browser.notify(env, gh) == "issue aberta, atribuída a dono"
    create = next(c for c in gh.calls if c[:2] == ("issue", "create"))
    assert create[-2:] == ("--assignee", "dono")


def test_atribuir_que_falha_nao_cala_o_aviso():
    class _Recusa(_FakeGh):
        def __call__(self, *args):
            if "--assignee" in args:
                raise RuntimeError("could not assign user")
            return super().__call__(*args)

    gh = _Recusa()
    env = {**PILOT, "ALERT": "true", "RUN_URL": "u", "ASSIGNEE": "fulano"}
    assert browser.notify(env, gh) == "issue aberta"
    assert any(c[:2] == ("issue", "create") and "--assignee" not in c for c in gh.calls)


def test_voltou_ao_pago_fecha_a_issue():
    gh = _FakeGh(issues=[{"number": 77, "title": browser.ISSUE_TITLE}])
    env = {**PILOT, "ALERT": "false", "RUN_URL": "u", "REASON": "dentro do orçamento"}
    assert browser.notify(env, gh) == "issue #77 fechada"
    assert [c for c in gh.calls if c[:2] in {("issue", "comment"), ("issue", "close")}] == [  # a volta diz onde e por quê, antes de fechar
        ("issue", "comment", "77", "--body", "Voltou ao pago neste grupo: u (dentro do orçamento). Fechando."),
        ("issue", "close", "77")]


def _tocou_parecida(gh):
    return any(n in c for c in gh.calls for n in ("3813", "3900"))


def test_vigia_fecha_so_a_issue_de_titulo_exato():
    gh = _FakeGh(issues=[*PARECIDAS, {"number": 77, "title": browser.ISSUE_TITLE}])
    assert browser.notify({**PILOT, "ALERT": "false", "RUN_URL": "u"}, gh) == "issue #77 fechada"
    assert ("issue", "close", "77") in gh.calls and not _tocou_parecida(gh)


def test_vigia_abre_a_sua_com_issue_de_titulo_parecido_aberta():
    gh = _FakeGh(issues=PARECIDAS)
    assert browser.notify({**PILOT, "ALERT": "true", "RUN_URL": "u"}, gh) == "issue aberta"
    assert any(c[:2] == ("issue", "create") for c in gh.calls) and not _tocou_parecida(gh)
    gh = _FakeGh(issues=PARECIDAS)
    assert browser.notify({**PILOT, "ALERT": "false", "RUN_URL": "u"}, gh) == "estado já registrado: nada a fazer"
    assert not _tocou_parecida(gh)


# ── As vigias de issue fixa pegam só a de título igual (DEV-2026-205, #4165) ──


def _parecidas(t):
    return [{"number": 3900, "title": f"{t} em novembro"}, {"number": 3901, "title": f"Investigar por que {t.lower()}"}]


def test_issue_aberta_e_so_a_de_titulo_exato():
    from issue_aberta import issue_aberta
    t = browser.ISSUE_TITLE
    gh = _FakeGh(issues=[*({**p, "body": "x"} for p in PARECIDAS), {"number": 77, "title": t, "body": "b"}])
    assert issue_aberta(gh, t)["number"] == 77
    assert issue_aberta(_FakeGh(issues=PARECIDAS), t) is None
    assert issue_aberta(gh, t, "body")["body"] == "b"
    assert gh.calls[-1] == ("issue", "list", "--state", "open", "--search", f'in:title "{t}"', "--json", "number,title,body")


def test_issue_aberta_na_linha_de_comando(gh_falso):
    t = browser.ISSUE_TITLE
    argv = ["python3", "scripts/issue_aberta.py", t]
    proc, _ = gh_falso(argv, [*_parecidas(t), {"number": 77, "title": t}], ROOT)
    assert (proc.returncode, proc.stdout) == (0, "77\n")
    proc, _ = gh_falso(argv, _parecidas(t), ROOT)
    assert (proc.returncode, proc.stdout) == (0, "\n")
    proc, _ = gh_falso(argv, _parecidas(t), ROOT, {"GH_FALSO_FALHA": "1"})
    assert proc.returncode != 0 and proc.stdout == ""  # falha do gh não vira "nenhuma issue"


def _workflow(nome):
    return yaml.safe_load((ROOT / ".github" / "workflows" / nome).read_text(encoding="utf-8"))


def _rodar_passo(tmp_path, gh_falso, passo, t, exata, env):
    """Roda o `run` do passo como o Actions, com as parecidas na frente (e a exata depois, se pedida)."""
    if not (pasta := tmp_path / "vigia").exists():
        pasta.mkdir()
        (pasta / "scripts").symlink_to(SCRIPTS)
        for arquivo in ("report.md", "cost.txt", "nonrequired.md"):
            (pasta / arquivo).write_text("## Orçamento de tempo\nrelatório\n", encoding="utf-8")
    issues = [*_parecidas(t), *([{"number": 77, "title": t, "body": "corpo"}] if exata else [])]
    proc, chamadas = gh_falso(["bash", "-eo", "pipefail", "-c", passo["run"]], issues, pasta, {"RUN_URL": "u", "ASSIGNEE": "", **env})
    assert proc.returncode == 0, proc.stderr
    assert not any(n in c for c in chamadas for n in ("3900", "3901"))
    return chamadas


def _cria(chamadas):
    return [c for c in chamadas if c[:2] == ("issue", "create")]


def test_vigia_do_tempo_da_ci_so_toca_a_issue_de_titulo_exato(tmp_path, gh_falso):
    job = _workflow("ci-time-watch.yml")["jobs"]["watch"]
    passo, t = next(s for s in job["steps"] if s.get("name") == "Abrir, comentar ou fechar a issue"), job["env"]["TITLE"]
    viva, morta = {"TITLE": t, "OVER": "true", "DRIFT": "false"}, {"TITLE": t, "OVER": "false", "DRIFT": "false"}
    assert _cria(_rodar_passo(tmp_path, gh_falso, passo, t, False, viva)) == [("issue", "create", "--title", t, "--body-file", "body.md")]
    for causa in (viva, {"TITLE": t, "OVER": "false", "DRIFT": "true"}):  # shards desequilibrados também é causa viva
        chamadas = _rodar_passo(tmp_path, gh_falso, passo, t, True, causa)
        assert not _cria(chamadas) and ("issue", "comment", "77", "--body-file", "body.md") in chamadas
    assert "make shard-weights" in (tmp_path / "vigia" / "body.md").read_text(encoding="utf-8")  # o aviso traz o conserto
    chamadas = _rodar_passo(tmp_path, gh_falso, passo, t, True, morta)
    assert ("issue", "close", "77") in chamadas and any(c[:3] == ("issue", "comment", "77") for c in chamadas)


def test_vigia_dos_jobs_nao_obrigatorios_so_toca_a_issue_de_titulo_exato(tmp_path, gh_falso):
    passo = next(s for s in _workflow("ci-time-watch.yml")["jobs"]["watch"]["steps"]
                 if s.get("name") == "Abrir, atualizar ou fechar a issue dos jobs não obrigatórios")
    t = passo["env"]["NR_TITLE"]
    viva, morta = {"NR_TITLE": t, "RED": "true"}, {"NR_TITLE": t, "RED": "false"}
    assert _cria(_rodar_passo(tmp_path, gh_falso, passo, t, False, viva)) == [("issue", "create", "--title", t, "--body-file", "nonrequired.md")]
    chamadas = _rodar_passo(tmp_path, gh_falso, passo, t, True, viva)
    assert not _cria(chamadas) and ("issue", "edit", "77", "--body-file", "nonrequired.md") in chamadas
    chamadas = _rodar_passo(tmp_path, gh_falso, passo, t, True, morta)
    assert ("issue", "close", "77") in chamadas and any(c[:3] == ("issue", "comment", "77") for c in chamadas)


def test_vigia_dos_retratos_so_toca_a_issue_de_titulo_exato(tmp_path, gh_falso):
    passos, t = _workflow("surfaces-visual-pinned.yml")["jobs"]["report"]["steps"], "Retratos presos ao macOS reprovaram no main"
    assert passos[0]["with"]["sparse-checkout"] == "scripts/issue_aberta.py"  # sem checkout, o runner não acha o helper
    cria = _cria(_rodar_passo(tmp_path, gh_falso, passos[-1], t, False, {}))
    assert len(cria) == 1 and cria[0][2:4] == ("--title", t) and "docs/reference/operator-visual-baselines.md" in cria[0][5]
    chamadas = _rodar_passo(tmp_path, gh_falso, passos[-1], t, True, {})
    assert not _cria(chamadas) and any(c[:3] == ("issue", "comment", "77") for c in chamadas)


def test_passo_de_escolha_que_falhou_tambem_alarma():
    gh = _FakeGh()  # sem ALERT: a escolha falhou e não deixou saída
    assert browser.notify({**PILOT, "RUN_URL": "u"}, gh) == "issue aberta"


def test_piloto_desligado_nao_alarma():
    gh = _FakeGh()
    assert "nada a avisar" in browser.notify({**PILOT, "CI_BROWSER_RUNNER": "", "ALERT": "true"}, gh)
    assert gh.calls == []


def test_alert_sai_quando_ligado_e_caiu(monkeypatch, capsys):
    monkeypatch.setattr(browser, "groups_since", lambda *a: 99)
    for k, v in {**PILOT, "CI_BROWSER_BUDGET_USD": "8"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(sys, "argv", ["ci_browser_runner.py"])
    browser.main()
    out = capsys.readouterr().out
    assert "alert=true" in out and "runner=ubuntu-latest" in out


def test_ready_nunca_chama_de_verde_a_evidencia_vermelha():
    ok = {"level": "preflight", "status": "pass", "seconds": 1, "started_at": "t"}
    assert "verde" in local_ci.evidence_line(ok, "a" * 40)
    for ev in ({**ok, "status": "fail"}, {**ok, "level": "fast"}, {**ok, "status": "stale"}, None):
        line = local_ci.evidence_line(ev, "a" * 40)
        assert "verde" not in line and "exceção declarada" in line


def test_ready_recusa_sem_veredito_do_revisor_e_aceita_com_a_arvore_certa(monkeypatch):
    """T4 (DEV-2026-165, I4): o `ready` lê o status `revisor` do head, pelo gh (aqui falso)."""
    arvore, statuses = "f" * 40, []

    def fake_gh(*args):
        if args[:2] == ("pr", "view"):
            return json.dumps({"files": [{"path": "shopman/x.py"}], "author": {"login": "p"}, "createdAt": "2026-12-05T10:00:00Z",
                               "headRefOid": "e" * 40})
        if args[-1] == ".commit.tree.sha":
            return arvore
        return json.dumps({"statuses": statuses})

    monkeypatch.setattr(local_ci, "gh", fake_gh)
    recusa = local_ci.veredito_problem(12)
    assert recusa == f"sem veredito APROVA do revisor para a árvore {arvore[:12]}: rode `python3 scripts/revisor.py rodar --pr 12`"
    statuses.append({"context": "revisor", "state": "success", "description": f"codex · árvore {arvore}"})
    assert local_ci.veredito_problem(12) is None


def test_fetch_do_ready_tenta_de_novo_quando_outro_processo_trava_o_ref(monkeypatch):
    calls = []

    def flaky_git(*args, **kwargs):
        calls.append(args)
        if len(calls) < 3:
            raise subprocess.CalledProcessError(1, "git fetch", "", "cannot lock ref")
        return ""

    monkeypatch.setattr(local_ci, "git", flaky_git)
    monkeypatch.setattr(local_ci.time, "sleep", lambda s: None)
    local_ci.fetch_main(Path("."))
    assert len(calls) == 3


# ── Node da CI ──────────────────────────────────────────────────────────────


def _fake_node(bindir: Path, version: str) -> Path:
    bindir.mkdir(parents=True)
    node = bindir / "node"
    node.write_text(f"#!/bin/sh\necho {version}\n")
    node.chmod(0o755)
    return bindir


def test_node_da_ci_vem_dos_workflows():
    assert local_ci.ci_node_major(ROOT) == "22"


def test_node_do_path_que_ja_serve_e_o_escolhido(tmp_path):
    on_path = _fake_node(tmp_path / "path", "v22.9.0")
    assert local_ci.find_ci_node("22", str(on_path), homes=()) == on_path


def test_node_diferente_no_path_busca_o_instalado(tmp_path):
    """Node 26 no PATH (sem localStorage) e o 22 instalado ao lado: usa o 22."""
    on_path = _fake_node(tmp_path / "path", "v26.4.0")
    _fake_node(tmp_path / "node@22" / "bin", "v22.23.1")
    found = local_ci.find_ci_node("22", str(on_path), homes=(str(tmp_path / "node@{m}" / "bin"),))
    assert found == tmp_path / "node@22" / "bin"


def test_sem_node_da_ci_nao_acha_nada(tmp_path):
    on_path = _fake_node(tmp_path / "path", "v26.4.0")
    assert local_ci.find_ci_node("22", str(on_path), homes=(str(tmp_path / "nada@{m}"),)) is None


# ── Faixa rápida e suítes da fila (#3635) ───────────────────────────────────


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([".github/workflows/surfaces-gate.yml", "scripts/local_ci.py", "Makefile"], set()),
        (["surfaces/storefront-nuxt/.gitignore", "docs/x.md"], set()),
        (["shopman/backstage/api/pos.py"], {"backstage"}),
        (["shopman/storefront/api/cart.py"], set()),
        (["shopman/shop/lifecycle.py"], {"shop", "backstage"}),
        (["packages/orderman/x.py", "scripts/local_ci.py"], {"shop", "backstage"}),
        (["constraints.txt"], {"shop", "backstage"}),  # desconhecido liga as duas
        (["pyproject.toml"], {"shop", "backstage"}),
    ],
)
def test_suites_da_fila_so_onde_o_diff_alcanca(files, expected):
    assert local_ci.queue_domains("preflight", files) == expected


def test_full_roda_as_suites_da_fila_sempre():
    assert local_ci.queue_domains("full", ["scripts/local_ci.py"]) == {"shop", "backstage"}


def test_diff_de_ferramenta_de_ci_prova_so_a_invocacao(tmp_path):
    diff = local_ci.Diff("origin/main", "0" * 40, ["scripts/local_ci.py", ".github/workflows/runtime-gate.yml"], [], "1" * 40)
    plan = local_ci.build_plan(ROOT, Path(sys.executable), "preflight", diff, 4)
    names = [s.name for s in plan.steps]
    assert not any(n.endswith("— fila") for n in names)
    assert "invocação das suítes da fila (make -n)" in names
    assert any("ficam para a fila" in n for n in plan.notes)


def test_faixa_rapida_tem_vaga_propria_e_mede_a_espera(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOPMAN_LOCAL_CI_HOME", str(tmp_path))
    with local_ci.machine_slot("quick", 2) as wait:
        assert (tmp_path / "locks" / "quick-0.lock").exists()
        assert wait["seconds"] < 5
    with local_ci.machine_slot("none", 2) as wait:
        assert wait == {"seconds": 0.0}


# ── Evidência por passo (#3635) ─────────────────────────────────────────────


def _tree(repo: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    return subprocess.run(["git", "write-tree"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


BASE = {
    "shopman/backstage/api.py": "a",
    "surfaces/pos-nuxt/app.vue": "pos",
    "surfaces/storefront-nuxt/app.vue": "loja",
    "surfaces/operator-kit/kit.ts": "kit",
    "surfaces/contracts.json": "{}",
    "scripts/surface_contract.mjs": "c",
}
POS = local_ci.Step("pos-nuxt › component", "npm run test:component", cwd="surfaces/pos-nuxt", slot="cpu")
SUITE = local_ci.Step("Testes (test-backstage) — fila", "make test-backstage", slot="cpu")
PY = Path("/venv/bin/python")


def test_passo_do_app_ignora_backend_e_o_app_irmao(repo):
    t1 = _tree(repo, BASE)
    t2 = _tree(repo, {"shopman/backstage/api.py": "b", "surfaces/storefront-nuxt/app.vue": "loja2"})
    assert local_ci.step_key(repo, POS, t1, "22", PY) == local_ci.step_key(repo, POS, t2, "22", PY)


def test_passo_do_app_muda_com_o_app_o_kit_a_raiz_e_o_node(repo):
    t1 = _tree(repo, BASE)
    k1 = local_ci.step_key(repo, POS, t1, "22", PY)
    assert local_ci.step_key(repo, POS, t1, "26", PY) != k1
    for change in ({"surfaces/pos-nuxt/app.vue": "pos2"}, {"surfaces/operator-kit/kit.ts": "kit2"},
                   {"surfaces/contracts.json": '{"x":1}'}, {"scripts/surface_contract.mjs": "c2"}):
        _tree(repo, BASE)
        assert local_ci.step_key(repo, POS, _tree(repo, change), "22", PY) != k1, change


def test_suite_python_ignora_surfaces_mas_nao_o_backend(repo):
    t1 = _tree(repo, BASE)
    k1 = local_ci.step_key(repo, SUITE, t1, "22", PY)
    assert local_ci.step_key(repo, SUITE, _tree(repo, {"surfaces/pos-nuxt/app.vue": "pos2"}), "22", PY) == k1
    assert local_ci.step_key(repo, SUITE, _tree(repo, {"shopman/backstage/api.py": "b"}), "22", PY) != k1


def test_passo_barato_e_npm_ci_sempre_rodam(repo):
    t1 = _tree(repo, BASE)
    assert local_ci.step_key(repo, local_ci.Step("pinos", "x"), t1, "22", PY) is None
    npm = local_ci.Step("pos-nuxt › npm ci", "npm ci", cwd="surfaces/pos-nuxt", slot="cpu")
    assert local_ci.step_key(repo, npm, t1, "22", PY) is None


def test_so_verde_e_reaproveitado(tmp_path, monkeypatch):
    monkeypatch.setenv("SHOPMAN_LOCAL_CI_HOME", str(tmp_path))
    local_ci.remember("k1", {"status": "pass", "seconds": 300, "at": "x"})
    local_ci.remember("k2", {"status": "fail", "seconds": 300, "at": "x"})
    assert local_ci.reusable("k1")["seconds"] == 300
    assert local_ci.reusable("k2") is None
    assert local_ci.reusable("k3") is None
    assert local_ci.reusable(None) is None


def test_leitores_de_surfaces_em_producao_estao_na_chave():
    """Código de produção novo que lê surfaces/ precisa entrar em PY_SURFACE_READERS."""
    hits = subprocess.run(
        ["git", "grep", "-l", "-E", local_ci.SURFACE_PATH_RE, "--", "shopman/**/*.py", "packages/**/*.py",
         "config/**/*.py", ":!**/tests/**", ":!**/migrations/**"],
        cwd=ROOT, capture_output=True, text=True,
    ).stdout.split()
    assert sorted(hits) == sorted(local_ci.PY_SURFACE_READERS), (
        "leitor de surfaces/ fora da chave das suítes Python: atualize PY_SURFACE_READERS em scripts/local_ci.py"
    )


def test_suite_python_ve_o_contrato_gerado(repo):
    t1 = _tree(repo, {**BASE, "surfaces/pos-nuxt/app/generated/posContract.ts": "v1", "surfaces/registry.json": "{}"})
    k1 = local_ci.step_key(repo, SUITE, t1, "22", PY)
    assert local_ci.step_key(repo, SUITE, _tree(repo, {"surfaces/pos-nuxt/app/generated/posContract.ts": "v2"}), "22", PY) != k1
    assert local_ci.step_key(repo, SUITE, _tree(repo, {"surfaces/registry.json": '{"a":1}'}), "22", PY) != k1


# ── Motores do Playwright declarados no contrato (#3650, 26/11) ─────────────


def test_motor_declarado_e_instalado_antes_da_fase_de_navegador(tmp_path):
    (tmp_path / "surfaces" / "production-nuxt" / "node_modules").mkdir(parents=True)
    entry = {"id": "production", "dir": "production-nuxt", "browser": True, "browser_engines": "chromium webkit"}
    steps = local_ci.surface_steps(tmp_path, [entry], local_ci.BROWSER_PHASES, [], set(), install=False)
    names = [s.name for s in steps]
    install = names.index("production-nuxt › navegadores do Playwright (chromium webkit)")
    assert install < names.index("production-nuxt › browser")
    assert "'chromium webkit'" in steps[install].cmd
    assert steps[install].slot == "none"  # sempre roda: estado da máquina, não da árvore


def test_fases_concorrentes_da_fila_rodam_em_serie_no_local(tmp_path):
    """#3804: `concurrentPhases` encurta o runner da fila; aqui, juntas, estouravam o webServer."""
    (tmp_path / "surfaces" / "pos-nuxt" / "node_modules").mkdir(parents=True)
    entry = {"id": "pos", "dir": "pos-nuxt", "geometry": True, "browser": True, "concurrent": "geometry browser"}
    steps = local_ci.surface_steps(tmp_path, [entry], local_ci.BROWSER_PHASES, [], set(), install=False)
    phases = [s for s in steps if s.name in ("pos-nuxt › geometry", "pos-nuxt › browser")]
    assert [s.name for s in phases] == ["pos-nuxt › geometry", "pos-nuxt › browser"]
    assert all(s.slot == "browser" and " run " in s.cmd and "run-many" not in s.cmd for s in phases)
    assert not any("juntas" in s.name for s in steps)


def test_dependencias_de_sistema_do_contrato_vao_ao_instalador(tmp_path):
    """#3900/#3920: sem as bibliotecas do sistema, o WebKit não abre no runner Linux da nuvem."""
    (tmp_path / "surfaces" / "production-nuxt" / "node_modules").mkdir(parents=True)
    entry = {"id": "production", "dir": "production-nuxt", "browser_suite": True, "browser_engines": "chromium webkit"}

    def install_cmd(e):
        steps = local_ci.surface_steps(tmp_path, [e], local_ci.BROWSER_PHASES, [], set(), install=False)
        names = [s.name for s in steps]
        at = names.index("production-nuxt › navegadores do Playwright (chromium webkit)")
        assert names[at + 1] == "production-nuxt › browserSuite"
        assert (steps[at].cwd, steps[at].slot) == ("surfaces/production-nuxt", "none")
        return steps[at].cmd

    cmd = "node ../../scripts/install_playwright_browsers.mjs 'chromium webkit'"
    assert install_cmd({**entry, "browser_with_deps": True}) == cmd + " --with-deps"
    assert install_cmd(entry) == cmd
    assert install_cmd({**entry, "browser_with_deps": False}) == cmd  # a matriz real manda o booleano


def test_sem_fase_de_navegador_nao_instala_motor(tmp_path):
    (tmp_path / "surfaces" / "pos-nuxt" / "node_modules").mkdir(parents=True)
    entry = {"id": "pos", "dir": "pos-nuxt", "browser_engines": "chromium"}
    steps = local_ci.surface_steps(tmp_path, [entry], ("unit", "lint"), [], set(), install=False)
    assert not any("navegadores do Playwright" in s.name for s in steps)


def test_um_npm_ci_por_diretorio():
    S = local_ci.Step
    steps = [S("operator-kit › npm ci", "npm ci", cwd="surfaces/operator-kit"), S("pos-nuxt › unit", "x", cwd="surfaces/pos-nuxt"),
             S("operator-kit › npm ci", "npm ci", cwd="surfaces/operator-kit"), S("pos-nuxt › browser", "y", cwd="surfaces/pos-nuxt")]
    assert [s.name for s in local_ci.once_per_install(steps)] == ["operator-kit › npm ci", "pos-nuxt › unit", "pos-nuxt › browser"]


def test_verde_fica_gravado_mesmo_se_a_rodada_morre_no_meio(repo, tmp_path_factory, monkeypatch):
    """Rodada interrompida (pkill, reinício) não perde o verde dos passos já feitos (28/11, #3701)."""
    # Fora do repo: estado dentro dele mudaria a árvore, e a trava (certa) não gravaria.
    monkeypatch.setenv("SHOPMAN_LOCAL_CI_HOME", str(tmp_path_factory.mktemp("home")))
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "a.yml").write_text('node-version: "22"\n')
    (repo / "packages").mkdir()
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "wf")
    tree = local_ci.working_tree_hash(repo)
    diff = local_ci.Diff("origin/main", "0" * 40, ["a.py"], [], tree)
    first = local_ci.Step("Testes (test-um)", "exit 0", slot="cpu")
    second = local_ci.Step("Testes (test-dois)", "exit 0", slot="cpu")
    plan = local_ci.Plan("preflight", {}, [first, second], [], [])
    real_run, calls = subprocess.run, []

    def dies_on_second(cmd, *a, **kw):
        if cmd[:2] == ["bash", "-c"]:
            calls.append(cmd)
            if len(calls) == 2:
                raise KeyboardInterrupt  # o pkill chegou no meio
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(local_ci.subprocess, "run", dies_on_second)
    with pytest.raises(KeyboardInterrupt):
        local_ci.run_plan(repo, Path(sys.executable), plan, diff, keep_going=True)
    node = local_ci.ci_node_major(repo)
    assert local_ci.reusable(local_ci.step_key(repo, first, tree, node, Path(sys.executable)))
    assert not local_ci.reusable(local_ci.step_key(repo, second, tree, node, Path(sys.executable)))


def test_node_modules_de_outro_lock_e_reinstalado(tmp_path):
    """Lock mudou (main trazido, bump) e o node_modules ficou: reinstala (28/11, #3690)."""
    app = tmp_path / "surfaces" / "pos-nuxt"
    (app / "node_modules").mkdir(parents=True)
    (app / "package-lock.json").write_text('{"v": 1}')
    entry = {"id": "pos", "dir": "pos-nuxt"}

    def names():
        return [s.name for s in local_ci.surface_steps(tmp_path, [entry], ("unit",), [], set(), install=False)]

    assert "pos-nuxt › npm ci" in names()  # sem carimbo: não se sabe de que lock veio
    import hashlib
    (app / "node_modules" / local_ci.LOCK_STAMP).write_text(hashlib.sha256(b'{"v": 1}').hexdigest())
    assert "pos-nuxt › npm ci" not in names()
    (app / "package-lock.json").write_text('{"v": 2}')
    assert "pos-nuxt › npm ci" in names()


# ── venv-sync não rebaixa a .venv compartilhada (29/11) ─────────────────────


def test_venv_sync_recusa_arvore_diferente_do_main_na_venv_compartilhada(repo, monkeypatch):
    (repo / "constraints.txt").write_text("stripe==15.6.1\n")
    monkeypatch.setattr(local_ci, "main_root", lambda root: repo)
    shared = repo / ".venv"
    msg = local_ci.shared_venv_refusal(repo, shared, "stripe==17.1.0\n")
    assert msg and "COMPARTILHADA" in msg and "SHOPMAN_VENV_SYNC_FORCE" in msg


def test_venv_sync_aceita_arvore_igual_ao_main_ou_venv_propria(repo, monkeypatch):
    (repo / "constraints.txt").write_text("stripe==17.1.0\n")
    monkeypatch.setattr(local_ci, "main_root", lambda root: repo)
    assert local_ci.shared_venv_refusal(repo, repo / ".venv", "stripe==17.1.0\n") is None
    (repo / "constraints.txt").write_text("stripe==16.0.0\n")
    propria = repo / "worktree" / ".venv"
    assert local_ci.shared_venv_refusal(repo, propria, "stripe==17.1.0\n") is None
    assert local_ci.shared_venv_refusal(repo, repo / ".venv", None) is None  # sem como ler o main: não trava


# ── Vigia dos jobs não obrigatórios da fila (scripts/ci_nonrequired_watch.py) ──

import ci_nonrequired_watch as watch  # noqa: E402

_REQ = frozenset({"Testes (test-shop)"})


def _queue(*groups: tuple[int, dict[str, dict[str, str]]]) -> tuple[list[dict], dict[int, list[dict]]]:
    """Grupos do mais velho para o mais novo: ``(pr, {workflow: {job: conclusion}})``."""
    runs, jobs = [], {}
    for minute, (pr, workflows) in enumerate(groups):
        for workflow, outcome in workflows.items():
            run_id = len(runs) + 1
            runs.append({
                "id": run_id, "name": workflow, "status": "completed",
                "head_branch": f"gh-readonly-queue/main/pr-{pr}-{'a' * 40}",
                "created_at": f"2026-11-29T10:{minute:02d}:00Z",
            })
            jobs[run_id] = [{"name": n, "conclusion": c} for n, c in outcome.items()]
    return runs, jobs


def _watch(runs, jobs, **kw):
    calls = []

    def jobs_of_run(run):
        calls.append(run["name"])
        return jobs[run["id"]]

    history, seen = watch.collect(watch.queue_groups(runs), jobs_of_run, _REQ, **kw)
    return watch.flagged(history, streak=kw.get("streak", 3)), seen, calls


def _green(pr):
    return (pr, {"Runtime": {"Testes (test-shop)": "success"}, "Surfaces": {"Preview kit": "success"}})


def _red(pr):
    return (pr, {"Runtime": {"Testes (test-shop)": "success"}, "Surfaces": {"Preview kit": "failure"}})


def test_watch_flags_three_reds_in_a_row_and_names_the_first_red_group():
    runs, jobs = _queue(_green(1), _red(2), _red(3), _red(4))
    flags, _, _ = _watch(runs, jobs)
    assert [(f["job"], f["reds"], f["first_red"]["pr"], f["last_green"]["pr"]) for f in flags] == [
        ("Preview kit", 3, 2, 1)
    ]


def test_watch_ignores_required_jobs_and_short_or_broken_streaks():
    required_red = (9, {"Runtime": {"Testes (test-shop)": "failure"}, "Surfaces": {"Preview kit": "success"}})
    runs, jobs = _queue(_red(1), required_red, required_red, required_red)
    assert _watch(runs, jobs)[0] == []  # obrigatório reprova a fila sozinho; não é assunto da vigia
    runs, jobs = _queue(_red(1), _green(2), _red(3), _red(4))
    assert _watch(runs, jobs)[0] == []  # só 2 seguidos


def test_watch_cancelled_or_skipped_does_not_break_or_extend_the_streak():
    cancelled = (5, {"Runtime": {"Testes (test-shop)": "failure"}, "Surfaces": {"Preview kit": "cancelled"}})
    runs, jobs = _queue(_green(1), _red(2), cancelled, _red(3), _red(4))
    flags, _, _ = _watch(runs, jobs)
    assert [(f["reds"], f["first_red"]["pr"]) for f in flags] == [(3, 2)]


def test_watch_hunts_the_last_green_only_in_the_red_jobs_workflow():
    runs, jobs = _queue(_green(1), *(_red(pr) for pr in range(2, 8)))
    flags, seen, calls = _watch(runs, jobs)
    assert (flags[0]["reds"], flags[0]["first_red"]["pr"], seen) == (6, 2, 7)
    # 3 grupos lidos inteiros; daí para trás só o workflow do job vermelho
    assert calls == ["Runtime", "Surfaces"] * 3 + ["Surfaces"] * 4


def test_watch_window_limit_is_said_in_the_report():
    runs, jobs = _queue(*(_red(pr) for pr in range(1, 6)))
    flags, seen, _ = _watch(runs, jobs, max_groups=4)
    text = watch.report(flags, scanned=seen, streak=3)
    assert "| Preview kit | 4 ou mais | #2 " in text and "não visto na janela" in text
    assert text.startswith(watch.MARKER.format("Preview kit"))


def test_watch_report_without_flags_keeps_the_empty_marker():
    assert watch.report([], scanned=12, streak=3).startswith(watch.MARKER.format(""))


def test_watch_reads_the_versioned_required_checks():
    required = watch.required_contexts()
    assert "Ficou de fora declarado" in required and "Preview interno — kitchensink-nuxt" not in required


def test_watch_main_exit_codes(monkeypatch, tmp_path):
    runs, jobs = _queue(_green(1), _red(2), _red(3), _red(4))
    monkeypatch.setattr(watch, "runs_for_day", lambda cache, event, day, today: runs if day == today else [])
    monkeypatch.setattr(watch, "jobs_for_run", lambda cache, run_id: jobs[run_id])
    monkeypatch.setattr(watch, "required_contexts", lambda: _REQ)
    out = tmp_path / "r.md"
    assert watch.main(["--cache", str(tmp_path / "c"), "--out", str(out)]) == 3
    assert "#2 (2026-11-29 10:01 UTC)" in out.read_text()
    runs[:] = _queue(_red(1), _green(2))[0]
    jobs.update(_queue(_red(1), _green(2))[1])
    assert watch.main(["--cache", str(tmp_path / "c"), "--out", str(out)]) == 0


# ── Guarda da fila: consultivo vermelho seguido reprova o grupo (01/12) ──────


def _gating(contexts=("Testes (test-shop)",), covered=()):
    g = object.__new__(watch.Gating)
    g.contexts, g.covered = frozenset(contexts), tuple(covered)
    return g


def _gate(groups, now, *, current="gh-readonly-queue/main/pr-99-x", gating=None):
    runs, jobs = _queue(*groups)
    asked = {}

    def now_outcomes(wanted):
        asked.update(wanted)
        return dict.fromkeys(wanted, now)

    blocking, seen_now = watch.gate(
        watch.queue_groups(runs), current, lambda run: jobs[run["id"]], gating or _gating(), now_outcomes=now_outcomes
    )
    return blocking, seen_now, asked


def test_gate_blocks_advisory_red_in_three_groups_and_still_red_here():
    blocking, now, asked = _gate([_green(1), _red(2), _red(3), _red(4)], "red")
    assert [(f["job"], f["first_red"]["pr"]) for f in blocking] == [("Preview kit", 2)]
    assert asked == {"Preview kit": {"Surfaces"}}  # espera só o workflow dele no grupo atual
    assert "**Este grupo reprova:**" in watch.gate_report(blocking, now, streak=3)


def test_gate_lets_the_fix_through_when_the_job_is_green_in_this_group():
    blocking, now, _ = _gate([_red(2), _red(3), _red(4)], "green")
    assert blocking == [] and now == {"Preview kit": "green"}
    assert "Voltou a passar neste grupo" in watch.gate_report(blocking, now, streak=3)


def test_gate_treats_absent_here_as_still_red():
    assert len(_gate([_red(2), _red(3), _red(4)], "absent")[0]) == 1


def test_gate_ignores_jobs_covered_by_a_required_aggregator():
    gating = _gating(covered=("Preview *",))
    blocking, now, asked = _gate([_red(2), _red(3), _red(4)], "red", gating=gating)
    assert (blocking, now, asked) == ([], {}, {})


def test_gate_skips_the_current_and_unfinished_groups():
    runs, jobs = _queue(_red(2), _red(3), _red(4))
    runs[-1]["status"] = "in_progress"  # grupo do #4 ainda rodando: não conta
    groups = watch.queue_groups(runs)
    blocking, _ = watch.gate(groups, "x", lambda run: jobs[run["id"]], _gating(), now_outcomes=lambda w: {})
    assert blocking == []
    current = groups[0]["key"]
    runs[-1]["status"] = "completed"
    groups = watch.queue_groups(runs)
    assert watch.gate(groups, current, lambda run: jobs[run["id"]], _gating(), now_outcomes=lambda w: {})[0] == []


def test_current_outcomes_waits_for_the_job_and_reads_absent_from_a_finished_workflow():
    pages = iter([
        {"workflow_runs": [{"id": 7, "name": "Surfaces", "status": "in_progress"}]},
        {"jobs": [{"name": "Preview kit", "status": "in_progress", "conclusion": None}]},
        {"workflow_runs": [{"id": 7, "name": "Surfaces", "status": "completed"}]},
        {"jobs": [{"name": "Preview kit", "status": "completed", "conclusion": "success"}]},
    ])
    slept = []
    out = watch.current_outcomes(
        "q", {"Preview kit": {"Surfaces"}}, fetch=lambda path: next(pages), sleep=slept.append, clock=lambda: 0
    )
    assert out == {"Preview kit": "green"} and slept == [30]
    finished = iter([{"workflow_runs": [{"id": 7, "name": "Surfaces", "status": "completed"}]}, {"jobs": []}])
    assert watch.current_outcomes("q", {"Preview kit": {"Surfaces"}}, fetch=lambda p: next(finished)) == {
        "Preview kit": "absent"
    }


def test_gating_reads_contexts_and_covered_by_from_the_versioned_file():
    g = watch.Gating()
    assert "PWA" in g and "PWA — pos" in g and "Backstage seed-1" in g
    assert "Preview interno — kitchensink-nuxt" not in g


# ── Chromium sem o CDN do Playwright (scripts/install_playwright_browsers.mjs, 30/11) ──


def test_cft_redirect_points_to_the_google_bucket_like_the_cdn_does():
    import shutil

    node = shutil.which("node")
    if not node:
        pytest.skip("sem node")
    code = (
        'import("./scripts/install_playwright_browsers.mjs").then((m) => console.log(JSON.stringify(['
        'm.cftRedirect("/builds/cft/153.0.8010.12/linux64/chrome-linux64.zip"),'
        'm.cftRedirect("/builds/cft/153.0.8010.12/mac-arm64/chrome-headless-shell-mac-arm64.zip?x=1"),'
        'm.cftRedirect("/builds/ffmpeg/1011/ffmpeg-linux.zip")])))'
    )
    out = subprocess.run([node, "-e", code], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    bucket = "https://storage.googleapis.com/chrome-for-testing-public"
    assert json.loads(out) == [
        f"{bucket}/153.0.8010.12/linux64/chrome-linux64.zip",
        f"{bucket}/153.0.8010.12/mac-arm64/chrome-headless-shell-mac-arm64.zip",
        None,  # só o Chromium (CfT) sai do CDN por esse caminho; o resto tem outros espelhos
    ]


# ── Evidência do preflight na nuvem (DEV-2026-122) ─────────────────────────
def _fake_gh(monkeypatch, tree, payload, runs=True):
    def fake(*args):
        if args[0] == "run" and args[1] == "list":
            assert "--status" not in args and "--commit" not in args  # os índices da API perdiam o run (#3907, #3924)
            return json.dumps([{"databaseId": 7, "headSha": "h1", "conclusion": "success"}] if runs else [])
        out = Path(args[args.index("-D") + 1])
        (out / "x").mkdir()
        (out / "x" / f"{tree}.json").write_text(json.dumps(payload))
        return ""
    monkeypatch.setattr(local_ci, "gh", fake)


def test_evidencia_da_nuvem_aceita_a_arvore_exata(monkeypatch):
    _fake_gh(monkeypatch, "t1", {"tree": "t1", "level": "preflight", "status": "pass"})
    ev = local_ci.cloud_evidence("h1", "t1")
    assert ev["status"] == "pass" and ev["cloud_run"] == 7


def test_evidencia_da_nuvem_recusa_arvore_diferente_ou_sem_run(monkeypatch):
    _fake_gh(monkeypatch, "t1", {"tree": "outra", "level": "preflight", "status": "pass"})
    assert local_ci.cloud_evidence("h1", "t1") is None
    _fake_gh(monkeypatch, "t1", {}, runs=False)
    assert local_ci.cloud_evidence("h1", "t1") is None


def test_evidencia_da_nuvem_escolhe_o_run_verde_do_head_sem_filtro_da_api(monkeypatch):
    """Os filtros `--status`/`--commit` do gh devolviam [] com o run verde ali (#3907, #3924); headSha e conclusion decidem."""
    calls = []

    def fake(*args):
        calls.append(args)
        if args[:2] == ("run", "list"):
            return json.dumps([{"databaseId": 1, "headSha": "h1", "conclusion": "failure"}, {"databaseId": 3, "headSha": "outro", "conclusion": "success"}, {"databaseId": 2, "headSha": "h1", "conclusion": "success"}])
        out = Path(args[args.index("-D") + 1])
        (out / "x").mkdir()
        (out / "x" / "t1.json").write_text(json.dumps({"tree": "t1", "level": "preflight", "status": "pass"}))
        return ""

    monkeypatch.setattr(local_ci, "gh", fake)
    ev = local_ci.cloud_evidence("h1", "t1")
    assert ev["cloud_run"] == 2 and calls[1][:3] == ("run", "download", "2")


def test_evidencia_da_nuvem_sem_run_verde_e_nada(monkeypatch):
    monkeypatch.setattr(local_ci, "gh", lambda *args: json.dumps([{"databaseId": 1, "headSha": "h1", "conclusion": "failure"}, {"databaseId": 3, "headSha": "outro", "conclusion": "success"}]))
    assert local_ci.cloud_evidence("h1", "t1") is None


def _grava_evidencia_local(tmp_path, monkeypatch, arquivo: str, payload: dict) -> None:
    monkeypatch.setenv("SHOPMAN_LOCAL_CI_HOME", str(tmp_path))
    pasta = local_ci.state_dir() / "evidence"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / f"{arquivo}.json").write_text(json.dumps(payload))


def test_evidencia_local_de_outra_arvore_nao_promove(tmp_path, monkeypatch):
    """#4235: arquivo com o nome da árvore do HEAD, mas com outra árvore dentro, não promove (como a nuvem já recusa)."""
    outra, head = "a" * 40, "b" * 40
    _grava_evidencia_local(tmp_path, monkeypatch, head, {"tree": outra, "level": "preflight", "status": "pass"})
    assert local_ci.find_evidence(head) is None


def test_evidencia_local_da_arvore_exata_continua_promovendo(tmp_path, monkeypatch):
    tree = "c" * 40
    _grava_evidencia_local(tmp_path, monkeypatch, tree, {"tree": tree, "level": "preflight", "status": "pass"})
    assert local_ci.promotable(local_ci.find_evidence(tree))


def test_promotable_so_aceita_preflight_ou_full_verde():
    assert local_ci.promotable({"status": "pass", "level": "preflight"})
    assert local_ci.promotable({"status": "pass", "level": "full"})
    # check-fast local da mesma árvore NÃO promove e não pode esconder a nuvem
    assert not local_ci.promotable({"status": "pass", "level": "fast"})
    assert not local_ci.promotable({"status": "fail", "level": "preflight"})
    assert not local_ci.promotable(None)


# ── DEV-2026-185 t3 ──────────────────────────────────────────────────────────


def _passos_dos_portoes(files, status=None, deleted=()):
    diff = local_ci.Diff("origin/main", "0" * 40, list(files), list(deleted), "t" * 40, status or {})
    plano = local_ci.build_plan(ROOT, Path("/v/bin/python"), "fast", diff, 4)
    return {n for n in ("check_orchestrator_units.py", "check_test_cost.py")
            for p in plano.steps if f"scripts/{n}" in p.cmd and "pytest" not in p.cmd}


def test_check_fast_agenda_so_o_portao_da_familia_tocada():
    assert _passos_dos_portoes(["scripts/test-shard-weights.json"]) == {"check_test_cost.py"}
    # A suíte do orquestrador está no plano e roda o script inteiro (#4213).
    assert _passos_dos_portoes(["docs/architecture/orchestrator-units.json"]) == set()


def _plano_fast(root: Path, files, deleted=(), status=None):
    diff = local_ci.Diff("origin/main", "0" * 40, list(files), list(deleted), "t" * 40, status or {})
    return local_ci.build_plan(root, Path("/v/bin/python"), "fast", diff, 4)


SCRIPT_DO_ORQUESTRADOR = "portão orchestrator-governance (script)"
SUITE_DO_ORQUESTRADOR = "scripts/tests/test_check_orchestrator_units.py"


def test_check_fast_nao_repete_o_portao_que_a_suite_ja_roda():
    for caminho in ("shopman/shop/policies/promotion.py", "docs/architecture/orchestrator-units.json"):
        passos = {s.name: s.cmd for s in _plano_fast(ROOT, [caminho]).steps}
        assert SUITE_DO_ORQUESTRADOR in passos["testes do que mudou (scripts)"], caminho
        assert SCRIPT_DO_ORQUESTRADOR not in passos, caminho
    units = json.loads((ROOT / "docs/architecture/orchestrator-units.json").read_text(encoding="utf-8"))["units"]
    citado = next(t.split("::")[0] for u in units for t in u.get("tests", [])
                  if not t.startswith(("shopman/shop/", "scripts/")))
    passos = _plano_fast(ROOT, [citado], [citado], {citado: "D"}).steps
    assert any(s.name == SCRIPT_DO_ORQUESTRADOR for s in passos), citado
    assert not any("test_check_orchestrator_units.py" in s.cmd for s in passos), citado


def test_portoes_derivados_pula_so_o_portao_cuja_suite_roda(tmp_path):
    diff = local_ci.Diff("origin/main", "0" * 40, ["docs/architecture/orchestrator-units.json",
                                                    "scripts/test-shard-weights.json"], [], "t" * 40)
    nomes = lambda rodando: [p.name for p in local_ci.portoes_derivados(tmp_path, Path("/v/bin/python"), diff, rodando)]  # noqa: E731
    assert nomes(()) == [SCRIPT_DO_ORQUESTRADOR, "portão test-cost (script)"]
    assert nomes([SUITE_DO_ORQUESTRADOR]) == ["portão test-cost (script)"]


def test_suite_pesada_do_portao_nao_tira_o_script(tmp_path):
    root = _repo_falso(tmp_path, {SUITE_DO_ORQUESTRADOR: 'EXERCISES = ("docs/architecture/*.json",)\nHEAVY = "medido"\n',
                                  "docs/architecture/orchestrator-units.json": "{}\n"})
    plano = _plano_fast(root, ["docs/architecture/orchestrator-units.json"])
    assert any(s.name == SCRIPT_DO_ORQUESTRADOR for s in plano.steps)
    assert any(r.startswith(f"{SUITE_DO_ORQUESTRADOR} exercita o que mudou e é pesado (medido)") for r in plano.remote)


def test_test_py_so_editado_nao_agenda_custo_e_adicionado_agenda():
    t = "packages/stockman/stockman/tests/test_novo_185.py"
    assert _passos_dos_portoes([t], {t: "M"}) == set()
    assert _passos_dos_portoes([t], {t: "A"}) == {"check_test_cost.py"}


def test_compute_diff_guarda_o_status_por_arquivo(repo):
    (repo / "a.py").write_text("x = 2\n")
    (repo / "old.py").unlink()
    (repo / "new.py").write_text("z = 1\n")
    _git(repo, "add", ".")
    d = local_ci.compute_diff(repo, "main")
    assert d.status["a.py"] == "M" and d.status["old.py"] == "D" and d.status["new.py"] == "A"


def test_ready_chama_fetch_main_antes_de_qualquer_gh_ou_git(monkeypatch, tmp_path):
    eventos = []

    def para(*a):
        eventos.append("gh")
        raise RuntimeError("para")

    monkeypatch.setattr(local_ci, "fetch_main", lambda root: eventos.append("fetch_main"))
    monkeypatch.setattr(local_ci, "gh", para)
    monkeypatch.setattr(local_ci, "git", lambda *a, **k: eventos.append("git") or "")
    with pytest.raises(RuntimeError):
        local_ci.cmd_ready(tmp_path, Path("/v/bin/python"), 7, None, True)
    assert eventos[0] == "fetch_main"


def test_manifesto_invalido_nao_derruba_o_plano_e_o_portao_roda(tmp_path):
    (tmp_path / "docs/architecture").mkdir(parents=True)
    (tmp_path / "docs/architecture/orchestrator-units.json").write_text("{not json")
    diff = local_ci.Diff("origin/main", "0" * 40, ["docs/architecture/orchestrator-units.json"], [], "t" * 40)
    passos = local_ci.portoes_derivados(tmp_path, Path("/v/bin/python"), diff)
    assert any("check_orchestrator_units.py" in p.cmd for p in passos)


# ── A escolha de scripts/tests pelo que o teste exercita (#4195, DEV-2026-210) ──


def _repo_falso(root: Path, arquivos: dict[str, str]) -> Path:
    for caminho, texto in arquivos.items():
        (root / caminho).parent.mkdir(parents=True, exist_ok=True)
        (root / caminho).write_text(texto, encoding="utf-8")
    return root


def _escolhidos(root: Path, caminho: str) -> list[str]:
    return sorted(t for v in local_ci.focused_tests(root, [caminho]).values() for t in v if t.startswith("scripts/tests/"))


def test_choice_follows_static_imports_and_exercises(tmp_path):
    root = _repo_falso(tmp_path, {
        "scripts/a.py": "def f():\n    import b\n",
        "scripts/b.py": "from shopman import m\n",
        "shopman/__init__.py": "", "shopman/m.py": "", "shopman/n.py": "",
        "scripts/tests/test_x.py": 'import a\n\nEXERCISES = ("docs/*.json", ".claude/agents/r.md")\n',
        "scripts/tests/test_a_extra.py": "",
        "docs/y.json": "{}", "docs/sub/y.json": "{}", ".claude/agents/r.md": "",
    })
    dois = ["scripts/tests/test_a_extra.py", "scripts/tests/test_x.py"]
    assert _escolhidos(root, "scripts/a.py") == dois  # pelo nome e pelo import
    assert _escolhidos(root, "scripts/b.py") == dois  # o import de dentro de função do a.py
    assert _escolhidos(root, "shopman/m.py") == dois  # o nome pontilhado num módulo de scripts/
    for caminho in ("docs/y.json", ".claude/agents/r.md"):
        assert _escolhidos(root, caminho) == ["scripts/tests/test_x.py"]
    for caminho in ("docs/sub/y.json", "shopman/n.py", "scripts/c.py"):
        assert _escolhidos(root, caminho) == []
    (root / "scripts/b.py").unlink()
    assert _escolhidos(root, "scripts/b.py") == dois  # o módulo apagado ainda escolhe quem o importa


def test_choice_resolves_names_like_the_contract(tmp_path):
    root = _repo_falso(tmp_path, {
        "scripts/tests/test_y.py": "import shopman.pkg.mod\nfrom scripts import c, d\nfrom . import helper\n"
                                   "import json\nimport util\nimport pkg\n",
        "shopman/__init__.py": "", "shopman/pkg/__init__.py": "", "shopman/pkg/mod.py": "",
        "scripts/c.py": "", "scripts/d.py": "", "scripts/tests/helper.py": "", "scripts/tests/util.py": "",
        "scripts/util.py": "", "scripts/pkg.py": "", "scripts/pkg/__init__.py": "",
    })
    for caminho in ("shopman/pkg/mod.py", "shopman/__init__.py", "shopman/pkg/__init__.py", "scripts/c.py", "scripts/d.py",
                    "scripts/tests/util.py", "scripts/pkg/__init__.py", "scripts/tests/helper.py"):
        assert _escolhidos(root, caminho) == ["scripts/tests/test_y.py"], caminho
    for caminho in ("scripts/util.py", "scripts/pkg.py"):
        assert _escolhidos(root, caminho) == [], caminho
    errado = _repo_falso(tmp_path / "errado", {"scripts/tests/test_z.py": "EXERCISES = make_patterns()\n", "docs/a.md": ""})
    with pytest.raises(ValueError):
        local_ci.focused_tests(errado, ["docs/a.md"])


def test_choice_of_issue_4195_cases():
    politica = local_ci.focused_tests(ROOT, ["shopman/shop/policies/promotion.py"])["."]
    assert {"scripts/tests/test_check_orchestrator_units.py", "scripts/tests/test_promotion_eligibility_policy.py",
            "scripts/tests/test_promotion_minimum_policy.py"} <= set(politica)
    revisor = {"scripts/tests/test_revisor.py", "scripts/tests/test_revisor_validar_cedo.py"}
    assert revisor <= set(local_ci.focused_tests(ROOT, [".claude/agents/revisor.md"])["."])
    for caminho in ("scripts/check_commitments.py", "scripts/brief.py"):  # o brief o revisor importa dentro de função
        assert revisor | {"scripts/tests/test_constituicao_no_revisor.py"} <= set(local_ci.focused_tests(ROOT, [caminho])["."])


def test_choice_closes_issue_4224(tmp_path):
    root = _repo_falso(tmp_path / "proprio", {"scripts/m.py": "", "scripts/tests/test_x.py": "import m\n",
                                              "scripts/tests/test_h.py": 'import m\n\nHEAVY = "medido"\n'})
    assert _escolhidos(root, "scripts/tests/test_x.py") == ["scripts/tests/test_x.py"]  # o próprio teste mudou
    for teste, ex in local_ci.scripts_tests_exercising(root).items():
        assert teste in ex.files
    passo, plan = _passo_de_scripts(root, "scripts/tests/test_h.py")
    assert passo is None and any(r.startswith("scripts/tests/test_h.py exercita o que mudou e é pesado") for r in plan.remote)
    pacote = _repo_falso(tmp_path / "pacote", {"scripts/tests/test_y.py": "import pkg\n", "scripts/pkg/__init__.py": ""})
    assert _escolhidos(pacote, "scripts/pkg/__init__.py") == ["scripts/tests/test_y.py"]
    for n, (nome, valor) in enumerate([("HEAVY", '("motivo",)'), ("HEAVY", '""'), ("HEAVY", '"  "'),
                                       ("EXERCISES", '["docs/a.md"]'), ("EXERCISES", '("docs/a.md", 1)'),
                                       ("HEAVY", '"a"\nHEAVY = "b"'), ("EXERCISES", '("docs/a.md",)\nEXERCISES = ("docs/a.md",)')]):
        errado = _repo_falso(tmp_path / f"errado{n}", {"scripts/tests/test_z.py": f"{nome} = {valor}\n", "docs/a.md": ""})
        with pytest.raises(ValueError) as erro:
            local_ci.focused_tests(errado, ["docs/a.md"])
        assert str(erro.value).startswith(f"scripts/tests/test_z.py: {nome}"), erro.value
    anotado = _repo_falso(tmp_path / "anotado", {
        "scripts/tests/test_w.py": 'EXERCISES: tuple[str, ...] = ("docs/a.md",)\n',
        "scripts/tests/test_v.py": 'EXERCISES = OUTRO = ("docs/b.md",)\n', "docs/a.md": "", "docs/b.md": ""})
    assert _escolhidos(anotado, "docs/a.md") == ["scripts/tests/test_w.py"]
    assert _escolhidos(anotado, "docs/b.md") == ["scripts/tests/test_v.py"]


_CONFTEST = ("import pytest\nfrom pytest import fixture\nfrom pytest import fixture as fx\n\n\n"
             "@pytest.fixture\ndef falso():\n    import m_falso\n\n\n"
             '@fixture(scope="module")\ndef outro(base):\n    import m_outro\n\n\n@fx\ndef terceiro():\n    import m_terceiro\n\n\n'
             "@pytest.fixture\ndef base():\n    import m_base\n")


def test_choice_follows_conftest_and_packages(tmp_path):
    root = _repo_falso(tmp_path, {
        "scripts/tests/conftest.py": _CONFTEST,
        **{f"scripts/m_{n}.py": "" for n in ("falso", "outro", "terceiro", "cliente", "topo", "base")},
        "scripts/tests/test_pede.py": "def test_a(falso):\n    pass\n",
        "scripts/tests/test_marca.py": 'import pytest\n\npytestmark = pytest.mark.usefixtures("outro")\n',
        "scripts/tests/test_nada.py": "def test_b(tmp_path):\n    pass\n",
        "scripts/tests/test_apelido.py": "def test_d(terceiro):\n    pass\n",
        "scripts/tests/test_cliente.py": "def test_c(cliente):\n    pass\n",
        "conftest.py": 'import pytest\n\n\n@pytest.fixture(name="cliente")\ndef monta_cliente(base):\n    import m_cliente\n',
        "shopman/shop/__init__.py": "",
        "shopman/shop/pol.py": "from shopman.shop.dep import f\nfrom .rel import g\nfrom . import irma\n",
        "shopman/shop/dep.py": "", "shopman/shop/rel.py": "", "shopman/shop/irma.py": "", "shopman/shop/solta.py": "",
        "scripts/tests/test_pol.py": "from shopman.shop import pol\n",
    })
    conftest = root / "scripts/tests/conftest.py"
    todos = sorted(f"scripts/tests/test_{n}.py" for n in ("pede", "marca", "nada", "apelido", "cliente", "pol"))
    for caminho in ("scripts/tests/conftest.py", "conftest.py"):  # o pytest carrega o conftest para todos
        assert _escolhidos(root, caminho) == todos, caminho
    pede = {"falso": "pede", "outro": "marca", "terceiro": "apelido", "cliente": "cliente"}  # o que a fixture importa
    for fixture, teste in pede.items():
        assert _escolhidos(root, f"scripts/m_{fixture}.py") == [f"scripts/tests/test_{teste}.py"], fixture
    # a fixture pedida por outra, no mesmo conftest e no da raiz (#4290)
    assert _escolhidos(root, "scripts/m_base.py") == ["scripts/tests/test_cliente.py", "scripts/tests/test_marca.py"]
    _repo_falso(root, {"conftest.py": 'import pytest\n\nNOME = "cliente"\n\n\n@pytest.fixture(name=NOME)\ndef monta():\n    import m_cliente\n'})
    assert _escolhidos(root, "scripts/m_cliente.py") == todos  # o nome só se sabe rodando
    for extra in ("import m_topo\n", "\n\ndef pytest_configure(config):\n    import m_topo\n",
                  '\npytest_plugins = ("m_topo",)\n', '\npytest_plugins = ["m_topo"]\n'):  # o nível de módulo, o gancho e o plugin valem para todos
        conftest.write_text(_CONFTEST + extra, encoding="utf-8")
        assert _escolhidos(root, "scripts/m_topo.py") == todos, extra
    for autouse in ("@pytest.fixture(autouse=True)\n", "FLAG = True\n\n\n@pytest.fixture(autouse=FLAG)\n"):  # #4284
        conftest.write_text(_CONFTEST.replace("@pytest.fixture\ndef falso", f"{autouse}def falso"), encoding="utf-8")
        assert _escolhidos(root, "scripts/m_falso.py") == todos, autouse
    conftest.unlink()
    assert _escolhidos(root, "scripts/tests/conftest.py") == todos
    _repo_falso(root, {"scripts/conftest.py": ""})
    assert _escolhidos(root, "scripts/conftest.py") == todos
    for caminho in ("shopman/shop/__init__.py", "shopman/__init__.py", "shopman/shop/pol.py", "shopman/shop/dep.py",
                    "shopman/shop/rel.py", "shopman/shop/irma.py"):
        assert "scripts/tests/test_pol.py" in _escolhidos(root, caminho), caminho
    assert _escolhidos(root, "shopman/shop/solta.py") == []
    porcao = _repo_falso(tmp_path / "porcao", {"scripts/tests/test_q.py": "import shopman.mod\n", "scripts/shopman/mod.py": "",
                                               "shopman/__init__.py": "", "shopman/mod.py": "import irmao\n",
                                               "shopman/irmao.py": "", "irmao.py": ""})
    for caminho in ("shopman/__init__.py", "shopman/mod.py", "irmao.py"):  # o pacote regular vence a porção namespace
        assert _escolhidos(porcao, caminho) == ["scripts/tests/test_q.py"], caminho
    for caminho in ("scripts/shopman/mod.py", "shopman/irmao.py"):  # a pasta do módulo de pacote não está no sys.path
        assert _escolhidos(porcao, caminho) == [], caminho
    namespace = _repo_falso(tmp_path / "namespace", {"scripts/tests/test_y.py": "import pkg.mod\n", "scripts/pkg/mod.py": ""})
    assert "scripts/pkg/__init__.py" in local_ci.scripts_tests_exercising(namespace)["scripts/tests/test_y.py"].files


_ANOTA = 'import os\n\nwith open(os.environ["REGISTRO"], "a") as f:\n    f.write(__name__ + "\\n")\n'


def test_choice_covers_what_pytest_imports(tmp_path):
    """O modelo conferido contra o pytest de verdade (#4280): o que a rodada importa para o teste, mudar o escolhe."""
    root = _repo_falso(tmp_path, {
        "pytest.ini": "[pytest]\n",
        **{f"scripts/m_{n}.py": _ANOTA for n in ("plugin", "cliente", "sombra_raiz", "sempre", "base", "sombra", "marca")},
        "conftest.py": 'import pytest\n\npytest_plugins = ["m_plugin"]\n\n\n@pytest.fixture(name="cliente")\n'
                       "def monta(base):\n    import m_cliente\n\n\n@pytest.fixture\ndef sombra():\n    import m_sombra_raiz\n",
        "scripts/tests/conftest.py": "import pytest\n\nFLAG = True\n\n\n@pytest.fixture(autouse=FLAG)\ndef sempre():\n"
                                     "    import m_sempre\n\n\n" + "".join(f"@pytest.fixture\ndef {n}():\n    import m_{n}\n\n\n"
                                                                        for n in ("base", "sombra", "marca")),
        "scripts/tests/test_cliente.py": "def test_c(cliente):\n    pass\n",
        "scripts/tests/test_sombra.py": "def test_s(sombra):\n    pass\n",
        "scripts/tests/test_marca.py": 'import pytest\n\npytestmark = pytest.mark.usefixtures("marca")\n\n\ndef test_m():\n    pass\n',
        "scripts/tests/test_nada.py": "def test_n():\n    pass\n",
    })
    registros = {}
    for teste in sorted((root / "scripts/tests").glob("test_*.py")):
        rel, registro = teste.relative_to(root).as_posix(), tmp_path / f"{teste.stem}.log"
        registro.write_text("", encoding="utf-8")
        rodada = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", rel], cwd=root,
                                env={**os.environ, "PYTHONPATH": "scripts", "REGISTRO": str(registro),
                                     "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},  # só o pytest, como a CI
                                capture_output=True, text=True)
        assert rodada.returncode == 0, rodada.stdout + rodada.stderr
        registros[rel] = set(registro.read_text(encoding="utf-8").split())
        for modulo in registros[rel]:
            assert rel in _escolhidos(root, f"scripts/{modulo}.py"), (rel, modulo)
    assert registros["scripts/tests/test_cliente.py"] == {"m_plugin", "m_sempre", "m_base", "m_cliente"}


def test_choice_of_issue_4214_cases():
    todos = {t.relative_to(ROOT).as_posix() for t in (ROOT / "scripts/tests").glob("test_*.py")}
    assert set(local_ci.focused_tests(ROOT, ["scripts/tests/conftest.py"])["."]) == todos
    revisor = set(local_ci.focused_tests(ROOT, ["scripts/revisor.py"])["."])  # o conftest o importa só na copia_guardada
    assert "scripts/tests/test_constituicao_no_revisor.py" in revisor and "scripts/tests/test_vigia_maquina.py" not in revisor
    casos = {"scripts/tests/fixtures/orchestrator_units/schema.json": "scripts/tests/test_check_orchestrator_units.py",
             "shopman/shop/policies/__init__.py": "scripts/tests/test_promotion_eligibility_policy.py",
             "shopman/shop/policies/promotion.py": "scripts/tests/test_group_free_shipping_policy.py"}
    for caminho, teste in casos.items():
        assert teste in local_ci.focused_tests(ROOT, [caminho])["."], caminho


def _pendente(caminho: str) -> bool:
    """O aceite pendente (§3.4.3, `caminho_pendente`) não roda na suíte até a entrega: nenhum teste o escolhe (DEV-2026-254).

    A forma é a de `check_frentes.caminho_pendente` para qualquer aceite (`pendente_<nome final>.py`), não só
    `pendente_test_*.py` (#4408): um aceite `scripts/tests/caso.py` também espera como `pendente_caso.py`."""
    nome = caminho.rpartition("/")[2]
    return nome.startswith("pendente_") and nome.endswith(".py")


def _orfaos(root: Path) -> list[str]:
    exercising = local_ci.scripts_tests_exercising(root).values()
    return [f for f in _git(root, "ls-files", "scripts/tests").splitlines()
            if not _pendente(f) and not any(f in ex.files or local_ci.check_commitments.matches_scope(f, list(ex.patterns)) for ex in exercising)]


def test_every_scripts_tests_file_is_chosen():
    if not (ROOT / ".git").exists():  # a cópia do revisor é um `git archive`, de propósito
        pytest.skip("sem .git (a cópia do revisor): o teste precisa do repositório")
    assert _orfaos(ROOT) == []


def test_scripts_tests_lock_reports_an_orphan(tmp_path):
    _repo_falso(tmp_path, {"scripts/tests/test_x.py": 'EXERCISES = ("scripts/tests/fixtures/a.json",)\n',
                           "scripts/tests/fixtures/a.json": "{}", "scripts/tests/fixtures/b.json": "{}"})
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    assert _orfaos(tmp_path) == ["scripts/tests/fixtures/b.json"]


def test_scripts_tests_lock_ignores_the_pending_acceptance(tmp_path):
    """DEV-2026-254: o aceite pendente (`pendente_test_*.py`, §3.4.3) não roda na suíte até a entrega; não é órfão."""
    fora = ["scripts/tests/pendente_test_y.py", "scripts/tests/fixtures/pendente_test_z.py",
            "scripts/tests/pendente_caso.py", "scripts/tests/fixtures/pendente_caso.py"]
    dentro = ["scripts/tests/fixtures/b.json", "scripts/tests/fixtures/test_pendente_v.py",
              "scripts/tests/fixtures/x_pendente_test_y.py", "scripts/tests/pendente_test_w.txt",
              "scripts/tests/pendente_x.json"]
    _repo_falso(tmp_path, {"scripts/tests/test_x.py": "EXERCISES = ()\n", **dict.fromkeys(fora + dentro, "x = 1\n")})
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    assert _orfaos(tmp_path) == dentro


def _padroes_mortos(root: Path) -> list[str]:
    versionados = _git(root, "ls-files").splitlines()
    return [f"{teste}: {padrao}" for teste, ex in local_ci.scripts_tests_exercising(root).items() for padrao in ex.patterns
            if not isinstance(padrao, str) or not any(local_ci.check_commitments.matches_scope(v, [padrao]) for v in versionados)]


def test_exercises_point_to_tracked_files():
    if not (ROOT / ".git").exists():  # a cópia do revisor é um `git archive`, de propósito
        pytest.skip("sem .git (a cópia do revisor): o teste precisa do repositório")
    assert _padroes_mortos(ROOT) == []


def test_exercises_lock_reports_a_dead_pattern(tmp_path):
    _repo_falso(tmp_path, {"scripts/tests/test_x.py": 'EXERCISES = ("docs/existe.md", "docs/sumiu.md")\n', "docs/existe.md": ""})
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    assert _padroes_mortos(tmp_path) == ["scripts/tests/test_x.py: docs/sumiu.md"]


def _passo_de_scripts(root: Path, caminho: str):
    plan = local_ci.build_plan(root, Path("/v/bin/python"), "fast", local_ci.Diff("origin/main", "0" * 40, [caminho], [], "t" * 40), 4)
    return next((s for s in plan.steps if s.name == "testes do que mudou (scripts)"), None), plan


def test_scripts_step_uses_xdist_only_above_three_targets(tmp_path):
    assert "-p no:django -p xdist -n auto" in _passo_de_scripts(ROOT, "scripts/check_commitments.py")[0].cmd
    assert "xdist" not in _passo_de_scripts(ROOT, "scripts/vigia_maquina.py")[0].cmd
    root = _repo_falso(tmp_path, {"scripts/m3.py": "import m4\n", "scripts/m4.py": "",
                                  **{f"scripts/tests/test_p{n}.py": "import m3\n" for n in (1, 2, 3)},
                                  "scripts/tests/test_p4.py": "import m4\n"})
    assert "xdist" not in _passo_de_scripts(root, "scripts/m3.py")[0].cmd
    assert "-p no:django -p xdist -n auto" in _passo_de_scripts(root, "scripts/m4.py")[0].cmd


def test_heavy_scripts_test_is_named_not_run(tmp_path):
    passo, plan = _passo_de_scripts(ROOT, ".claude/agents/revisor.md")
    assert passo is None
    for nome in ("test_revisor.py", "test_revisor_validar_cedo.py"):
        teste = f"scripts/tests/{nome}"
        heavy = local_ci.scripts_tests_exercising(ROOT)[teste].heavy
        assert (f"{teste} exercita o que mudou e é pesado ({heavy}); à mão: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "
                f".venv/bin/python -m pytest -p no:django {teste}") in plan.remote
    root = _repo_falso(tmp_path, {"scripts/m.py": "", "scripts/tests/test_leve.py": "import m\n",
                                  "scripts/tests/test_pesado.py": 'import m\n\nHEAVY = "medido"\n'})
    passo, plan = _passo_de_scripts(root, "scripts/m.py")
    assert "test_leve.py" in passo.cmd and "test_pesado.py" not in passo.cmd
    assert any(r.startswith("scripts/tests/test_pesado.py exercita o que mudou e é pesado (medido)") for r in plan.remote)
    (root / "scripts/tests/test_leve.py").unlink()
    passo, plan = _passo_de_scripts(root, "scripts/m.py")
    assert passo is None and any("test_pesado.py" in r for r in plan.remote)


# ── A escolha fecha a #4340, a #4350, a #4331, a #4274 e nomeia os guardas da árvore (#4212, DEV-2026-248) ──


def test_choice_counts_declarations_before_reading_them(tmp_path):
    """#4340: a primeira declaração que não é literal não esconde o teste que declarou duas vezes."""
    for n, (nome, valor) in enumerate([("HEAVY", 'make()\nHEAVY = "b"'), ("EXERCISES", 'make()\nEXERCISES = ("docs/a.md",)')]):
        errado = _repo_falso(tmp_path / f"errado{n}", {"scripts/tests/test_z.py": f"{nome} = {valor}\n", "docs/a.md": ""})
        with pytest.raises(ValueError) as erro:
            local_ci.focused_tests(errado, ["docs/a.md"])
        assert str(erro.value).startswith(f"scripts/tests/test_z.py: {nome}"), erro.value


_CONFTEST_AUXILIAR = (
    "import pytest\n\n\ndef ajuda():\n    import m_ajuda\n    return outra()\n\n\ndef outra():\n    import m_outra\n\n\n"
    "async def assincrona():\n    import m_assincrona\n\n\n"
    "def geral():\n    import m_geral\n\n\nVALOR = geral()\n\n\ndef do_gancho():\n    import m_gancho\n\n\n"
    "def pytest_configure(config):\n    do_gancho()\n\n\ndef do_sempre():\n    import m_sempre\n\n\n"
    "def da_dinamica():\n    import m_dinamica\n\n\ndef chamada():\n    import m_chamada\n\n\n"
    "@pytest.fixture\ndef falso():\n    return ajuda(), assincrona\n\n\n"
    "@pytest.fixture(autouse=True)\ndef sempre():\n    do_sempre()\n\n\n"
    'NOME = "dinamica"\n\n\n@pytest.fixture(name=NOME)\ndef dinamica():\n    return da_dinamica()\n')
_AUXILIARES = ("ajuda", "ajuda_raiz", "outra", "assincrona", "geral", "gancho", "sempre", "dinamica", "chamada")


def _repo_das_auxiliares(root: Path, modulo: str) -> Path:
    return _repo_falso(root, {
        "pytest.ini": "[pytest]\n",
        "scripts/tests/conftest.py": _CONFTEST_AUXILIAR,
        "conftest.py": "def ajuda():\n    import m_ajuda_raiz\n",  # o mesmo nome noutro conftest
        **{f"scripts/m_{n}.py": modulo for n in _AUXILIARES},
        "scripts/tests/test_pede.py": "def test_a(falso):\n    pass\n",
        "scripts/tests/test_nada.py": "def test_b(tmp_path):\n    pass\n",
    })


def test_choice_follows_the_conftest_helper_call(tmp_path):
    """#4350: a função auxiliar do conftest vai com quem a chama, não com todos."""
    root = _repo_das_auxiliares(tmp_path, "")
    _repo_falso(root, {"scripts/tests/test_chama.py": "from conftest import chamada\n\n\ndef test_c():\n    chamada()\n"})
    todos = ["scripts/tests/test_chama.py", "scripts/tests/test_nada.py", "scripts/tests/test_pede.py"]
    for modulo in ("ajuda", "ajuda_raiz", "outra", "assincrona"):  # a fixture pedida pelo nome chama a auxiliar
        assert _escolhidos(root, f"scripts/m_{modulo}.py") == ["scripts/tests/test_pede.py"], modulo
    for modulo in ("geral", "gancho", "sempre", "dinamica"):  # nível de módulo, gancho, autouse e name dinâmico: todos
        assert _escolhidos(root, f"scripts/m_{modulo}.py") == todos, modulo
    assert _escolhidos(root, "scripts/m_chamada.py") == ["scripts/tests/test_chama.py"]  # o teste chama direto


_CONFTEST_CICLO = (
    "import pytest\n\n\ndef ajuda():\n    import m_ajuda\n    return outra()\n\n\n"
    "def outra():\n    import m_outra\n    return ajuda()\n\n\n"
    "@pytest.fixture\ndef ciclica():\n    return ajuda()\n")


def test_choice_terminates_the_conftest_helper_cycle(tmp_path):
    """#4386: com ajuda() chamando outra() e outra() chamando ajuda(), a escolha termina nos dois módulos."""
    root = _repo_falso(tmp_path, {
        "pytest.ini": "[pytest]\n",
        "scripts/tests/conftest.py": _CONFTEST_CICLO,
        "scripts/m_ajuda.py": "",
        "scripts/m_outra.py": "",
        "scripts/tests/test_pede.py": "def test_a(ciclica):\n    pass\n",
        "scripts/tests/test_nada.py": "def test_b(tmp_path):\n    pass\n",
    })
    for modulo in ("ajuda", "outra"):  # o ciclo fecha e os dois lados vão com quem pede a fixture
        assert _escolhidos(root, f"scripts/m_{modulo}.py") == ["scripts/tests/test_pede.py"], modulo


def _registro_do_pytest(root: Path, tmp_path: Path, rel: str) -> set[str]:
    registro = tmp_path / f"{Path(rel).stem}.log"
    registro.write_text("", encoding="utf-8")
    rodada = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", rel], cwd=root,
                            env={**os.environ, "PYTHONPATH": "scripts", "REGISTRO": str(registro),
                                 "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}, capture_output=True, text=True)
    assert rodada.returncode == 0, rodada.stdout + rodada.stderr
    return set(registro.read_text(encoding="utf-8").split())


def test_choice_follows_the_conftest_helper_like_pytest(tmp_path):
    """#4350 conferida contra o pytest de verdade: o que a rodada importa pela auxiliar, mudar escolhe o teste."""
    root = _repo_das_auxiliares(tmp_path / "repo", _ANOTA)
    registros = {rel: _registro_do_pytest(root, tmp_path, rel) for rel in ("scripts/tests/test_pede.py", "scripts/tests/test_nada.py")}
    for rel, modulos in registros.items():
        for modulo in modulos:
            assert rel in _escolhidos(root, f"scripts/{modulo}.py"), (rel, modulo)
    assert registros == {"scripts/tests/test_pede.py": {"m_geral", "m_gancho", "m_sempre", "m_ajuda", "m_outra"},
                         "scripts/tests/test_nada.py": {"m_geral", "m_gancho", "m_sempre"}}


_CONFTEST_TEXTO = ('import pytest as pt\n\n\n@pt.fixture\ndef cliente():\n    import m_cliente\n\n\n@pt.fixture\ndef inner():\n'
                   '    import m_inner\n\n\n@pt.fixture\ndef outer(request):\n    return request.getfixturevalue("inner")\n\n\n'
                   '@pt.fixture\ndef marcada():\n    return ["inner"]\n')


def test_choice_follows_getfixturevalue_and_pytest_alias(tmp_path):
    """#4331: a fixture pedida pelo texto dentro de outra, e a de `@pt.fixture`, vão com quem pede."""
    root = _repo_falso(tmp_path / "repo", {
        "pytest.ini": "[pytest]\n",
        "scripts/tests/conftest.py": _CONFTEST_TEXTO,
        **{f"scripts/m_{n}.py": _ANOTA for n in ("cliente", "inner")},
        **{f"scripts/tests/test_{n}.py": f"def test_x({n}):\n    pass\n" for n in ("cliente", "outer", "marcada")},
        "scripts/tests/test_nada.py": "def test_c(tmp_path):\n    pass\n",
    })
    assert _escolhidos(root, "scripts/m_cliente.py") == ["scripts/tests/test_cliente.py"]
    assert _escolhidos(root, "scripts/m_inner.py") == ["scripts/tests/test_marcada.py", "scripts/tests/test_outer.py"]
    registros = {n: _registro_do_pytest(root, tmp_path, f"scripts/tests/test_{n}.py") for n in ("cliente", "outer", "nada")}
    assert registros == {"cliente": {"m_cliente"}, "outer": {"m_inner"}, "nada": set()}


def test_choice_follows_the_core_package(tmp_path):
    """#4274: o módulo de shopman/ que importa shopman.<core> leva ao pacote do Core em packages/<core>."""
    core = "packages/orderman/shopman/orderman"
    root = _repo_falso(tmp_path / "core", {
        "scripts/tests/test_q.py": "from shopman.shop import pol\nimport m\n",
        "shopman/shop/__init__.py": "",
        "shopman/shop/pol.py": "from shopman.orderman.services import f\nimport shopman.orderman.direto\n",
        f"{core}/__init__.py": "", f"{core}/services.py": "from .models import M\n",
        **{f"{core}/{n}.py": "" for n in ("direto", "models", "solto")}, "packages/orderman/m.py": "",
    })
    for nome in ("__init__", "services", "models", "direto"):
        assert _escolhidos(root, f"{core}/{nome}.py") == ["scripts/tests/test_q.py"], nome
    for caminho in (f"{core}/solto.py", "packages/orderman/m.py"):  # só o nome shopman.<...> vai a packages/
        assert _escolhidos(root, caminho) == [], caminho
    ordem = _repo_falso(tmp_path / "ordem", {
        "scripts/tests/test_l.py": "import shopman.legado\nimport shopman.zeta.mod\n",
        "shopman/legado/__init__.py": "", "packages/legado/shopman/legado/__init__.py": "",
        "packages/alfa/shopman/alfa/__init__.py": "", "packages/zeta/shopman/zeta/mod.py": "",
    })
    assert _escolhidos(ordem, "shopman/legado/__init__.py") == ["scripts/tests/test_l.py"]  # a raiz antes de packages/
    assert _escolhidos(ordem, "packages/legado/shopman/legado/__init__.py") == []
    assert _escolhidos(ordem, "packages/zeta/shopman/zeta/mod.py") == ["scripts/tests/test_l.py"]  # não para na 1ª pasta
    # a falta real que o gancho `open` mostra (#4274): o guarda das frentes lê a Constituição
    assert "scripts/tests/test_check_frentes.py" in local_ci.focused_tests(ROOT, ["docs/constitution.md"])["."]


def test_check_fast_names_the_tree_guards_that_the_pr_runs():
    """#4212: o check-fast não roda os guardas que varrem a árvore; nomeia-os, e o check-impact os roda."""
    def plano(nivel: str, caminho: str):
        diff = local_ci.Diff("origin/main", "0" * 40, [caminho], [], "t" * 40)
        return local_ci.build_plan(ROOT, Path("/v/bin/python"), nivel, diff, 4)
    guardas = ("check_ai_port.py", "check_experiments.py", "check_tenant_config.py", "constitution_guards.py")
    rapido, impacto = plano("fast", "shopman/shop/ai.py"), plano("impact", "shopman/shop/ai.py")
    assert local_ci.GUARDAS_DA_ARVORE in rapido.remote
    for guarda in guardas:
        assert not any(f"scripts/{guarda}" in s.cmd for s in rapido.steps), guarda
        assert any(f"scripts/{guarda}" in s.cmd for s in impacto.steps), guarda
    assert local_ci.GUARDAS_DA_ARVORE not in plano("fast", "docs/README.md").remote
    plano_ci = (ROOT / "docs/plans/CI-DX-LOCAL-FIRST-PLAN.md").read_text(encoding="utf-8")
    for titulo, issue in (("**Guardas que varrem a árvore fora do `check-fast`**", "#4212"),
                          ("**Sem trava de completude pelo gancho `open`**", "#4274")):
        item = " ".join(plano_ci.split(f"- {titulo}", 1)[1].split("\n- ", 1)[0].split())  # sem a quebra de linha
        assert "DEV-2026-248" in item and issue in item and "a confirmar com o dono" in item, titulo


def test_nvmrc_declara_o_node_da_ci_numa_fonte_so():
    """#2370: o Node local tem aviso de versão, numa fonte só, igual ao major da CI."""
    nvmrc = ROOT / ".nvmrc"
    assert nvmrc.is_file(), "falta .nvmrc na raiz: a máquina local não sabe o Node que a CI usa"
    assert not (ROOT / ".node-version").is_file(), ".nvmrc e .node-version são duas fontes para a mesma versão"
    npmrc = ROOT / ".npmrc"
    assert "engine-strict" not in (npmrc.read_text(encoding="utf-8") if npmrc.is_file() else ""), (
        "engine-strict no .npmrc seria uma segunda fonte de versão"
    )
    tool_versions = ROOT / ".tool-versions"
    assert not (tool_versions.is_file() and any(
        linha.split()[:1] == ["nodejs"] for linha in tool_versions.read_text(encoding="utf-8").splitlines() if linha.strip()
    )), ".tool-versions com nodejs seria uma segunda fonte de versão"
    linhas = [linha.strip() for linha in nvmrc.read_text(encoding="utf-8").splitlines() if linha.strip()]
    assert len(linhas) == 1, f".nvmrc declara uma versão só: {linhas}"
    versao = linhas[0].removeprefix("v")
    major, *resto = versao.split(".")
    assert major.isdigit() and all(parte.isdigit() for parte in resto), versao
    assert major == local_ci.ci_node_major(ROOT), (
        f".nvmrc pede Node {versao}; a CI roda Node {local_ci.ci_node_major(ROOT)}"
    )
