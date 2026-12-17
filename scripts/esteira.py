#!/usr/bin/env python3
"""A esteira do Chefe (DEV-2026-189): encadeia o que a base já faz, espera sempre com prazo e diz o desfecho.

Contrato: `## Contrato` de docs/frentes/DEV-2026-189.md, com o passo 6 (`--corpo-novo`) trocado pelo de
docs/frentes/DEV-2026-1411.md; aceite: scripts/tests/test_esteira.py. Só stdlib.

    python3 scripts/esteira.py vigia --pr N [--max M]
    python3 scripts/esteira.py fila --pr N [--max M] [--sem-preflight "motivo"] [--apos M|DEV-AAAA-NNN]
    python3 scripts/esteira.py revisa-e-enfileira --pr N [--apos ...] [--max M] [--sem-preflight ...] [--corpo-novo]
    python3 scripts/esteira.py fecha --frente DEV-AAAA-NNN --pr N [--max M]

Cada saída imprime `esteira: PR <N> <DESFECHO> (código <c>)` e vira uma linha JSON em `$SHOPMAN_ESTEIRA_LOG`
(padrão `~/.shopman-esteira/eventos.jsonl`), que só cresce. Todo comando externo passa por `rodar`, todo prazo
por `agora` e toda espera por `dormir`: o aceite troca as três.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tmp_orfaos  # noqa: E402

CODIGOS = {
    "MERGED": 0, "CLOSED": 0, "VERMELHO": 1, "FORA_DA_FILA": 2, "PRAZO": 3, "VERDE_FORA_DA_FILA": 4,
    "UNMERGEABLE": 5, "GH_FORA": 6, "DEPENDENCIA_SEM_MERGE": 7, "REPROVA": 8, "PREFLIGHT_VERMELHO": 9,
    "CANCELADO": 10, "CORPO_REPROVA": 11, "SEM_VEREDITO": 12, "ERRO_LOCAL": 13, "DEPLOY_VERMELHO": 14,
}
VERMELHOS = {"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"}
LEITURA_S = 60  # toda espera lê de novo a cada minuto
FALHAS_MAX = 5  # leituras seguidas com o gh (ou o git de uma espera) fora: GH_FORA
CLEAN_MAX = 15  # leituras verdes, com auto-merge e fora da fila: VERDE_FORA_DA_FILA
RELIGA_MAX = 2  # vezes que a fila religa o auto-merge ou roda de novo o check cancelado
PRAZO_APOS_MIN, PRAZO_PREFLIGHT_MIN = 360, 70
NUMERO = re.compile(r"[1-9]\d*")
FRENTE_RE = re.compile(r"DEV-\d{4}-\d{3,}")
COMPROMISSO_RE = re.compile(
    r"(?m)^\s*Compromisso:\s*(?P<valor>(?:DEV-\d{4}-\d{3,}|#\d{3,})"
    r"(?:\s*,\s*(?:DEV-\d{4}-\d{3,}|#\d{3,}))*|nenhum)\s*$",
    re.IGNORECASE,
)
ORIGIN_RE = re.compile(r"(?:https://github\.com/|git@github\.com:)([\w.-]+)/([\w.-]+?)(?:\.git)?/?")
COMANDOS = {
    "vigia": {"--pr", "--max"},
    "fila": {"--pr", "--max", "--apos", "--sem-preflight"},
    "revisa-e-enfileira": {"--pr", "--max", "--apos", "--sem-preflight", "--corpo-novo"},
    "fecha": {"--pr", "--max", "--frente"},
}
GRAPHQL = ("query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name)"
           "{pullRequest(number:$number){mergeQueueEntry{state}}}}")
FALHOU = object()  # leitura que não decide


class Sai(Exception):
    """Desfecho da esteira; `detalhe` se imprime antes da linha `esteira:`."""

    def __init__(self, desfecho: str, detalhe: str = "", dados: object = None):
        super().__init__(desfecho)
        self.desfecho, self.detalhe, self.dados = desfecho, detalhe, dados


def rodar(argv: list[str], cwd: str | None = None) -> tuple[int, str]:
    """O único ponto que roda comando externo: (código de saída, saída padrão); o stderr vai ao terminal."""
    try:
        feito = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE, text=True, check=False)
    except OSError as erro:
        print(f"esteira: não rodou {argv[0]}: {erro}", file=sys.stderr)
        return 127, ""
    return feito.returncode, feito.stdout or ""


def agora() -> float:
    """Relógio de parede em segundos: o prazo se mede só por ele."""
    return time.time()


def dormir(segundos: float) -> None:
    time.sleep(segundos)


class Esteira:
    def __init__(self, comando: str, opcoes: dict, repo: tuple[str, str]):
        self.op = opcoes
        self.pr = int(opcoes["--pr"])
        self.dono, self.nome = repo
        self.repo = f"{self.dono}/{self.nome}"
        self.max_s = int(opcoes.get("--max") or (180 if comando == "fecha" else 120)) * 60
        self.motivo = opcoes.get("--sem-preflight")
        self.ancestral: dict[str, bool] = {}  # headSha de deploy -> contém o merge

    # ── leitura e espera ──────────────────────────────────────────────────

    def ler_json(self, argv: list[str], cwd: str | None = None):
        rc, saida = rodar(argv, cwd=cwd)
        if rc != 0:
            print(f"esteira: leitura falhou ({rc}): {' '.join(argv[:4])}")
            return FALHOU
        try:
            return json.loads(saida)
        except ValueError:
            print(f"esteira: JSON ilegível de {' '.join(argv[:4])}")
            return FALHOU

    def ler_pr(self, n: int, campos: str):
        d = self.ler_json(["gh", "pr", "view", str(n), "--repo", self.repo, "--json", campos])
        return d if isinstance(d, dict) else FALHOU

    def esperar(self, passo, limite: float):
        """Chama `passo` a cada minuto até ele devolver algo; cinco falhas seguidas saem GH_FORA, o prazo PRAZO."""
        falhas = 0
        while True:
            r = passo()
            if r is FALHOU:
                falhas += 1
                if falhas >= FALHAS_MAX:
                    raise Sai("GH_FORA", f"{FALHAS_MAX} leituras seguidas falharam")
            else:
                falhas = 0
                if r is not None:
                    return r
            if agora() >= limite:
                raise Sai("PRAZO")
            dormir(LEITURA_S)

    def mudar(self, argv: list[str], cwd: str | None = None) -> None:
        """Comando que muda o PR: a falha só se imprime, e a leitura seguinte decide."""
        rc, _ = rodar(argv, cwd=cwd)
        if rc != 0:
            print(f"esteira: {' '.join(argv[:4])} saiu {rc}; sigo, a próxima leitura decide")

    def git(self, *args: str, cwd: str | None = None) -> str:
        """Git fora de espera: falhou, ERRO_LOCAL."""
        rc, saida = rodar(["git", *args], cwd=cwd)
        if rc != 0:
            raise Sai("ERRO_LOCAL", f"git {' '.join(args[:3])} saiu {rc}")
        return saida

    # ── vigia ─────────────────────────────────────────────────────────────

    def vigia(self, n: int, limite: float) -> str:
        limpas = 0

        def passo():
            nonlocal limpas
            d = self.ler_pr(n, "state,mergeStateStatus,autoMergeRequest,statusCheckRollup")
            if d is FALHOU:
                return FALHOU
            if d.get("state") in ("MERGED", "CLOSED"):
                return d["state"]
            ultimo: dict[str, dict] = {}
            for c in d.get("statusCheckRollup") or []:
                nome = c.get("name") or c.get("context") or "?"
                if nome not in ultimo or quando(c) >= quando(ultimo[nome]):
                    ultimo[nome] = c
            resultado = {nome: (c.get("conclusion") or c.get("state") or "").upper() for nome, c in ultimo.items()}
            if vermelhos := sorted(k for k, v in resultado.items() if v in VERMELHOS):
                raise Sai("VERMELHO", "checks vermelhos: " + ", ".join(vermelhos))
            if cancelados := sorted(k for k, v in resultado.items() if v == "CANCELLED"):
                raise Sai("CANCELADO", "checks cancelados: " + ", ".join(cancelados), [ultimo[k] for k in cancelados])
            fila = self.ler_json(["gh", "api", "graphql", "-f", f"query={GRAPHQL}", "-f", f"owner={self.dono}",
                                  "-f", f"name={self.nome}", "-F", f"number={n}"])
            try:
                entrada = fila["data"]["repository"]["pullRequest"]["mergeQueueEntry"]
            except (TypeError, KeyError):
                return FALHOU
            if entrada is None and not d.get("autoMergeRequest"):
                dormir(20)  # o merge pode ter acabado de acontecer: relê antes de acusar
                de_novo = self.ler_pr(n, "state")
                if de_novo is FALHOU:
                    return FALHOU
                if de_novo.get("state") == "MERGED":
                    return "MERGED"
                raise Sai("FORA_DA_FILA", "fora da fila e sem auto-merge")
            if entrada is not None and entrada.get("state") == "UNMERGEABLE":
                raise Sai("UNMERGEABLE")
            limpas = limpas + 1 if entrada is None and d.get("mergeStateStatus") == "CLEAN" else 0
            if limpas >= CLEAN_MAX:
                raise Sai("VERDE_FORA_DA_FILA", f"verde, com auto-merge e fora da fila em {CLEAN_MAX} leituras")
            return None

        return self.esperar(passo, limite)

    # ── fila ──────────────────────────────────────────────────────────────

    def make_ready(self, n: int, cwd: str | None, motivo: str | None, limite: float) -> None:
        argv = ["make", "ready", f"pr={n}"] + ([f"sem_preflight={motivo}"] if motivo else [])
        for tentativa in (1, 2):
            rc, saida = rodar(argv, cwd=cwd)
            print(saida, end="")
            if rc == 0:
                return
            if agora() >= limite:  # o max vale para a fila inteira: sem tempo, não repete
                raise Sai("PRAZO", "o make ready falhou e o prazo da fila venceu")
            if tentativa == 1:
                dormir(LEITURA_S)  # o artefato do preflight demora a aparecer (#3967)
                if agora() >= limite:
                    raise Sai("PRAZO", "o make ready falhou e o prazo da fila venceu antes da segunda tentativa")
        raise Sai("FORA_DA_FILA", "make ready saiu diferente de 0 duas vezes")

    def fila(self, n: int, cwd: str | None = None, motivo: str | None = None) -> str:
        limite = agora() + self.max_s
        self.make_ready(n, cwd, motivo, limite)
        religou = rodou = 0
        while True:
            try:
                return self.vigia(n, limite)
            except Sai as s:
                if s.desfecho == "VERDE_FORA_DA_FILA" and religou < RELIGA_MAX:
                    religou += 1
                    print(f"esteira: {s.detalhe}; religo o auto-merge ({religou}/{RELIGA_MAX})")
                    self.mudar(["gh", "pr", "merge", str(n), "--repo", self.repo, "--disable-auto"])
                    self.make_ready(n, cwd, motivo, limite)
                elif s.desfecho == "CANCELADO" and rodou < RELIGA_MAX:
                    rodou += 1
                    print(f"esteira: {s.detalhe}; rodo de novo ({rodou}/{RELIGA_MAX})")
                    for run in sorted({m.group(1) for c in s.dados if (m := RUN_RE.search(c.get("detailsUrl") or ""))}):
                        self.mudar(["gh", "run", "rerun", run, "--repo", self.repo])
                else:
                    raise

    # ── apos ──────────────────────────────────────────────────────────────

    def apos(self) -> None:
        alvo = self.op.get("--apos")
        if not alvo:
            return
        if NUMERO.fullmatch(alvo):
            def passo():
                d = self.ler_pr(int(alvo), "state")
                if d is FALHOU:
                    return FALHOU
                if d.get("state") == "CLOSED":
                    raise Sai("DEPENDENCIA_SEM_MERGE", f"o PR {alvo} fechou sem merge")
                return True if d.get("state") == "MERGED" else None
        else:
            def passo():
                if rodar(["git", "fetch", "origin", "main"])[0] != 0:
                    return FALHOU
                rc, texto = rodar(["git", "show", f"origin/main:docs/frentes/{alvo}.md"])
                estado = estado_da_ficha(texto)[0] if rc == 0 else None
                if estado is None:
                    return FALHOU
                if estado == "CANCELADA":
                    raise Sai("DEPENDENCIA_SEM_MERGE", f"a frente {alvo} foi CANCELADA")
                return True if estado == "FECHADA" else None
        print(f"esteira: espero {alvo} (prazo {PRAZO_APOS_MIN} min)")
        self.esperar(passo, agora() + PRAZO_APOS_MIN * 60)

    # ── worktree descartável ──────────────────────────────────────────────

    def com_worktree(self, faz, *add: str) -> str:
        """Roda `faz(w)` numa worktree descartável do origin/main e a remove em qualquer desfecho."""
        self.git("fetch", "origin")
        if tmp_orfaos.varrer(("esteira-",)):  # worktree de quem morreu sem o `finally`; o git esquece o que sumiu
            rodar(["git", "worktree", "prune"])
        w = tempfile.mkdtemp(prefix="esteira-")
        try:
            self.git("worktree", "add", *add, w, "origin/main")
            return faz(w)
        finally:
            if rodar(["git", "worktree", "remove", "--force", w])[0] != 0:
                print(f"esteira: não removi a worktree {w}")
            if os.path.isdir(w) and not os.listdir(w):
                os.rmdir(w)

    # ── revisa-e-enfileira ────────────────────────────────────────────────

    def revisa_e_enfileira(self) -> str:
        n = self.pr
        self.apos()
        limite = agora() + self.max_s
        d = self.esperar(lambda: self.ler_pr(n, "state,isDraft,title,headRefOid"), limite)
        if d.get("state") in ("MERGED", "CLOSED"):
            return d["state"]
        if d.get("isDraft"):
            self.mudar(["gh", "pr", "ready", str(n), "--repo", self.repo])
        if (d.get("title") or "").startswith("WIP: "):
            self.mudar(["gh", "pr", "edit", str(n), "--repo", self.repo, "--title", d["title"].removeprefix("WIP: ")])
        self.mudar(["gh", "pr", "update-branch", str(n), "--repo", self.repo])
        dormir(20)
        h = self.esperar(lambda: self.ler_pr(n, "headRefOid"), limite).get("headRefOid") or d["headRefOid"]
        if h != d["headRefOid"]:
            print(f"esteira: o branch remoto ganhou um merge do main ({h[:7]}); quem tem o branch local faz git pull "
                  "antes do próximo push")
        return self.com_worktree(lambda w: self._revisa_em(w, n, h), "--detach")

    def _revisa_em(self, w: str, n: int, h: str) -> str:
        self.git("fetch", "origin", f"pull/{n}/head", cwd=w)
        for guarda in ("check_camada.py", "check_ficou_de_fora.py"):
            rc, saida = rodar(["python3", f"scripts/{guarda}", "--pr", str(n)], cwd=w)
            if rc != 0:
                raise Sai("CORPO_REPROVA", f"{saida.rstrip()}\n{guarda} reprovou o corpo do PR".lstrip())
        if "--corpo-novo" in self.op:
            self.rodar_de_novo_o_que_falhou(h)
        preflight = f"ci-preflight/{n}-{h[:7]}"
        empurrou = agora()
        if not self.motivo:
            self.git("push", "-f", "origin", f"{h}:refs/heads/{preflight}", cwd=w)
            empurrou = agora()
        checar = ["python3", "scripts/revisor.py", "checar", "--pr", str(n)]
        if rodar(checar, cwd=w)[0] != 0:
            rc_rodar, saida = rodar(["python3", "scripts/revisor.py", "rodar", "--pr", str(n), "--revisor", "codex"], cwd=w)
            print(saida, end="")
            if rodar(checar, cwd=w)[0] != 0:
                raise Sai("REPROVA" if rc_rodar == 1 else "SEM_VEREDITO", f"revisor saiu {rc_rodar}")
        if not self.motivo:
            self.esperar_preflight(preflight, h, empurrou + PRAZO_PREFLIGHT_MIN * 60)
        self.git("checkout", "--detach", h, cwd=w)
        return self.fila(n, cwd=w, motivo=self.motivo)

    def rodar_de_novo_o_que_falhou(self, h: str) -> None:
        """`--corpo-novo`: o Quality lê o corpo vivo do PR (DEV-2026-1407), então rodar de novo os jobs que falharam
        no head basta. Sem commit: o head, o preflight e o veredito do revisor seguem os mesmos."""
        def ler():
            runs = self.ler_json(["gh", "run", "list", "--repo", self.repo, "--commit", h, "--event", "pull_request",
                                  "--limit", "200", "--json", "databaseId,workflowName,status,conclusion,createdAt"])
            return runs if isinstance(runs, list) else FALHOU

        runs = self.esperar(ler, agora() + self.max_s)
        chave = lambda r: (r.get("createdAt") or "", int(r.get("databaseId") or 0))  # noqa: E731
        ultimo: dict[str, dict] = {}  # a execução mais recente de cada workflow decide
        for r in runs:
            nome = r.get("workflowName") or "?"
            if nome not in ultimo or chave(r) > chave(ultimo[nome]):
                ultimo[nome] = r
        falhos = sorted((r for r in ultimo.values() if r.get("status") == "completed"
                         and (r.get("conclusion") or "").upper() in VERMELHOS), key=chave)
        if not falhos:
            print(f"esteira: --corpo-novo: nenhum run com falha no head {h[:7]}; nada a rodar de novo")
            return
        for r in falhos:
            print(f"esteira: --corpo-novo: rodo de novo os jobs que falharam no run {r['databaseId']} "
                  f"({r.get('workflowName') or '?'}), sem commit")
            self.mudar(["gh", "run", "rerun", str(r["databaseId"]), "--repo", self.repo, "--failed"])

    def esperar_preflight(self, branch: str, h: str, limite: float) -> None:
        def passo():
            runs = self.ler_json(["gh", "run", "list", "--repo", self.repo, "--branch", branch,
                                  "--json", "databaseId,headSha,status,conclusion,createdAt"])
            if not isinstance(runs, list):
                return FALHOU
            do_head = [r for r in runs if r.get("headSha") == h]
            if not do_head:
                return None
            # Dois runs do mesmo headSha: o mais recente decide; no empate, a falha vence.
            chave = lambda r: (r.get("createdAt") or "", int(r.get("databaseId") or 0))  # noqa: E731
            recente = max(chave(r) for r in do_head)
            empate = [r for r in do_head if chave(r) == recente]
            run = next((r for r in empate if r.get("status") == "completed"
                        and r.get("conclusion") not in (None, "", "success", "cancelled")), empate[0])
            if run.get("status") != "completed":
                return None
            if run.get("conclusion") != "success":
                raise Sai("PREFLIGHT_VERMELHO", f"run {run.get('databaseId')} do preflight: {run.get('conclusion')}")
            return True

        print(f"esteira: espero o preflight de {branch} (prazo {PRAZO_PREFLIGHT_MIN} min)")
        self.esperar(passo, limite)

    # ── fecha ─────────────────────────────────────────────────────────────

    def fecha(self) -> str:
        n, frente = self.pr, self.op["--frente"]
        limite = agora() + self.max_s

        def merged():
            d = self.ler_pr(n, "state,mergeCommit,body")
            if d is FALHOU:
                return FALHOU
            if d.get("state") == "CLOSED":
                raise Sai("DEPENDENCIA_SEM_MERGE", f"o PR {n} fechou sem merge")
            if d.get("state") != "MERGED":
                return None
            citados = [m.group("valor") for m in COMPROMISSO_RE.finditer(d.get("body") or "")]
            if not any(re.search(rf"\b{re.escape(frente)}\b", valor, re.IGNORECASE) for valor in citados):
                raise Sai("ERRO_LOCAL", f"o PR {n} não cita Compromisso: {frente}; não é execução desta frente")
            return (d.get("mergeCommit") or {}).get("oid")

        mc = self.esperar(merged, limite)
        print(f"esteira: PR {n} no main ({mc[:7]}); espero o Deploy Images que o contém")
        run = self.esperar(lambda: self.deploy(mc), limite)
        branch = f"claude/{frente.rsplit('-', 1)[1].lstrip('0')}-fecha"

        def faz(w: str) -> str:
            fecha_ficha(w, frente, f"PR #{n} no main ({mc[:7]}), deploy verde no run {run} do Deploy Images")
            self.git("add", "--", f"docs/frentes/{frente}.md", f"docs/coordination/commitments/{frente}.json", cwd=w)
            self.git("commit", "-m", f"docs(frentes): {frente} FECHADA\n\nCompromisso: {frente}", cwd=w)
            self.git("push", "-u", "origin", branch, cwd=w)
            corpo = (f"Compromisso: {frente}\n\nFecha a ficha: a execução #{n} entrou no main ({mc[:7]}) e o deploy "
                     f"(run {run}) ficou verde.\n\n## Ficou de fora\nnada\n")
            rc, saida = rodar(["gh", "pr", "create", "--repo", self.repo, "--base", "main", "--head", branch,
                               "--title", f"docs(frentes): {frente} FECHADA", "--body", corpo], cwd=w)
            m = re.search(r"/pull/(\d+)", saida)
            if rc != 0 or not m:
                raise Sai("ERRO_LOCAL", f"gh pr create saiu {rc} sem a URL do PR")
            novo = int(m.group(1))
            print(f"esteira: PR de fechamento #{novo}")
            if self.fila(novo, cwd=w, motivo="PR só de docs (fechamento da ficha)") == "CLOSED":
                raise Sai("DEPENDENCIA_SEM_MERGE", f"o PR de fechamento #{novo} fechou sem merge: a ficha não fechou")
            return "MERGED"

        return self.com_worktree(faz, "-b", branch)

    def deploy(self, mc: str):
        """O id do "Deploy Images" verde que contém `mc`; None se ainda não há; DEPLOY_VERMELHO se só há vermelho."""
        runs = self.ler_json(["gh", "run", "list", "--repo", self.repo, "--workflow", "Deploy Images", "--branch", "main",
                              "--json", "databaseId,headSha,status,conclusion"])
        if not isinstance(runs, list):
            return FALHOU
        for sha in {r.get("headSha") or "" for r in runs} - self.ancestral.keys():  # a ancestralidade não muda
            if rodar(["git", "fetch", "origin", sha])[0] != 0:
                return FALHOU
            rc, _ = rodar(["git", "merge-base", "--is-ancestor", mc, sha])
            if rc > 1:
                return FALHOU
            self.ancestral[sha] = rc == 0
        contem = [r for r in runs if self.ancestral[r.get("headSha") or ""]]
        feitos = [r for r in contem if r.get("status") == "completed"]
        if verde := next((r for r in feitos if r.get("conclusion") == "success"), None):
            return verde.get("databaseId")
        vermelhos = [r for r in feitos if r.get("conclusion") != "cancelled"]
        if vermelhos and len(feitos) == len(contem):
            raise Sai("DEPLOY_VERMELHO", f"run {vermelhos[0].get('databaseId')} do Deploy Images: {vermelhos[0].get('conclusion')}")
        return None


RUN_RE = re.compile(r"/actions/runs/(\d+)")


def quando(check: dict) -> str:
    return check.get("startedAt") or check.get("createdAt") or ""


def estado_da_ficha(texto: str) -> tuple[str | None, tuple[int, int] | None]:
    """O `estado` do front matter da ficha e o trecho dele no texto (o corpo pode citar outro estado)."""
    cabeca = re.match(r"---\n(.*?)\n---", texto, re.S)
    m = re.search(r'"estado"\s*:\s*"(\w+)"', cabeca.group(1)) if cabeca else None
    return (m.group(1), (cabeca.start(1) + m.start(1), cabeca.start(1) + m.end(1))) if m else (None, None)


def fecha_ficha(w: str, frente: str, prova: str) -> None:
    ficha = Path(w) / f"docs/frentes/{frente}.md"
    texto = ficha.read_text(encoding="utf-8")
    estado, trecho = estado_da_ficha(texto)
    if estado not in ("ABERTA", "NO_AR"):
        raise Sai("ERRO_LOCAL", f"a ficha {frente} está {estado}, não ABERTA nem NO_AR")
    ficha.write_text(texto[: trecho[0]] + "FECHADA" + texto[trecho[1]:], encoding="utf-8")
    caminho = Path(w) / f"docs/coordination/commitments/{frente}.json"
    comp = json.loads(caminho.read_text(encoding="utf-8"))
    comp.update(estado="FEITO", prova=prova)
    caminho.write_text(json.dumps(comp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ler_opcoes(argv: list[str]) -> tuple[str | None, dict, list[str]]:
    """(comando, opções, erros): tudo validado antes de qualquer comando externo."""
    comando, resto, op, erros = (argv[0] if argv else None), argv[1:], {}, []
    permitidas = COMANDOS.get(comando, set())
    if comando not in COMANDOS:
        erros.append(f"comando desconhecido: {comando} (use {', '.join(COMANDOS)})")
    i = 0
    while i < len(resto):
        nome = resto[i]
        if nome == "--corpo-novo":
            valor, i = "1", i + 1
        elif nome.startswith("--") and i + 1 < len(resto) and not resto[i + 1].startswith("--"):  # opção não é valor
            valor, i = resto[i + 1], i + 2
        else:
            erros.append(f"argumento solto ou sem valor: {nome}")
            i += 1
            continue
        if nome in op:
            erros.append(f"{nome} repetida")
        if nome not in permitidas:
            erros.append(f"{nome} não vale em {comando}")
        op[nome] = valor
    for nome, regra in (("--pr", NUMERO), ("--max", NUMERO), ("--frente", FRENTE_RE)):
        if nome in op and not regra.fullmatch(op[nome]):
            erros.append(f"{nome} inválido: {op[nome]!r}")
    if "--apos" in op and not (NUMERO.fullmatch(op["--apos"]) or FRENTE_RE.fullmatch(op["--apos"])):
        erros.append(f"--apos inválido: {op['--apos']!r} (PR ou DEV-AAAA-NNN)")
    if "--sem-preflight" in op and not op["--sem-preflight"].strip():
        erros.append("--sem-preflight pede o motivo")
    if "--pr" not in op:
        erros.append("--pr é obrigatória")
    if comando == "fecha" and "--frente" not in op:
        erros.append("--frente é obrigatória no fecha")
    return comando, op, erros


def repositorio() -> tuple[str, str] | None:
    rc, saida = rodar(["git", "remote", "get-url", "origin"])
    m = ORIGIN_RE.fullmatch(saida.strip()) if rc == 0 else None
    return (m.group(1), m.group(2)) if m else None


def registrar(fato: dict) -> bool:
    """Acrescenta o fato ao log, que só cresce; sem gravação, quem chamou troca a saída para ERRO_LOCAL (K2)."""
    log = Path(os.environ.get("SHOPMAN_ESTEIRA_LOG") or Path.home() / ".shopman-esteira" / "eventos.jsonl")
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as arquivo:
            arquivo.write(json.dumps(fato, ensure_ascii=False) + "\n")
    except OSError as erro:
        print(f"esteira: não gravei o fato em {log}: {erro}", file=sys.stderr)
        return False
    return True


def main(argv: list[str]) -> int:
    inicio = agora()
    comando, op, erros = ler_opcoes(argv)
    pr = int(op["--pr"]) if NUMERO.fullmatch(op.get("--pr") or "") else None
    try:
        if erros:
            raise Sai("ERRO_LOCAL", "\n".join(f"esteira: uso: {e}" for e in erros))
        repo = repositorio()
        if repo is None:
            raise Sai("ERRO_LOCAL", "esteira: o origin não é https://github.com/<dono>/<nome> nem git@github.com:<dono>/<nome>")
        esteira_ = Esteira(comando, op, repo)
        if comando == "vigia":
            desfecho = esteira_.vigia(esteira_.pr, agora() + esteira_.max_s)
        elif comando == "fila":
            esteira_.apos()
            desfecho = esteira_.fila(esteira_.pr, motivo=esteira_.motivo)
        elif comando == "revisa-e-enfileira":
            desfecho = esteira_.revisa_e_enfileira()
        else:
            desfecho = esteira_.fecha()
    except Sai as s:
        desfecho = s.desfecho
        if s.detalhe:
            print(s.detalhe)
    except (OSError, ValueError) as erro:  # arquivo local ausente ou ilegível (ficha, compromisso, worktree)
        desfecho = "ERRO_LOCAL"
        print(f"esteira: {type(erro).__name__}: {erro}")
    codigo = CODIGOS[desfecho]
    fato = {"pr": pr, "comando": comando, "desfecho": desfecho, "codigo": codigo,
            "minutos": int((agora() - inicio) // 60), "em": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    if not registrar(fato):
        # O fato é a promessa da K2: sem ele, não há sucesso que se possa afirmar.
        desfecho, codigo = "ERRO_LOCAL", 13
    print(f"esteira: PR {pr if pr is not None else '-'} {desfecho} (código {codigo})")
    return codigo


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
