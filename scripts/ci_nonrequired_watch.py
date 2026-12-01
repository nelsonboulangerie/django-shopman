#!/usr/bin/env python
"""Vigia dos jobs NÃO obrigatórios da fila (DEV-2026-098).

Job fora da lista de checks obrigatórios (``.github/required-status-checks.json``)
pode reprovar na fila e o PR entra assim mesmo: ninguém vê. Foi o que houve com
"Preview interno — kitchensink-nuxt", vermelho desde o grupo do #3690 (axe 4.14.1)
sem que nada acusasse (coordenação, 29/11/2026: "Sim para (b)").

A regra: job não obrigatório que reprovou nos últimos ``--streak`` grupos da fila
em que rodou (padrão 3) é sinalizado com o nome, o primeiro grupo da sequência
vermelha e o PR desse grupo (o suspeito). A vigia diária (``ci-time-watch.yml``)
abre ou atualiza UMA issue com o relatório e a fecha quando nada mais está
sinalizado. Não torna o job obrigatório: só faz o vermelho aparecer.

Contagem por grupo: vermelho = ``failure`` ou ``timed_out``; ``success`` conta como
verde; ``cancelled``/``skipped``/em andamento não contam (o grupo não disse nada
sobre aquele job). Um job com o mesmo nome em vários workflows do grupo (``Escopo
do PR``) é vermelho no grupo se qualquer um reprovou.

    python scripts/ci_nonrequired_watch.py --cache .ci-baseline --out report.md

Saída: ``0`` nada sinalizado, ``3`` algo sinalizado (como o ``ci_baseline``).
Sem dependência fora da stdlib; fala com o GitHub pelo ``gh`` já autenticado.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import re
import sys
import time
import urllib.parse
from collections.abc import Callable, Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ci_baseline import REPO, Cache, gh_json, jobs_for_run, runs_for_day, runs_in_window, ts  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ROOT / ".github" / "required-status-checks.json"
QUEUE_PREFIX = "gh-readonly-queue/"
RED = frozenset({"failure", "timed_out"})
GREEN = frozenset({"success"})
#: Marca no corpo da issue com os jobs sinalizados: a vigia só comenta (e
#: notifica) quando o conjunto muda; no resto, atualiza o corpo em silêncio.
MARKER = "<!-- jobs-sinalizados: {} -->"


def required_contexts(path: Path = REQUIRED) -> frozenset[str]:
    return frozenset(json.loads(path.read_text())["contexts"])


def group_pr(head_branch: str) -> int | None:
    match = re.search(r"/pr-(\d+)-", head_branch or "")
    return int(match.group(1)) if match else None


def queue_groups(runs: Iterable[dict]) -> list[dict]:
    """Grupos da fila, do mais novo para o mais velho: ``{key, pr, created, runs}``."""
    groups: dict[str, dict] = {}
    for run in runs:
        key = run.get("head_branch") or ""
        if not key.startswith(QUEUE_PREFIX):
            continue
        group = groups.setdefault(key, {"key": key, "pr": group_pr(key), "created": run["created_at"], "runs": []})
        group["runs"].append(run)
        if ts(run["created_at"]) < ts(group["created"]):
            group["created"] = run["created_at"]
    return sorted(groups.values(), key=lambda g: ts(g["created"]), reverse=True)


def group_outcomes(jobs: Iterable[dict]) -> dict[str, str]:
    """``{job: "red"|"green"}`` de um grupo; o que não concluiu fica de fora."""
    out: dict[str, str] = {}
    for job in jobs:
        name, conclusion = job.get("name"), job.get("conclusion")
        if conclusion in RED:
            out[name] = "red"
        elif conclusion in GREEN:
            out.setdefault(name, "green")
    return out


def collect(
    groups: list[dict],
    jobs_of_run: Callable[[dict], list[dict]],
    required: frozenset[str] | Gating,
    *,
    streak: int = 3,
    max_groups: int = 40,
    workflows: dict[str, set[str]] | None = None,
) -> tuple[dict[str, list[tuple[dict, str]]], int]:
    """Histórico por job não obrigatório, do grupo mais novo para o mais velho,
    e quantos grupos foram lidos.

    Duas fases, dentro do teto de grupos (o limite de chamadas do ``GITHUB_TOKEN``):

    1. lê todos os workflows do grupo até cada job visto ter ``streak``
       resultados (o preview do kit só roda quando o kit muda, então aparece em
       poucos grupos);
    2. para o job que está só vermelho, continua para trás lendo APENAS o
       workflow dele, até achar o último verde: é ele que diz onde a sequência
       começou e qual PR é o suspeito.
    """
    history: dict[str, list[tuple[dict, str]]] = {}
    workflow_of: dict[str, set[str]] = {} if workflows is None else workflows
    seen = 0

    def only_red(name: str) -> bool:
        return all(o == "red" for _, o in history[name])

    for group in groups[:max_groups]:
        filled = seen >= streak and history and all(len(h) >= streak for h in history.values())
        hunting = {name for name in history if len(history[name]) >= streak and only_red(name)}
        if filled and not hunting:
            break
        wanted = None if not filled else set().union(*(workflow_of[name] for name in hunting))
        seen += 1
        jobs = []
        for run in group["runs"]:
            if run.get("status") != "completed" or (wanted is not None and run.get("name") not in wanted):
                continue
            for job in jobs_of_run(run):
                jobs.append(job)
                workflow_of.setdefault(job.get("name"), set()).add(run.get("name"))
        for name, outcome in group_outcomes(jobs).items():
            if name in required or (wanted is not None and name not in hunting):
                continue
            history.setdefault(name, []).append((group, outcome))
    return history, seen


def flagged(history: dict[str, list[tuple[dict, str]]], *, streak: int = 3) -> list[dict]:
    """Jobs cujos últimos ``streak`` resultados são vermelhos, com o começo da sequência."""
    out = []
    for name, outcomes in sorted(history.items()):
        if len(outcomes) < streak or any(o != "red" for _, o in outcomes[:streak]):
            continue
        run = 0
        while run < len(outcomes) and outcomes[run][1] == "red":
            run += 1
        last_green = outcomes[run][0] if run < len(outcomes) else None
        out.append(
            {
                "job": name,
                "reds": run,
                "complete": last_green is not None,
                "first_red": outcomes[run - 1][0],
                "last_red": outcomes[0][0],
                "last_green": last_green,
            }
        )
    return out


def _group_link(group: dict | None) -> str:
    if group is None:
        return "não visto na janela"
    pr = f"#{group['pr']}" if group["pr"] else group["key"]
    return f"{pr} ({group['created'][:16].replace('T', ' ')} UTC)"


def report(flags: list[dict], *, scanned: int, streak: int, run_url: str = "") -> str:
    lines = [MARKER.format("|".join(f["job"] for f in flags))]
    if not flags:
        lines += ["", f"Nenhum job não obrigatório vermelho em {streak} grupos seguidos ({scanned} grupos lidos)."]
        return "\n".join(lines) + "\n"
    lines += [
        "",
        f"A vigia diária{f' ({run_url})' if run_url else ''} encontrou job **não obrigatório** reprovando "
        f"na fila em {streak} grupos seguidos ou mais. O PR entra assim mesmo, porque o job não é check "
        "obrigatório; por isso esta issue (DEV-2026-098).",
        "",
        "| Job | Grupos vermelhos seguidos | Primeiro grupo vermelho (PR suspeito) | Último verde |",
        "|---|---|---|---|",
    ]
    for f in flags:
        reds = f"{f['reds']}" if f["complete"] else f"{f['reds']} ou mais"
        lines.append(f"| {f['job']} | {reds} | {_group_link(f['first_red'])} | {_group_link(f['last_green'])} |")
    lines += [
        "",
        'Quando o último verde é "não visto na janela", a sequência começou antes dos '
        f"{scanned} grupos lidos: o PR suspeito é o limite da janela, não necessariamente a causa.",
        "",
        "Para ver o erro, abra o grupo do PR suspeito em Actions (evento `merge_group`). "
        "Esta issue fecha sozinha na vigia do dia em que o job voltar a passar.",
    ]
    return "\n".join(lines) + "\n"


class Gating:
    """Nome de job que JÁ barra o PR: obrigatório ou coberto por agregador obrigatório.

    Lê ``contexts`` e ``covered_by`` de ``.github/required-status-checks.json``; o
    que sobra é consultivo (``advisory``) ou ainda não classificado, e é isso que
    a vigia e a guarda da fila olham.
    """

    def __init__(self, path: Path = REQUIRED) -> None:
        data = json.loads(path.read_text())
        self.contexts = frozenset(data["contexts"])
        self.covered = tuple(data.get("covered_by", {}))

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and (
            name in self.contexts or any(fnmatch.fnmatchcase(name, p) for p in self.covered)
        )


def current_outcomes(
    current: str,
    wanted: dict[str, set[str]],
    *,
    fetch: Callable[[str], dict] = gh_json,
    wait_seconds: float = 20 * 60,
    every: float = 30,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, str]:
    """``{job: red|green|absent}`` no grupo ATUAL, esperando os jobs terminarem.

    ``wanted``: job → workflows em que ele rodou nos grupos anteriores. Um job está
    decidido quando terminou, ou quando todo run do workflow dele neste grupo
    terminou sem ele (``absent``). Estourou a espera: o que não decidiu é ``absent``.
    """
    deadline = clock() + wait_seconds
    while True:
        runs = fetch(
            f"repos/{REPO}/actions/runs?event=merge_group&branch={urllib.parse.quote(current, safe='')}&per_page=100"
        ).get("workflow_runs", [])
        jobs_by_workflow: dict[str, list[dict]] = {}
        open_workflows: set[str] = set()
        for run in runs:
            if run.get("status") != "completed":
                open_workflows.add(run.get("name"))
            if run.get("name") in set().union(*wanted.values()):
                data = fetch(f"repos/{REPO}/actions/runs/{run['id']}/jobs?per_page=100&filter=latest")
                jobs_by_workflow.setdefault(run.get("name"), []).extend(data.get("jobs", []))
        seen_workflows = {run.get("name") for run in runs}
        out: dict[str, str] = {}
        undecided = False
        for name, workflows in wanted.items():
            jobs = [j for wf in workflows for j in jobs_by_workflow.get(wf, []) if j.get("name") == name]
            done = [j for j in jobs if j.get("status") == "completed"]
            if done and len(done) == len(jobs):
                out[name] = group_outcomes(done).get(name, "absent")
            elif not jobs and workflows <= seen_workflows and not (workflows & open_workflows):
                out[name] = "absent"
            else:
                undecided = True
        if not undecided or clock() >= deadline:
            return {name: out.get(name, "absent") for name in wanted}
        sleep(every)


def gate(
    groups: list[dict],
    current: str,
    jobs_of_run: Callable[[dict], list[dict]],
    gating: Gating | frozenset[str],
    *,
    streak: int = 3,
    max_groups: int = 6,
    now_outcomes: Callable[[dict[str, set[str]]], dict[str, str]],
) -> tuple[list[dict], dict[str, str]]:
    """Consultivos com ``streak`` grupos vermelhos seguidos e o resultado deles AGORA.

    Barra (devolve em ``blocking``) só o que segue vermelho ou ausente no grupo
    atual: o PR que conserta o job passa no próprio grupo, sem ficar preso ao
    vermelho dos anteriores.
    """
    previous = [
        g for g in groups
        if g["key"] != current and all(r.get("status") == "completed" for r in g["runs"])
    ]
    workflows: dict[str, set[str]] = {}
    history, _ = collect(previous, jobs_of_run, gating, streak=streak, max_groups=max_groups, workflows=workflows)
    flags = flagged(history, streak=streak)
    if not flags:
        return [], {}
    now = now_outcomes({f["job"]: workflows.get(f["job"], set()) for f in flags})
    blocking = [f for f in flags if now.get(f["job"]) != "green"]
    return blocking, now


def gate_report(blocking: list[dict], now: dict[str, str], *, streak: int) -> str:
    if not now:
        return f"Nenhum job consultivo vermelho em {streak} grupos seguidos da fila.\n"
    lines = [] if not blocking else [
        "| Job consultivo | Vermelho nos últimos grupos | Primeiro vermelho (PR suspeito) | Neste grupo |",
        "|---|---|---|---|",
    ]
    for f in sorted(blocking, key=lambda f: f["job"]):
        lines.append(f"| {f['job']} | {f['reds']} | {_group_link(f['first_red'])} | {now.get(f['job'])} |")
    passed = sorted(name for name, outcome in now.items() if outcome == "green")
    text = "\n".join(lines) + "\n"
    if passed:
        text += f"\nVoltou a passar neste grupo (a sequência acaba aqui): {', '.join(passed)}.\n"
    if blocking:
        text += (
            f"\n**Este grupo reprova:** job consultivo vermelho em {streak} grupos seguidos e ainda vermelho "
            "(ou ausente) aqui. Conserte o job, ou torne-o obrigatório/consultivo com outro motivo em "
            "`.github/required-status-checks.json` (DEV-2026-098).\n"
        )
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--days", type=int, default=4, help="dias de grupos da fila lidos (padrão 4)")
    parser.add_argument("--streak", type=int, default=3)
    parser.add_argument("--max-groups", type=int, default=40)
    parser.add_argument("--cache", default=".ci-baseline")
    parser.add_argument("--out", default="-", help="arquivo do relatório (padrão: stdout)")
    parser.add_argument("--run-url", default="")
    parser.add_argument(
        "--gate", action="store_true",
        help="modo guarda da fila: lê os grupos anteriores ao --current e reprova (saída 1) consultivo vermelho seguido",
    )
    parser.add_argument("--current", default="", help="branch do grupo atual (gh-readonly-queue/...), só com --gate")
    args = parser.parse_args(argv)
    gating = Gating()

    if args.gate:
        since = (dt.datetime.now(dt.UTC) - dt.timedelta(days=2)).date().isoformat()
        runs, _ = runs_in_window("merge_group", f">={since}")
        groups = queue_groups(runs)
        blocking, now = gate(
            groups, args.current, lambda run: jobs_for_run(Cache(Path(args.cache)), run["id"]), gating,
            streak=args.streak, max_groups=min(args.max_groups, 6),
            now_outcomes=lambda wanted: current_outcomes(args.current, wanted),
        )
        text = gate_report(blocking, now, streak=args.streak)
        sys.stdout.write(text)
        if args.out != "-":
            Path(args.out).write_text(text)
        for f in blocking:
            print(f"::error::{f['job']}: consultivo vermelho em {f['reds']} grupos seguidos e {now.get(f['job'])} neste grupo")
        return 1 if blocking else 0

    cache = Cache(Path(args.cache))
    today = dt.datetime.now(dt.UTC).date()
    runs = [
        run
        for back in range(args.days)
        for run in runs_for_day(cache, "merge_group", today - dt.timedelta(days=back), today)
    ]
    groups = queue_groups(runs)

    history, scanned = collect(
        groups,
        lambda run: jobs_for_run(cache, run["id"]),
        gating,
        streak=args.streak,
        max_groups=args.max_groups,
    )
    flags = flagged(history, streak=args.streak)
    text = report(flags, scanned=scanned, streak=args.streak, run_url=args.run_url)
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).write_text(text)
    print(
        f"{REPO}: {len(groups)} grupos da fila em {args.days} dias, {scanned} lidos; "
        f"{len(flags)} job(s) sinalizado(s).",
        file=sys.stderr,
    )
    return 3 if flags else 0


if __name__ == "__main__":
    raise SystemExit(main())
