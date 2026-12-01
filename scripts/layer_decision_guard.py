#!/usr/bin/env python3
"""Hook PreToolUse: nenhum código muda antes da decisão de camada da sessão.

Lê o pedido do Claude Code no stdin. Para ``Edit``/``Write``/``MultiEdit``/``NotebookEdit``
num arquivo de código deste repositório, exige o arquivo
``.claude/layer-decisions/<session_id>.md`` com as três linhas de ``layer_decision.FIELDS``.
Sem ele, sai com código 2: a ferramenta não roda e o agente lê o porquê e o molde.

Livre: documentação (``docs/``, ``*.md``), o próprio ``.claude/`` e arquivo fora do
repositório (memória, rascunho). A regra e o porquê moram em ``scripts/layer_decision.py``.

**A porta que não se contorna é o ``git commit``.** Código também muda por ``Bash`` (``sed -i``,
um script, um heredoc), e esse caminho não passa por ``Edit``/``Write``. Medido em 30/11/2026: a
primeira versão só olhava as ferramentas de edição, e o CLAUDE.md enxuto mexeu em quatro
arquivos de código por ``python3`` sem ser barrado. Todo código chega ao repositório por um
commit, então o commit com arquivo de código no stage também exige a decisão.

Hook vale para sessão aberta DEPOIS de ele estar no ``.claude/settings.json`` da worktree: o
Claude Code carrega os hooks no início da sessão.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from layer_decision import PRINCIPLES, TEMPLATE, missing  # noqa: E402

TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
_COMMIT = re.compile(r"\bgit\b(?:\s+-C\s+(?P<dir>\S+))?[^;&|\n]*?\bcommit\b")
_ALL = re.compile(r"\bcommit\b[^;&|\n]*\s(?:-a\b|--all\b|-[a-zA-Z]*a[a-zA-Z]*\b)")
_CD = re.compile(r"(?:^|[;&|]\s*)cd\s+(?P<dir>[^\s;&|]+)")


def _is_code(relative: str) -> bool:
    first = relative.split("/", 1)[0]
    return bool(relative) and first not in {".claude", "docs"} and not relative.endswith(".md")


def committed_files(command: str, cwd: Path) -> list[str]:
    """Os arquivos que o ``git commit`` do comando levaria: o stage, e com ``-a`` também o modificado."""
    match = _COMMIT.search(command)
    if match is None:
        return []
    where = cwd
    for cd in _CD.finditer(command[: match.start()]):
        where = (where / cd.group("dir")).resolve() if not os.path.isabs(cd.group("dir")) else Path(cd.group("dir"))
    if match.group("dir"):
        where = Path(match.group("dir")) if os.path.isabs(match.group("dir")) else where / match.group("dir")
    args = [["diff", "--cached", "--name-only"]]
    if _ALL.search(command):
        args.append(["diff", "--name-only"])
    files: list[str] = []
    for arg in args:
        try:
            out = subprocess.run(["git", "-C", str(where), *arg], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        files.extend(line for line in out.splitlines() if line)
    return files


def needs_decision(target: Path, root: Path) -> bool:
    try:
        relative = target.resolve().relative_to(root.resolve())
    except ValueError:
        return False  # fora do repositório: memória, rascunho
    return _is_code(relative.as_posix())


def decision_path(root: Path, session_id: str) -> Path:
    return root / ".claude" / "layer-decisions" / f"{session_id or 'sem-sessao'}.md"


def check(payload: dict, root: Path) -> str | None:
    """A mensagem que barra a ferramenta, ou ``None`` quando ela pode rodar."""
    tool_input = payload.get("tool_input") or {}
    if payload.get("tool_name") == "Bash":
        code = [f for f in committed_files(str(tool_input.get("command") or ""),
                                           Path(payload.get("cwd") or root)) if _is_code(f)]
        return _blocked(root, payload, f"commit com código ({', '.join(code[:3])})") if code else None
    if payload.get("tool_name") not in TOOLS:
        return None
    raw = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not raw:
        return None
    target = Path(raw) if os.path.isabs(raw) else Path(payload.get("cwd") or root) / raw
    if not needs_decision(target, root):
        return None
    return _blocked(root, payload, "edição de código")


def _blocked(root: Path, payload: dict, what: str) -> str | None:
    note = decision_path(root, str(payload.get("session_id") or ""))
    problems = missing(note.read_text(encoding="utf-8")) if note.exists() else ["o arquivo ainda não existe"]
    if not problems:
        return None
    return (
        f"Antes de mudar código ({what}), escreva a decisão de camada desta sessão.\n"
        f"Arquivo: {note}\n"
        f"Problema: {'; '.join(problems)}\n\n"
        f"Molde (três linhas, as mesmas vão para a seção '## Camada' do PR):\n{TEMPLATE}\n\n"
        f"Princípios do dono: {PRINCIPLES}\n"
        "Se a resposta honesta for 'a base não resolve', diga o que você leu do Core para concluir isso."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0  # pedido ilegível não é decisão; outras travas seguem valendo
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")
    message = check(payload, root)
    if message is None:
        return 0
    print(message, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
