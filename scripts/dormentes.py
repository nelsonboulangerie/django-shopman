#!/usr/bin/env python3
"""Detector de trabalho dormente: roda na ronda da coordenação e imprime SÓ o que pede ação.

`make dormentes`. Sem achado, uma linha: ``ok``. Só leitura: `gh` (uma consulta GraphQL
para todos os PRs abertos, uma para os branches com PR, uma para as issues
``ficou-de-fora``) e `git` local (sem fetch, para caber em segundos).

Achados, uma linha cada, ``#N · idade · o quê → próximo passo``:

1. PR aberto, não-draft, fora da fila e sem atividade (commit ou check) há mais de 1 h.
2. PR draft sem atividade há mais de 24 h.
3. PR que saiu da fila (``removed_from_merge_queue``) e não voltou, com o check que reprovou.
4. Worktree com mudança não commitada ou commit não publicado há mais de 2 h, sem PR aberto.
5. Issue ``ficou-de-fora`` aberta há mais de 7 dias sem PR ligado.
6. Compromisso vencido no ledger (`make commitments`).

Complementa, não duplica: `make inflight` é o retrato humano (tabelas, cores, `git fetch`);
este é o detector com limiares e idade. O ruído de dev (`.nuxtrc`, `.claude/`...) é o mesmo
do `inflight.sh`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REPO = ("nelsonboulangerie", "django-shopman")
LIMIAR_PR_PARADO = dt.timedelta(hours=1)
LIMIAR_DRAFT = dt.timedelta(hours=24)
LIMIAR_WORKTREE = dt.timedelta(hours=2)
LIMIAR_FICOU_DE_FORA = dt.timedelta(days=7)
BASE = "origin/main"
# Mesmo ruído do scripts/inflight.sh: artefato de dev que não é trabalho.
NOISE = re.compile(r"^.. (.*/)?(\.nuxtrc|\.alpha-tmp/|\.claude/|\.codex/|\.local-tests/|\.artifacts/|\.orders-lab/|output/|\.env|\.env\.local)$")

QUERY = """
query($owner:String!,$name:String!){repository(owner:$owner,name:$name){
 pullRequests(states:OPEN,first:100,orderBy:{field:UPDATED_AT,direction:DESC}){nodes{
  number title isDraft headRefName isInMergeQueue
  autoMergeRequest{enabledAt}
  author{login}
  timelineItems(last:1,itemTypes:[REMOVED_FROM_MERGE_QUEUE_EVENT]){nodes{
   ... on RemovedFromMergeQueueEvent{createdAt reason}}}
  commits(last:1){nodes{commit{committedDate statusCheckRollup{contexts(first:60){nodes{
   ... on CheckRun{name conclusion startedAt completedAt}
   ... on StatusContext{context state createdAt}}}}}}}
 }}}}
