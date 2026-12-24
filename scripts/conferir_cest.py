#!/usr/bin/env python3
"""Confere a tabela de CEST do pacote com a página viva do CONFAZ; se ela mudou, abre um PR com a diferença.

Roda uma vez por semana numa máquina no Brasil, porque o CONFAZ não aceita conexão do servidor da loja (medido em
24/12/2026). Quem chama é `scripts/conferir_cest.sh`, que cria e remove a worktree temporária do ``origin/main`` onde
este script roda; em qualquer outra árvore, ou numa com arquivo mexido, ele para e diz.

- Igual: grava a conferência no registro local. Se a data publicada (``checked_on``) já tem 30 dias, abre um PR que
  só troca essa data: é ela que o alpha lê, e a sonda ``cest_checked`` avisa quando passa de 45 dias.
- Diferente: abre um PR com o dado regenerado e a lista de códigos novos, retirados e mudados.
- Falhou: grava o motivo no registro e sai 3 (o lançador grava os outros). Nada é publicado.

Limites: toca só ``cest.tsv`` e ``sources.json``; nunca enfileira nem faz merge; com um PR ``cest/`` aberto, não abre
outro. ``--seco`` compara e não publica.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = "packages/fiscalman/shopman/fiscalman/data"
MAY_TOUCH = {f"{DATA}/cest.tsv", f"{DATA}/sources.json"}
BRANCH = "cest/"
#: O compromisso que os PRs de dado citam. Frente eles não citam: o gate os reconhece pelos arquivos (DEV-2026-1633).
COMMITMENT = "DEV-2026-1621"
#: O que o revisor lê no lugar da ficha.
SPEC = "docs/reference/revisao-do-dado-do-cest.md"
REPUBLISH_AFTER = timedelta(days=30)
RECORDED_FAILURE = 3  # o 1 é do próprio Python, que morreu sem gravar o motivo
LISTED = 60  # códigos por lista no corpo do PR; o resto está no diff


class Stop(Exception):
    """Parou sem publicar nada. O texto é o motivo, que vai ao registro."""


def run(*command: str, cwd: Path) -> str:
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Stop(f"{' '.join(command[:3])}: {error}") from error
    if done.returncode:
        raise Stop(f"{' '.join(command[:3])} saiu {done.returncode}: {(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout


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
        raise Stop(str(error)) from error
    sources = json.loads(manifest.read_text(encoding="utf-8"))
    source = sources["cest"]
    if not changed and today - date.fromisoformat(source.get("checked_on") or source["read_on"]) >= REPUBLISH_AFTER:
        source["checked_on"] = today.isoformat()
        manifest.write_text(json.dumps(sources, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"sha256": source["sha256"], "act": source["act"],
            "differences": differences(before, table.read_text(encoding="utf-8")) if changed else {}}


def pull_request(found: dict, today: date) -> tuple[str, str]:
    day = f"{today:%d/%m/%Y}"
    lines = [f"Compromisso: {COMMITMENT}", "", "Origem do defeito: externo", ""]
    if found["differences"]:
        title = f"data(fiscal): a tabela oficial de CEST mudou, conferida em {day} ({COMMITMENT})"
        lines += [f"O CONFAZ mudou a tabela de CEST (Conv. ICMS 142/2018). Última alteração: {found['act']}.", "",
                  "Código retirado ou mudado pode estar em produto da casa: confira antes do merge."]
        for key, name in (("added", "Novos"), ("removed", "Retirados ou revogados"), ("changed", "Mudados")):
            codes = found["differences"][key]
            lines += ["", f"**{name} ({len(codes)})**", *(f"- {code}" for code in codes[:LISTED])]
            if len(codes) > LISTED:
                lines.append(f"- e mais {len(codes) - LISTED}, no diff.")
    else:
        title = f"data(fiscal): tabela de CEST conferida com o CONFAZ em {day} ({COMMITMENT})"
        lines += [f"A tabela de CEST do pacote está igual à página do CONFAZ em {day}. Este PR só troca a data da "
                  "conferência, que o alpha lê para saber que ela está em dia."]
    lines += ["", f"Digest da tabela: `{found['sha256']}`. Aberto por `scripts/conferir_cest.py`; ninguém edita o dado à mão.", "",
              f"Revisão: `python3 scripts/revisor.py rodar --pr <N> --spec {SPEC}`.", "",
              "## Camada", "Camada: `packages/fiscalman`, o dado oficial que vem no pacote.",
              "A base já resolve: o gerador lê a página e recusa o que não sabe ler; o aceite confere o digest.",
              "Por que não é remendo: o dado é o da fonte, regerado inteiro.", "", "## Ficou de fora", "nada", ""]
    return title, "\n".join(lines)


def check(repo: Path, today: date, *, dry: bool = False) -> dict:
    if run("git", "status", "--porcelain", cwd=repo):
        raise Stop(f"árvore com arquivo mexido: {repo}")
    if run("git", "rev-parse", "HEAD", cwd=repo) != run("git", "rev-parse", "origin/main", cwd=repo):
        raise Stop(f"esta árvore não é a do origin/main: rode pelo scripts/conferir_cest.sh ({repo})")
    found = compare(today)
    touched = {line[3:] for line in run("git", "status", "--porcelain", cwd=repo).splitlines()}
    if not touched <= MAY_TOUCH:
        raise Stop(f"mexeu em arquivo que não é o dado: {', '.join(sorted(touched - MAY_TOUCH))}")
    result = {"result": "diferente" if found["differences"] else "igual", **found}
    if not touched or dry:
        return result
    return {**result, "pull_request": publish(repo, found, today)}


def publish(repo: Path, found: dict, today: date) -> str:
    """O endereço do PR: o que já estava aberto, ou o que acabou de abrir."""
    opened = json.loads(run("gh", "pr", "list", "--state", "open", "--limit", "200", "--json", "headRefName,url", cwd=repo))
    for pull in opened:
        if pull["headRefName"].startswith(BRANCH):
            return pull["url"]
    title, body = pull_request(found, today)
    branch = f"{BRANCH}{today.isoformat()}"
    run("git", "add", *sorted(MAY_TOUCH), cwd=repo)
    run("git", "commit", "-m", title, cwd=repo)
    run("git", "push", "origin", f"HEAD:refs/heads/{branch}", cwd=repo)
    try:
        return run("gh", "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body, cwd=repo).strip()
    except Stop:
        run("git", "push", "origin", "--delete", branch, cwd=repo)  # sem PR, a branch que acabou de subir não fica
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seco", action="store_true", help="compara e diz, sem publicar nada")
    parser.add_argument("--registro", type=Path, required=True, help="o registro local, uma linha JSON por volta")
    parser.add_argument("--hoje", type=date.fromisoformat, default=date.today(), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        result = check(REPO, args.hoje, dry=args.seco)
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
