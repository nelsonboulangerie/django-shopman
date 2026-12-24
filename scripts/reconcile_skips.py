#!/usr/bin/env python3
"""Todo teste pulado no SQLite roda no gate PostgreSQL, ou declara um motivo que não é o banco (#5714).

Cruza o que cada rodada SQLite pulou (`config/skip_ledger.py`, artefatos `DIR/skips-<nome>/ledger-*.json`) com o
que o gate coletou (`--gate`). Pulado fora do gate (módulo pulado: nenhum teste do arquivo) e fora de
`scripts/declared-skips.json` reprova com a lista; artefato ausente, vazio ou ilegível também: nunca passa calado.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DECLARED = Path(__file__).resolve().parent / "declared-skips.json"


class Unreadable(Exception):
    """Artefato que falta ou não se lê: a conferência não pode dizer verde."""


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Unreadable(f"{path}: {exc}") from exc


def read_ledgers(ledgers_dir: Path, expected: list[str]) -> dict[str, str]:
    """nodeid pulado → motivo, de todas as rodadas esperadas."""
    skipped, problems = {}, []
    for name in expected:
        folder = ledgers_dir / f"skips-{name}"
        files = sorted(folder.glob("ledger-*.json"))
        if not files:
            problems.append(
                f"artefato skips-{name} ausente: nenhum {folder}/ledger-*.json (o passo que o publica rodou?)"
            )
        reports = 0
        for file in files:
            try:
                data = _load(file)
                reports += int(data["reports"])
                skipped.update({entry["nodeid"]: entry["reason"] for entry in data["skipped"]})
            except (Unreadable, KeyError, TypeError, ValueError) as exc:
                problems.append(f"skips-{name}: {file.name} ilegível ({exc})")
        if files and not reports:
            problems.append(f"skips-{name}: a rodada não registrou teste nenhum")
    if problems:
        raise Unreadable("\n".join(problems))
    return skipped


def read_gate(path: Path) -> set[str]:
    try:
        data = _load(path)
    except Unreadable as exc:
        raise Unreadable(
            f"artefato runtime-collected (coleta do gate PostgreSQL) ausente ou ilegível em {exc}"
        ) from exc
    if not isinstance(data, dict) or not data.get("collected"):
        raise Unreadable(f"{path}: o gate PostgreSQL não registrou teste coletado nenhum")
    return set(data["collected"])


def declares(entry: str, nodeid: str) -> bool:
    """A entrada declara o nodeid: ele mesmo, uma parametrização dele, ou (sem `::`) o arquivo inteiro."""
    return nodeid == entry or nodeid.startswith(f"{entry}[" if "::" in entry else f"{entry}::")


def reconcile(skipped: dict[str, str], gate: set[str], declared: dict[str, str]) -> tuple[list[str], dict[str, int]]:
    """(pulados sem cobertura nem motivo declarado, quantos pulados cada entrada declarada cobriu)."""
    gate_files = {nodeid.split("::", 1)[0] for nodeid in gate}
    uses, orphans = dict.fromkeys(declared, 0), []
    for nodeid in sorted(skipped):
        if nodeid in gate or ("::" not in nodeid and nodeid in gate_files):
            continue
        entry = next((e for e in declared if declares(e, nodeid)), None)
        if entry is None:
            orphans.append(nodeid)
        else:
            uses[entry] += 1
    return orphans, uses


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledgers", type=Path, required=True)
    parser.add_argument("--expect", nargs="+", required=True, help="rodadas SQLite (artefatos skips-<nome>)")
    parser.add_argument("--gate", type=Path, nargs="+", required=True, help="JSON da coleta de cada shard do gate PostgreSQL")
    parser.add_argument("--declared", type=Path, default=DECLARED)
    args = parser.parse_args(argv)
    try:
        skipped = read_ledgers(args.ledgers, args.expect)
        gate = set().union(*(read_gate(path) for path in args.gate))
        declared = dict(_load(args.declared)["declared"])
    except (Unreadable, KeyError, TypeError, ValueError) as exc:
        print(f"Reconciliação de skips REPROVADA: não consegui ler o que preciso.\n{exc}", file=sys.stderr)
        return 1

    orphans, uses = reconcile(skipped, gate, declared)
    by_reason = sum(uses.values())
    print(
        f"{len(skipped)} pulado(s) no SQLite em {len(args.expect)} rodada(s); "
        f"{len(skipped) - len(orphans) - by_reason} coletado(s) no gate PostgreSQL ({len(gate)} testes), "
        f"{by_reason} com motivo declarado, {len(orphans)} fora."
    )
    for entry in (e for e, count in uses.items() if not count):
        print(f"aviso: a entrada declarada '{entry}' não cobriu nenhum pulado; se o skip sumiu, tire a linha")
    if orphans:
        print(
            "\nReconciliação de skips REPROVADA: estes testes pularam no SQLite e o gate PostgreSQL não os coletou, "
            "então não rodam em CI nenhuma. Se o motivo é o banco, use `@requires_postgres` e liste o arquivo em "
            "DEFAULT_RUNTIME_TEST_PATHS (scripts/run_runtime_tests.py); se não é, declare em scripts/declared-skips.json:",
            file=sys.stderr,
        )
        for nodeid in orphans:
            print(f"- {nodeid}: {skipped[nodeid]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