"""


def _t(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def idade(delta: dt.timedelta) -> str:
    minutos = int(delta.total_seconds() // 60)
    if minutos < 60:
        return f"{minutos} min"
    if minutos < 48 * 60:
        return f"{minutos // 60} h"
    return f"{minutos // 1440} d"


def _contexts(pr: dict) -> list[dict]:
    commit = ((pr.get("commits") or {}).get("nodes") or [{}])[0].get("commit") or {}
    rollup = commit.get("statusCheckRollup") or {}
    return [c for c in (rollup.get("contexts") or {}).get("nodes") or [] if c]


def ultima_atividade(pr: dict) -> dt.datetime | None:
    """O instante mais recente entre o último commit e qualquer check do HEAD."""
    commit = ((pr.get("commits") or {}).get("nodes") or [{}])[0].get("commit") or {}
    marcas = [_t(commit.get("committedDate"))]
    for ctx in _contexts(pr):
        marcas += [_t(ctx.get("startedAt")), _t(ctx.get("completedAt")), _t(ctx.get("createdAt"))]
    marcas = [m for m in marcas if m]
    return max(marcas) if marcas else None


def check_reprovado(pr: dict) -> str | None:
    for ctx in _contexts(pr):
        if ctx.get("conclusion") in {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "CANCELLED"}:
            return ctx.get("name")
        if ctx.get("state") in {"FAILURE", "ERROR"}:
            return ctx.get("context")
    return None


def achados_prs(prs: list[dict], agora: dt.datetime) -> list[tuple[str, str]]:
    saida: list[tuple[str, str]] = []
    for pr in prs:
        n = pr["number"]
        if (pr.get("author") or {}).get("login", "").startswith("dependabot"):
            continue
        if pr.get("isInMergeQueue"):
            continue
        ativ = ultima_atividade(pr)
        parado = (agora - ativ) if ativ else None
        evento = next(iter((pr.get("timelineItems") or {}).get("nodes") or []), None)
        if pr.get("isDraft"):
            if parado and parado > LIMIAR_DRAFT:
                saida.append(("drafts parados", f"#{n} · {idade(parado)} · draft parado → retomar, ou fechar com motivo no PR"))
            continue
        if evento:
            quando = _t(evento.get("createdAt"))
            reprovou = check_reprovado(pr)
            causa = f"check que reprovou: {reprovou}" if reprovou else f"motivo: {evento.get('reason') or '?'}"
            saida.append(("PRs fora da fila", f"#{n} · {idade(agora - quando)} · saiu da fila e não voltou ({causa}) → "
                             "consertar a causa e `make ready`, ou `update-branch` se for conflito"))
            continue
        if parado and parado > LIMIAR_PR_PARADO and not pr.get("autoMergeRequest"):
            saida.append(("PRs parados", f"#{n} · {idade(parado)} · parado fora da fila (sem auto-merge, sem commit nem check) → "
                             f"`make ready pr={n}` se verde; se não, nomear o bloqueio no PR"))
    return saida


def achados_ficou_de_fora(issues: list[dict], agora: dt.datetime) -> list[tuple[str, str]]:
    saida = []
    for issue in sorted(issues, key=lambda i: i["createdAt"]):
        criada = _t(issue["createdAt"])
        if agora - criada <= LIMIAR_FICOU_DE_FORA:
            continue
        if issue.get("closedByPullRequestsReferences"):
            continue
        n = issue["number"]
        saida.append(("ficou-de-fora", f"#{n} · {idade(agora - criada)} · ficou-de-fora sem PR ligado → abrir o PR (`Closes #{n}`), "
                         "ou decidir não fazer e fechar como not planned"))
    return saida


def achados_worktrees(worktrees: list[dict], branches_com_pr_aberto: set[str],
                      agora: dt.datetime) -> list[tuple[str, str]]:
    """``worktrees``: dicts com name, branch, dirty_mtime, unpushed, last_commit, ahead."""
    saida = []
    for w in worktrees:
        if w["branch"] in branches_com_pr_aberto:
            continue  # o PR aberto é regra 1/2/3
        marcas = [m for m in (w.get("dirty_mtime"), w.get("last_commit") if w.get("unpushed") else None) if m]
        if not marcas:
            continue
        parado = agora - max(marcas)
        if parado <= LIMIAR_WORKTREE:
            continue
        o_que = []
        if w.get("dirty_mtime"):
            o_que.append("mudança não commitada")
        if w.get("unpushed"):
            o_que.append(w["unpushed"])
        saida.append(("worktrees", f"worktree {w['name']} · {idade(parado)} · {', '.join(o_que)}, sem PR aberto → "
                         "commitar por arquivo nomeado, `make preflight`, push e PR (draft `WIP:` se parcial)"))
    return saida


def achados_compromissos(hoje: dt.date) -> list[tuple[str, str]]:
    from scripts import check_commitments as cc

    entradas, _erros = cc.load_ledger(ROOT)
    saida = []
    for e in cc.overdue(entradas, hoje):
        venceu = dt.date.fromisoformat(e.revisar_em)
        saida.append(("compromissos vencidos", f"{e.id} · {(hoje - venceu).days} d · compromisso vencido ({e.estado}, dono {e.dono}): "
                         f"{e.compromisso[:60]} → entregar, ou renegociar `revisar_em` com motivo"))
    return saida


# ── coleta (só leitura) ────────────────────────────────────────────────────

def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 20) -> str:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=True).stdout


def coletar_prs() -> list[dict]:
    out = _run(["gh", "api", "graphql", "-f", f"query={QUERY}", "-F", f"owner={REPO[0]}", "-F", f"name={REPO[1]}"])
    return json.loads(out)["data"]["repository"]["pullRequests"]["nodes"]


def coletar_ficou_de_fora() -> list[dict]:
    out = _run(["gh", "issue", "list", "--label", "ficou-de-fora", "--state", "open", "--limit", "200",
                "--json", "number,createdAt,closedByPullRequestsReferences"])
    return json.loads(out)


def coletar_worktrees() -> list[dict]:
    brutos, atual = [], {}
    for linha in _run(["git", "worktree", "list", "--porcelain"], cwd=ROOT).splitlines() + [""]:
        if not linha:
            if atual.get("worktree") and atual.get("branch"):
                brutos.append(atual)
            atual = {}
        elif " " in linha:
            k, v = linha.split(" ", 1)
            atual[k] = v
    brutos = [b for b in brutos if Path(b["worktree"]).is_dir()]
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(_estado_worktree, brutos))


def _estado_worktree(b: dict) -> dict:
    if True:
        path = Path(b["worktree"])
        branch = b["branch"].removeprefix("refs/heads/")
        dirty = [l for l in _run(["git", "status", "--porcelain"], cwd=path).splitlines() if not NOISE.match(l)]
        mtime = None
        for l in dirty:
            arq = path / l[3:].split(" -> ")[-1].strip('"')
            try:
                m = dt.datetime.fromtimestamp(arq.stat().st_mtime, dt.timezone.utc)
            except OSError:
                m = dt.datetime.now(dt.timezone.utc)  # arquivo removido: mudança de agora
            mtime = max(mtime, m) if mtime else m
        unpushed, last_commit = "", None
        try:
            up = _run(["git", "rev-parse", "--abbrev-ref", "@{u}"], cwd=path).strip()
            n = int(_run(["git", "rev-list", "--count", f"{up}..HEAD"], cwd=path).strip())
            if n:
                unpushed = f"{n} commit(s) não publicados"
        except subprocess.CalledProcessError:
            try:
                n = int(_run(["git", "rev-list", "--count", f"{BASE}..HEAD"], cwd=path).strip())
            except subprocess.CalledProcessError:
                n = 0
            if n:
                unpushed = f"branch nunca publicada ({n} commit(s))"
        if unpushed:
            last_commit = _t(_run(["git", "log", "-1", "--format=%cI"], cwd=path).strip())
        return {"name": path.name, "branch": branch, "dirty_mtime": mtime,
                "unpushed": unpushed, "last_commit": last_commit}


LIMITE_POR_TIPO = 8


def limitar(achados: list[tuple[str, str]], todos: bool = False) -> list[str]:
    """Uma ronda que despeja 100 linhas não é lida. Mostra os LIMITE_POR_TIPO mais antigos de
    cada tipo e diz quantos faltam; ``TODOS=1`` lista tudo."""
    por_tipo: dict[str, list[str]] = {}
    for tipo, texto in achados:
        por_tipo.setdefault(tipo, []).append(texto)
    linhas: list[str] = []
    for tipo, textos in por_tipo.items():
        mostrados = textos if todos else textos[:LIMITE_POR_TIPO]
        linhas += mostrados
        if len(mostrados) < len(textos):
            linhas.append(f"… +{len(textos) - len(mostrados)} {tipo} (TODOS=1 make dormentes lista tudo)")
    return linhas


def main() -> int:
    agora = dt.datetime.now(dt.timezone.utc)
    achados: list[tuple[str, str]] = []
    falhas: list[str] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futuros = {"PRs": pool.submit(coletar_prs), "issues": pool.submit(coletar_ficou_de_fora),
                   "worktrees": pool.submit(coletar_worktrees)}
    dados = {}
    for nome, fut in futuros.items():
        try:
            dados[nome] = fut.result()
        except Exception as exc:  # noqa: BLE001  gh fora do ar não pode virar "ok"
            falhas.append(f"dormentes: não consegui ler {nome} ({type(exc).__name__}); o ok desta rodada não vale")
    if "PRs" in dados:
        achados += achados_prs(dados["PRs"], agora)
    if "issues" in dados:
        achados += achados_ficou_de_fora(dados["issues"], agora)
    if "worktrees" in dados:
        abertos = {pr["headRefName"] for pr in dados.get("PRs", [])}
        achados += achados_worktrees(dados["worktrees"], abertos, agora)
    try:
        achados += achados_compromissos(agora.date())
    except Exception as exc:  # noqa: BLE001
        falhas.append(f"dormentes: não consegui ler o ledger de compromissos ({type(exc).__name__})")
    linhas = falhas + limitar(achados, todos=bool(os.environ.get("TODOS")))
    print("\n".join(linhas) if linhas else "ok")
    return 1 if falhas else 0


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(main())
