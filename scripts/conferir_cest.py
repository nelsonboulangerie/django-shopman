#!/usr/bin/env python3
"""Confere a tabela de CEST do pacote com a página viva do CONFAZ; se ela mudou, abre um PR com a diferença.

Roda uma vez por semana numa máquina no Brasil, porque o CONFAZ não aceita conexão do servidor da loja (medido em
24/12/2026). Uma tarefa agendada própria chama, sem opção nenhuma:

    <checkout principal>/.venv/bin/python <checkout principal>/scripts/conferir_cest.py

- Igual: grava a conferência no registro local. Se a data publicada (``checked_on``) já tem 30 dias, abre um PR que
  só troca essa data: é ela que o alpha lê, e a sonda ``cest_checked`` avisa quando passa de 45 dias.
- Diferente: abre um PR com o dado regenerado e a lista de códigos novos, retirados e mudados.
- Falhou: grava o motivo no registro e sai 1. Nada é publicado.

Limites: trabalha numa worktree temporária do ``origin/main``, que ele cria e remove; toca só ``cest.tsv`` e
``sources.json``; nunca enfileira nem faz merge; com um PR ``cest/`` aberto, não abre outro; se esta cópia do script
não é a do ``origin/main`` (checkout atrasado ou arquivo editado), para e diz. ``--seco`` compara e não publica.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = "scripts/conferir_cest.py"
DATA = "packages/fiscalman/shopman/fiscalman/data"
MAY_TOUCH = {f"{DATA}/cest.tsv", f"{DATA}/sources.json"}
BRANCH = "cest/"
#: A frente permanente dos PRs de dado (aberta pelo Chefe): o gate do corpo cobra uma.
FRENTE = "DEV-2026-1621"
REPUBLISH_AFTER = timedelta(days=30)
RECORD = REPO.parent / ".chefe-trabalho/conferencia-cest/registro.jsonl"
LISTED = 60  # códigos por lista no corpo do PR; o resto está no diff


class Stop(Exception):
    """Parou sem publicar nada. O texto é o motivo, que vai ao registro."""


def run(*command: str, cwd: Path, env: dict | None = None) -> str:
    try:
        done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Stop(f"{' '.join(command[:3])}: {error}") from error
    if done.returncode:
        raise Stop(f"{' '.join(command[:3])} saiu {done.returncode}: {(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout


# ── dentro da worktree temporária, com o código do origin/main ──
def differences(before: str, after: str) -> dict[str, list[str]]:
    """Códigos novos, retirados (ou revogados) e mudados (texto, NCM ou vigência), cada um com o texto."""
    def by_code(tsv: str) -> dict[str, list[list[str]]]:
        table: dict[str, list[list[str]]] = {}
        for line in tsv.splitlines()[1:]:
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
    return found


def compare(today: date) -> dict:
    """Baixa a página, regera a tabela no lugar e diz o que mudou. Só escreve os arquivos de `MAY_TOUCH`."""
    import build_fiscal_tables as builder
    from shopman.fiscalman.official_sources import CEST_URL, Suspicious

    from shopman.shop.services.fiscal_sources import SourceUnavailable, fetch

    table, manifest = builder.DATA_DIR / "cest.tsv", builder.DATA_DIR / "sources.json"
    before = table.read_text(encoding="utf-8")
    try:
        with contextlib.redirect_stdout(sys.stderr):
            changed = builder.generate(fetch(CEST_URL).body.decode("utf-8"), None, today, builder.DATA_DIR)["cest"]
    except (SourceUnavailable, Suspicious, UnicodeDecodeError) as error:
        return {"failed": str(error)}
    sources = json.loads(manifest.read_text(encoding="utf-8"))
    source = sources["cest"]
    if not changed and today - date.fromisoformat(source.get("checked_on") or source["read_on"]) >= REPUBLISH_AFTER:
        source["checked_on"] = today.isoformat()
        manifest.write_text(json.dumps(sources, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"sha256": source["sha256"], "act": source["act"],
            "differences": differences(before, table.read_text(encoding="utf-8")) if changed else {}}


# ── no checkout que chamou ──
def pull_request(found: dict, today: date) -> tuple[str, str]:
    day = f"{today:%d/%m/%Y}"
    lines = [f"Compromisso: {FRENTE}", "Tarefa: 1", "", "Origem do defeito: externo", ""]
    if found["differences"]:
        title = f"data(fiscal): a tabela oficial de CEST mudou, conferida em {day} ({FRENTE})"
        lines += [f"O CONFAZ mudou a tabela de CEST (Conv. ICMS 142/2018). Última alteração: {found['act']}.", "",
                  "Código retirado ou mudado pode estar em produto da casa: confira antes do merge."]
        for key, name in (("added", "Novos"), ("removed", "Retirados ou revogados"), ("changed", "Mudados")):
            codes = found["differences"][key]
            lines += ["", f"**{name} ({len(codes)})**", *(f"- {code}" for code in codes[:LISTED])]
            if len(codes) > LISTED:
                lines.append(f"- e mais {len(codes) - LISTED}, no diff.")
    else:
        title = f"data(fiscal): tabela de CEST conferida com o CONFAZ em {day} ({FRENTE})"
        lines += [f"A tabela de CEST do pacote está igual à página do CONFAZ em {day}. Este PR só troca a data da "
                  "conferência, que o alpha lê para saber que ela está em dia."]
    lines += ["", f"Digest da tabela: `{found['sha256']}`. Aberto por `{SCRIPT}`; ninguém edita o dado à mão.", "",
              "## Camada", "Camada: `packages/fiscalman`, o dado oficial que vem no pacote.",
              "A base já resolve: o gerador lê a página e recusa o que não sabe ler; o aceite confere o digest.",
              "Por que não é remendo: o dado é o da fonte, regerado inteiro.", "", "## Ficou de fora", "nada", ""]
    return title, "\n".join(lines)


def check(repo: Path, today: date, *, dry: bool = False) -> dict:
    run("git", "fetch", "origin", "main", cwd=repo)
    if run("git", "show", f"origin/main:{SCRIPT}", cwd=repo) != (repo / SCRIPT).read_text(encoding="utf-8"):
        raise Stop(f"esta cópia de {SCRIPT} não é a do origin/main: atualize o checkout ({repo})")
    copy = repo / ".claude/worktrees" / f"conferir-cest-{today.isoformat()}"
    if copy.exists():  # sobra de uma volta que morreu no meio; o nome é só dele
        run("git", "worktree", "remove", "--force", str(copy), cwd=repo)
    run("git", "worktree", "add", "--detach", str(copy), "origin/main", cwd=repo)
    try:
        path = run("make", "-s", "--no-print-directory", "pythonpath", cwd=copy).strip().splitlines()[-1]
        found = json.loads(run(sys.executable, SCRIPT, "--na-copia", "--hoje", today.isoformat(), cwd=copy,
                               env={**os.environ, "PYTHONPATH": path}).splitlines()[-1])
        if "failed" in found:
            raise Stop(found["failed"])
        touched = {line[3:] for line in run("git", "status", "--porcelain", cwd=copy).splitlines()}
        if not touched <= MAY_TOUCH:
            raise Stop(f"mexeu em arquivo que não é o dado: {', '.join(sorted(touched - MAY_TOUCH))}")
        result = {"result": "diferente" if found["differences"] else "igual", **found}
        if not touched or dry:
            return result
        return {**result, "pull_request": publish(copy, found, today)}
    finally:
        run("git", "worktree", "remove", "--force", str(copy), cwd=repo)


def publish(copy: Path, found: dict, today: date) -> str:
    """O endereço do PR: o que já estava aberto, ou o que acabou de abrir."""
    opened = json.loads(run("gh", "pr", "list", "--state", "open", "--limit", "200", "--json", "headRefName,url", cwd=copy))
    for pull in opened:
        if pull["headRefName"].startswith(BRANCH):
            return pull["url"]
    title, body = pull_request(found, today)
    branch = f"{BRANCH}{today.isoformat()}"
    run("git", "add", *sorted(MAY_TOUCH), cwd=copy)
    run("git", "commit", "-m", title, cwd=copy)
    run("git", "push", "origin", f"HEAD:refs/heads/{branch}", cwd=copy)
    return run("gh", "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body, cwd=copy).strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seco", action="store_true", help="compara e diz, sem publicar nada")
    parser.add_argument("--registro", type=Path, default=RECORD, help="o registro local, uma linha JSON por volta")
    parser.add_argument("--hoje", type=date.fromisoformat, default=date.today(), help=argparse.SUPPRESS)
    parser.add_argument("--na-copia", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.na_copia:
        print(json.dumps(compare(args.hoje), ensure_ascii=False))
        return 0
    try:
        result = check(REPO, args.hoje, dry=args.seco)
    except Stop as error:
        result = {"result": "falhou", "reason": str(error)}
    line = json.dumps({"at": datetime.now().astimezone().isoformat(timespec="seconds"), **result}, ensure_ascii=False)
    args.registro.parent.mkdir(parents=True, exist_ok=True)
    with args.registro.open("a", encoding="utf-8") as record:
        record.write(line + "\n")
    print(line)
    return 1 if result["result"] == "falhou" else 0


if __name__ == "__main__":
    sys.exit(main())
