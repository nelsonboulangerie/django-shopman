from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts import placar as p

DIA = dt.date(2026, 12, 3)  # quinta, semana ISO 2026-W49 (segunda 2026-11-30)


def _git(repo: Path, *args: str, data: str | None = None) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    if data:
        env["GIT_COMMITTER_DATE"] = f"{data}T12:00:00+00:00"
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"]
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def _escreve(repo: Path, rel: str, texto: str) -> None:
    f = repo / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(texto)


def _pr(repo: Path, n: int, titulo: str, data: str) -> None:
    _git(repo, "checkout", "-q", "-b", f"pr{n}")
    _git(repo, "commit", "--allow-empty", "-q", "-m", f"trabalho {n}", data=data)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "--no-ff", "-q", f"pr{n}", "-m", f"Merge pull request #{n} from x/pr{n}\n\n{titulo}", data=data)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _escreve(tmp_path, "CLAUDE.md", "a\nb\nc\n")
    _git(tmp_path, "add", "CLAUDE.md")
    _git(tmp_path, "commit", "-q", "-m", "init", data="2026-10-01")
    return tmp_path


def _commit_tudo(repo: Path, *nomes: str) -> None:
    _git(repo, "add", *nomes)
    _git(repo, "commit", "-q", "-m", "arquivos", data="2026-11-01")


def test_m1_conta_fix_e_feat_por_titulo_de_pr(repo):
    _pr(repo, 1, "fix(loja): conserta", "2026-12-01")
    _pr(repo, 2, "FIX: sem escopo", "2026-12-02")
    _pr(repo, 3, "feat(loja): novo", "2026-12-02")
    _pr(repo, 4, "docs: ignora", "2026-12-02")
    _pr(repo, 5, "fix(x): semana passada", "2026-11-25")  # só na janela de 30 dias
    r = p.m1(repo, "main", DIA)
    assert (r["semana"]["fix"], r["semana"]["feat"], r["semana"]["razao"]) == (2, 1, 2.0)
    assert (r["janela_30_dias"]["fix"], r["janela_30_dias"]["feat"]) == (3, 1)
    assert r["semana"]["inicio"] == "2026-11-30"


def test_m1_denominador_zero_vira_sem_dado(repo):
    _pr(repo, 1, "fix: so correcao", "2026-12-01")
    r = p.m1(repo, "main", DIA)
    assert r["semana"]["razao"] is None
    assert "sem dado" in p._razao(r["semana"])


def test_m4_m5_sem_diretorio_e_sem_dado(repo):
    m4, m5 = p.m4_m5(repo, "main")
    assert m4["valor"] == p.SEM_DADO and m5["valor"] == p.SEM_DADO


def test_m4_m5_com_dois_arquivos(repo):
    def frente(i, tipo, estado):
        cab = json.dumps({"id": f"DEV-2026-{i}", "tipo": tipo, "estado": estado})
        _escreve(repo, f"docs/frentes/DEV-2026-{i}.md", f"---\n{cab}\n---\ncorpo\n")
    frente(170, "frente", "ABERTA")
    frente(171, "reparo", "FECHADA")
    _escreve(repo, "docs/frentes/README.md", "# Frentes\n")
    _commit_tudo(repo, "docs/frentes")
    m4, m5 = p.m4_m5(repo, "main")
    assert m4["valor"] == 1
    assert m4["arquivos_ilegiveis"] == 0  # o README.md não é frente
    assert m5["valor"]["frente"] == {"abertas": 1, "limite": 2, "dentro": True}
    assert m5["valor"]["reparo"]["abertas"] == 0
    assert m5["valor"]["remocao"]["limite"] == 2


def test_m7_respeita_o_filtro(repo, tmp_path):
    _escreve(repo, "a/x.py", "1\n2\n3\n")
    _escreve(repo, "a/y.ts", "1\n2")
    _escreve(repo, "web/node_modules/lib/z.js", "1\n" * 100)
    _escreve(repo, "web/package-lock.json", "1\n" * 100)
    _escreve(repo, "web/app.min.js", "1\n" * 100)
    _escreve(repo, "web/tipos.d.ts", "1\n" * 100)
    _escreve(repo, "web/c.vue", "1\n")
    _escreve(repo, "web/README.md", "1\n" * 100)
    _commit_tudo(repo, "a", "web")
    mem = tmp_path / "mem"
    r = p.m7(repo, "main", mem)
    assert r["linhas_por_extensao"] == {".py": 3, ".ts": 2, ".vue": 1, ".js": 0}
    assert r["linhas_versionadas"] == 6 and r["arquivos_contados"] == 3
    assert r["linhas_claude_md"] == 3
    assert r["arquivos_de_memoria"] == p.SEM_DADO
    mem.mkdir()
    (mem / "um.md").write_text("x")
    (mem / "dois.txt").write_text("x")
    assert p.m7(repo, "main", mem)["arquivos_de_memoria"] == 1


def test_grava_com_nome_da_semana_iso_e_e_deterministico(repo, tmp_path, capsys):
    _pr(repo, 1, "fix: a", "2026-12-01")
    args = ["--repo", str(repo), "--ref", "main", "--data", "2026-12-03", "--memoria", str(tmp_path / "nada")]
    assert p.main(args) == 0
    alvo = repo / "docs/coordination/placar/2026-W49.json"
    primeiro = alvo.read_text()
    assert p.main(args) == 0
    assert alvo.read_text() == primeiro
    dado = json.loads(primeiro)
    assert dado["semana"] == "2026-W49" and len(dado["sha"]) == 40 and dado["ref"] == "main"
    assert set(dado["medidas"]) == {"M1", "M4", "M5", "M7"}
    assert "M1" in capsys.readouterr().out


def test_sem_gravar_nao_cria_arquivo(repo, tmp_path):
    assert p.main(["--repo", str(repo), "--ref", "main", "--data", "2026-12-03", "--sem-gravar",
                   "--memoria", str(tmp_path / "nada")]) == 0
    assert not (repo / "docs/coordination/placar").exists()
