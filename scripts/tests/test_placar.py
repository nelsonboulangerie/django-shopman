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
    assert m5["valor"] == {"frente": 1, "reparo": 0, "remocao": 0}
    assert m5["sobreposicoes"] == [] and "limites" not in m5


def test_m5_lista_as_sobreposicoes_da_t1(repo):
    def frente(i, tipo, estado, tocar):
        cab = json.dumps({"id": f"DEV-2026-{i}", "tipo": tipo, "estado": estado,
                          "tarefas": [{"n": 1, "papel": "execucao", "modelo": "sonnet", "pode_tocar": tocar}]})
        _escreve(repo, f"docs/frentes/DEV-2026-{i}.md", f"---\n{cab}\n---\ncorpo\n")
        _escreve(repo, f"docs/coordination/commitments/DEV-2026-{i}.json", "{}")
    frente(170, "remocao", "ABERTA", ["scripts/*.py"])
    frente(171, "reparo", "ABERTA", ["scripts/a.py"])
    frente(172, "frente", "RASCUNHO", ["scripts/a.py"])
    _escreve(repo, "scripts/a.py", "x\n")
    _commit_tudo(repo, "docs", "scripts")
    _, m5 = p.m4_m5(repo, "main")
    assert m5["valor"] == {"frente": 0, "reparo": 1, "remocao": 1}
    assert m5["sobreposicoes"] == [
        "T1: DEV-2026-170 (tarefa 1) e DEV-2026-171 (tarefa 1) estão ABERTA e dividem o arquivo scripts/a.py; "
        "uma espera a outra fechar"
    ]
    placar = {"ref": "main", "sha": "0" * 40, "data": "2026-12-03", "semana": "2026-W49",
              "medidas": {"M1": p.m1(repo, "main", DIA), "M2": p.m2(repo, "main", DIA), "M4": {"valor": 0},
                          "M5": m5, "M7": p.m7(repo, "main", repo / "nada")}}
    assert "M5 Abertas por tipo: frente 0, reparo 1, remocao 1; sobreposições: 1" in p.tela(placar)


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
    assert set(dado["medidas"]) == {"M1", "M2", "M4", "M5", "M7"}
    assert dado["medidas"]["M2"]["valor"] == p.SEM_DADO  # sem --gh
    assert "M1" in capsys.readouterr().out


def test_sem_gravar_nao_cria_arquivo(repo, tmp_path):
    assert p.main(["--repo", str(repo), "--ref", "main", "--data", "2026-12-03", "--sem-gravar",
                   "--memoria", str(tmp_path / "nada")]) == 0
    assert not (repo / "docs/coordination/placar").exists()


# ── M2: defeito escapado (I6) ──────────────────────────────────────────────

CRIADO = "2026-12-06T10:00:00Z"
STATUS = {"sha50": [{"context": "revisor", "state": "success", "description": "codex · árvore treesha50"}],
          "sha51": [{"context": "ci", "state": "success"},
                    {"context": "revisor", "state": "success", "description": "deepseek · árvore treesha51"}],
          "sha52": [{"context": "revisor", "state": "success", "description": "codex · árvore OUTRA"}],
          **{f"sha{n}": [{"context": "revisor", "state": "success", "description": f"codex · árvore treesha{n}"}]
             for n in (9000, 9001)}}
CORPOS = {
    101: ("Origem do defeito: #50\n", CRIADO), 102: ("Origem do defeito: #51\n", CRIADO), 103: ("Origem do defeito: #52\n", CRIADO),
    104: ("Origem do defeito: anterior ao esquema\n", CRIADO), 105: ("Origem do defeito: Externo\n", CRIADO),
    106: ("sem a linha\n<!-- Origem do defeito: #50 -->\n", CRIADO),
    111: ("Origem do defeito: externo\nOrigem do defeito: #50\n", CRIADO), 112: ("Origem do defeito: talvez\n", CRIADO),
    **{n: (f"Compromisso: DEV-2026-{f}\nTarefa: 2\nOrigem do defeito: externo\n", CRIADO)
       for n, f in {113: 171, 114: 172, 115: 173, 116: 174}.items()},
    107: ("sem linha, mas antiga\n", "2026-12-04T10:00:00Z"), 117: ("Compromisso: DEV-2026-171\n", "2026-12-04T10:00:00Z"),
    118: ("Origem do defeito: #9000\n", CRIADO), 119: ("Origem do defeito: #9001\n", CRIADO),  # OPEN; base feature
    109: ("Compromisso: DEV-2026-170\nTarefa: 2\nOrigem do defeito: externo\n", CRIADO),
}


