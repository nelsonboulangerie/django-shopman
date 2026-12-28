"""#5714: teste pulado no SQLite roda no gate PostgreSQL, ou declara um motivo que não é o banco.

Prova pelo comportamento, como a fila roda: `scripts/reconcile_skips.py` e o plugin `config/skip_ledger.py` por
subprocesso, contra listas de exemplo. Sem Django: roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import local_ci  # noqa: E402

SCRIPT = ROOT / "scripts" / "reconcile_skips.py"
DECLARED = ROOT / "scripts" / "declared-skips.json"

DB_SKIP = "shopman/shop/tests/test_x.py::test_race"


def _ledger(base: Path, run: str, skipped: dict[str, str], reports: int = 5) -> None:
    folder = base / f"skips-{run}"
    folder.mkdir(parents=True)
    entries = [{"nodeid": nodeid, "reason": reason} for nodeid, reason in skipped.items()]
    (folder / "ledger-1-abc.json").write_text(json.dumps({"reports": reports, "skipped": entries}), encoding="utf-8")


def _reconcile(tmp: Path, runs: list[str], gate: list[str] | None, declared=None, ledgers="ledgers"):
    gate_file, declared_file = tmp / "gate.json", tmp / "declared.json"
    gate_file.unlink(missing_ok=True)
    if gate is not None:
        gate_file.write_text(json.dumps({"collected": gate}), encoding="utf-8")
    declared_file.write_text(json.dumps({"declared": declared or {}}), encoding="utf-8")
    cmd = [sys.executable, str(SCRIPT), "--ledgers", str(tmp / ledgers), "--expect", *runs, "--gate", str(gate_file)]
    return subprocess.run([*cmd, "--declared", str(declared_file)], capture_output=True, text=True)


def test_a_database_skip_outside_the_gate_reproves_and_is_named(tmp_path):
    _ledger(tmp_path / "ledgers", "shop-rest-1", {DB_SKIP: "Requires PostgreSQL"})
    proc = _reconcile(tmp_path, ["shop-rest-1"], ["shopman/shop/tests/test_y.py::test_other"])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"- {DB_SKIP}: Requires PostgreSQL" in proc.stderr, proc.stderr


def test_a_skip_collected_by_the_gate_passes(tmp_path):
    _ledger(tmp_path / "ledgers", "shop-rest-1", {DB_SKIP: "Requires PostgreSQL"})
    module = "packages/x/tests/test_mod.py"  # módulo pulado inteiro na coleta: o gate coletou algum teste dele
    _ledger(tmp_path / "ledgers", "test-cores", {module: "module skip"})
    proc = _reconcile(tmp_path, ["shop-rest-1", "test-cores"], [DB_SKIP, f"{module}::test_a"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "2 coletado(s) no gate PostgreSQL" in proc.stdout, proc.stdout


def test_a_skip_with_a_declared_reason_passes(tmp_path):
    nodeids = [
        "shopman/a/test_admin.py::test_render[shop.coupon]",
        "shopman/a/test_load.py::test_peak",
        "shopman/a/t.py::test_p",
    ]
    _ledger(tmp_path / "ledgers", "backstage-heavy-1", dict.fromkeys(nodeids, "motivo"))
    # a parametrização inteira, o arquivo inteiro e o próprio teste
    declared = dict.fromkeys(
        ["shopman/a/test_admin.py::test_render", "shopman/a/test_load.py", "shopman/a/t.py::test_p"], "x"
    )
    proc = _reconcile(tmp_path, ["backstage-heavy-1"], ["shopman/b/test_ok.py::test_a"], declared)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "3 com motivo declarado, 0 fora" in proc.stdout, proc.stdout

    # A entrada de um teste não declara o vizinho de nome parecido.
    _ledger(tmp_path / "vizinho", "shop-heavy", {"shopman/a/t.py::test_p_two": "Requires PostgreSQL"})
    proc = _reconcile(tmp_path, ["shop-heavy"], ["shopman/b/test_ok.py::test_a"], declared, ledgers="vizinho")
    assert proc.returncode == 1, proc.stdout + proc.stderr


def test_a_missing_or_unreadable_artifact_reproves(tmp_path):
    _ledger(tmp_path / "ledgers", "shop-heavy", {})
    proc = _reconcile(tmp_path, ["shop-heavy", "shop-rest-2"], [DB_SKIP])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    missing = f"artefato skips-shop-rest-2 ausente: nenhum {tmp_path / 'ledgers' / 'skips-shop-rest-2'}/ledger-*.json"
    assert missing in proc.stderr, proc.stderr

    proc = _reconcile(tmp_path, ["shop-heavy"], None)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert (
        f"artefato runtime-collected (coleta do gate PostgreSQL) ausente ou ilegível em {tmp_path / 'gate.json'}"
        in proc.stderr
    )

    proc = _reconcile(tmp_path, ["shop-heavy"], [])
    assert proc.returncode == 1, "a coleta vazia do gate não prova nada"

    (tmp_path / "ledgers" / "skips-shop-heavy" / "ledger-2-bad.json").write_text("{", encoding="utf-8")
    proc = _reconcile(tmp_path, ["shop-heavy"], [DB_SKIP])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "ilegível" in proc.stderr, proc.stderr

    _ledger(tmp_path / "ledgers", "test-cores", {}, reports=0)
    proc = _reconcile(tmp_path, ["test-cores"], [DB_SKIP])
    assert proc.returncode == 1, "rodada sem teste nenhum não é prova de que nada pulou"


def test_the_plugin_records_skips_from_the_repo_root_also_under_xdist(tmp_path):
    """O plugin numa rodada de pacote (rootdir abaixo da raiz) e com workers: nodeids da raiz, xfail fora."""
    repo = tmp_path / "repo"
    pkg = repo / "packages" / "p"
    pkg.mkdir(parents=True)
    (repo / ".git").mkdir()
    (pkg / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (pkg / "test_a.py").write_text(
        "import pytest\nFLAG = True\n\n\n"
        "@pytest.mark.skipif(FLAG, reason='condição numa constante')\ndef test_const():\n    pass\n\n\n"
        "def test_body():\n    pytest.skip('dentro do corpo')\n\n\n"
        "@pytest.mark.xfail(reason='roda e falha')\ndef test_xfail():\n    assert False\n\n\n"
        "def test_ok():\n    pass\n\n\n"
        "def test_nested_run():\n    import subprocess, sys\n"  # sonda: pytest aberto por um teste, que pula
        "    probe = 'probe_nested.py'\n"
        "    open(probe, 'w').write('import pytest\\n\\n\\ndef test_sonda():\\n    pytest.skip(\\'sonda\\')\\n')\n"
        "    cmd = [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-p', 'config.skip_ledger', probe]\n"
        "    assert subprocess.run(cmd).returncode == 0\n",
        encoding="utf-8",
    )
    (pkg / "test_mod.py").write_text("import pytest\n\npytest.skip('m', allow_module_level=True)\n", encoding="utf-8")
    for label, extra in (("serial", []), ("xdist", ["-p", "xdist", "-n", "2"])):
        out = tmp_path / label / "skips-test-cores"
        env = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONPATH": str(ROOT)}
        env.pop("SHOPMAN_SKIP_LEDGER_ACTIVE", None)  # a rodada de fora já o liga; o filho tem de gravar o dele
        env["SHOPMAN_SKIP_LEDGER_DIR"] = str(out)
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "config.skip_ledger", *extra]
        proc = subprocess.run(cmd, cwd=pkg, env=env, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        files = sorted(out.glob("ledger-*.json"))
        assert files, f"{label}: o plugin não gravou ledger nenhum"
        skipped = {e["nodeid"] for f in files for e in json.loads(f.read_text(encoding="utf-8"))["skipped"]}
        expected = {"packages/p/test_a.py::test_const", "packages/p/test_a.py::test_body", "packages/p/test_mod.py"}
        assert skipped == expected, f"{label}: {skipped}"

        proc = _reconcile(tmp_path, ["test-cores"], ["packages/p/test_a.py::test_const"], ledgers=label)
        assert proc.returncode == 1, f"{label}: o pulado fora do gate passou\n{proc.stdout}{proc.stderr}"
        assert "packages/p/test_a.py::test_body" in proc.stderr and "packages/p/test_mod.py" in proc.stderr
        assert "test_const" not in proc.stderr, "o coletado no gate não é pendência"


def test_the_queue_reconciles_every_sqlite_run_against_the_gate():
    """A lista de rodadas do Coverage Gate é a das matrizes: rodada nova fora dela pularia sem conferência."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/runtime-gate.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    steps = [s for s in jobs["coverage-gate"]["steps"] if "SKIP_RUNS" in (s.get("env") or {})]
    assert len(steps) == 1, "o Coverage Gate não reconcilia os pulados do SQLite com o gate PostgreSQL"
    assert "scripts/reconcile_skips.py" in steps[0]["run"]
    runs = set(steps[0]["env"]["SKIP_RUNS"].split())
    expected = (
        set(jobs["tests"]["strategy"]["matrix"]["suite"])
        | {f"backstage-{s}" for s in jobs["tests-backstage-shards"]["strategy"]["matrix"]["shard"]}
        | {f"shop-{s}" for s in jobs["tests-shop-shards"]["strategy"]["matrix"]["shard"]}
    )
    assert runs == expected, f"sem conferência: {sorted(expected - runs)}; mortos: {sorted(runs - expected)}"
    assert "runtime-security-reliability" in jobs["coverage-gate"]["needs"], "o Coverage Gate não espera o gate"
    in_pr = [s for s in jobs["tests"]["steps"] if "scripts/reconcile_skips.py --ledgers" in str(s.get("run"))]
    assert len(in_pr) == 1, "a suíte que roda inteira no PR não confere os pulados dela"
    changed = [s for s in jobs["quality"]["steps"] if "scripts/reconcile_skips.py --run" in str(s.get("run"))]
    assert [s.get("if") for s in changed] == ["github.event_name == 'pull_request'"], "o PR não roda os testes que muda"


