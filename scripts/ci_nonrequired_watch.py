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
import json
import re
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ci_baseline import REPO, Cache, jobs_for_run, runs_for_day, ts  # noqa: E402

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
    required: frozenset[str],
    *,
    streak: int = 3,
    max_groups: int = 40,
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
    workflow_of: dict[str, set[str]] = {}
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--days", type=int, default=4, help="dias de grupos da fila lidos (padrão 4)")
    parser.add_argument("--streak", type=int, default=3)
    parser.add_argument("--max-groups", type=int, default=40)
    parser.add_argument("--cache", default=".ci-baseline")
    parser.add_argument("--out", default="-", help="arquivo do relatório (padrão: stdout)")
    parser.add_argument("--run-url", default="")
    args = parser.parse_args(argv)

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
        required_contexts(),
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
