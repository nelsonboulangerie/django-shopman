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

O script só decide; quem apaga é o workflow, para o `gh` e o token ficarem
num lugar só. A saída é uma linha ``<id> <bytes>`` por cache a apagar.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

MAIN_REF = "refs/heads/main"
QUEUE_PREFIX = "refs/heads/gh-readonly-queue/"
PR_PREFIX = "refs/pull/"


@dataclass(frozen=True)
class Cache:
    id: int
    ref: str
    size: int
    last_accessed: str

    @property
    def is_pr(self) -> bool:
        return self.ref.startswith(PR_PREFIX)

    @property
    def is_main(self) -> bool:
        return self.ref == MAIN_REF

    @property
    def is_queue(self) -> bool:
        return self.ref.startswith(QUEUE_PREFIX)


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
    args = parser.parse_args(argv)

    caches = _load_caches(args.caches)
    delete, before, after, over_limit = plan_cleanup(
        caches,
        _load_prs(args.open_prs),
        set(_load_refs(args.live_queue)),
        limit_bytes=args.limit_mb * 1_000_000,
        target_bytes=args.target_mb * 1_000_000,
    )
    for cache in sorted(delete, key=lambda cache: cache.id):
        print(f"{cache.id} {cache.size}")
    print(
        f"cache: {before / 1_000_000:.0f} MB -> {after / 1_000_000:.0f} MB; "
        f"apagar {len(delete)} caches (limite {args.limit_mb} MB, alvo {args.target_mb} MB)"
        + (" [acima do limite]" if over_limit else ""),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