def test_every_declared_skip_points_at_a_test_file_that_exists():
    """A lista só encolhe: entrada de arquivo que sumiu é linha morta."""
    assert DECLARED.is_file(), "falta scripts/declared-skips.json"
    declared = json.loads(DECLARED.read_text(encoding="utf-8"))["declared"]
    dead = sorted(entry for entry in declared if not (ROOT / entry.split("::", 1)[0]).is_file())
    assert not dead, f"entradas de scripts/declared-skips.json sem o arquivo de teste: {dead}"
    assert all(reason.strip() for reason in declared.values()), "entrada sem motivo"


CASE_6083 = ROOT / "docs" / "tests" / "fixtures" / "dev-2026-1800-pr-6083.json"


@pytest.mark.parametrize(("moment", "code"), [("antes", 1), ("depois", 0)])
def test_the_case_that_cost_25_minutes_of_queue(tmp_path, moment, code):
    """O #6083 (28/12/2026) com o que pulou e a lista do gate de cada commit, medidos e guardados."""
    assert CASE_6083.is_file(), "sem o caso guardado"
    case = json.loads(CASE_6083.read_text(encoding="utf-8"))[moment]
    _ledger(tmp_path / "ledgers", "pr", {e["nodeid"]: e["reason"] for e in case["skipped"]}, case["reports"])
    proc = _reconcile(tmp_path, ["pr"], case["gate"])
    assert proc.returncode == code, proc.stdout + proc.stderr
    named = "test_saida_e_coleta_simultaneas.py::test_toque_e_aviso_da_coleta_ao_mesmo_tempo" in proc.stderr
    assert named is bool(code), proc.stderr


