#!/usr/bin/env python3
"""O run agendado do Watchman Infrastructure que sai vermelho avisa por issue; o verde fecha (#5371, DEV-2026-1339).

O aviso pelo Sentry só sai com `SENTRY_DSN`, e o vermelho de 14 a 16/12 ficou três dias sem leitor. Aqui o canal
é o das outras vigias: uma issue fixa, achada pelo título exato (`issue_aberta.py`), com o label `alerta`.

- `failure`: abre a issue, ou comenta na aberta, com a lista `blocking`, o link do run e a data.
- `success`: comenta na aberta e a fecha.
- qualquer outro resultado (`cancelled`, `skipped`): nada, porque não prova verde nem vermelho.

Só stdlib: o job do aviso não instala dependência. A lista `blocking` sai do relatório do run, pelo mesmo
`classify_results` que decidiu o vermelho.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from issue_aberta import gh_cli, issue_aberta
from run_watchman_infrastructure_ci import classify_results

TITLE = "Watchman Infrastructure vermelho no main"
LABEL = "alerta"
BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
SUMMARY_MAX = 300  # o mesmo corte do evento do Sentry: o repositório é público


def blocking_lines(report: Path) -> list[str]:
    """Uma linha por check bloqueante do relatório; sem relatório legível, a linha diz isso e onde olhar."""
    try:
        payload = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["- o relatório do Watchman não saiu: o run caiu antes dele. A causa está no log do run."]
    blocking, _pending, _warnings = classify_results(payload)
    if not blocking:
        return ["- o relatório não traz check bloqueante: o run caiu em outro passo. A causa está no log do run."]
    return [f"- `{item.get('id', 'unknown')}`: {' '.join(str(item.get('summary', '')).split())[:SUMMARY_MAX]}"
            for item in blocking]


def failure_body(report: Path, run_url: str, now: datetime) -> str:
    quando = now.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M")
    return "\n".join([
        f"O run agendado do Watchman Infrastructure saiu vermelho em {quando} (Brasília): {run_url}",
        "",
        "**Bloqueantes (`blocking`):**",
        *blocking_lines(report),
        "",
        "O relatório inteiro está no artefato `watchman-infrastructure-<run_id>` do run.",
        "Esta issue fecha sozinha quando um run agendado voltar ao verde. DEV-2026-1339.",
    ])


def reconcile(result: str, report: Path, gh, run_url: str, assignee: str = "", now: datetime | None = None) -> str:
    """Aplica o resultado do job do contrato à issue fixa e diz o que fez."""
    if result not in ("failure", "success"):
        return f"resultado {result or 'vazio'}: nada a fazer"
    aberta = issue_aberta(gh, TITLE)
    if result == "success":
        if aberta is None:
            return "verde, sem issue: nada a fazer"
        n = str(aberta["number"])
        gh("issue", "comment", n, "--body", f"O run agendado do Watchman Infrastructure voltou ao verde: {run_url}. Fechando.")
        gh("issue", "close", n)
        return f"issue #{n} fechada"
    body = failure_body(report, run_url, now or datetime.now(UTC))
    if aberta is not None:
        gh("issue", "comment", str(aberta["number"]), "--body", body)
        return f"issue #{aberta['number']} comentada"
    criar = ("issue", "create", "--title", TITLE, "--label", LABEL, "--body", body)
    if assignee:
        try:
            gh(*criar, "--assignee", assignee)
            return "issue aberta"
        except subprocess.CalledProcessError as exc:  # atribuir que falhe (login errado) não cala o aviso
            print(f"::warning title=Watchman issue::atribuir a {assignee} falhou (saída {exc.returncode}); abre sem dono")
    gh(*criar)
    return "issue aberta"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", required=True, help="needs.<job>.result do job do contrato")
    parser.add_argument("--report", type=Path, default=Path("watchman-infrastructure.json"))
    args = parser.parse_args()
    print(reconcile(args.result, args.report, gh_cli, os.environ["RUN_URL"], os.environ.get("ASSIGNEE", "")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
