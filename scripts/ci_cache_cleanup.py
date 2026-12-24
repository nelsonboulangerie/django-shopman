#!/usr/bin/env python3
"""Política de limpeza do cache do Actions, para a cota não expulsar o `main`.

Medido em 14/12/2026 (#4791): o PR #5117 sozinho tinha 73 caches em
`refs/pull/5117/merge`, 8,6 GB de 10,6 GB em uso. O `surfaces-gate.yml` gravava
um cache npm por app a cada PR; a cota de 10 GB expulsava a chave de Playwright
do `main` e a fila voltava a baixar navegador do zero.

A regra:

* cache de fila morta e de PR fechado sai sempre (o que o workflow já fazia);
* se o total passa de ``--limit-mb``, os caches de PR (aberto ou fechado) saem
  do mais antigo para o mais novo até o total caber em ``--target-mb``;
* `refs/heads/main` e ref de fila viva nunca saem;
* o resto (branch vivo que não é PR) fica, e o workflow avisa se o total ainda
  passa do limite.

O `main` tem teto próprio (#5132). Medido em 14/12/2026, 11h50: o `main` sozinho
tinha 9.272 MB de 10.148 MB, 5.464 MB deles em 104 blobs do buildkit, porque
cada deploy (`deploy-images.yml`, ``mode=max``) grava camadas novas e as velhas
ficam. Antes da regra dos PRs, o `main` perde o que nenhuma leitura usa mais:

* blob do buildkit que nenhum índice mais novo tocou. O export de cada escopo
  toca todo blob que o índice dele cita (medido: no máximo 57 s antes do índice);
  blob com último uso anterior ao índice mais novo do escopo mais atrasado, com
  folga de ``BUILDKIT_MARGIN``, não é citado por índice nenhum. Sem índice no
  `main`, nenhum blob sai;
* chave de conteúdo (hash no fim: npm, pip, codeql) que uma chave mais nova da
  mesma família substituiu e ninguém leu desde então nem nas últimas
  ``STALE_AFTER``. Faltou, o `playwright-cache-main.yml` grava de novo;
* base do overlay do CodeQL (``codeql-overlay-base-database-...-<sha>-<run>-<tentativa>``)
  que uma mais nova do mesmo prefixo substituiu e ninguém leu nos últimos
  ``BUILDKIT_MARGIN``. A ação grava uma por push no `main` (~380 MB por
  linguagem) e restaura pelo prefixo, que devolve só a mais nova: a velha nunca
  mais é lida. Medido em 16/12/2026, 22h35 (#5226): 11 bases, 4.002 MB, só do
  dia; nenhuma lida depois de nascer a seguinte;
* chave npm de lock que o `main` já não tem. A limpeza calcula a chave de hoje
  de cada app (a mesma fórmula do `playwright-cache-main.yml`) e, quando todas já
  estão gravadas, tira as outras `npm-Linux-X64-` que ninguém leu há
  ``BUILDKIT_MARGIN``, sem esperar 24 h. Se falta uma, não tira nenhuma;
* blob do buildkit que ninguém leu desde que nasceu e que nasceu fora da janela
  do índice mais novo de todos os escopos. Um deploy só do ``web`` deixa ~80 MB
  assim, que a regra de cima não alcança enquanto outro escopo não reexporta;
* chave do Playwright e índice do buildkit nunca saem.

A base substituída e lida há menos de ``BUILDKIT_MARGIN`` fica, mas não conta para
o alvo: já tem a saída marcada, e contá-la abria o alerta a cada push no `main`
(#5826).

Se o `main` sozinho ainda passa do alvo, o script sai com código 3 e o workflow
abre a issue "Cache do main passou do alvo da limpeza".

O script só decide; quem apaga é o workflow, para o `gh` e o token ficarem
num lugar só. A saída é uma linha ``<id> <bytes>`` por cache a apagar.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

MAIN_REF = "refs/heads/main"
QUEUE_PREFIX = "refs/heads/gh-readonly-queue/"
PR_PREFIX = "refs/pull/"
MAIN_OVER_TARGET = 3
BUILDKIT_MARGIN = timedelta(minutes=15)
STALE_AFTER = timedelta(hours=24)
NPM_PREFIX = "npm-Linux-X64-"
NEVER_REREAD = timedelta(minutes=1)
_CONTENT_KEY = re.compile(r"^(?P<family>.+?)-?[0-9a-f]{40,64}$")
_CODEQL_OVERLAY_KEY = re.compile(r"^(?P<prefix>codeql-overlay-base-database-.+-)[0-9a-f]{40}-\d+-\d+$")


@dataclass(frozen=True)
class Cache:
    id: int
    ref: str
    size: int
    last_accessed: str
    key: str = ""
    created: str = ""

    @property
    def is_pr(self) -> bool:
        return self.ref.startswith(PR_PREFIX)

    @property
    def is_main(self) -> bool:
        return self.ref == MAIN_REF

    @property
    def is_queue(self) -> bool:
        return self.ref.startswith(QUEUE_PREFIX)


def family(key: str) -> str:
    """Família para o relatório: buildkit, npm, pip, playwright, codeql, ..."""
    if key.startswith(("buildkit-", "index-")):
        return "buildkit"
    if key.startswith("setup-python-"):
        return "pip"
    if key.startswith("node-cache-"):
        return "npm"
    return key.split("-", 1)[0] or "?"


def _when(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None


def npm_keys(surfaces: Path, dirs: list[str]) -> frozenset[str]:
    """Chaves npm de hoje: o ``hashFiles(lock do app, lock do operator-kit)`` do Actions."""
    keys = set()
    for name in dirs:
        digest = hashlib.sha256()
        for app in dict.fromkeys((name, "operator-kit")):
            digest.update(hashlib.sha256((surfaces / app / "package-lock.json").read_bytes()).digest())
        keys.add(NPM_PREFIX + digest.hexdigest())
    return frozenset(keys)


def readable_main(caches: list[Cache]) -> list[Cache]:
    """Caches do `main` com datas legíveis: sem elas, a poda não decide nada sobre eles."""
    return [c for c in caches if c.is_main and _when(c.last_accessed) and _when(c.created)]


def superseded_overlays(caches: list[Cache]) -> list[Cache]:
    """Bases do overlay do CodeQL que já têm uma mais nova do mesmo prefixo."""
    overlays: dict[str, list[Cache]] = defaultdict(list)
    for c in readable_main(caches):
        match = _CODEQL_OVERLAY_KEY.match(c.key)
        if match:
            overlays[match["prefix"]].append(c)
    older: list[Cache] = []
    for members in overlays.values():
        newest = max(members, key=lambda c: (_when(c.created), c.id))
        older += [c for c in members if c is not newest]
    return older


def plan_main(caches: list[Cache], *, now: datetime, live_npm: frozenset[str] = frozenset()) -> list[Cache]:
    """Caches do `main` que nenhuma leitura usa mais (regras no topo do módulo)."""
    main = readable_main(caches)
    prune: list[Cache] = []

    newest_index: dict[str, datetime] = {}
    for c in main:
        if c.key.startswith("index-"):
            group = c.key.split("#", 1)[0]
            newest_index[group] = max(newest_index.get(group, _when(c.created)), _when(c.created))
    if newest_index:
        cutoff = min(newest_index.values()) - BUILDKIT_MARGIN
        windows = [(stamp - BUILDKIT_MARGIN, stamp + NEVER_REREAD) for stamp in newest_index.values()]
        for c in main:
            if not c.key.startswith("buildkit-blob-"):
                continue
            read = _when(c.last_accessed)
            # O export de um escopo lê todo blob que o índice dele cita: nunca relido
            # e nascido fora da janela de todo índice mais novo, nenhum o cita.
            orphan = (
                read - _when(c.created) < NEVER_REREAD
                and read < now - BUILDKIT_MARGIN
                and not any(start <= read <= end for start, end in windows)
            )
            if read < cutoff or orphan:
                prune.append(c)

    # Só com todas as chaves de hoje gravadas: lock recém-mergeado ainda sem
    # cache, ou fórmula que se afastou do workflow, não apaga nada.
    if live_npm and live_npm <= {c.key for c in main}:
        prune += [
            c for c in main
            if c.key.startswith(NPM_PREFIX) and c.key not in live_npm
            and _when(c.last_accessed) < now - BUILDKIT_MARGIN
        ]

    groups: dict[str, list[Cache]] = defaultdict(list)
    for c in main:
        match = _CONTENT_KEY.match(c.key)
        if match and not c.key.startswith(("buildkit-", "index-", "playwright-")):
            groups[match["family"]].append(c)
    for members in groups.values():
        newest = max(_when(c.created) for c in members)
        prune += [
            c for c in members
            if _when(c.last_accessed) < newest - BUILDKIT_MARGIN
            and _when(c.last_accessed) < now - STALE_AFTER
        ]

    prune += [c for c in superseded_overlays(main) if _when(c.last_accessed) < now - BUILDKIT_MARGIN]
    return list(dict.fromkeys(prune))


def _pr_number(ref: str) -> int | None:
    rest = ref[len(PR_PREFIX):]
    number, _, _ = rest.partition("/")
    try:
        return int(number)
    except ValueError:
        return None


def _load_caches(path: Path) -> list[Cache]:
    """Aceita o JSON da API e o JSONL que o ``gh api --paginate --jq`` produz."""
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):
        rows = data.get("actions_caches", [])
    elif isinstance(data, list):
        rows = data
    else:
        rows = []
    caches: list[Cache] = []
    for row in rows:
        try:
            caches.append(
                Cache(
                    id=int(row["id"]),
                    ref=str(row["ref"]),
                    size=int(row.get("size_in_bytes") or 0),
                    last_accessed=str(row.get("last_accessed_at") or ""),
                    key=str(row.get("key") or ""),
                    created=str(row.get("created_at") or ""),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return caches


def _load_refs(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _load_prs(path: Path) -> set[int]:
    return {int(line) for line in _load_refs(path) if line.isdigit()}


def plan_cleanup(
    caches: list[Cache],
    open_prs: set[int],
    live_queue: set[str],
    *,
    limit_bytes: int,
    target_bytes: int,
) -> tuple[list[Cache], int, int, bool]:
    """Devolve ``(a_apagar, bytes_antes, bytes_depois, passou_do_limite)``."""
    before = sum(cache.size for cache in caches)
    delete: list[Cache] = []
    kept: list[Cache] = []

    for cache in caches:
        if cache.is_main:
            kept.append(cache)
            continue
        if cache.is_queue and cache.ref not in live_queue:
            delete.append(cache)
            continue
        if cache.is_pr and (_pr_number(cache.ref) not in open_prs):
            delete.append(cache)
            continue
        kept.append(cache)

    after = sum(cache.size for cache in kept)
    over_limit = before > limit_bytes
    if over_limit and after > target_bytes:
        # PR é cache descartável: o main aquece a chave que a fila lê e o PR
        # volta a baixar se precisar. Nunca tocamos em main ou fila viva.
        candidates = sorted(
            (cache for cache in kept if cache.is_pr),
            key=lambda cache: (cache.last_accessed, cache.id),
        )
        for cache in candidates:
            if after <= target_bytes:
                break
            delete.append(cache)
            after -= cache.size
        kept = [cache for cache in kept if cache not in delete]

    return delete, before, after, over_limit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Decide quais caches do Actions apagar.")
    parser.add_argument("--caches", type=Path, required=True, help="JSON de actions/caches")
    parser.add_argument("--open-prs", type=Path, required=True, help="um número de PR aberto por linha")
    parser.add_argument("--live-queue", type=Path, required=True, help="um ref de fila viva por linha")
    parser.add_argument("--limit-mb", type=int, default=9000)
    parser.add_argument("--target-mb", type=int, default=8000)
    parser.add_argument("--report", type=Path, help="markdown com o `main` por família")
    parser.add_argument("--now", help="ISO 8601; padrão: agora (UTC)")
    parser.add_argument("--surfaces", type=Path, default=Path("surfaces"), help="raiz dos locks npm")
    parser.add_argument("--npm-dirs", nargs="*", default=[], help="apps cujo cache npm o main aquece")
    args = parser.parse_args(argv)

    caches = _load_caches(args.caches)
    now = _when(args.now) if args.now else datetime.now(UTC)
    main_prune = plan_main(caches, now=now, live_npm=npm_keys(args.surfaces, args.npm_dirs))
    main_kept = [c for c in caches if c.is_main and c not in main_prune]
    main_before = sum(c.size for c in caches if c.is_main)
    # O que o `plan_main` já marcou e só espera a margem: fora da conta, mas dito.
    leaving = superseded_overlays(main_kept)
    counted = [c for c in main_kept if c not in leaving]
    main_after = sum(c.size for c in counted)
    leaving_mb = sum(c.size for c in leaving) / 1_000_000
    main_over = main_after > args.target_mb * 1_000_000

    rest = [c for c in caches if c not in main_prune]
    delete, before, after, over_limit = plan_cleanup(
        rest,
        _load_prs(args.open_prs),
        set(_load_refs(args.live_queue)),
        limit_bytes=args.limit_mb * 1_000_000,
        target_bytes=args.target_mb * 1_000_000,
    )
    before += sum(c.size for c in main_prune)
    delete = main_prune + delete
    for cache in sorted(delete, key=lambda cache: cache.id):
        print(f"{cache.id} {cache.size}")
    by_family: dict[str, int] = defaultdict(int)
    for c in counted:
        by_family[family(c.key)] += c.size
    families = ", ".join(f"{name} {size / 1_000_000:.0f} MB" for name, size in sorted(by_family.items(), key=lambda kv: -kv[1]))
    line = (
        f"main: {main_before / 1_000_000:.0f} MB -> {main_after / 1_000_000:.0f} MB "
        f"(alvo {args.target_mb} MB); apagar {len(main_prune)} caches sem uso; {families}; "
        f"de saída, fora da conta: {leaving_mb:.0f} MB"
    )
    print(line + (" [main acima do alvo]" if main_over else ""), file=sys.stderr)
    if args.report and main_over:
        args.report.write_text(
            f"O cache do `main` sozinho está em {main_after / 1_000_000:.0f} MB depois da poda, "
            f"acima do alvo de {args.target_mb} MB da limpeza (#5132).\n\n"
            f"Por família: {families}.\n\n"
            f"De saída, fora da conta: {leaving_mb:.0f} MB de base do CodeQL substituída "
            "(a poda apaga depois de 15 min sem leitura).\n\n"
            "A limpeza só apaga do `main` o que nenhuma leitura usa mais; o resto é cache vivo. "
            "Conserto: achar a família que cresceu e dar teto a quem grava "
            "(`deploy-images.yml` para buildkit, `playwright-cache-main.yml` para npm e Playwright).\n",
            encoding="utf-8",
        )
    print(
        f"cache: {before / 1_000_000:.0f} MB -> {after / 1_000_000:.0f} MB; "
        f"apagar {len(delete)} caches (limite {args.limit_mb} MB, alvo {args.target_mb} MB)"
        + (" [acima do limite]" if over_limit else ""),
        file=sys.stderr,
    )
    return MAIN_OVER_TARGET if main_over else 0


if __name__ == "__main__":
    raise SystemExit(main())
