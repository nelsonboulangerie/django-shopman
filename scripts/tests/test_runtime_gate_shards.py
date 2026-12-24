"""O gate PostgreSQL roda em shards sem perder teste nem o nome obrigatório (#5811).

Em série num runner só ele passou o teto de 13 min de scripts/ci-time-budget.json (p50 16,8).
"""

from __future__ import annotations

import fnmatch
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import run_runtime_tests as gate  # noqa: E402

CONTEXT = "PostgreSQL + Redis runtime stress gate"


def _jobs() -> dict:
    return yaml.safe_load((ROOT / ".github/workflows/runtime-gate.yml").read_text(encoding="utf-8"))["jobs"]


def _shards(monkeypatch) -> list[list[str]]:
    monkeypatch.delenv("SHOPMAN_RUNTIME_TEST_PATHS", raising=False)
    parts = []
    for k in (1, 2):
        monkeypatch.setenv("SHOPMAN_RUNTIME_SHARD", f"{k}/2")
        parts.append(gate._runtime_paths())
    return parts


def test_the_shards_cover_every_gate_file_exactly_once(monkeypatch):
    first, second = _shards(monkeypatch)
    assert not set(first) & set(second), "o mesmo arquivo roda nos dois shards"
    assert sorted(first + second) == sorted(gate.DEFAULT_RUNTIME_TEST_PATHS), "arquivo do gate fora dos shards"
    for part in (first, second):
        # Só com raízes diferentes o rootdir do pytest é o repositório, e as settings são as do projeto.
        assert len({path.split("/")[0] for path in part}) > 1, f"shard com um rootdir só: {part}"
    weights = json.loads(gate.RUNTIME_WEIGHTS.read_text(encoding="utf-8"))["seconds"]
    assert not sorted(set(weights) - set(gate.DEFAULT_RUNTIME_TEST_PATHS)), "peso de arquivo fora do gate"
    loads = [sum(weights.get(path, 0) for path in part) for part in (first, second)]
    assert max(loads) <= 1.35 * min(loads), f"shards desequilibrados pelos pesos medidos: {loads}"


def test_the_queue_runs_both_shards_and_keeps_the_required_context():
    jobs = _jobs()
    shards = [j for j in jobs.values() if j.get("name") == CONTEXT + " (${{ matrix.shard }})"]
    assert len(shards) == 1, "o gate não está partido em shards"
    assert shards[0]["strategy"]["matrix"]["shard"] == list(range(1, gate.RUNTIME_SHARDS + 1))
    env = next(s["env"] for s in shards[0]["steps"] if s.get("run") == "make test-runtime")
    assert env["SHOPMAN_RUNTIME_SHARD"] == "${{ matrix.shard }}/" + str(gate.RUNTIME_SHARDS)

    aggregators = [j for j in jobs.values() if j.get("name") == CONTEXT]
    assert len(aggregators) == 1 and aggregators[0].get("if") == "always()"
    budget = json.loads((ROOT / "scripts/ci-time-budget.json").read_text(encoding="utf-8"))["jobs"]
    for k in (1, 2):
        name = f"Runtime Gate › {CONTEXT} ({k})"
        limits = [limit for pattern, limit in budget.items() if fnmatch.fnmatch(name, pattern)]
        assert limits == [13], f"{name} sem o teto de 13 min da vigia: {limits}"


def test_the_required_context_fails_unless_the_shards_passed_or_were_meant_to_skip():
    aggregator = _jobs()["runtime-security-reliability"]
    assert "runtime-security-reliability-shards" in aggregator["needs"], "o agregador não espera os shards"
    script = aggregator["steps"][0]["run"]
    cases = {
        ("success", "merge_group", "false"): 0,
        ("skipped", "pull_request", ""): 0,
        ("skipped", "merge_group", "true"): 0,
        ("skipped", "merge_group", "false"): 1,
        ("failure", "merge_group", "false"): 1,
        ("failure", "pull_request", "true"): 1,
        ("cancelled", "merge_group", "false"): 1,
    }
    for (result, event, docs_only), expected in cases.items():
        rendered = (
            script.replace("${{ needs.runtime-security-reliability-shards.result }}", result)
            .replace("${{ github.event_name }}", event)
            .replace("${{ needs.scope.outputs.docs_only }}", docs_only)
        )
        code = subprocess.run(["bash", "-e", "-c", rendered], capture_output=True).returncode
        assert code == expected, f"{result} em {event} (docs_only={docs_only}): saiu {code}, esperado {expected}"


def test_the_coverage_gate_reads_the_collection_of_every_shard(tmp_path):
    ledger = tmp_path / "skips-test-cores" / "ledger-1.json"
    ledger.parent.mkdir()
    skipped = [{"nodeid": f"p/test_{k}.py::test_x", "reason": "r"} for k in (1, 2)]
    ledger.write_text(json.dumps({"reports": 2, "skipped": skipped}), encoding="utf-8")
    declared = tmp_path / "declared.json"
    declared.write_text(json.dumps({"declared": {}}), encoding="utf-8")
    files = []
    for k in (1, 2):
        files.append(tmp_path / f"runtime-collected-{k}.json")
        files[-1].write_text(json.dumps({"collected": [f"p/test_{k}.py::test_x"]}), encoding="utf-8")
    cmd = [sys.executable, str(ROOT / "scripts/reconcile_skips.py"), "--ledgers", str(tmp_path),
           "--expect", "test-cores", "--declared", str(declared), "--gate"]

    both = subprocess.run([*cmd, *map(str, files)], capture_output=True, text=True)
    assert both.returncode == 0, both.stdout + both.stderr
    files[1].unlink()
    missing = subprocess.run([*cmd, *map(str, files)], capture_output=True, text=True)
    assert missing.returncode == 1 and "runtime-collected-2.json" in missing.stderr, missing.stderr
