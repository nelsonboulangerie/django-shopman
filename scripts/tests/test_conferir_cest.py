"""A conferência semanal do CEST com a página do CONFAZ (DEV-2026-1619): publica no branch de dado, e só nele.

O git é de verdade (um repositório de mentira com `origin`); a página é a dos testes do leitor.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from scripts.tests.test_fiscal_tables import page, row

try:
    from scripts import conferir_cest as weekly
except ImportError:

    class _Missing:  # reprova por asserção dentro do teste, não na coleta nem na fixture
        def __getattr__(self, name):
            raise AssertionError("não há conferência semanal do CEST com o CONFAZ")

    weekly = _Missing()

TODAY = date(2027, 2, 1)
SHIPPED = "packages/fiscalman/shopman/fiscalman/data/cest.tsv"
DADO = "refs/heads/dados/cest"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def table_of(html):
    from shopman.fiscalman.official_sources import read_cest, to_tsv

    return to_tsv(read_cest(html, TODAY.isoformat())[0])


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A cópia do `origin/main` onde o script roda, com a tabela da página de mentira no pacote."""
    for key, value in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.test", "GIT_COMMITTER_NAME": "t",
                       "GIT_COMMITTER_EMAIL": "t@t.test", "GIT_CONFIG_GLOBAL": os.devnull}.items():
        monkeypatch.setenv(key, value)
    origin, checkout = tmp_path / "origin.git", tmp_path / "checkout"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "init", "-q", "-b", "main", str(checkout))
    git(checkout, "remote", "add", "origin", str(origin))
    (checkout / SHIPPED).parent.mkdir(parents=True)
    (checkout / SHIPPED).write_text(table_of(page()))
    git(checkout, "add", ".")
    git(checkout, "commit", "-qm", "base")
    git(checkout, "push", "-q", "origin", "main")
    return checkout


@pytest.fixture
def site(monkeypatch):
    """A página que o CONFAZ responde."""
    from shopman.shop.services import fiscal_sources

    answer = {"html": page()}
    fetched = type("F", (), {"body": property(lambda self: answer["html"].encode())})()
    monkeypatch.setattr(fiscal_sources, "fetch", lambda url: fetched)
    return answer


def published(repo):
    git(repo, "fetch", "-q", "origin", DADO)
    return json.loads(git(repo, "show", "FETCH_HEAD:cest.json"))


def heads(repo):
    return git(repo, "ls-remote", "--heads", "origin").split()[1::2]


def test_an_equal_table_is_published_with_the_day_because_the_day_is_the_proof(repo, site):
    main = git(repo, "rev-parse", "origin/main")
    done = weekly.check(repo, TODAY)
    assert (done["result"], done["differences"]) == ("igual", {})
    data = published(repo)
    assert (data["checked_on"], data["rows"]) == ("2027-02-01", 25)
    table = "\n".join(data["table"]) + "\n"
    assert table == table_of(page()) and data["sha256"] == hashlib.sha256(table.encode()).hexdigest()
    weekly.check(repo, date(2027, 2, 8))
    assert published(repo)["checked_on"] == "2027-02-08"
    assert git(repo, "rev-list", "--count", "FETCH_HEAD").strip() == "2", "a volta seguinte continua a história"
    assert git(repo, "ls-remote", "origin", "refs/heads/main").split()[0] == main.strip()


def test_the_branch_has_the_data_and_nothing_that_a_workflow_or_a_build_would_run(repo, site):
    weekly.check(repo, TODAY)
    assert heads(repo) == [DADO, "refs/heads/main"]
    published(repo)
    assert git(repo, "ls-tree", "-r", "--name-only", "FETCH_HEAD").split() == ["cest.json"]
    assert git(repo, "log", "-1", "--format=%s", "FETCH_HEAD").startswith("[CF-Pages-Skip]")
    assert git(repo, "status", "--porcelain") == ""


def test_a_changed_table_says_what_changed_since_the_last_one_published(repo, site):
    weekly.check(repo, TODAY)
    site["html"] = page(IV=[row("1.0", "03.001.00", "2202", "Outro texto")])
    done = weekly.check(repo, date(2027, 2, 8))
    assert done["result"] == "diferente" and any("Outro texto" in code for codes in done["differences"].values() for code in codes)
    assert any("Outro texto" in line for line in published(repo)["table"])
    message = git(repo, "log", "-1", "--format=%B", "FETCH_HEAD")
    assert "0300100" in message and "Outro texto" in message, "a história do branch não diz o que mudou"
    assert weekly.check(repo, date(2027, 2, 15))["result"] == "igual"


