#!/usr/bin/env python3
"""Todo teste pulado no SQLite roda no gate PostgreSQL, ou declara um motivo que não é o banco (#5714).

Cruza o que cada rodada SQLite pulou (`config/skip_ledger.py`, artefatos `DIR/skips-<nome>/ledger-*.json`) com o
que o gate coletou (`--gate`). Pulado fora do gate (módulo pulado: nenhum teste do arquivo) e fora de
`scripts/declared-skips.json` reprova com a lista; artefato ausente, vazio ou ilegível também: nunca passa calado.

A mesma lei na fonte, em segundos, no PR e no `check-fast` (`--source RAIZ`, DEV-2026-1800): lê os arquivos de teste e
reprova o que pula pelo banco fora do marcador da casa (`requires_postgres`) ou fora do gate. A lista é a do gate
(`DEFAULT_RUNTIME_TEST_PATHS`) e a dívida, a do `declared-skips.json`. O que a leitura não alcança a fila ainda confere.
"""

from __future__ import annotations

import argparse
import ast
import json
import operator
import os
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


MARKER = "requires_postgres"
DB_DEBT = "DÍVIDA DE BANCO"
NOT_PROJECT = {".git", ".venv", "node_modules", "build", "dist", ".claude", ".codex", ".revisor", "__pycache__"}
COMPARE = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Is: operator.eq, ast.IsNot: operator.ne,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}  # fmt: skip
UNKNOWN = object()


def on_sqlite(node: ast.AST, names: dict[str, ast.AST], seen: frozenset[str] = frozenset()):
    """(o valor da expressão quando o banco é SQLite, ou UNKNOWN; se ela olha o banco).

    Sabe `connection.vendor`, o `ENGINE` das settings e o `DATABASE_URL`, os nomes que guardam um deles, comparação,
    `and`/`or`/`not` e `startswith`. O resto é UNKNOWN, e quem chama conta o desconhecido como pulo."""

    def sub(child: ast.AST):
        return on_sqlite(child, names, seen)

    if isinstance(node, ast.Constant):
        return node.value, False
    if isinstance(node, ast.Name) and node.id in names and node.id not in seen:
        return on_sqlite(names[node.id], names, seen | {node.id})
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        parts = [sub(e) for e in node.elts]
        values = [v for v, _ in parts]
        return (UNKNOWN if UNKNOWN in values else tuple(values)), any(db for _, db in parts)
    if isinstance(node, ast.Attribute) and node.attr == "vendor":
        return "sqlite", True
    if isinstance(node, ast.Attribute) and node.attr == "features":
        return UNKNOWN, True
    if isinstance(node, (ast.Subscript, ast.Call)):
        texts = {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        method = node.func if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) else None
        if method and method.attr in ("startswith", "endswith", "lower"):
            (value, db), args = sub(method.value), [sub(a)[0] for a in node.args]
            known = isinstance(value, str) and UNKNOWN not in args
            return (getattr(value, method.attr)(*args) if known else UNKNOWN), db
        if "ENGINE" in texts:
            return "django.db.backends.sqlite3", True
        if "DATABASE_URL" in texts:
            return "sqlite:///db.sqlite3", True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        value, db = sub(node.operand)
        return (UNKNOWN if value is UNKNOWN else not value), db
    if isinstance(node, ast.BoolOp):
        parts = [sub(v) for v in node.values]
        values, db = [v for v, _ in parts], any(d for _, d in parts)
        decides = isinstance(node.op, ast.Or)  # um verdadeiro decide o `or`; um falso, o `and`
        if any(v is not UNKNOWN and bool(v) is decides for v in values):
            return decides, db
        return (UNKNOWN if UNKNOWN in values else not decides), db
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        (left, db_left), (right, db_right) = sub(node.left), sub(node.comparators[0])
        compare = COMPARE.get(type(node.ops[0]))
        try:
            known = compare and left is not UNKNOWN and right is not UNKNOWN
            return (compare(left, right) if known else UNKNOWN), db_left or db_right
        except TypeError:
            return UNKNOWN, db_left or db_right
    return UNKNOWN, any(sub(child)[1] for child in ast.iter_child_nodes(node) if isinstance(child, ast.expr))


