#!/usr/bin/env python3
"""A issue aberta de uma vigia é a de título IGUAL ao dela, nunca a primeira da busca (#4165).

A busca do GitHub (`in:title "..."`) casa todo título que CONTÉM a frase, sem olhar maiúsculas:
a vigia que toma a primeira da lista comenta, edita ou fecha a issue de outra causa, ou deixa
de abrir a sua. Mesmo padrão do `revisor.py` (`avisar_dono`) e do `ci_browser_runner.py`.

No shell: `n="$(python3 scripts/issue_aberta.py "$TITLE")"` dá o número, ou vazio.
"""

from __future__ import annotations

import json
import subprocess
import sys


def issue_aberta(gh, titulo: str, *campos: str) -> dict | None:
    """A primeira issue aberta de título igual a `titulo`, com `number`, `title` e `campos`; None se nenhuma."""
    abertas = json.loads(gh("issue", "list", "--state", "open", "--search", f'in:title "{titulo}"',
                            "--json", ",".join(("number", "title", *campos))) or "[]")
    return next((i for i in abertas if i.get("title") == titulo), None)


def criar_issue(gh, titulo: str, label: str, body: str, assignee: str = "") -> str:
    """Abre a issue da vigia, atribuída a `assignee` (`CI_ALERT_ASSIGNEE`); atribuir que falhe abre sem dono."""
    criar = ("issue", "create", "--title", titulo, "--label", label, "--body", body)
    if assignee:
        try:
            return gh(*criar, "--assignee", assignee)
        except subprocess.CalledProcessError as exc:
            print(f"::warning title={titulo}::atribuir a {assignee} falhou (saída {exc.returncode}); abre sem dono")
    return gh(*criar)


def gh_cli(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def main(argv: list[str]) -> int:
    issue = issue_aberta(gh_cli, argv[1])
    print(issue["number"] if issue else "")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
