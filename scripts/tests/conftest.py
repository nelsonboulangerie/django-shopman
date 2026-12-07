"""Peças comuns dos testes de scripts: o `gh` falso das vigias de shell (DEV-2026-205)."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

GH_FALSO = f'''#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GH_FALSO_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if os.environ.get("GH_FALSO_FALHA") == "1":
    sys.exit(1)  # o GitHub fora do ar
issues = json.loads(os.environ["GH_FALSO_ISSUES"])
if args[:2] == ["issue", "list"]:
    if "--jq" in args or args[2:4] != ["--state", "open"]:
        sys.exit("gh falso: só lista issue aberta e não aplica jq; peça o JSON e filtre")
    campos = args[args.index("--json") + 1].split(",")
    print(json.dumps([{{c: i[c] for c in campos}} for i in issues]))
elif args[:2] == ["issue", "view"]:
    print(next((i.get("body", "") for i in issues if str(i["number"]) == args[2]), ""))
'''


@pytest.fixture
def gh_falso(tmp_path):
    """`rodar(argv, issues, cwd, env)` roda `argv` com um `gh` falso no PATH: (processo, chamadas ao gh)."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "gh").write_text(GH_FALSO, encoding="utf-8")
    (bin_ / "gh").chmod(0o755)
    (bin_ / "python3").symlink_to(sys.executable)
    log = tmp_path / "gh.log"

    def rodar(argv, issues, cwd, env=None):
        log.write_text("", encoding="utf-8")
        extra = {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "GH_FALSO_LOG": str(log), "GH_FALSO_ISSUES": json.dumps(issues)}
        proc = subprocess.run(argv, cwd=cwd, env={**os.environ, **(env or {}), **extra}, capture_output=True, text=True)
        return proc, [tuple(json.loads(linha)) for linha in log.read_text(encoding="utf-8").splitlines()]

    return rodar
