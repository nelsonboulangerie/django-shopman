"""Aceite da DEV-2026-189: a esteira do Chefe (`scripts/esteira.py`) espera sempre com prazo e diz o desfecho.

Contrato: `## Contrato` da ficha. Sem rede nem espera real: comandos pelo dublê de `esteira.rodar`, tempo por um
relógio falso (`dormir` avança `agora`); `subprocess` e `time.sleep` reais estouram.

| código | desfecho | caso |
|---|---|---|
| 0 | MERGED / CLOSED | vigia, fila, revisa-e-enfileira, fecha |
| 1 | VERMELHO | só o resultado mais recente de cada check conta |
| 2 | FORA_DA_FILA | sem fila e sem auto-merge (relê o estado: corrida com o merge); `make ready` falhou duas vezes |
| 3 | PRAZO | vigia (`max`), preflight (70 min), `apos` (360 min), deploy (`max`); falha do `gh` conta para o prazo |
| 4 | VERDE_FORA_DA_FILA | 15 leituras limpas fora da fila; a fila religa 2 vezes e sai na terceira |
| 5 | UNMERGEABLE | na fila |
| 6 | GH_FORA | cinco leituras seguidas com o `gh` fora ou JSON ilegível |
| 7 | DEPENDENCIA_SEM_MERGE | `apos=M` fechado sem merge, `apos=DEV-...` CANCELADA, PR de execução fechado no `fecha` |
| 8 | REPROVA | o `rodar` saiu 1 e o `checar` não libera |
| 9 | PREFLIGHT_VERMELHO | o run do preflight da árvore exata |
| 10 | CANCELADO | check cancelado; a fila roda de novo 2 vezes e sai na terceira |
| 11 | CORPO_REPROVA | `check_camada.py` ou `check_ficou_de_fora.py`, antes de revisor e preflight |
| 12 | SEM_VEREDITO | o `rodar` saiu com outro código e o `checar` não libera |
| 13 | ERRO_LOCAL | uso, `origin` fora do formato, ficha fora do estado no `fecha` |
| 14 | DEPLOY_VERMELHO | o "Deploy Images" que contém o merge |

Mais: repositório do `origin`; `git` de escrita só na worktree descartável, removida sempre; fato no log; `make brief`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

try:
    from scripts import esteira
except ImportError:  # o pendente cai por asserção, um teste por vez, enquanto a esteira não existe
    esteira = None

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda.
EXERCISES = ("Makefile",)

REPO = Path(__file__).resolve().parents[2]
DONO, NOME = "acme", "loja"
H = "a" * 40
H2 = "b" * 40
MC = "d" * 40
FRENTE = "DEV-2026-999"
ESCRITA_GIT = {"checkout", "switch", "reset", "rebase", "commit", "commit-tree", "push", "add", "merge", "pull", "stash"}

def pr(n=7, **muda):
    dado = {
        "number": n, "state": "OPEN", "mergeStateStatus": "CLEAN", "autoMergeRequest": {"enabledAt": "2026-12-07T10:00:00Z"},
        "statusCheckRollup": [], "isDraft": False, "title": "feat: coisa", "headRefName": "claude/coisa",
        "headRefOid": H, "mergeCommit": None, "body": f"Compromisso: {FRENTE}\n",
    }
    dado.update(muda)
    return dado

def check(nome, conclusao, quando="2026-12-07T10:00:00Z", run=555):
    return {"__typename": "CheckRun", "name": nome, "status": "COMPLETED", "conclusion": conclusao, "startedAt": quando,
            "detailsUrl": f"https://github.com/{DONO}/{NOME}/actions/runs/{run}/job/1"}


FICHA = """---
{
  "id": "DEV-2026-999",
  "tipo": "reparo",
  "estado": "ABERTA",
  "tarefas": []
}
---
## Jornada (aprovada pelo dono)
A ficha cita "estado": "ABERTA" no corpo também, e o corpo não muda.
"""
COMPROMISSO = {"id": FRENTE, "tipo": "solicitacao", "estado": "ABERTO", "prova": "-"}

class Mundo:
    """O dublê de tudo que a esteira roda: responde por comando e grava `(argv, cwd)` de cada chamada."""

    def __init__(self, tmp_path):
        self.t = 0.0
        self.chamadas: list[tuple[list[str], str | None]] = []
        self.origin = f"git@github.com:{DONO}/{NOME}.git"
        self.prs: dict[int, list] = {7: [pr()]}  # cada `gh pr view` consome um (o último se repete)
        self.fila: list = [None]  # o `mergeQueueEntry.state` de cada consulta GraphQL (None: fora da fila)
        self.ready_rc: list[int] = [0]
        self.merge_no_ready = True  # o `make ready` de um PR faz o PR seguinte dele ler MERGED
        self.corpo_rc = {"check_camada.py": 0, "check_ficou_de_fora.py": 0}
        self.checar_rc: list[int] = [1, 0]
        self.rodar_rc = 0
        self.preflight: list[list[dict]] = [[{"databaseId": 31, "headSha": H, "status": "completed", "conclusion": "success"}]]
        self.deploys: list[list[dict]] = [[]]  # cada `gh run list` do deploy consome um
        self.runs_do_head: list[dict] = []  # o `gh run list --commit` do `--corpo-novo`
        self.gh_falha: set[tuple[str, str]] = set()  # subcomandos do gh que saem 1
        self.contem: set[str] = set()
        self.frente_main: list[str] = ["FECHADA"]
        self.update_muda_head = False
        self.worktrees: list[Path] = []
        self.removidas: list[Path] = []
        self.ficha = FICHA

    def agora(self):
        return self.t

    def dormir(self, segundos):
        assert segundos >= 0
        self.t += segundos

    @staticmethod
    def _proximo(lista):
        return lista.pop(0) if len(lista) > 1 else lista[0]

    def chamadas_de(self, *prefixo):
        return [(a, c) for a, c in self.chamadas if a[: len(prefixo)] == list(prefixo)]

    def rodar(self, argv, cwd=None):
        argv = [str(a) for a in argv]
        self.chamadas.append((argv, None if cwd is None else str(cwd)))
        if argv[0] == "gh":
            assert "--jq" not in argv and "--template" not in argv, f"a esteira lê o JSON inteiro: {argv}"
            if argv[1] in ("pr", "run"):
                assert "--repo" in argv and argv[argv.index("--repo") + 1] == f"{DONO}/{NOME}", f"sem --repo do origin: {argv}"
            return self._gh(argv)
        if argv[0] == "git":
            return self._git(argv, cwd)
        if argv[0] == "make":
            assert argv[1] == "ready", argv
            n = int(argv[2].removeprefix("pr="))
            rc = self._proximo(self.ready_rc)
            if rc == 0 and self.merge_no_ready:
                self.prs[n] = [pr(n, state="MERGED")]
            return rc, ""
        for nome, rc in self.corpo_rc.items():
            if any(a.endswith(f"scripts/{nome}") for a in argv):
                return rc, ""
        if any(a.endswith("scripts/revisor.py") for a in argv):
            if "checar" in argv:
                return self._proximo(self.checar_rc), ""
            assert "rodar" in argv and "codex" in argv, argv
            return self.rodar_rc, "APROVA" if self.rodar_rc == 0 else "REPROVA"
        raise AssertionError(f"comando inesperado: {argv}")

    def _gh(self, argv):
        if tuple(argv[1:3]) in self.gh_falha:
            return 1, ""
        if argv[1:3] == ["pr", "view"]:
            item = self._proximo(self.prs[int(argv[3])])
            return {"falha": (1, ""), "lixo": (0, "isto não é JSON")}[item] if isinstance(item, str) else (0, json.dumps(item))
        if argv[1:3] == ["api", "graphql"]:
            junto = " ".join(argv)
            assert DONO in junto and NOME in junto, f"GraphQL sem o repositório do origin: {argv}"
            entrada = None if (estado := self._proximo(self.fila)) is None else {"state": estado}
            return 0, json.dumps({"data": {"repository": {"pullRequest": {"mergeQueueEntry": entrada}}}})
        if argv[1:3] == ["run", "list"]:
            if "--commit" in argv:
                assert argv[argv.index("--event") + 1] == "pull_request", argv
                assert int(argv[argv.index("--limit") + 1]) >= 100, "o padrão do gh (20) esconde run de workflow antigo"
                return 0, json.dumps(self.runs_do_head)
            if "--workflow" in argv:
                assert argv[argv.index("--workflow") + 1] == "Deploy Images" and "main" in argv, argv
                return 0, json.dumps(self._proximo(self.deploys))
            assert argv[argv.index("--branch") + 1].startswith("ci-preflight/"), argv
            return 0, json.dumps(self._proximo(self.preflight))
        if argv[1:3] == ["pr", "update-branch"]:
            if self.update_muda_head:
                self.prs[int(argv[3])] = [pr(int(argv[3]), headRefOid=H2)]
            return 0, ""
        if argv[1:3] == ["pr", "create"]:
            return 0, f"https://github.com/{DONO}/{NOME}/pull/9001\n"
        if argv[1:3] in (["pr", "ready"], ["pr", "edit"], ["pr", "merge"], ["run", "rerun"]):
            return 0, ""
        raise AssertionError(f"gh inesperado: {argv}")

    def _git(self, argv, cwd):
        sub = argv[1]
        if argv[1:3] == ["remote", "get-url"]:
            return 0, self.origin + "\n"
        if argv[1:3] == ["worktree", "add"]:
            w = next(Path(a) for a in argv[3:] if os.path.isabs(a))
            self.worktrees.append(w)
            for pasta in ("docs/frentes", "docs/coordination/commitments"):
                (w / pasta).mkdir(parents=True, exist_ok=True)
            (w / f"docs/frentes/{FRENTE}.md").write_text(self.ficha, encoding="utf-8")
            (w / f"docs/coordination/commitments/{FRENTE}.json").write_text(json.dumps(COMPROMISSO, indent=2) + "\n", encoding="utf-8")
            return 0, ""
        if argv[1:3] == ["worktree", "remove"]:
            self.removidas.append(next(Path(a) for a in argv[3:] if os.path.isabs(a)))
            return 0, ""
        if sub == "show":
            return 0, FICHA.replace('"estado": "ABERTA",', f'"estado": "{self._proximo(self.frente_main)}",', 1)
        if sub == "merge-base":
            return (0 if argv[-1] in self.contem else 1), ""
        if sub == "commit-tree":
            return 0, "c" * 40 + "\n"
        return 0, ""  # fetch, checkout, add, commit, push

@pytest.fixture
def mundo(tmp_path, monkeypatch):
    assert esteira is not None, "scripts/esteira.py não existe"
    m = Mundo(tmp_path)
    monkeypatch.setattr(esteira, "rodar", m.rodar)
    monkeypatch.setattr(esteira, "agora", m.agora)
    monkeypatch.setattr(esteira, "dormir", m.dormir)
    monkeypatch.setenv("SHOPMAN_ESTEIRA_LOG", str(tmp_path / "fatos" / "eventos.jsonl"))

    def proibido(*a, **k):
        raise AssertionError("subprocess ou sleep real: tudo passa por esteira.rodar e esteira.dormir")

    for alvo, nome in ((subprocess, "run"), (subprocess, "Popen"), (subprocess, "check_output"), (subprocess, "call"), (time, "sleep")):
        monkeypatch.setattr(alvo, nome, proibido)
    yield m
    junto = json.dumps(m.chamadas)
    assert "nelsonboulangerie" not in junto, "repositório fixo no código: tem de sair do origin"
    # nenhum git de escrita fora da worktree descartável, e toda worktree sai
    ws = {str(w) for w in m.worktrees}
    for argv, cwd in m.chamadas:
        if argv[0] == "git" and argv[1] in ESCRITA_GIT:
            assert cwd in ws, f"git de escrita fora da worktree descartável: {argv} em {cwd}"
    assert sorted(map(str, m.removidas)) == sorted(ws), "worktree descartável não foi removida"

def roda(*argv):
    return esteira.main([str(a) for a in argv])

def saiu(capsys, n, desfecho, codigo):
    out = capsys.readouterr().out
    assert f"esteira: PR {n} {desfecho} (código {codigo})" in out, out
    return out

def fatos(tmp_path):
    return [json.loads(linha) for linha in (tmp_path / "fatos" / "eventos.jsonl").read_text(encoding="utf-8").splitlines()]

# ── vigia ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("estado", ["MERGED", "CLOSED"])
def test_vigia_sai_0_com_o_estado_final(mundo, capsys, estado):
    mundo.prs[7] = [pr(), pr(state=estado)]
    mundo.fila = ["QUEUED"]
    assert roda("vigia", "--pr", 7) == 0
    saiu(capsys, 7, estado, 0)

def test_vigia_vermelho_conta_so_a_execucao_mais_recente_de_cada_check(mundo, capsys):
    curado = [check("Lint", "FAILURE", "2026-12-07T09:00:00Z"), check("Lint", "SUCCESS", "2026-12-07T10:00:00Z")]
    mundo.prs[7] = [pr(statusCheckRollup=curado), pr(statusCheckRollup=curado + [
        check("Testes", "SUCCESS", "2026-12-07T09:00:00Z"), check("Testes", "FAILURE", "2026-12-07T10:00:00Z")])]
    mundo.fila = ["QUEUED"]
    assert roda("vigia", "--pr", 7) == 1
    out = saiu(capsys, 7, "VERMELHO", 1)
    assert "Testes" in out and "Lint" not in out
    status = {"__typename": "StatusContext", "context": "revisor", "state": "FAILURE", "createdAt": "2026-12-07T10:00:00Z"}
    mundo.prs[7] = [pr(statusCheckRollup=[status])]  # status de commit também conta
    assert roda("vigia", "--pr", 7) == 1
    assert "revisor" in saiu(capsys, 7, "VERMELHO", 1)

def test_vigia_check_cancelado_sai_10(mundo, capsys):
    mundo.prs[7] = [pr(statusCheckRollup=[check("Testes", "CANCELLED")])]
    mundo.fila = ["QUEUED"]
    assert roda("vigia", "--pr", 7) == 10
    assert "Testes" in saiu(capsys, 7, "CANCELADO", 10)

def test_vigia_fora_da_fila_sem_auto_merge_reconfere_e_sai_2(mundo, capsys):
    mundo.prs[7] = [pr(autoMergeRequest=None)]
    assert roda("vigia", "--pr", 7) == 2
    saiu(capsys, 7, "FORA_DA_FILA", 2)
    assert len(mundo.chamadas_de("gh", "pr", "view")) >= 2, "não releu o estado antes de acusar"

def test_vigia_fora_da_fila_porque_acabou_de_entrar_sai_0(mundo, capsys):
    mundo.prs[7] = [pr(autoMergeRequest=None), pr(state="MERGED")]
    assert roda("vigia", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)

def test_vigia_unmergeable_na_fila_sai_5(mundo, capsys):
    mundo.fila = ["UNMERGEABLE"]
    assert roda("vigia", "--pr", 7) == 5
    saiu(capsys, 7, "UNMERGEABLE", 5)

def test_vigia_verde_com_auto_merge_e_fora_da_fila_15_leituras_sai_4(mundo, capsys):
    assert roda("vigia", "--pr", 7) == 4
    saiu(capsys, 7, "VERDE_FORA_DA_FILA", 4)
    assert len(mundo.chamadas_de("gh", "pr", "view")) == 15

def test_vigia_leitura_na_fila_zera_a_conta_dos_15(mundo, capsys):
    mundo.prs[7] = [pr()] * 29 + [pr(state="MERGED")]
    mundo.fila = [None] * 14 + ["QUEUED"] + [None] * 14 + [None]
    assert roda("vigia", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)

def test_vigia_prazo_vencido_sai_3(mundo, capsys):
    mundo.fila = ["AWAITING_CHECKS"]
    assert roda("vigia", "--pr", 7, "--max", 30) == 3
    saiu(capsys, 7, "PRAZO", 3)
    assert 30 * 60 <= mundo.t <= 32 * 60

def test_vigia_gh_fora_cinco_vezes_seguidas_sai_6(mundo, capsys):
    mundo.prs[7] = ["falha", "lixo", "falha", "lixo", "falha"]
    assert roda("vigia", "--pr", 7) == 6
    saiu(capsys, 7, "GH_FORA", 6)
    assert len(mundo.chamadas_de("gh", "pr", "view")) == 5

def test_vigia_falha_do_gh_que_volta_zera_a_conta(mundo, capsys):
    mundo.prs[7] = ["falha"] * 4 + [pr()] + ["falha"] * 4 + [pr(state="MERGED")]
    mundo.fila = ["QUEUED"]
    assert roda("vigia", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)

def test_vigia_falha_do_gh_conta_para_o_prazo(mundo, capsys):
    mundo.prs[7] = ["falha", "falha", "falha", "falha", pr(), "falha"]
    mundo.fila = ["QUEUED"]
    assert roda("vigia", "--pr", 7, "--max", 2) == 3
    saiu(capsys, 7, "PRAZO", 3)

# ── fila ───────────────────────────────────────────────────────────────────

def test_fila_chama_o_make_ready_com_a_excecao_declarada_e_vigia(mundo, capsys):
    assert roda("fila", "--pr", 7, "--sem-preflight", "PR só de docs (ficha)") == 0
    saiu(capsys, 7, "MERGED", 0)
    assert [a for a, _ in mundo.chamadas_de("make")] == [["make", "ready", "pr=7", "sem_preflight=PR só de docs (ficha)"]]

@pytest.mark.parametrize("rcs,codigo,desfecho", [([1], 2, "FORA_DA_FILA"), ([1, 0], 0, "MERGED")])
def test_fila_make_ready_que_falha_repete_uma_vez(mundo, capsys, rcs, codigo, desfecho):
    mundo.ready_rc = rcs
    assert roda("fila", "--pr", 7) == codigo
    saiu(capsys, 7, desfecho, codigo)
    assert [a for a, _ in mundo.chamadas_de("make")] == [["make", "ready", "pr=7"]] * 2 and mundo.t >= 60

def test_fila_com_prazo_vencido_nao_repete_o_make_ready(mundo, capsys):
    """O `max` vale para a fila inteira: vencido depois da primeira falha, sai PRAZO antes de repetir."""
    mundo.ready_rc = [1]
    assert roda("fila", "--pr", 7, "--max", 1) == 3
    saiu(capsys, 7, "PRAZO", 3)
    assert len(mundo.chamadas_de("make")) == 1, "repetiu o make ready depois do prazo"

def test_fila_religa_o_auto_merge_duas_vezes_e_sai_4_na_terceira(mundo, capsys):
    mundo.merge_no_ready = False
    assert roda("fila", "--pr", 7, "--max", 600) == 4
    saiu(capsys, 7, "VERDE_FORA_DA_FILA", 4)
    desliga = [a for a, _ in mundo.chamadas_de("gh", "pr", "merge")]
    assert len(desliga) == 2 and all("--disable-auto" in a and a[3] == "7" for a in desliga)
    assert len(mundo.chamadas_de("make")) == 3

def test_fila_roda_de_novo_o_check_cancelado_duas_vezes_e_sai_10(mundo, capsys):
    mundo.merge_no_ready = False
    mundo.prs[7] = [pr(statusCheckRollup=[check("Testes", "CANCELLED", run=555)])]
    mundo.fila = ["QUEUED"]
    assert roda("fila", "--pr", 7) == 10
    saiu(capsys, 7, "CANCELADO", 10)
    assert [a[3] for a, _ in mundo.chamadas_de("gh", "run", "rerun")] == ["555", "555"]

def test_fila_check_cancelado_que_volta_verde_segue(mundo, capsys):
    mundo.merge_no_ready = False
    mundo.prs[7] = [pr(statusCheckRollup=[check("Testes", "CANCELLED", run=555)]), pr(state="MERGED")]
    mundo.fila = ["QUEUED"]
    assert roda("fila", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)
    assert len(mundo.chamadas_de("gh", "run", "rerun")) == 1

def test_fila_vermelho_sai_como_veio(mundo, capsys):
    mundo.merge_no_ready = False
    mundo.prs[7] = [pr(statusCheckRollup=[check("Testes", "FAILURE")])]
    mundo.fila = ["QUEUED"]
    assert roda("fila", "--pr", 7) == 1
    saiu(capsys, 7, "VERMELHO", 1)
    assert not mundo.chamadas_de("gh", "run", "rerun")

# ── apos ───────────────────────────────────────────────────────────────────

def test_apos_pr_espera_o_merge_da_dependencia(mundo, capsys):
    mundo.prs[5] = [pr(5), pr(5), pr(5, state="MERGED")]
    assert roda("fila", "--pr", 7, "--apos", 5) == 0
    saiu(capsys, 7, "MERGED", 0)
    vistos = [a for a, _ in mundo.chamadas if a[:2] in (["gh", "pr"], ["make", "ready"])]
    primeiro_ready = vistos.index(["make", "ready", "pr=7"])
    assert all(a[3] == "5" for a in vistos[:primeiro_ready]), "o make ready rodou antes do merge da dependência"

@pytest.mark.parametrize("apos", ["5", "DEV-2026-233"])
def test_apos_que_termina_sem_merge_sai_7(mundo, capsys, apos):
    mundo.prs[5], mundo.frente_main = [pr(5, state="CLOSED")], ["CANCELADA"]
    assert roda("fila", "--pr", 7, "--apos", apos) == 7
    saiu(capsys, 7, "DEPENDENCIA_SEM_MERGE", 7)
    assert not mundo.chamadas_de("make")

def test_apos_frente_espera_fechada_no_origin_main(mundo, capsys):
    mundo.frente_main = ["ABERTA", "NO_AR", "FECHADA"]
    assert roda("fila", "--pr", 7, "--apos", "DEV-2026-233") == 0
    saiu(capsys, 7, "MERGED", 0)
    shows = [a for a, _ in mundo.chamadas_de("git", "show")]
    assert len(shows) == 3 and all("origin/main:docs/frentes/DEV-2026-233.md" in a for a in shows)
    assert mundo.chamadas_de("git", "fetch"), "leu o origin/main sem buscá-lo"

def test_apos_tem_prazo_proprio_e_o_max_conta_depois_dele(mundo, capsys):
    mundo.prs[5] = [pr(5)] * 5 + [pr(5, state="MERGED")]
    mundo.merge_no_ready = False
    mundo.fila = ["QUEUED"]
    assert roda("fila", "--pr", 7, "--max", 2, "--apos", 5) == 3
    saiu(capsys, 7, "PRAZO", 3)
    leituras_do_7 = [a for a, _ in mundo.chamadas_de("gh", "pr", "view") if a[3] == "7"]
    assert len(leituras_do_7) >= 3, "o max contou o tempo do apos"

def test_apos_tem_prazo_de_360_min(mundo, capsys):
    mundo.prs[5] = [pr(5)]
    assert roda("fila", "--pr", 7, "--apos", 5) == 3
    saiu(capsys, 7, "PRAZO", 3)
    assert 360 * 60 <= mundo.t <= 362 * 60
    assert not mundo.chamadas_de("make")

# ── revisa-e-enfileira ─────────────────────────────────────────────────────

def _w(mundo):
    assert len(mundo.worktrees) == 1, mundo.worktrees
    return str(mundo.worktrees[0])

def _indice(mundo, pred):
    return next(i for i, (a, c) in enumerate(mundo.chamadas) if pred(a, c))

def test_revisa_caminho_feliz_na_ordem_do_contrato(mundo, capsys, tmp_path):
    assert roda("revisa-e-enfileira", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)
    w = _w(mundo)
    add = _indice(mundo, lambda a, c: a[:3] == ["git", "worktree", "add"])
    assert "--detach" in mundo.chamadas[add][0] and "origin/main" in mundo.chamadas[add][0]
    assert mundo.chamadas[add][1] is None or mundo.chamadas[add][1] != w
    update = _indice(mundo, lambda a, c: a[1:3] == ["pr", "update-branch"])
    pull = _indice(mundo, lambda a, c: a[:2] == ["git", "fetch"] and "pull/7/head" in a)
    assert mundo.chamadas[pull][1] == w
    corpo = [_indice(mundo, lambda a, c, n=n: any(x.endswith(f"scripts/{n}") for x in a)) for n in mundo.corpo_rc]
    push = _indice(mundo, lambda a, c: a[:2] == ["git", "push"] and f"{H}:refs/heads/ci-preflight/7-{H[:7]}" in a)
    assert "-f" in mundo.chamadas[push][0] or "--force" in mundo.chamadas[push][0]
    checar = _indice(mundo, lambda a, c: any(x.endswith("scripts/revisor.py") for x in a) and "checar" in a)
    rodar = _indice(mundo, lambda a, c: any(x.endswith("scripts/revisor.py") for x in a) and "rodar" in a)
    lista = _indice(mundo, lambda a, c: a[1:3] == ["run", "list"])
    checkout = _indice(mundo, lambda a, c: a[:2] == ["git", "checkout"])
    assert mundo.chamadas[checkout][0][-1] == H and "--detach" in mundo.chamadas[checkout][0]
    ready = _indice(mundo, lambda a, c: a[:2] == ["make", "ready"])
    assert update < add < pull < min(corpo) and max(corpo) < push < checar < rodar < lista < checkout < ready
    for i in (*corpo, checar, rodar, checkout, ready):
        assert mundo.chamadas[i][1] == w, mundo.chamadas[i]
    assert mundo.chamadas[ready][0] == ["make", "ready", "pr=7"]
    assert len([1 for a, _ in mundo.chamadas if any(x.endswith("scripts/revisor.py") for x in a) and "rodar" in a]) == 1
    assert len(fatos(tmp_path)) == 1, "o revisa-e-enfileira chama a fila e grava uma linha só"

def test_revisa_tira_o_rascunho_e_o_wip(mundo, capsys):
    mundo.prs[7] = [pr(isDraft=True, title="WIP: feat: coisa")]
    assert roda("revisa-e-enfileira", "--pr", 7) == 0
    assert mundo.chamadas_de("gh", "pr", "ready")
    edita = [a for a, _ in mundo.chamadas_de("gh", "pr", "edit")]
    assert len(edita) == 1 and edita[0][edita[0].index("--title") + 1] == "feat: coisa"

def test_revisa_comando_que_muda_o_pr_e_falha_so_se_imprime(mundo, capsys):
    mundo.prs[7] = [pr(isDraft=True, title="WIP: feat: coisa")]
    mundo.gh_falha = {("pr", "ready"), ("pr", "edit"), ("pr", "update-branch")}
    assert roda("revisa-e-enfileira", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)

def test_revisa_pr_ja_fechado_sai_0_sem_worktree(mundo, capsys):
    mundo.prs[7] = [pr(state="MERGED")]
    assert roda("revisa-e-enfileira", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)
    assert not mundo.worktrees and not mundo.chamadas_de("make")

def test_revisa_update_branch_que_muda_o_head_avisa_e_usa_o_novo(mundo, capsys):
    mundo.update_muda_head = True
    mundo.preflight = [[{"databaseId": 31, "headSha": H2, "status": "completed", "conclusion": "success"}]]
    assert roda("revisa-e-enfileira", "--pr", 7) == 0
    out = saiu(capsys, 7, "MERGED", 0)
    assert "git pull" in out
    assert any(f"{H2}:refs/heads/ci-preflight/7-{H2[:7]}" in a for a, _ in mundo.chamadas_de("git", "push"))
    assert mundo.chamadas_de("git", "checkout")[-1][0][-1] == H2

@pytest.mark.parametrize("guarda", ["check_camada.py", "check_ficou_de_fora.py"])
def test_revisa_corpo_que_reprova_sai_11_antes_de_revisor_e_preflight(mundo, capsys, guarda):
    mundo.corpo_rc[guarda] = 1
    assert roda("revisa-e-enfileira", "--pr", 7) == 11
    saiu(capsys, 7, "CORPO_REPROVA", 11)
    assert not mundo.chamadas_de("git", "push")
    assert not [a for a, _ in mundo.chamadas if any(x.endswith("scripts/revisor.py") for x in a)]

def test_revisa_arvore_ja_aprovada_nao_roda_o_revisor(mundo, capsys):
    mundo.checar_rc = [0]
    assert roda("revisa-e-enfileira", "--pr", 7) == 0
    assert not [a for a, _ in mundo.chamadas if any(x.endswith("scripts/revisor.py") for x in a) and "rodar" in a]

def test_revisa_reprova_sai_8(mundo, capsys):
    mundo.checar_rc, mundo.rodar_rc = [1], 1
    assert roda("revisa-e-enfileira", "--pr", 7) == 8
    saiu(capsys, 7, "REPROVA", 8)
    assert not mundo.chamadas_de("make")

@pytest.mark.parametrize("rc", [2, 3])
def test_revisa_revisor_sem_veredito_sai_12(mundo, capsys, rc):
    mundo.checar_rc, mundo.rodar_rc = [1], rc
    assert roda("revisa-e-enfileira", "--pr", 7) == 12
    saiu(capsys, 7, "SEM_VEREDITO", 12)
    assert not mundo.chamadas_de("make")

def test_revisa_preflight_vermelho_sai_9(mundo, capsys):
    mundo.preflight = [[{"databaseId": 31, "headSha": H, "status": "in_progress", "conclusion": ""}],
                       [{"databaseId": 31, "headSha": H, "status": "completed", "conclusion": "failure"}]]
    assert roda("revisa-e-enfileira", "--pr", 7) == 9
    saiu(capsys, 7, "PREFLIGHT_VERMELHO", 9)
    assert not mundo.chamadas_de("make")

def test_revisa_preflight_de_dois_runs_da_mesma_arvore_vale_o_mais_recente(mundo, capsys):
    """Dois runs do mesmo headSha: o mais recente decide, e a falha dele não pode enfileirar a árvore."""
    antigo_verde = {"databaseId": 30, "headSha": H, "status": "completed", "conclusion": "success",
                    "createdAt": "2026-12-07T10:00:00Z"}
    novo_vermelho = {"databaseId": 31, "headSha": H, "status": "completed", "conclusion": "failure",
                     "createdAt": "2026-12-07T11:00:00Z"}
    mundo.preflight = [[antigo_verde, novo_vermelho]]
    assert roda("revisa-e-enfileira", "--pr", 7) == 9
    saiu(capsys, 7, "PREFLIGHT_VERMELHO", 9)
    assert not mundo.chamadas_de("make")

def test_revisa_preflight_verde_mais_recente_depois_do_vermelho_segue(mundo, capsys):
    antigo_vermelho = {"databaseId": 30, "headSha": H, "status": "completed", "conclusion": "failure",
                       "createdAt": "2026-12-07T10:00:00Z"}
    novo_verde = {"databaseId": 31, "headSha": H, "status": "completed", "conclusion": "success",
                  "createdAt": "2026-12-07T11:00:00Z"}
    mundo.preflight = [[antigo_vermelho, novo_verde]]
    assert roda("revisa-e-enfileira", "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)
    assert mundo.chamadas_de("make")

def test_revisa_preflight_de_outra_arvore_nao_conta_e_o_prazo_e_70_min(mundo, capsys):
    mundo.preflight = [[{"databaseId": 30, "headSha": "f" * 40, "status": "completed", "conclusion": "success"}]]
    assert roda("revisa-e-enfileira", "--pr", 7) == 3
    saiu(capsys, 7, "PRAZO", 3)
    assert 70 * 60 <= mundo.t <= 73 * 60
    assert not mundo.chamadas_de("make")

def test_revisa_sem_preflight_nao_empurra_nem_espera(mundo, capsys):
    assert roda("revisa-e-enfileira", "--pr", 7, "--sem-preflight", "PR só de docs (ficha)") == 0
    assert not mundo.chamadas_de("git", "push")
    assert not mundo.chamadas_de("gh", "run", "list")
    assert [a for a, _ in mundo.chamadas_de("make")] == [["make", "ready", "pr=7", "sem_preflight=PR só de docs (ficha)"]]

def _run(id_, workflow, conclusao, quando="2026-12-07T10:00:00Z", status="completed"):
    return {"databaseId": id_, "workflowName": workflow, "status": status, "conclusion": conclusao, "createdAt": quando}

def test_revisa_corpo_novo_roda_de_novo_so_o_que_falhou_no_head_sem_commit(mundo, capsys):
    mundo.runs_do_head = [
        _run(40, "Runtime Gate", "failure", "2026-12-07T09:00:00Z"),
        _run(41, "Runtime Gate", "failure", "2026-12-07T10:00:00Z"),  # a mais recente do workflow decide
        _run(42, "Security Gate", "success"),
        _run(43, "Ficou de fora", "failure", "2026-12-07T09:00:00Z"), _run(44, "Ficou de fora", "success"),
        _run(45, "Surfaces Gate", "", status="in_progress"),
    ]
    assert roda("revisa-e-enfileira", "--pr", 7, "--corpo-novo") == 0
    saiu(capsys, 7, "MERGED", 0)
    assert [a for a, _ in mundo.chamadas_de("gh", "run", "rerun")] == [
        ["gh", "run", "rerun", "41", "--repo", f"{DONO}/{NOME}", "--failed"]]
    assert not mundo.chamadas_de("git", "commit-tree") and not mundo.chamadas_de("git", "commit")
    pushes = [a for a, _ in mundo.chamadas_de("git", "push")]
    assert pushes == [["git", "push", "-f", "origin", f"{H}:refs/heads/ci-preflight/7-{H[:7]}"]], "o head não muda"

def test_revisa_corpo_novo_sem_run_com_falha_nao_faz_nada_e_diz(mundo, capsys):
    mundo.runs_do_head = [_run(42, "Runtime Gate", "success")]
    assert roda("revisa-e-enfileira", "--pr", 7, "--corpo-novo") == 0
    out = saiu(capsys, 7, "MERGED", 0)
    assert f"nenhum run com falha no head {H[:7]}" in out
    assert not mundo.chamadas_de("gh", "run", "rerun") and not mundo.chamadas_de("git", "commit-tree")

def test_revisa_apos_frente_espera_antes_de_tudo(mundo, capsys):
    mundo.frente_main = ["ABERTA", "FECHADA"]
    assert roda("revisa-e-enfileira", "--pr", 7, "--apos", "DEV-2026-233") == 0
    primeiro_gh = _indice(mundo, lambda a, c: a[:2] == ["gh", "pr"])
    ultimo_show = max(i for i, (a, _) in enumerate(mundo.chamadas) if a[:2] == ["git", "show"])
    assert ultimo_show < primeiro_gh

# ── fecha ──────────────────────────────────────────────────────────────────

def _fecha_pronto(mundo):
    mundo.prs[7] = [pr(state="MERGED", mergeCommit={"oid": MC})]
    mundo.deploys = [[
        {"databaseId": 900, "headSha": "9" * 40, "status": "completed", "conclusion": "success"},  # antigo: não contém o merge
        {"databaseId": 901, "headSha": MC, "status": "completed", "conclusion": "cancelled"},  # cancelado na espera da concurrency
        {"databaseId": 902, "headSha": "8" * 40, "status": "completed", "conclusion": "success"},  # o seguinte, que o leva
    ]]
    mundo.contem = {MC, "8" * 40}

def test_fecha_espera_o_deploy_que_contem_o_merge_e_abre_o_pr(mundo, capsys):
    _fecha_pronto(mundo)
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 0
    saiu(capsys, 7, "MERGED", 0)
    w = Path(_w(mundo))
    antes, depois = FICHA.splitlines(), (w / f"docs/frentes/{FRENTE}.md").read_text(encoding="utf-8").splitlines()
    assert len(antes) == len(depois)
    mudou = [(a, d) for a, d in zip(antes, depois, strict=True) if a != d]
    assert mudou == [('  "estado": "ABERTA",', '  "estado": "FECHADA",')], mudou
    comp = json.loads((w / f"docs/coordination/commitments/{FRENTE}.json").read_text(encoding="utf-8"))
    assert comp["estado"] == "FEITO" and "#7" in comp["prova"] and MC[:7] in comp["prova"] and "902" in comp["prova"]
    adds = [a for a, _ in mundo.chamadas_de("git", "add")]
    assert not {"-A", "--all", ".", "-u", "--update"} & {x for a in adds for x in a[2:]}, adds
    caminhos = {Path(x).relative_to(w).as_posix() if os.path.isabs(x) else x for a in adds for x in a[2:] if x != "--"}
    assert caminhos == {f"docs/frentes/{FRENTE}.md", f"docs/coordination/commitments/{FRENTE}.json"}, adds
    cria = [a for a, _ in mundo.chamadas_de("gh", "pr", "create")]
    assert len(cria) == 1
    titulo = cria[0][cria[0].index("--title") + 1]
    corpo = cria[0][cria[0].index("--body") + 1]
    assert f"{FRENTE} FECHADA" in titulo
    assert f"Compromisso: {FRENTE}" in corpo and "#7" in corpo and "902" in corpo
    assert re.search(r"^## Ficou de fora\s*\nnada\s*$", corpo, re.MULTILINE)
    ready = mundo.chamadas_de("make")
    assert ready == [(["make", "ready", "pr=9001", "sem_preflight=PR só de docs (fechamento da ficha)"], str(w))]
    criar = _indice(mundo, lambda a, c: a[1:3] == ["pr", "create"])
    empurra = _indice(mundo, lambda a, c: a[:2] == ["git", "push"])
    assert empurra < criar

def test_fecha_espera_o_merge_e_o_deploy_em_curso(mundo, capsys):
    _fecha_pronto(mundo)
    mundo.prs[7] = [pr(), pr(), pr(state="MERGED", mergeCommit={"oid": MC})]
    em_curso = [{"databaseId": 901, "headSha": MC, "status": "in_progress", "conclusion": ""}]
    mundo.deploys = [em_curso, em_curso, *mundo.deploys]
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 0
    assert len(mundo.chamadas_de("gh", "run", "list")) == 3

def test_fecha_deploy_cancelado_nao_conta_como_vermelho(mundo, capsys):
    _fecha_pronto(mundo)
    so_o_cancelado = [mundo.deploys[0][1]]  # só o run do merge, cancelado na espera da concurrency
    mundo.deploys = [so_o_cancelado, so_o_cancelado, *mundo.deploys]
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 0
    assert len(mundo.chamadas_de("gh", "run", "list")) == 3

def test_fecha_gh_pr_create_que_falha_sai_13(mundo, capsys):
    _fecha_pronto(mundo)
    mundo.gh_falha = {("pr", "create")}
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 13
    saiu(capsys, 7, "ERRO_LOCAL", 13)
    assert not mundo.chamadas_de("make")

def test_fecha_pr_de_fechamento_fechado_sem_merge_sai_7(mundo, capsys):
    _fecha_pronto(mundo)
    mundo.merge_no_ready = False
    mundo.prs[9001] = [pr(9001, state="CLOSED")]
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 7
    saiu(capsys, 7, "DEPENDENCIA_SEM_MERGE", 7)

def test_fecha_deploy_vermelho_que_contem_o_merge_sai_14(mundo, capsys):
    _fecha_pronto(mundo)
    mundo.deploys = [[{"databaseId": 901, "headSha": MC, "status": "completed", "conclusion": "failure"}]]
    mundo.contem = {MC}
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 14
    saiu(capsys, 7, "DEPLOY_VERMELHO", 14)
    assert not mundo.chamadas_de("gh", "pr", "create")

def test_fecha_deploy_que_nao_contem_o_merge_nao_conta(mundo, capsys):
    _fecha_pronto(mundo)
    mundo.contem = set()
    assert roda("fecha", "--frente", FRENTE, "--pr", 7, "--max", 30) == 3
    saiu(capsys, 7, "PRAZO", 3)
    assert not mundo.chamadas_de("gh", "pr", "create")

def test_fecha_recusa_pr_que_nao_cita_a_frente(mundo, capsys):
    """O PR da execução carrega `Compromisso: <frente>`; outro PR mergeado não fecha esta ficha."""
    _fecha_pronto(mundo)
    mundo.prs[7] = [pr(state="MERGED", mergeCommit={"oid": MC}, body="Compromisso: DEV-2026-888\n")]
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 13
    saiu(capsys, 7, "ERRO_LOCAL", 13)
    assert not mundo.worktrees and not mundo.chamadas_de("gh", "pr", "create")

def test_fecha_recusa_compromisso_malformado(mundo, capsys):
    """A linha precisa ser um `Compromisso:` canônico: texto solto antes do ID não é registro da frente."""
    _fecha_pronto(mundo)
    mundo.prs[7] = [pr(state="MERGED", mergeCommit={"oid": MC}, body=f"Compromisso: lixo {FRENTE}\n")]
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 13
    saiu(capsys, 7, "ERRO_LOCAL", 13)
    assert not mundo.worktrees and not mundo.chamadas_de("gh", "pr", "create")

def test_fecha_execucao_fechada_sem_merge_sai_7(mundo, capsys):
    mundo.prs[7] = [pr(state="CLOSED")]
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 7
    saiu(capsys, 7, "DEPENDENCIA_SEM_MERGE", 7)

def test_fecha_ficha_fora_de_aberta_ou_no_ar_sai_13(mundo, capsys):
    _fecha_pronto(mundo)
    mundo.ficha = FICHA.replace('"estado": "ABERTA",', '"estado": "PRONTA",', 1)
    assert roda("fecha", "--frente", FRENTE, "--pr", 7) == 13
    saiu(capsys, 7, "ERRO_LOCAL", 13)
    assert not mundo.chamadas_de("gh", "pr", "create")

# ── repositório, fato e uso ───────────────────────────────────────────────

@pytest.mark.parametrize("origin,codigo", [(f"https://github.com/{DONO}/{NOME}.git", 0), (f"https://github.com/{DONO}/{NOME}", 0),
                                           ("/srv/git/loja.git", 13)])
def test_repositorio_sai_do_origin(mundo, capsys, origin, codigo):
    mundo.origin = origin
    mundo.prs[7] = [pr(state="MERGED")]
    assert roda("vigia", "--pr", 7) == codigo
    saiu(capsys, 7, "MERGED" if codigo == 0 else "ERRO_LOCAL", codigo)

@pytest.mark.parametrize("argv", [
    ["vigia"], ["vigia", "--pr", "sete"], ["vigia", "--pr", "0"], ["vigia", "--pr", "7", "--max", "0"],
    ["vigia", "--pr", "7", "--max", "-1"], ["vigia", "--pr", "7", "--frente", FRENTE], ["vigia", "--pr", "7", "--apos", "5"],
    ["fila", "--pr", "7", "--corpo-novo"], ["fila", "--pr", "7", "--apos", "DEV-26-1"], ["fila", "--pr", "7", "--sem-preflight", ""],
    ["fecha", "--pr", "7"], ["fecha", "--pr", "7", "--frente", "DEV-2026-9x"], ["revisa-e-enfileira", "--pr", "7", "--frente", FRENTE],
    ["espera", "--pr", "7"],
])
def test_uso_invalido_sai_13_sem_comando_externo(mundo, capsys, argv):
    assert esteira.main(argv) == 13
    assert mundo.chamadas == []
    assert "ERRO_LOCAL (código 13)" in capsys.readouterr().out

def test_uso_sem_pr_legivel_imprime_traco_e_grava_pr_nulo(mundo, capsys, tmp_path):
    assert esteira.main(["vigia", "--pr", "sete"]) == 13
    saiu(capsys, "-", "ERRO_LOCAL", 13)
    assert fatos(tmp_path)[-1]["pr"] is None and fatos(tmp_path)[-1]["codigo"] == 13

def test_cada_saida_vira_uma_linha_de_fato_que_so_cresce(mundo, capsys, tmp_path):
    log = tmp_path / "fatos" / "eventos.jsonl"
    mundo.prs[7] = [pr()] * 3 + [pr(state="MERGED")]
    mundo.fila = ["QUEUED"]
    assert roda("vigia", "--pr", 7) == 0
    mundo.prs[7] = [pr(statusCheckRollup=[check("Testes", "FAILURE")])]
    assert roda("vigia", "--pr", 7) == 1
    linhas = fatos(tmp_path)
    assert len(linhas) == 2 and log.read_text(encoding="utf-8").endswith("\n")
    um, dois = linhas
    assert {k: um[k] for k in ("pr", "comando", "desfecho", "codigo")} == {"pr": 7, "comando": "vigia", "desfecho": "MERGED", "codigo": 0}
    assert {k: dois[k] for k in ("pr", "desfecho", "codigo")} == {"pr": 7, "desfecho": "VERMELHO", "codigo": 1}
    assert isinstance(um["minutos"], int) and um["minutos"] == 3
    assert dt.datetime.fromisoformat(um["em"]).tzinfo is not None

def test_fato_que_nao_grava_nao_termina_em_sucesso(mundo, capsys, tmp_path, monkeypatch):
    """Sem o fato durável, o comando não pode sair 0 (K2): o destino é um diretório e a gravação falha."""
    monkeypatch.setenv("SHOPMAN_ESTEIRA_LOG", str(tmp_path))
    mundo.prs[7] = [pr(state="MERGED")]
    assert roda("vigia", "--pr", 7) == 13
    capturado = capsys.readouterr()
    assert "esteira: PR 7 ERRO_LOCAL (código 13)" in capturado.out
    assert "não gravei" in capturado.err

def test_evidencia_da_nuvem_recusa_verde_antigo_quando_o_run_novo_falhou(monkeypatch):
    """A mesma precedência do preflight vale para a evidência local: o run mais novo do head decide."""
    from scripts import local_ci
    monkeypatch.setattr(local_ci.revisor, "repo_slug", lambda: "acme/loja", raising=False)

    def fake(*args):
        if args[:2] == ("run", "list"):
            return json.dumps([
                {"databaseId": 10, "headSha": "h1", "conclusion": "success", "createdAt": "2026-12-11T10:00:00Z"},
                {"databaseId": 11, "headSha": "h1", "conclusion": "failure", "createdAt": "2026-12-11T11:00:00Z"},
            ])
        out = Path(args[args.index("-D") + 1])
        (out / "t1.json").write_text(json.dumps({"tree": "t1", "level": "preflight", "status": "pass"}))
        return ""

    monkeypatch.setattr(local_ci, "gh", fake)
    assert local_ci.cloud_evidence("h1", "t1") is None

def test_o_repositorio_do_revisor_e_do_local_ci_sai_do_origin(monkeypatch):
    """Nenhum repositório fixo: o revisor e o `make ready` leem o `origin` do checkout (como a esteira)."""
    fontes = "\n".join((REPO / "scripts" / nome).read_text(encoding="utf-8") for nome in ("revisor.py", "local_ci.py"))
    assert 'REPO_SLUG = "nelsonboulangerie/django-shopman"' not in fontes, "repositório fixo no revisor ou no local_ci"
    from scripts import revisor
    derivar = getattr(revisor, "_origin_slug", None)
    assert derivar is not None, "o revisor não deriva o repositório do origin"
    feito = subprocess.CompletedProcess([], 0, "git@github.com:acme/loja.git\n", "")
    monkeypatch.setattr(revisor.subprocess, "run", lambda *a, **k: feito)
    assert derivar() == "acme/loja"

# ── make ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("alvo,args,esperado", [
    ("vigia", ["pr=7"], ["vigia", "--pr", "7"]),
    ("fila", ["pr=7", "max=30", "sem_preflight=PR só de docs"], ["fila", "--pr", "7", "--max", "30", "--sem-preflight", "PR só de docs"]),
    ("revisa-e-enfileira", ["pr=7", "apos=5", "corpo_novo=1"], ["revisa-e-enfileira", "--pr", "7", "--apos", "5", "--corpo-novo"]),
    ("fecha", ["frente=DEV-2026-999", "pr=7"], ["fecha", "--frente", "DEV-2026-999", "--pr", "7"]),
])
def test_make_chama_a_esteira(alvo, args, esperado):
    out = subprocess.run(["make", "-n", alvo, *args], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    linha = next((x for x in out.stdout.splitlines() if "scripts/esteira.py" in x), "")
    for pedaco in esperado:
        assert pedaco in linha, (pedaco, linha)

@pytest.mark.parametrize("fetch_rc", [0, 1])
def test_make_brief_busca_o_origin_main_antes_de_ler(tmp_path, fetch_rc):
    git = shutil.which("git")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "git").write_text(f'#!/bin/sh\nif [ "$1" = fetch ]; then echo "$@" >> "{tmp_path}/fetch"; exit {fetch_rc}; fi\nexec "{git}" "$@"\n')
    (bin_ / "git").chmod(0o755)
    marca = tmp_path / "brief"
    falso = tmp_path / "python-falso"
    falso.write_text(f'#!/bin/sh\necho "$@" > "{marca}"\n')
    falso.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}
    out = subprocess.run(["make", "brief", "frente=DEV-2026-999", "tarefa=1", f"PYTHON={falso}"], cwd=REPO, env=env,
                         capture_output=True, text=True, timeout=60)
    assert (tmp_path / "fetch").exists(), "a receita do brief não roda git fetch"
    assert "origin main" in (tmp_path / "fetch").read_text()
    if fetch_rc:
        assert out.returncode != 0
        assert "Brief: sem acesso ao origin para buscar o main" in out.stdout + out.stderr
        assert not marca.exists(), "o brief.py rodou sem o fetch"
    else:
        assert out.returncode == 0, out.stdout + out.stderr
        assert "scripts/brief.py" in marca.read_text()