def _run(tmp: Path, files: dict[str, str]):
    """`--run` em arquivos de mentira, sem Django: a conferência é do que o pytest pulou, não de como se escreveu."""
    for name, body in files.items():
        (tmp / name).write_text("import os\nimport pytest\n\n" + body, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "DATABASE_URL", "SHOPMAN_SKIP_LEDGER_ACTIVE")}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    cmd = [sys.executable, str(SCRIPT), "--run", *(str(tmp / name) for name in files)]
    return subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)


def test_run_reproves_what_skipped_however_it_was_written(tmp_path):
    test = "def test_a():\n    pass\n"
    files = {
        # as formas que o revisor achou na leitura do código (#6126)
        "test_url.py": f"@pytest.mark.skipif(not os.environ.get('DATABASE_URL'), reason='x')\n{test}",
        "test_anotada.py": f"SQLITE: bool = True\n\n\n@pytest.mark.skipif(SQLITE, reason='x')\n{test}",
        "corrida_test.py": "V = True\n\n\ndef outra():\n    V = False\n    return V\n\n\n"
        "def test_a():\n    if V:\n        pytest.skip('x')\n",
    }
    proc = _run(tmp_path, files)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    missing = [name for name in files if f"{name}::test_a" not in proc.stderr]
    assert not missing, proc.stdout + proc.stderr


def test_run_sees_the_module_that_skips_itself(tmp_path):
    proc = _run(tmp_path, {"test_mod.py": "pytest.skip('x', allow_module_level=True)\n"})
    # com a pasta temporária dentro do repositório, o plugin anota o caminho a partir da raiz
    assert proc.returncode == 1 and "test_mod.py: Skipped: x" in proc.stderr, proc.stdout + proc.stderr


def test_run_passes_what_ran_and_keeps_the_failure_of_the_test(tmp_path):
    beta = "@pytest.mark.skipif(False, reason='features.beta: não é banco')\ndef test_a():\n    pass\n"
    proc = _run(tmp_path, {"test_ok.py": beta})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _run(tmp_path, {"test_ok.py": "def test_a():\n    assert False\n"})
    assert proc.returncode == 1 and "REPROVADA" not in proc.stderr, proc.stdout + proc.stderr
    proc = _run(tmp_path, {"test_ok.py": "TEXTO = 'nenhum teste'\n"})
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize(("changed", "where", "target"), [
    ("shopman/shop/tests/test_runtime_gate.py", ".", "shopman/shop/tests/test_runtime_gate.py"),
    ("packages/utils/shopman/utils/tests/test_monetary.py", "packages/utils", "."),
])
def test_check_fast_runs_the_changed_tests_through_this_check(changed, where, target):
    diff = local_ci.Diff("origin/main", "0" * 40, [changed], [], "t" * 40)
    plan = local_ci.build_plan(ROOT, Path(sys.executable), "fast", diff, 1)
    cmds = [s.cmd for s in plan.steps if s.name == f"testes do que mudou ({where})" and s.cwd == where]
    assert any(cmd.endswith(f"scripts/reconcile_skips.py --run {target}") for cmd in cmds), cmds