def _called(node: ast.AST) -> str:
    func = node.func if isinstance(node, ast.Call) else node
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def database_skips(tree: ast.Module) -> list[tuple[int, str, bool]]:
    """(linha, `Classe::teste`, é o marcador da casa) de cada pulo que acontece porque o banco é SQLite."""
    names: dict[str, ast.AST] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            names[node.targets[0].id] = node.value
    house = {id(n.value) for n in tree.body if isinstance(n, ast.Assign) and _target(n) == MARKER}
    found: list[tuple[int, str, bool]] = []

    def because_of_the_database(*conditions: ast.AST) -> bool:
        parts = [on_sqlite(c, names) for c in conditions]
        return any(db for _, db in parts) and all(value is UNKNOWN or value for value, _ in parts)

    def visit(node: ast.AST, where: tuple[str, ...], ifs: tuple[ast.AST, ...]) -> None:
        call = _called(node) if isinstance(node, ast.Call) else ""
        raises = isinstance(node, ast.Raise) and node.exc is not None and _called(node.exc) == "SkipTest"
        skips = False
        if call in ("skipif", "skipIf", "skipUnless"):
            conditions = [k.value for k in node.keywords if k.arg == "condition"] or list(node.args[:1])
            if call == "skipUnless":
                conditions = [ast.UnaryOp(ast.Not(), c) for c in conditions]
            skips = bool(conditions) and because_of_the_database(*conditions)
        elif call in ("skipUnlessDBFeature", "skipIfDBFeature", "skipUnlessAnyDBFeature"):
            skips = True
        elif call in ("skip", "skipTest") or raises:
            skips = bool(ifs) and because_of_the_database(*ifs)
        if skips:
            found.append((node.lineno, "::".join(where), id(node) in house))
        if isinstance(node, (ast.If, ast.IfExp)):
            for field, condition in (("body", node.test), ("orelse", ast.UnaryOp(ast.Not(), node.test))):
                block = getattr(node, field)
                for child in block if isinstance(block, list) else [block]:
                    visit(child, where, (*ifs, condition))
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            where = (*where, node.name)  # o decorador também é do teste que ele pula
        for child in ast.iter_child_nodes(node):
            visit(child, where, ifs)

    visit(tree, (), ())
    return found


def _target(node: ast.Assign) -> str:
    return getattr(node.targets[0], "id", "")


def uses_marker(tree: ast.Module) -> bool:
    """O arquivo define, importa ou aplica o marcador da casa."""
    return any(
        MARKER in (getattr(n, "id", ""), getattr(n, "attr", "")) or (isinstance(n, ast.alias) and n.name == MARKER)
        for n in ast.walk(tree)
    )


def gate_paths(root: Path) -> set[str]:
    """`DEFAULT_RUNTIME_TEST_PATHS` do checkout, lida sem importar."""
    path = root / "scripts" / "run_runtime_tests.py"
    try:
        body = ast.parse(path.read_text(encoding="utf-8")).body
        [value] = [n.value for n in body if isinstance(n, ast.Assign) and _target(n) == "DEFAULT_RUNTIME_TEST_PATHS"]
        return set(ast.literal_eval(value))
    except (OSError, SyntaxError, ValueError) as exc:
        raise Unreadable(f"{path}: não li DEFAULT_RUNTIME_TEST_PATHS ({exc})") from exc


def suite_files(root: Path) -> list[Path]:
    """Os `.py` de teste do projeto: `test_*.py`, `conftest.py` e as auxiliares das pastas `tests`."""
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in NOT_PROJECT]
        inside = "tests" in Path(folder).relative_to(root).parts
        names = [f for f in files if f.endswith(".py") and (inside or f.startswith(("test_", "conftest")))]
        found += [Path(folder) / f for f in names]
    return sorted(found)


def source_problems(root: Path, declared: dict[str, str]) -> list[str]:
    """O que pula pelo banco fora do marcador da casa ou fora da lista do gate, uma linha por conserto."""
    gate = gate_paths(root)
    debt = [entry for entry, reason in declared.items() if reason.startswith(DB_DEBT)]
    problems = []
    for path in suite_files(root):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "skip" not in text.lower() and MARKER not in text:
            continue
        rel = path.relative_to(root).as_posix()
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            problems.append(f"{rel}: não consegui ler ({exc})")
            continue
        skips = [s for s in database_skips(tree) if not any(declares(entry, f"{rel}::{s[1]}") for entry in debt)]
        problems += [
            f"{rel}:{line}: pula pelo banco sem o marcador da casa; escreva `{MARKER} = pytest.mark.skipif(...)` no "
            f"módulo e use `@{MARKER}`"
            for line, _where, house in skips
            if not house
        ]
        if path.name.startswith("test_") and rel not in gate and (skips or uses_marker(tree)):
            problems.append(
                f"{rel}: só roda no PostgreSQL e não está no gate, então não roda em CI nenhuma; acrescente a "
                "DEFAULT_RUNTIME_TEST_PATHS (scripts/run_runtime_tests.py)"
            )
    return problems


def check_source(root: Path, declared_file: Path) -> int:
    try:
        problems = source_problems(root, dict(_load(declared_file)["declared"]))
    except (Unreadable, KeyError, TypeError, ValueError) as exc:
        print(f"Pulo por banco na fonte REPROVADO: não consegui ler o que preciso.\n{exc}", file=sys.stderr)
        return 1
    if problems:
        print("Pulo por banco na fonte REPROVADO:", *(f"- {p}" for p in problems), sep="\n", file=sys.stderr)
        return 1
    print("Pulo por banco na fonte: todo teste que pula no SQLite usa o marcador da casa e está no gate PostgreSQL.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, metavar="RAIZ", help="só lê o código dos testes deste checkout")
    parser.add_argument("--ledgers", type=Path)
    parser.add_argument("--expect", nargs="+", help="rodadas SQLite (artefatos skips-<nome>)")
    parser.add_argument("--gate", type=Path, nargs="+", help="JSON da coleta de cada shard do gate PostgreSQL")
    parser.add_argument("--declared", type=Path, default=DECLARED)
    args = parser.parse_args(argv)
    if args.source:
        return check_source(args.source, args.declared)
    if not (args.ledgers and args.expect and args.gate):
        parser.error("--ledgers, --expect e --gate são obrigatórios sem --source")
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
