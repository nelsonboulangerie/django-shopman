#!/usr/bin/env python3
"""O que mudou nas tabelas oficiais de CEST e NCM, e se a rotina que as acompanha está viva (DEV-2026-1605).

    python3 scripts/fiscal_tables_watch.py summary --before <dir> [--out corpo.md]   # o corpo do PR da rotina
    python3 scripts/fiscal_tables_watch.py health                                    # a vigia diária

`summary` compara as tabelas de antes com as do repositório: códigos que entraram, saíram, foram revogados ou
mudaram, com a vigência, e onde o cadastro da casa (`config/management/commands`) usa um deles.

`health` olha a última rodada do `fiscal-tables-refresh.yml` no main. Vermelha, ou sem rodada verde há mais de
`MAX_SILENCE` dias: mantém UMA issue aberta, dizendo o motivo. Verde e recente: fecha. O GitHub atrasa e pula
rodada agendada sem avisar; por isso quem confere é outra rotina, a `ci-time-watch.yml`, que roda todo dia.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from issue_aberta import criar_issue, gh_cli, issue_aberta

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "packages/fiscalman/shopman/fiscalman/data"
HOUSE = "config/management/commands/*.py"  # a Mercearia (GROCERY), o CEST por NCM da casa e o seed
WORKFLOW = "fiscal-tables-refresh.yml"
TITLE = "Tabelas fiscais (CEST e NCM): a rotina semanal não conferiu"
LABEL = "alerta"
MAX_SILENCE = 10  # dias: a rotina é semanal, e o GitHub pode atrasar uma rodada
MAX_LISTED = 60


# ── o que mudou ──
def load(path: Path) -> dict[str, list[dict[str, str]]]:
    header, *lines = path.read_text(encoding="utf-8").splitlines()
    table: dict[str, list[dict[str, str]]] = {}
    for line in lines:
        row = dict(zip(header.split("\t"), line.split("\t"), strict=True))
        table.setdefault(line.split("\t")[0], []).append(row)
    return table


def _br(iso: str) -> str:
    return "/".join(reversed(iso.split("-")))


def _text(row: dict[str, str]) -> str:
    span = [f"a partir de {_br(row['valid_from'])}"] if row["valid_from"] else []
    span += [f"até {_br(row['valid_until'])}"] if row["valid_until"] else []
    ncm = f" (NCM {row['ncm']})" if row.get("annex") and row["ncm"] else ""
    revoked = "REVOGADO, era " if row.get("status") == "revoked" else ""
    return f'{revoked}"{row["description"]}"{ncm}' + (f", {' '.join(span)}" if span else "")


def compare(before: dict, after: dict) -> dict[str, dict[str, str]]:
    """`{seção: {código: linha do resumo}}`. Código com a mesma redação e as mesmas datas não aparece."""
    found: dict[str, dict[str, str]] = {"Entraram": {}, "Saíram": {}, "Revogados": {}, "Mudaram": {}}
    for code in sorted(before.keys() | after.keys()):
        old, new = before.get(code, []), after.get(code, [])
        if old == new:
            continue
        now = "; ".join(map(_text, new))
        if not old:
            found["Entraram"][code] = now
        elif not new:
            found["Saíram"][code] = f"era {'; '.join(map(_text, old))}"
        elif any(r.get("status") == "revoked" for r in new) and all(r.get("status") != "revoked" for r in old):
            found["Revogados"][code] = now
        else:
            found["Mudaram"][code] = f"antes {'; '.join(map(_text, old))}. Agora {now}"
    return found


def house_uses(codes: set[str], root: Path = ROOT) -> dict[str, list[str]]:
    """Onde o cadastro da casa escreve um destes códigos: `{código: ["SKU (arquivo, linha N)"]}`."""
    uses: dict[str, list[str]] = {}
    for path in sorted(root.glob(HOUSE)):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant)]
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in codes:
                owner = next((c.args[0].value for c in calls if any(a is node for a in c.args)
                              or any(k.value is node for k in c.keywords)), "")
                sku = f"`{owner}` " if isinstance(owner, str) and owner and owner != node.value else ""
                uses.setdefault(node.value, []).append(f"{sku}({path.name}, linha {node.lineno})")
    return uses


def summary(before: Path, after: Path = DATA_DIR, root: Path = ROOT) -> str:
    """O corpo do PR da rotina, ou vazio se nada mudou."""
    sections, touched = [], set()
    sources = json.loads((after / "sources.json").read_text(encoding="utf-8"))
    for name in ("cest", "ncm"):
        found = compare(load(before / f"{name}.tsv"), load(after / f"{name}.tsv"))
        for title, items in found.items():
            if not items:
                continue
            touched |= set(items) if title != "Entraram" else set()
            lines = [f"- **{code}**: {text}" for code, text in items.items()]
            rest = [f"- e mais {len(lines) - MAX_LISTED}: veja `{name}.tsv` no diff."] if len(lines) > MAX_LISTED else []
            sections += [f"### {name.upper()}: {title.lower()} ({len(items)})", *lines[:MAX_LISTED], *rest, ""]
    if not sections:
        return ""
    uses = house_uses(touched, root)
    house = [f"- **{code}**: {', '.join(places)}" for code, places in sorted(uses.items())]
    return "\n".join([
        "Compromisso: DEV-2026-1605",
        "",
        "A rotina semanal achou mudança nas tabelas oficiais e gravou o dado novo. **Este PR não se enfileira "
        "sozinho:** alguém lê o resumo e decide.",
        "",
        *(f"- {s['norm']}: {s['act']}. Lido em {_br(s['read_on'])}: {s['url']}" for s in sources.values()),
        "",
        "## O que mudou",
        *sections,
        "## O que atinge a casa",
        *(house or ["Nenhum código que saiu, foi revogado ou mudou está no cadastro da casa (Mercearia e seed)."]),
        "",
        "No sistema vivo, o painel do produto no Catálogo passa a avisar depois do merge: código revogado, fora da "
        "tabela, fora da vigência ou incompatível com o NCM. Mudança só de texto não gera aviso: confira aqui.",
        "",
        "Vigência futura não vale antes da data: as duas redações ficam na tabela, e o sistema usa a do dia.",
        "",
        "## Para enfileirar",
        "PR aberto por workflow nasce sem checks. Abra o compromisso e a ficha de trilho rápido deste PR neste "
        "branch: o push de uma pessoa destrava os checks.",
        "",
        "## Camada",
        "Camada: dado do `packages/fiscalman`, gerado por `scripts/fiscal_tables.py`.",
        "A base já resolve: o leitor escolhe a redação pelo dia; nenhum código muda.",
        "Por que não é remendo: o arquivo é o que a fonte oficial publica, sem edição à mão.",
        "",
        "## Ficou de fora",
        "nada",
        "",
    ])


# ── a rotina está viva? ──
def diagnose(runs: list[dict], now: datetime) -> str:
    """O motivo de abrir a issue, ou vazio se a última rodada concluída está verde e é recente."""
    done = [run for run in runs if run["conclusion"] not in ("", None, "cancelled", "skipped")]
    green = next((run for run in done if run["conclusion"] == "success"), None)
    since = f"A última conferência que deu certo foi em {green['createdAt'][:10]}." if green else "Nenhuma deu certo ainda."
    if done and done[0]["conclusion"] != "success":
        return f"A última rodada falhou: {done[0]['url']}. O motivo está no resumo dela. {since}"
    if not green or (now - datetime.fromisoformat(green["createdAt"])).days > MAX_SILENCE:
        return f"A rotina parou de rodar: nenhuma rodada verde nos últimos {MAX_SILENCE} dias. {since}"
    return ""


def issue_body(problem: str) -> str:
    return "\n".join([
        problem, "",
        "O sistema segue com a última tabela boa, e a venda e a nota não param. O risco é um código revogado ou novo "
        "passar sem aviso.", "",
        f"Conferir à mão: `gh workflow run {WORKFLOW}`. Fonte fora do ar: espere e rode de novo. Página em formato "
        "novo: o erro diz a linha, e quem muda é `scripts/fiscal_tables.py`.", "",
        "Esta issue fecha sozinha quando uma rodada voltar ao verde. DEV-2026-1605."])


def health(gh, now: datetime, run_url: str = "", assignee: str = "") -> str:
    runs = json.loads(gh("run", "list", "--workflow", WORKFLOW, "--branch", "main", "--limit", "20", "--json",
                         "conclusion,createdAt,url") or "[]")
    problem, issue = diagnose(runs, now), issue_aberta(gh, TITLE, "body")
    if not problem and not issue:
        return "a rotina conferiu e está em dia"
    if not problem:
        gh("issue", "comment", str(issue["number"]), "--body", f"A rotina voltou a conferir as tabelas. Fechando. {run_url}")
        gh("issue", "close", str(issue["number"]))
        return f"issue #{issue['number']} fechada"
    body = issue_body(problem)
    if issue is None:
        criar_issue(gh, TITLE, LABEL, body, assignee)
        return "issue aberta"
    if issue["body"].strip() != body:
        gh("issue", "edit", str(issue["number"]), "--body", body)
        return f"issue #{issue['number']} atualizada"
    return f"issue #{issue['number']} segue aberta"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    diff = commands.add_parser("summary")
    diff.add_argument("--before", type=Path, required=True)
    diff.add_argument("--out", type=Path)
    commands.add_parser("health")
    args = parser.parse_args(argv)
    if args.command == "health":
        print(health(gh_cli, datetime.now(UTC), os.environ.get("RUN_URL", ""), os.environ.get("ASSIGNEE", "")))
        return 0
    text = summary(args.before)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text or "Nada mudou.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
