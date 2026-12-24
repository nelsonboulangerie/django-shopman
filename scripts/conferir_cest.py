#!/usr/bin/env python3
"""Lê a tabela de CEST na página viva do CONFAZ e a publica no branch ``dados/cest``, que o alpha lê.

Roda uma vez por semana numa máquina no Brasil, porque o CONFAZ não aceita conexão do servidor da loja (medido em
24/12/2026). Quem chama é `scripts/conferir_cest.sh`, que cria e remove a worktree temporária do ``origin/main`` onde
este script roda; em qualquer outra árvore, ou numa com arquivo mexido, ele para e diz.

O branch só tem um arquivo, ``cest.json``: a tabela, o ato, o digest e o dia da conferência. Um só, e não a tabela à
parte, porque o GitHub guarda cada arquivo no cache por conta própria e o alpha leria um novo e outro velho. Ele não
vira PR nem entra no ``main``: é dado, e quem decide se ele passa a valer é o ``fiscalman``, com as regras da NCM.
Tabela igual também se publica, porque a data é a prova de que alguém conferiu.

Falhou: grava o motivo no registro local e sai 3 (o lançador grava os outros). Nada é publicado, a data envelhece e a
sonda ``cest_checked`` avisa. Tabela que encolheu mais de 5%, no total ou num anexo, também para: costuma ser página
cortada. Se a norma encolheu mesmo, uma pessoa a lê e roda com ``--aceita-queda "motivo"``. ``--seco`` compara e não
publica.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BRANCH = "dados/cest"
FILE = "cest.json"
SHIPPED = "packages/fiscalman/shopman/fiscalman/data/cest.tsv"
KINDS = {"added": "novo", "removed": "retirado", "changed": "mudado"}
RECORDED_FAILURE = 3  # o 1 é do próprio Python, que morreu sem gravar o motivo


class Stop(Exception):
    """Parou sem publicar nada. O texto é o motivo, que vai ao registro."""


def git(*command: str, cwd: Path, stdin: str | None = None) -> str:
    try:
        done = subprocess.run(["git", *command], cwd=cwd, input=stdin, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Stop(f"git {command[0]}: {error}") from error
    if done.returncode:
        raise Stop(f"git {command[0]} saiu {done.returncode}: {(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout.strip()


def differences(before: list[str], after: list[str]) -> dict[str, list[str]]:
    """Códigos novos, retirados (ou revogados) e mudados (texto, NCM ou vigência), cada um com o texto."""
    def by_code(lines: list[str]) -> dict[str, list[list[str]]]:
        table: dict[str, list[list[str]]] = {}
        for line in lines[1:]:
            table.setdefault(line.split("\t")[0], []).append(line.split("\t"))
        return table

    def ends(rows: list[list[str]]) -> bool:
        return rows[-1][6] == "revoked"

    old, new = by_code(before), by_code(after)
    found: dict[str, list[str]] = {"added": [], "removed": [], "changed": []}
    for code in sorted(old.keys() | new.keys()):
        if old.get(code) == new.get(code):
            continue
        if code not in old:
            found["added"].append(f"{code}: {new[code][-1][7]}")
        elif code not in new or (ends(new[code]) and not ends(old[code])):
            found["removed"].append(f"{code}: {old[code][-1][7]}")
        else:
            was, now = old[code][-1], new[code][-1]
            what = " · ".join(f"{was[i] or 'sem data'} → {now[i] or 'sem data'}" for i in (3, 4, 5, 7) if was[i] != now[i])
            found["changed"].append(f"{code}: {what or 'redações com data'}")
    return {kind: codes for kind, codes in found.items() if codes}


def read(today: date) -> dict:
    """O que a página do CONFAZ diz hoje, no formato do arquivo publicado."""
    from shopman.fiscalman.official_sources import CEST_URL, Suspicious, read_cest, to_tsv

    from shopman.shop.services.fiscal_sources import SourceUnavailable, fetch

    try:
        rows, _, act, _ = read_cest(fetch(CEST_URL).body.decode("utf-8"), today.isoformat())
    except (SourceUnavailable, Suspicious, UnicodeDecodeError) as error:
        raise Stop(str(error)) from error
    table = to_tsv(rows)
    return {"about": "Publicado por scripts/conferir_cest.py; ninguém edita à mão.", "url": CEST_URL, "act": act,
            "checked_on": today.isoformat(), "rows": len(rows), "sha256": hashlib.sha256(table.encode()).hexdigest(),
            "table": table.splitlines()}


def check(repo: Path, today: date, *, dry: bool = False, accept_drop: str = "") -> dict:
    from shopman.fiscalman.official_sources import ANNEXES, Suspicious, check_drop

    if git("status", "--porcelain", cwd=repo):
        raise Stop(f"árvore com arquivo mexido: {repo}")
    if git("rev-parse", "HEAD", cwd=repo) != git("rev-parse", "origin/main", cwd=repo):
        raise Stop(f"esta árvore não é a do origin/main: rode pelo scripts/conferir_cest.sh ({repo})")
    found = read(today)
    parent = ""
    before = (repo / SHIPPED).read_text(encoding="utf-8").splitlines()  # a primeira volta compara com a do pacote
    if git("ls-remote", "origin", f"refs/heads/{BRANCH}", cwd=repo):
        git("fetch", "-q", "origin", f"refs/heads/{BRANCH}", cwd=repo)
        parent = git("rev-parse", "FETCH_HEAD", cwd=repo)
        before = json.loads(git("show", f"{parent}:{FILE}", cwd=repo))["table"]
    if not accept_drop:
        try:
            check_drop("CEST", "\n".join(before), "\n".join(found["table"]), ANNEXES)
        except Suspicious as error:
            raise Stop(str(error)) from error
    changes = differences(before, found["table"])
    result = {"result": "diferente" if changes else "igual", "sha256": found["sha256"], "act": found["act"],
              "differences": changes}
    return result if dry else {**result, "published": publish(repo, found, changes, parent, accept_drop)}


def publish(repo: Path, found: dict, changes: dict, parent: str, accept_drop: str = "") -> str:
    """O commit no branch de dado. Nada passa pela árvore de trabalho, e o push nunca é forçado."""
    text = json.dumps(found, ensure_ascii=False, indent=1) + "\n"  # uma linha por código: o diff do branch se lê
    blob = git("hash-object", "-w", "--stdin", cwd=repo, stdin=text)
    tree = git("mktree", cwd=repo, stdin=f"100644 blob {blob}\t{FILE}\n")
    count = ", ".join(f"{len(codes)} {KINDS[kind]}" for kind, codes in changes.items()) or "tabela igual"
    # O Cloudflare Pages compila todo push de branch; aqui não há site.
    message = "\n".join([f"[CF-Pages-Skip] CEST conferido em {found['checked_on']}: {count}", "",
                         *([f"Queda aceita: {accept_drop}", ""] if accept_drop else []),
                         *(f"{KINDS[kind]} {code}" for kind, codes in changes.items() for code in codes)])
    commit = git("commit-tree", tree, *(("-p", parent) if parent else ()), "-F", "-", cwd=repo, stdin=message)
    git("push", "-q", "origin", f"{commit}:refs/heads/{BRANCH}", cwd=repo)
    return commit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seco", action="store_true", help="compara e diz, sem publicar nada")
    parser.add_argument("--aceita-queda", default="", metavar="MOTIVO", help="publica a tabela menor: diga por quê")
    parser.add_argument("--registro", type=Path, required=True, help="o registro local, uma linha JSON por volta")
    parser.add_argument("--hoje", type=date.fromisoformat, default=date.today(), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        result = check(REPO, args.hoje, dry=args.seco, accept_drop=args.aceita_queda.strip())
    except Stop as error:
        result = {"result": "falhou", "reason": str(error)}
    except Exception as error:  # nenhuma volta termina sem linha no registro
        result = {"result": "falhou", "reason": f"{type(error).__name__}: {error}"}
    line = json.dumps({"at": datetime.now().astimezone().isoformat(timespec="seconds"), **result}, ensure_ascii=False)
    args.registro.parent.mkdir(parents=True, exist_ok=True)
    with args.registro.open("a", encoding="utf-8") as record:
        record.write(line + "\n")
    print(line)
    return RECORDED_FAILURE if result["result"] == "falhou" else 0


if __name__ == "__main__":
    sys.exit(main())
