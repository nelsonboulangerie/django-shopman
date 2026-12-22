#!/usr/bin/env python3
"""Todo teste pulado no SQLite roda no gate PostgreSQL, ou declara um motivo que não é o banco (#5714).

A fila roda a suíte em SQLite (shards e matriz `Testes`) e o gate de runtime em PostgreSQL. Um teste
que se pula no SQLite e o gate não coleta não roda em CI nenhuma, e o relatório ainda diz verde. A
trava por leitura de código (#5713) persegue as formas de escrever o skip, e sempre sobra outra. Aqui
a conferência é do fato: o plugin `config/skip_ledger.py` anota o que cada rodada SQLite pulou, o gate
anota o que coletou (`SHOPMAN_RUNTIME_COLLECTED_FILE`), e este script cruza as duas listas.

Cada pulado passa se:
- o gate coletou o mesmo nodeid (módulo pulado inteiro: o gate coletou algum teste do arquivo); ou
- está declarado em `scripts/declared-skips.json`, a lista versionada de motivos que não são o banco
  (e da dívida de banco com issue aberta). Ela só encolhe.

Fora disso reprova, com a lista. Artefato que falta, vazio ou ilegível também reprova: nunca passa calado.

    python3 scripts/reconcile_skips.py --ledgers DIR --expect test-cores shop-heavy ... --gate collected.json

`DIR/skips-<nome>/` é o artefato de cada rodada SQLite (um ou mais `ledger-*.json`).
Saída 0: tudo reconciliado; 1: pulado fora do gate sem motivo declarado, ou artefato faltando.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DECLARED = ROOT / "scripts" / "declared-skips.json"


class Unreadable(Exception):
    """Artefato que falta ou não se lê: a conferência não pode dizer verde."""


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Unreadable(f"{path}: {exc}") from exc


def read_ledgers(ledgers_dir: Path, expected: list[str]) -> dict[str, str]:
    """nodeid pulado → motivo, de todas as rodadas esperadas. Rodada sem arquivo legível reprova."""
    skipped: dict[str, str] = {}
    problems = []
    for name in expected:
        folder = ledgers_dir / f"skips-{name}"
        files = sorted(folder.glob("ledger-*.json")) if folder.is_dir() else []
        if not files:
            problems.append(f"skips-{name}: artefato ausente ou sem ledger-*.json em {folder}")
            continue
        reports = 0
        for file in files:
            try:
                data = _load_json(file)
                reports += int(data["reports"])
                for entry in data["skipped"]:
                    skipped[entry["nodeid"]] = entry["reason"]
            except (Unreadable, KeyError, TypeError, ValueError) as exc:
                problems.append(f"skips-{name}: {file.name} ilegível ({exc})")
        if not reports:
            problems.append(f"skips-{name}: a rodada não registrou teste nenhum (o plugin rodou sem suíte?)")
    if problems:
        raise Unreadable("\n".join(problems))
    return skipped


def read_gate(path: Path) -> set[str]:
    data = _load_json(path)
    collected = data.get("collected") if isinstance(data, dict) else None
    if not collected:
        raise Unreadable(f"{path}: o gate PostgreSQL não registrou teste coletado nenhum")
    return set(collected)


def read_declared(path: Path = DECLARED) -> dict[str, str]:
    data = _load_json(path)
    return dict(data["declared"])


def declares(entry: str, nodeid: str) -> bool:
    """A entrada declara o nodeid: ele mesmo, uma parametrização dele, ou (sem `::`) o arquivo inteiro."""
    if "::" not in entry:
        return nodeid == entry or nodeid.startswith(f"{entry}::")
    return nodeid == entry or nodeid.startswith(f"{entry}[")


def reconcile(skipped: dict[str, str], gate: set[str], declared: dict[str, str]) -> tuple[list[str], dict[str, int]]:
    """(pulados sem cobertura nem motivo declarado, quantos pulados cada entrada declarada cobriu)."""
    gate_files = {nodeid.split("::", 1)[0] for nodeid in gate}
    uses = dict.fromkeys(declared, 0)
    orphans = []
    for nodeid in sorted(skipped):
        if nodeid in gate or ("::" not in nodeid and nodeid in gate_files):
            continue
        pattern = next((entry for entry in declared if declares(entry, nodeid)), None)
        if pattern is None:
            orphans.append(nodeid)
        else:
            uses[pattern] += 1
    return orphans, uses


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledgers", type=Path, required=True)
    parser.add_argument("--expect", nargs="+", required=True, help="nomes das rodadas SQLite (artefatos skips-<nome>)")
    parser.add_argument("--gate", type=Path, required=True, help="JSON da coleta do gate PostgreSQL")
    parser.add_argument("--declared", type=Path, default=DECLARED)
    args = parser.parse_args(argv)

    try:
        skipped = read_ledgers(args.ledgers, args.expect)
        gate = read_gate(args.gate)
        declared = read_declared(args.declared)
    except (Unreadable, KeyError, TypeError) as exc:
        print(f"Reconciliação de skips REPROVADA: não consegui ler o que preciso.\n{exc}", file=sys.stderr)
        return 1

    orphans, uses = reconcile(skipped, gate, declared)
    covered = len(skipped) - len(orphans) - sum(uses.values())
    print(
        f"{len(skipped)} pulado(s) no SQLite em {len(args.expect)} rodada(s); {covered} coletado(s) no gate PostgreSQL "
        f"({len(gate)} testes), {sum(uses.values())} com motivo declarado, {len(orphans)} fora."
    )
    for pattern, count in uses.items():
        if not count:
            print(
                f"aviso: a entrada declarada '{pattern}' não casou nenhum pulado nesta rodada; se o skip sumiu, tire a linha"
            )
    if orphans:
        print(
            "\nReconciliação de skips REPROVADA: estes testes pularam no SQLite e o gate PostgreSQL não os coletou, "
            "então não rodam em CI nenhuma. Se o motivo é o banco, use `@requires_postgres` e liste o arquivo em "
            "DEFAULT_RUNTIME_TEST_PATHS (scripts/run_runtime_tests.py); se não é, declare o motivo em "
            "scripts/declared-skips.json:",
            file=sys.stderr,
        )
        for nodeid in orphans:
            print(f"- {nodeid}: {skipped[nodeid]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
