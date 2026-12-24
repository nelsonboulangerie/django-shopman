"""A conferência semanal do CEST com a página do CONFAZ (DEV-2026-1619): publica só o dado, e só por PR.

O git é de verdade (um repositório de mentira com `origin`); o `gh` é um programa que grava o que recebeu.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import date
from pathlib import Path

import pytest

try:
    from scripts import conferir_cest as weekly
except ImportError:

    class _Missing:  # reprova por asserção dentro do teste, não na coleta nem na fixture
        def __getattr__(self, name):
            raise AssertionError("não há conferência semanal do CEST com o CONFAZ")

    weekly = _Missing()

TODAY = date(2027, 2, 1)
HEADER = "cest\tannex\titem\tncm\tvalid_from\tvalid_until\tstatus\tdescription\n"
DATA = "packages/fiscalman/shopman/fiscalman/data"
SAME = {"sha256": "a1", "act": "Convênio ICMS 1/27", "differences": {}}
CHANGED = {**SAME, "differences": {"added": ["0300200: Água nova"], "removed": ["0300300: Água antiga"],
                                   "changed": ["0300400: 2201 → 2202"]}}


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """Um checkout com `origin`, onde o script do main é um dublê que escreve o que o teste manda."""
    for key, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.test", "GIT_COMMITTER_NAME": "t",
                       "GIT_COMMITTER_EMAIL": "t@t.test", "GIT_CONFIG_GLOBAL": os.devnull}.items():
        monkeypatch.setenv(key, value)
    origin, checkout, tools = tmp_path / "origin.git", tmp_path / "checkout", tmp_path / "bin"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "init", "-q", "-b", "main", str(checkout))
    git(checkout, "remote", "add", "origin", str(origin))
    (checkout / DATA).mkdir(parents=True)
    (checkout / DATA / "cest.tsv").write_text("antes\n")
    (checkout / DATA / "sources.json").write_text("{}\n")
    (checkout / "Makefile").write_text("pythonpath:\n\t@echo .\n")
    (checkout / ".gitignore").write_text(".claude/\n")
    (checkout / "scripts").mkdir()
    (checkout / "scripts/conferir_cest.py").write_text(
        "import json, os\nplan = json.loads(os.environ['PLAN'])\n"
        "for path, text in plan['writes'].items():\n    open(path, 'w').write(text)\nprint(json.dumps(plan['found']))\n")
    git(checkout, "add", ".")
    git(checkout, "commit", "-qm", "base")
    git(checkout, "push", "-q", "origin", "main")
    tools.mkdir()
    (tools / "gh").write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$@\" >> \"$GH_LOG\"\n"
        "if [ \"$2\" = list ]; then echo \"$GH_OPEN\"; else echo https://github.test/pull/9; fi\n")
    (tools / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GH_LOG", str(tmp_path / "gh.log"))
    monkeypatch.setenv("GH_OPEN", "[]")
    return checkout


def plan(monkeypatch, found, **writes):
    monkeypatch.setenv("PLAN", json.dumps({"found": found, "writes": {f"{DATA}/{k.replace('_', '.')}": v for k, v in writes.items()}}))


def branches(repo):
    return git(repo, "ls-remote", "--heads", "origin").split()[1::2]


def clean(repo):
    """Nada sobrou: nem worktree, nem branch local, nem arquivo mexido no checkout que chamou."""
    return (len(git(repo, "worktree", "list").splitlines()) == 1 and git(repo, "status", "--porcelain") == ""
            and git(repo, "branch", "--format=%(refname:short)").split() == ["main"])


def test_a_changed_table_opens_a_pull_request_with_the_lists_and_never_merges(repo, monkeypatch):
    plan(monkeypatch, CHANGED, cest_tsv="depois\n", sources_json='{"x": 1}\n')
    result = weekly.check(repo, TODAY)
    assert (result["result"], result["pull_request"]) == ("diferente", "https://github.test/pull/9")
    assert branches(repo) == ["refs/heads/cest/2027-02-01", "refs/heads/main"]
    assert clean(repo)
    git(repo, "fetch", "-q", "origin", "cest/2027-02-01")
    assert set(git(repo, "diff", "--name-only", "origin/main", "FETCH_HEAD").split()) == weekly.MAY_TOUCH
    sent = Path(os.environ["GH_LOG"]).read_text()
    for text in ("0300200: Água nova", "0300300: Água antiga", "0300400: 2201 → 2202", "Compromisso: DEV-",
                 "Origem do defeito: externo"):
        assert text in sent
    assert "merge\n" not in sent and "--auto" not in sent


def test_an_equal_table_publishes_nothing(repo, monkeypatch):
    plan(monkeypatch, SAME)
    assert weekly.check(repo, TODAY)["result"] == "igual"
    assert branches(repo) == ["refs/heads/main"] and clean(repo) and not Path(os.environ["GH_LOG"]).exists()


def test_the_monthly_date_goes_in_a_pull_request_of_its_own(repo, monkeypatch):
    plan(monkeypatch, SAME, sources_json='{"checked_on": "2027-02-01"}\n')
    result = weekly.check(repo, TODAY)
    assert result["result"] == "igual" and result["pull_request"]
    assert "só troca a data" in Path(os.environ["GH_LOG"]).read_text()


def test_with_one_open_it_does_not_open_another(repo, monkeypatch):
    monkeypatch.setenv("GH_OPEN", '[{"headRefName": "outra", "url": "u1"}, {"headRefName": "cest/2027-01-25", "url": "u2"}]')
    plan(monkeypatch, CHANGED, cest_tsv="depois\n")
    assert weekly.check(repo, TODAY)["pull_request"] == "u2"
    assert branches(repo) == ["refs/heads/main"] and clean(repo)


def test_dry_run_compares_and_publishes_nothing(repo, monkeypatch):
    plan(monkeypatch, CHANGED, cest_tsv="depois\n")
    assert weekly.check(repo, TODAY, dry=True)["result"] == "diferente"
    assert branches(repo) == ["refs/heads/main"] and clean(repo)


def test_it_stops_when_this_copy_of_the_script_is_not_the_one_in_main(repo, monkeypatch):
    plan(monkeypatch, SAME)
    (repo / "scripts/conferir_cest.py").write_text("editado\n")
    with pytest.raises(weekly.Stop, match="não é a do origin/main"):
        weekly.check(repo, TODAY)


def test_it_stops_if_anything_but_the_data_was_touched(repo, monkeypatch):
    plan(monkeypatch, CHANGED, ncm_tsv="intruso\n")
    with pytest.raises(weekly.Stop, match="não é o dado"):
        weekly.check(repo, TODAY)
    assert branches(repo) == ["refs/heads/main"] and clean(repo)


def test_a_failure_goes_to_the_record_with_the_reason_and_leaves_nothing(repo, monkeypatch, tmp_path, capsys):
    plan(monkeypatch, {"failed": "não aceitou conexão em 15 s"})
    monkeypatch.setattr(weekly, "REPO", repo)
    record = tmp_path / "registro/volta.jsonl"
    assert weekly.main(["--registro", str(record), "--hoje", "2027-02-01"]) == 1
    (line,) = map(json.loads, record.read_text().splitlines())
    assert (line["result"], line["reason"]) == ("falhou", "não aceitou conexão em 15 s")
    assert clean(repo)


def test_the_differences_say_what_is_new_gone_revoked_and_changed():
    def row(cest, ncm, text, status="in_force"):
        return f"{cest}\tIV\t1.0\t{ncm}\t\t\t{status}\t{text}\n"

    before = HEADER + row("1", "2201", "fica") + row("2", "2201", "sai") + row("3", "2201", "revoga") + row("4", "2201", "A")
    after = HEADER + row("1", "2201", "fica") + row("3", "2201", "revoga", "revoked") + row("4", "2202", "B") + row("5", "1", "novo")
    assert weekly.differences(before, after) == {
        "added": ["5: novo"], "removed": ["2: sai", "3: revoga"], "changed": ["4: 2201 → 2202 · A → B"]}


@pytest.fixture
def package(tmp_path, monkeypatch):
    """A tabela do pacote de mentira, e a página que o `fetch` devolve."""
    from scripts.tests.test_fiscal_tables import ncm, note, page, row, tables
    from shopman.shop.services import fiscal_sources

    assert weekly.compare
    site = {"html": page()}
    fetched = type("F", (), {"body": property(lambda self: site["html"].encode())})()
    monkeypatch.setattr(fiscal_sources, "fetch", lambda url: fetched)
    monkeypatch.syspath_prepend(str(Path(weekly.__file__).parent))
    import build_fiscal_tables

    monkeypatch.setattr(build_fiscal_tables, "DATA_DIR", tmp_path)
    tables.generate(page(), ncm(), date(2027, 1, 20), tmp_path)
    return tmp_path, site, (note, page, row)


def test_an_equal_page_only_moves_the_date_after_30_days(package):
    data, _, _ = package
    first = (data / "sources.json").read_text()
    assert weekly.compare(date(2027, 2, 18))["differences"] == {}
    assert (data / "sources.json").read_text() == first
    weekly.compare(date(2027, 2, 19))
    source = json.loads((data / "sources.json").read_text())
    assert (source["cest"]["read_on"], source["cest"]["checked_on"]) == ("2027-01-20", "2027-02-19")
    assert source["ncm"] == json.loads(first)["ncm"]


def test_a_changed_page_rewrites_the_table_and_an_unreadable_one_says_why(package):
    data, site, (_, page, row) = package
    before = (data / "cest.tsv").read_text()
    site["html"] = "<html>Serviço indisponível</html>"
    assert "anexo faltando" in weekly.compare(TODAY)["failed"] and (data / "cest.tsv").read_text() == before
    site["html"] = page(IV=[row("1.0", "03.001.00", "2202", "Outro texto")])
    found = weekly.compare(TODAY)
    assert found["differences"]["added"] or found["differences"]["changed"]
    assert "Outro texto" in (data / "cest.tsv").read_text()
