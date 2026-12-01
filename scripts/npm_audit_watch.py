#!/usr/bin/env python3
"""Vigia do audit npm no `main` (DEV-2026-132).

O `Supply chain` é obrigatório na fila: alerta npm NOVO, sem correção no lock, reprova todo
grupo e tira PR bom da fila (01/12: minimatch, ws e tar, três no mesmo dia). Esta vigia roda
o MESMO gate (`check_npm_audit_gate.mjs --audit-level=high`) em cada superfície com lock,
a cada hora, no `main`, e mantém UMA issue fixa:

* gate vermelho e sem issue aberta → abre, com os GHSA, a versão corrigida e a receita;
* gate vermelho e o conjunto de GHSA mudou → atualiza o corpo e comenta;
* gate verde e issue aberta → comenta e fecha.

Não corrige nada, não atribui ninguém e não toca a allowlist: quem vê a issue na ronda
despacha a correção. (PR aberto com o GITHUB_TOKEN não dispara os checks obrigatórios.)
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ISSUE_TITLE = "Supply chain: alerta npm novo no main"
GHSA = re.compile(r"GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}", re.I)
RECIPE = (
    "Receita (a do #3845 e do #3855), num branch novo a partir do `main`, só nos blocos do pacote:\n"
    "1. `npm update <pacote> --package-lock-only --ignore-scripts` em cada superfície afetada "
    "(confira que o npm não reescreveu marcas `dev` à toa);\n"
    "2. se o pai prende a faixa (a correção é de outra linha principal), `overrides` no "
    "`package.json` de cada superfície e `npm install --package-lock-only --ignore-scripts`;\n"
    "3. allowlist (`surfaces/npm-audit-allowlist.json`) só se não houver correção publicada, "
    "com expiração e motivo;\n"
    "4. `node scripts/check_npm_audit_gate.mjs --audit-level=high --allowlist=surfaces/npm-audit-allowlist.json` "
    "dentro de cada superfície, `make test-surface-versions`."
)


def run_gate(root: Path) -> dict[str, str]:
    """Superfícies cujo gate reprova → saída do gate."""
    failing: dict[str, str] = {}
    for lock in sorted(root.glob("surfaces/*/package-lock.json")):
        surface = lock.parent
        proc = subprocess.run(
            ["node", str(root / "scripts/check_npm_audit_gate.mjs"), "--audit-level=high",
             f"--allowlist={root / 'surfaces/npm-audit-allowlist.json'}"],
            cwd=surface, capture_output=True, text=True)
        if proc.returncode:
            failing[surface.name] = (proc.stdout + proc.stderr).strip()
    return failing


def patched(gh, ghsa: str) -> str:
    try:
        data = json.loads(gh("api", f"/advisories/{ghsa}"))
        return "; ".join(f"{v['package']['name']} {v['vulnerable_version_range']} → {v['first_patched_version'] or 'sem correção publicada'}"
                         for v in data.get("vulnerabilities", []))
    except Exception:  # advisory sem consulta: o alerta sai mesmo assim
        return "versão corrigida: consulte o advisory"


def build_body(failing: dict[str, str], gh, run_url: str) -> tuple[str, set[str]]:
    ids = sorted({g.upper() for out in failing.values() for g in GHSA.findall(out)})
    lines = [f"O audit npm (`--audit-level=high`) reprova no `main` em: {', '.join(sorted(failing))}.", ""]
    lines += [f"- [{g}](https://github.com/advisories/{g}): {patched(gh, g)}" for g in ids] or ["- (nenhum GHSA identificado: veja a saída do gate)"]
    lines += ["", RECIPE, "", f"Run: {run_url}", "", "Esta issue fecha sozinha quando o audit voltar verde. Vigia: `.github/workflows/npm-audit-watch.yml`."]
    return "\n".join(lines), set(ids)


def reconcile(failing: dict[str, str], gh, run_url: str) -> str:
    found = gh("issue", "list", "--state", "open", "--search", f'in:title "{ISSUE_TITLE}"',
               "--json", "number,body", "--jq", ".[0] // empty").strip()
    issue = json.loads(found) if found else None
    if failing:
        body, ids = build_body(failing, gh, run_url)
        if not issue:
            gh("issue", "create", "--title", ISSUE_TITLE, "--body", body)
            return "issue aberta"
        if {g.upper() for g in GHSA.findall(issue["body"] or "")} >= ids:
            return "estado já registrado: nada a fazer"
        gh("issue", "edit", str(issue["number"]), "--body", body)
        gh("issue", "comment", str(issue["number"]), "--body", f"Novos alertas no `main`: {', '.join(sorted(ids))}. Corpo atualizado. {run_url}")
        return f"issue #{issue['number']} atualizada"
    if issue:
        gh("issue", "comment", str(issue["number"]), "--body", f"Audit verde no `main` em todas as superfícies: {run_url}. Fechando.")
        gh("issue", "close", str(issue["number"]))
        return f"issue #{issue['number']} fechada"
    return "audit verde, sem issue: nada a fazer"


def gh_cli(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def main() -> int:
    import os
    root = Path(__file__).resolve().parents[1]
    run_url = (f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
               if os.environ.get("GITHUB_RUN_ID") else "(execução manual)")
    print(reconcile(run_gate(root), gh_cli, run_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
