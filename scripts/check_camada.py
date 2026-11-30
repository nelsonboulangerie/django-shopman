#!/usr/bin/env python
"""Todo PR de código declara a decisão de camada: onde o problema mora e por que não é remendo.

A regra e o porquê moram em ``scripts/layer_decision.py``. Aqui só a porta do PR: o corpo
tem a seção ``## Camada`` com as três linhas. PR só de documentação (``docs/``, ``*.md``)
não precisa. Isento como no "Ficou de fora": robô, draft, PR aberto antes da trava e o
evento ``merge_group`` (o corpo já foi conferido no PR).

Uso:
    python scripts/check_camada.py                      # no CI (GITHUB_EVENT_PATH)
    python scripts/check_camada.py --pr 3780            # local, pelo gh (make ready)
    python scripts/check_camada.py --body-file corpo.md # só o texto, sem rede
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from check_ficou_de_fora import exemption  # noqa: E402
from layer_decision import SECTION, TEMPLATE, missing, section  # noqa: E402

#: PR aberto antes disto não tinha como conhecer a regra.
CUTOFF = "2026-11-30T18:00:00Z"


def is_code(path: str) -> bool:
    return not (path.startswith("docs/") or path.endswith(".md"))


def problems_in_text(body: str) -> list[str]:
    text = section(body)
    if text is None:
        return [f"o corpo não tem a seção '## {SECTION}'"]
    return missing(text)


def _gh(args: list[str]) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def changed_files(repo: str, number: int) -> list[str]:
    out = _gh(["api", "--paginate", f"repos/{repo}/pulls/{number}/files", "--jq", ".[].filename"])
    return [line for line in out.splitlines() if line]


def _pr_from_event() -> dict | None:
    if os.environ.get("GITHUB_EVENT_NAME") == "merge_group":
        return None
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path:
        return None
    pr = json.loads(Path(path).read_text()).get("pull_request") or {}
    return {"body": pr.get("body") or "", "author": (pr.get("user") or {}).get("login", ""),
            "createdAt": pr.get("created_at", ""), "isDraft": bool(pr.get("draft")), "number": pr.get("number")}


def _pr_from_gh(number: int) -> dict:
    data = json.loads(_gh(["pr", "view", str(number), "--json", "body,author,createdAt,isDraft,number"]))
    data["author"] = (data.get("author") or {}).get("login", "")
    return data


def _report(errors: list[str], label: str) -> int:
    if not errors:
        print(f"camada: {label} declara a camada.")
        return 0
    print(f"✗ camada: {label} não declara a decisão de camada:")
    for error in errors:
        print(f"  - {error}")
    print(f"\nNo corpo do PR:\n## {SECTION}\n{TEMPLATE}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Todo PR de código declara a decisão de camada.")
    parser.add_argument("--pr", type=int)
    parser.add_argument("--body-file")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "nelsonboulangerie/django-shopman"))
    args = parser.parse_args(argv)
    if args.body_file:
        return _report(problems_in_text(Path(args.body_file).read_text()), "corpo")
    pr = _pr_from_gh(args.pr) if args.pr else _pr_from_event()
    if pr is None:
        print("camada: fora de PR (merge_group ou sem evento): nada a conferir.")
        return 0
    label = f"PR #{pr.get('number')}"
    why = exemption(pr)
    if why is None and (pr.get("createdAt") or "") and pr["createdAt"] < CUTOFF:
        why = f"é anterior à trava ({pr['createdAt']})"
    if why:
        print(f"camada: {label} isento: {why}.")
        return 0
    if not any(is_code(path) for path in changed_files(args.repo, int(pr["number"]))):
        print(f"camada: {label} só mexe em documentação: isento.")
        return 0
    return _report(problems_in_text(pr.get("body") or ""), label)


if __name__ == "__main__":
    sys.exit(main())
