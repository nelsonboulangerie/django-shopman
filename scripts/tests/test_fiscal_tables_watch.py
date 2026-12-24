"""A rotina das tabelas de CEST e NCM diz o que mudou e não para calada (DEV-2026-1605)."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/fiscal_tables_watch.py"
WORKFLOWS = ROOT / ".github/workflows"
EXERCISES = (".github/workflows/fiscal-tables-refresh.yml", ".github/workflows/ci-time-watch.yml")
NOW = datetime(2027, 1, 20, 12, tzinfo=UTC)
CEST = "cest\tannex\titem\tncm\tvalid_from\tvalid_until\tstatus\tdescription\n"
NCM = "ncm\tvalid_from\tvalid_until\tdescription\n"


def _watch():
    assert SCRIPT.is_file(), "não há rotina que diga o que mudou nas tabelas nem quem note que ela parou"
    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("fiscal_tables_watch", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _data(folder, cest, ncm="22021000\t2022-04-01\t\tÁguas\n"):
    folder.mkdir()
    (folder / "cest.tsv").write_text(CEST + cest, encoding="utf-8")
    (folder / "ncm.tsv").write_text(NCM + ncm, encoding="utf-8")
    source = {"norm": "Norma", "act": "Ato 1", "read_on": "2027-01-18", "url": "https://fonte"}
    (folder / "sources.json").write_text(json.dumps({"cest": source, "ncm": source}), encoding="utf-8")
    return folder


OLD = ("0300700\tIV\t7.0\t2202\t\t\tin_force\tTônica\n"
       "0300800\tIV\t8.0\t2202\t\t\tin_force\tSoda\n"
       "0300900\tIV\t9.0\t2202\t\t\tin_force\tMate\n")
NEW = ("0300700\tIV\t7.0\t2202\t\t2027-02-28\tin_force\tTônica\n"
       "0300700\tIV\t7.0\t2202\t2027-03-01\t\tin_force\tTônica em lata\n"
       "0300800\tIV\t8.0\t2202\t2027-01-01\t\trevoked\tSoda\n"
       "0301000\tIV\t10.0\t2202\t2027-03-01\t\tin_force\tCola\n")


def test_the_summary_says_what_changed_since_when_and_which_product_of_the_house_uses_it(tmp_path):
    watch = _watch()
    commands = tmp_path / "config/management/commands"
    commands.mkdir(parents=True)
    (commands / "grocery.py").write_text('Item("TONICA", "Tônica", "22021000", "0300700")\nItem("COLA", cest="0301000")\n')
    before, after = _data(tmp_path / "before", OLD), _data(tmp_path / "after", NEW)

    body = watch.summary(before, after, tmp_path)

    changed, house = body.split("## O que mudou")[1].split("## O que atinge a casa")
    parts = {part.split(" (")[0]: part for part in changed.split("### ")[1:]}
    assert "**0301000**" in parts["CEST: entraram"] and "a partir de 01/03/2027" in parts["CEST: entraram"]
    assert "**0300900**" in parts["CEST: saíram"]
    assert "**0300800**" in parts["CEST: revogados"] and "a partir de 01/01/2027" in parts["CEST: revogados"]
    assert "até 28/02/2027" in parts["CEST: mudaram"] and '"Tônica em lata"' in parts["CEST: mudaram"]
    assert "NCM" not in " ".join(parts)
    assert "`TONICA` (grocery.py, linha 1)" in house and "COLA" not in house
    assert watch.summary(before, before, tmp_path) == ""


def _run(days_ago, conclusion):
    return {"conclusion": conclusion, "createdAt": (NOW - timedelta(days=days_ago)).isoformat(), "url": f"run-{days_ago}"}


def _gh(runs, issues=()):
    calls = []

    def gh(*args):
        calls.append(args)
        if args[:2] == ("run", "list"):
            return json.dumps(runs)
        return json.dumps(list(issues)) if args[:2] == ("issue", "list") else ""
    return gh, lambda: [args[1] for args in calls if args[0] == "issue" and args[1] != "list"]


def test_a_red_run_or_a_routine_that_stopped_opens_one_issue_and_green_closes_it():
    watch = _watch()
    is_open = {"number": 7, "title": watch.TITLE, "body": "x"}
    for runs, issues, acts in (
        ([_run(1, "success")], [], []),
        ([_run(0, ""), _run(1, "cancelled"), _run(2, "success")], [], []),  # em andamento e cancelada não decidem
        ([_run(1, "failure"), _run(8, "success")], [], ["create"]),
        ([_run(1, "startup_failure"), _run(8, "success")], [], ["create"]),
        ([_run(watch.MAX_SILENCE + 1, "success")], [], ["create"]),
        ([], [], ["create"]),
        ([_run(1, "failure")], [is_open], ["edit"]),
        ([_run(1, "success")], [is_open], ["comment", "close"]),
    ):
        gh, done = _gh(runs, issues)
        watch.health(gh, NOW)
        assert done() == acts, runs

    gh, done = _gh([_run(1, "failure")], [{**is_open, "body": watch.issue_body(watch.diagnose([_run(1, "failure")], NOW))}])
    watch.health(gh, NOW)
    assert done() == [], "o mesmo motivo não avisa de novo"


def test_another_routine_looks_at_it_every_day_and_the_pr_never_enters_the_queue_alone():
    watch = _watch()
    refresh = (WORKFLOWS / watch.WORKFLOW).read_text(encoding="utf-8")
    daily = yaml.safe_load((WORKFLOWS / "ci-time-watch.yml").read_text(encoding="utf-8"))
    steps = [step.get("run", "") for step in daily["jobs"]["watch"]["steps"]]
    assert any("fiscal_tables_watch.py health" in run for run in steps)
    assert yaml.safe_load(refresh)["on"]["schedule"]
    assert "gh pr create" in refresh and "gh pr merge" not in refresh and "make ready" not in refresh