def test_dry_run_compares_and_publishes_nothing(repo, site):
    site["html"] = page(IV=[row("1.0", "03.001.00", "2202", "Outro texto")])
    assert weekly.check(repo, TODAY, dry=True)["result"] == "diferente"
    assert heads(repo) == ["refs/heads/main"]


@pytest.mark.parametrize("html, why", [
    ("<html>Serviço indisponível</html>", "anexo faltando"),
    (page() + "<p>ANEXO XXX</p><p>SEGMENTO NOVO</p>", "anexo novo .*XXX"),
])
def test_a_page_it_cannot_read_publishes_nothing_and_says_why(repo, site, html, why):
    site["html"] = html
    with pytest.raises(weekly.Stop, match=why):
        weekly.check(repo, TODAY)
    assert heads(repo) == ["refs/heads/main"]


def test_a_page_cut_in_half_is_not_published_unless_a_person_says_why(repo, site):
    def rows(count):
        return [row(f"{n}.0", f"03.{n:03d}.00", "2202", f"Item {n}") for n in range(1, count + 1)]

    site["html"] = page(IV=rows(20))
    weekly.check(repo, TODAY)
    site["html"] = page(IV=rows(10))
    with pytest.raises(weekly.Stop, match="Anexo IV: caiu de 20 para 10"):
        weekly.check(repo, date(2027, 2, 8))
    assert published(repo)["rows"] == 44
    weekly.check(repo, date(2027, 2, 8), accept_drop="Convênio 1/27 encolheu o Anexo IV")
    assert published(repo)["rows"] == 34
    assert "Queda aceita: Convênio 1/27" in git(repo, "log", "-1", "--format=%B", "FETCH_HEAD")


def test_it_never_overwrites_what_another_run_published(repo, site):
    weekly.check(repo, TODAY)
    parent = git(repo, "rev-parse", "origin/main").strip()  # a volta que leu o branch antes da outra publicar
    with pytest.raises(weekly.Stop, match="git push"):
        weekly.publish(repo, {"checked_on": "2027-02-01", "table": []}, {}, parent)
    assert published(repo)["table"]


def test_it_only_runs_in_a_clean_copy_of_main(repo, site):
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


@pytest.mark.parametrize("error", ["Stop", "ValueError"])
def test_a_failure_goes_to_the_record_with_the_reason(repo, monkeypatch, tmp_path, error):
    def down(today):
        raise {"Stop": weekly.Stop, "ValueError": ValueError}[error]("não aceitou conexão")

    monkeypatch.setattr(weekly, "read", down)
    monkeypatch.setattr(weekly, "REPO", repo)
    record = tmp_path / "registro/volta.jsonl"
    assert weekly.main(["--registro", str(record), "--hoje", "2027-02-01"]) == 3
    (line,) = map(json.loads, record.read_text().splitlines())
    assert line["result"] == "falhou" and "não aceitou conexão" in line["reason"]


def test_the_branch_audit_neither_breaks_nor_accuses_the_data_branch(repo, site, tmp_path, monkeypatch):
    """O branch não tem história em comum com o main: sem o desvio, a auditoria morria sem imprimir a tabela."""
    weekly.check(repo, TODAY)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/gh").write_text("#!/bin/sh\n")
    (tmp_path / "bin/gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    audit = Path(__file__).parents[1] / "audit-branches.sh"
    done = subprocess.run(["bash", str(audit)], cwd=repo, capture_output=True, text=True)
    assert done.returncode == 0 and "Nenhum branch com trabalho não mergeado" in done.stdout, done.stderr
    assert "dados/cest" not in done.stdout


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
    def line(cest, ncm, text, status="in_force"):
        return f"{cest}\tIV\t1.0\t{ncm}\t\t\t{status}\t{text}"

    before = ["cest", line("1", "2201", "fica"), line("2", "2201", "sai"), line("3", "2201", "revoga"), line("4", "2201", "A")]
    after = ["cest", line("1", "2201", "fica"), line("3", "2201", "revoga", "revoked"), line("4", "2202", "B"), line("5", "1", "novo")]
    assert weekly.differences(before, after) == {
        "added": ["5: novo"], "removed": ["2: sai", "3: revoga"], "changed": ["4: 2201 → 2202 · A → B"]}