def _gh(*args: str) -> str:
    if args[0] == "api":
        sha = args[1].split("/")[-2 if args[1].endswith("/status") else -1]
        return json.dumps({"statuses": STATUS[sha]} if args[1].endswith("/status") else {"commit": {"tree": {"sha": f"tree{sha}"}}})
    if args[3:] == ("--json", "state,mergedAt,baseRefName"):
        estado, base = {"9000": ("OPEN", "main"), "9001": ("MERGED", "feature")}.get(args[2], ("MERGED", "main"))
        return json.dumps({"state": estado, "mergedAt": "2026-12-01T10:00:00Z", "baseRefName": base})
    if args[3:] == ("--json", "headRefOid"):
        return json.dumps({"headRefOid": f"sha{args[2]}"})
    if int(args[2]) == 666:
        raise p.GhFalhou("gh pr view: HTTP 502")
    corpo, criado = CORPOS.get(int(args[2]), ("feat\n", CRIADO))
    return json.dumps({"body": corpo, "createdAt": criado})


def _frente(repo: Path, n: int, tarefa: dict, ledger: bool = True, **extra) -> None:
    cab = {"id": f"DEV-2026-{n}", "tipo": "reparo", "estado": "ABERTA", "tarefas": [tarefa], **extra}
    _escreve(repo, f"docs/frentes/DEV-2026-{n}.md", f"---\n{json.dumps(cab)}\n---\n")
    if ledger:
        _escreve(repo, f"docs/coordination/commitments/DEV-2026-{n}.json", "{}\n")


@pytest.fixture
def semana(repo):
    boa = {"n": 2, "papel": "execucao", "modelo": "sonnet", "pode_tocar": ["a"]}
    _frente(repo, 170, boa)
    _frente(repo, 172, {"n": 2, "papel": "execucao", "pode_tocar": ["a"]})  # tarefa sem modelo
    _frente(repo, 173, boa, ledger=False)
    _frente(repo, 174, boa, aceite="x")
    _escreve(repo, "docs/frentes/DEV-2026-171.md", "lixo\n")
    _commit_tudo(repo, "docs/frentes", "docs/coordination")
    for n in range(101, 110):  # 108 é feat e 109 é test (reparo); o resto é fix
        _pr(repo, n, {108: "feat: x", 109: "test: x"}.get(n, "fix: x"), "2026-12-02")
    _pr(repo, 110, "fix(j): semana passada", "2026-11-25")
    for n in range(111, 120):
        _pr(repo, n, "fix: x", "2026-12-02")
    return repo


def test_m2_cobre_todos_os_baldes(semana):
    valor = p.m2(semana, "main", DIA, gh=_gh)["valor"]
    sem = valor.pop("sem_dado")  # frentes 171 a 174: lixo, sem modelo, sem ledger, `aceite` inválido
    assert sorted(sem) == ["113", "114", "115", "116", "118", "119"]
    assert all("frente citada não carrega" in sem[k] for k in ("113", "114", "115", "116"))
    assert "origem inválida" in sem["118"] and "origem inválida" in sem["119"]  # `revisor=success`, mas OPEN / base feature
    assert valor == {
        "por_revisor": {"codex": [101], "deepseek": [102]},
        "sem_veredito": [103], "anterior_ao_esquema": [104], "externo": [105, 109],
        "sem_linha": [106, 111, 112], "antes_da_t6": [107, 117],
    }


def test_tela_do_placar_mostra_o_m2(semana):
    texto = p.tela(p.montar(semana, "main", DIA, semana / "memoria", gh=_gh))
    assert "codex 1" in texto and "deepseek 1" in texto and "sem_linha 3" in texto and "sem_dado 6" in texto
    assert "M2 Defeito escapado: sem dado (sem --gh)" in p.tela(p.montar(semana, "main", DIA, semana / "memoria"))


def test_m2_sem_gh_ou_com_o_gh_falhando_e_sem_dado(semana):
    assert p.m2(semana, "main", DIA)["valor"] == p.SEM_DADO
    _pr(semana, 666, "fix(k): x", "2026-12-03")
    r = p.m2(semana, "main", DIA, gh=_gh)
    assert r["valor"] == p.SEM_DADO and "HTTP 502" in r["motivo"]


def test_m1_nao_muda_com_a_regex_importada(semana):
    r = p.m1(semana, "main", DIA)
    assert (r["semana"]["fix"], r["semana"]["feat"], r["janela_30_dias"]["fix"]) == (16, 1, 17)


def test_m2_bom_ja_gravado_nao_e_sobrescrito_por_sem_dado(semana, tmp_path):
    base = ["--repo", str(semana), "--ref", "main", "--data", "2026-12-03", "--memoria", str(tmp_path / "x")]
    alvo = semana / "docs/coordination/placar/2026-W49.json"
    bom = p.montar(semana, "main", DIA, tmp_path / "x", gh=_gh)
    alvo.parent.mkdir(parents=True)
    alvo.write_text(json.dumps(bom))
    assert p.main(base) == 0  # sem --gh: M2 "sem dado"; as outras medidas se regravam
    assert json.loads(alvo.read_text())["medidas"]["M2"] == bom["medidas"]["M2"]
    alvo.write_text(json.dumps({**bom, "medidas": {**bom["medidas"], "M2": {"valor": p.SEM_DADO}}}))
    assert p.main(base) == 0  # o gravado também era "sem dado": grava o novo
    assert json.loads(alvo.read_text())["medidas"]["M2"]["valor"] == p.SEM_DADO
