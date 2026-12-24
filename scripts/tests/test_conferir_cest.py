"""A conferência semanal do CEST com a página do CONFAZ (DEV-2026-1619): publica só o dado, e só por PR.

O git é de verdade (um repositório de mentira com `origin`); o `gh` é um programa que grava o que recebeu.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from scripts import check_commitments as gate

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
    """A cópia do `origin/main` onde o script roda."""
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
    plan.repo = checkout
    return checkout


def plan(monkeypatch, found, **writes):
    """O que a comparação com a página devolve e escreve."""
    def compare(today):
        for name, text in writes.items():
            Path(plan.repo, DATA, name.replace("_", ".")).write_text(text)
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(weekly, "compare", compare)


def branches(repo):
    return git(repo, "ls-remote", "--heads", "origin").split()[1::2]


def test_a_changed_table_opens_a_pull_request_with_the_lists_and_never_merges(repo, monkeypatch):
    plan(monkeypatch, CHANGED, cest_tsv="depois\n", sources_json='{"x": 1}\n')
    result = weekly.check(repo, TODAY)
    assert (result["result"], result["pull_request"]) == ("diferente", "https://github.test/pull/9")
    assert branches(repo) == ["refs/heads/cest/2027-02-01", "refs/heads/main"]
    git(repo, "fetch", "-q", "origin", "cest/2027-02-01")
    assert set(git(repo, "diff", "--name-only", "origin/main", "FETCH_HEAD").split()) == weekly.MAY_TOUCH
    sent = Path(os.environ["GH_LOG"]).read_text()
    for text in ("0300200: Água nova", "0300300: Água antiga", "0300400: 2201 → 2202", "Compromisso: DEV-",
                 "Origem do defeito: externo", weekly.SPEC):
        assert text in sent
    assert "merge\n" not in sent and "--auto" not in sent and "Tarefa:" not in sent


def test_an_equal_table_publishes_nothing(repo, monkeypatch):
    plan(monkeypatch, SAME)
    assert weekly.check(repo, TODAY)["result"] == "igual"
    assert branches(repo) == ["refs/heads/main"] and not Path(os.environ["GH_LOG"]).exists()


def test_the_monthly_date_goes_in_a_pull_request_of_its_own(repo, monkeypatch):
    plan(monkeypatch, SAME, sources_json='{"checked_on": "2027-02-01"}\n')
    result = weekly.check(repo, TODAY)
    assert result["result"] == "igual" and result["pull_request"]
    assert "só troca a data" in Path(os.environ["GH_LOG"]).read_text()


def test_with_one_open_it_does_not_open_another(repo, monkeypatch):
    monkeypatch.setenv("GH_OPEN", '[{"headRefName": "outra", "url": "u1"}, {"headRefName": "cest/2027-01-25", "url": "u2"}]')
    plan(monkeypatch, CHANGED, cest_tsv="depois\n")
    assert weekly.check(repo, TODAY)["pull_request"] == "u2"
    assert branches(repo) == ["refs/heads/main"]


def test_dry_run_compares_and_publishes_nothing(repo, monkeypatch):
    plan(monkeypatch, CHANGED, cest_tsv="depois\n")
    assert weekly.check(repo, TODAY, dry=True)["result"] == "diferente"
    assert branches(repo) == ["refs/heads/main"]


def test_it_only_runs_in_a_clean_copy_of_main(repo, monkeypatch):
    plan(monkeypatch, SAME)
    (repo / "solto.txt").write_text("x")
    with pytest.raises(weekly.Stop, match="arquivo mexido"):
        weekly.check(repo, TODAY)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "fora do main")
    with pytest.raises(weekly.Stop, match="não é a do origin/main"):
        weekly.check(repo, TODAY)
    git(repo, "push", "-q", "origin", "HEAD:main")
    git(repo, "checkout", "-q", "HEAD~1")
    with pytest.raises(weekly.Stop, match="não é a do origin/main"):
        weekly.check(repo, TODAY)


def test_when_the_pull_request_is_refused_the_branch_does_not_stay(repo, monkeypatch, tmp_path):
    plan(monkeypatch, CHANGED, cest_tsv="depois\n")
    (tmp_path / "bin/gh").write_text('#!/bin/sh\n[ "$2" = list ] && echo "[]" && exit 0\necho recusado >&2\nexit 1\n')
    with pytest.raises(weekly.Stop, match="recusado"):
        weekly.check(repo, TODAY)
    assert "cest/" not in git(repo, "ls-remote", "origin")


def test_it_stops_if_anything_but_the_data_was_touched(repo, monkeypatch):
    plan(monkeypatch, CHANGED, ncm_tsv="intruso\n")
    with pytest.raises(weekly.Stop, match="não é o dado: .*ncm.tsv"):
        weekly.check(repo, TODAY)
    assert branches(repo) == ["refs/heads/main"]


@pytest.mark.parametrize("known", [True, False])
def test_a_failure_goes_to_the_record_with_the_reason(repo, monkeypatch, tmp_path, known):
    plan(monkeypatch, weekly.Stop("não aceitou conexão") if known else ValueError("não aceitou conexão"))
    monkeypatch.setattr(weekly, "REPO", repo)
    record = tmp_path / "registro/volta.jsonl"
    assert weekly.main(["--registro", str(record), "--hoje", "2027-02-01"]) == 3
    (line,) = map(json.loads, record.read_text().splitlines())
    assert line["result"] == "falhou" and "não aceitou conexão" in line["reason"]


@pytest.fixture
def launch(repo, tmp_path, monkeypatch):
    """O lançador contra um checkout principal atrasado: o script que ele roda é o que está no `origin/main`."""
    launcher = Path(__file__).parents[1] / "conferir_cest.sh"
    old = git(repo, "rev-parse", "HEAD").strip()
    (repo / "Makefile").write_text("pythonpath:\n\t@echo caminho-da-copia\n")
    (repo / ".gitignore").write_text(".claude/\n.venv/\n")
    (repo / "scripts").mkdir()
    (repo / "scripts/conferir_cest.py").write_text(
        "import os, sys\nopen(sys.argv[2], 'a').write(f\"{os.getcwd()} {os.environ['PYTHONPATH']} {sys.argv[3:]}\\n\")\n"
        "if os.environ.get('TRAVA'): os.system('git worktree lock .')\n"
        "sys.exit(int(os.environ.get('SAIDA', 0)))\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "o script")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "checkout", "-q", old)
    (repo / ".venv/bin").mkdir(parents=True)
    (repo / ".venv/bin/python").symlink_to(sys.executable)
    monkeypatch.setenv("CONFERENCIA_RAIZ", str(repo))

    def go(**env):
        assert launcher.is_file(), "não há lançador da conferência semanal"
        done = subprocess.run([str(launcher), "--seco"], env={**os.environ, **env}, capture_output=True, text=True)
        assert len(git(repo, "worktree", "list").splitlines()) == 1, "sobrou worktree"
        return done.returncode, (tmp_path / ".chefe-trabalho/conferencia-cest/registro.jsonl").read_text().splitlines()
    return go


def test_the_launcher_runs_the_script_of_main_and_removes_the_copy(repo, launch):
    assert not (repo / "scripts/conferir_cest.py").exists()
    code, (line,) = launch()
    assert code == 0 and line.endswith("/.claude/worktrees/conferencia-cest caminho-da-copia ['--seco']")
    code, lines = launch(SAIDA="3")
    assert code == 1 and len(lines) == 2, "falha que o script já gravou não se grava de novo"


def test_the_launcher_records_its_own_failure(repo, launch):
    code, lines = launch(SAIDA="1")
    assert code == 1 and "morreu sem gravar" in json.loads(lines[-1])["reason"]
    git(repo, "remote", "set-url", "origin", "/nao/existe")
    code, lines = launch()
    assert code == 1 and json.loads(lines[-1]) == {**json.loads(lines[-1]), "result": "falhou",
                                                    "reason": "lançador: o git fetch do origin/main falhou"}


def test_a_copy_that_does_not_go_away_is_a_recorded_failure(repo, launch):
    with pytest.raises(AssertionError, match="sobrou worktree"):
        launch(TRAVA="1")
    record = repo.parent / ".chefe-trabalho/conferencia-cest/registro.jsonl"
    reason = json.loads(record.read_text().splitlines()[-1])["reason"]
    assert "a worktree temporária não saiu" in reason and "locked" in reason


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

    site = {"html": page()}
    fetched = type("F", (), {"body": property(lambda self: site["html"].encode())})()
    monkeypatch.setattr(fiscal_sources, "fetch", lambda url: fetched)
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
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
    assert gate._so_a_entrada_do_cest(json.loads(first), source, com_tabela=False), "o gate pediria frente"


def test_a_changed_page_rewrites_the_table_and_an_unreadable_one_says_why(package):
    data, site, (_, page, row) = package
    weekly.compare(date(2027, 2, 20))  # já conferida uma vez: a data não some quando a tabela muda
    before, sources = (data / "cest.tsv").read_text(), json.loads((data / "sources.json").read_text())
    site["html"] = "<html>Serviço indisponível</html>"
    with pytest.raises(weekly.Stop, match="anexo faltando"):
        weekly.compare(TODAY)
    site["html"] = page() + "<p>ANEXO XXX</p><p>SEGMENTO NOVO</p>"
    with pytest.raises(weekly.Stop, match="anexo novo .*XXX"):
        weekly.compare(TODAY)
    assert (data / "cest.tsv").read_text() == before
    site["html"] = page(IV=[row("1.0", "03.001.00", "2202", "Outro texto")])
    found = weekly.compare(date(2027, 3, 1))
    assert found["differences"]["added"] or found["differences"]["changed"]
    now = json.loads((data / "sources.json").read_text())
    assert gate._so_a_entrada_do_cest(sources, now, com_tabela=True), "o gate pediria frente"
    source = now["cest"]
    assert (source["read_on"], source["checked_on"]) == ("2027-03-01", "2027-03-01")
    assert "Outro texto" in (data / "cest.tsv").read_text()
