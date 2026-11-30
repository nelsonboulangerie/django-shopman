#!/usr/bin/env python3
"""Hook PreToolUse: nenhum código muda antes da decisão de camada da sessão.

Lê o pedido do Claude Code no stdin. Para ``Edit``/``Write``/``MultiEdit``/``NotebookEdit``
num arquivo de código deste repositório, exige o arquivo
``.claude/layer-decisions/<session_id>.md`` com as três linhas de ``layer_decision.FIELDS``.
Sem ele, sai com código 2: a ferramenta não roda e o agente lê o porquê e o molde.

Livre: documentação (``docs/``, ``*.md``), o próprio ``.claude/`` e arquivo fora do
repositório (memória, rascunho). A regra e o porquê moram em ``scripts/layer_decision.py``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from layer_decision import PRINCIPLES, TEMPLATE, missing  # noqa: E402

TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})


def needs_decision(target: Path, root: Path) -> bool:
    try:
        relative = target.resolve().relative_to(root.resolve())
    except ValueError:
        return False  # fora do repositório: memória, rascunho
    parts = relative.parts
    if not parts or parts[0] in {".claude", "docs"} or relative.suffix == ".md":
        return False
    return True


def decision_path(root: Path, session_id: str) -> Path:
    return root / ".claude" / "layer-decisions" / f"{session_id or 'sem-sessao'}.md"


def check(payload: dict, root: Path) -> str | None:
    """A mensagem que barra a ferramenta, ou ``None`` quando ela pode rodar."""
    if payload.get("tool_name") not in TOOLS:
        return None
    tool_input = payload.get("tool_input") or {}
    raw = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not raw:
        return None
    target = Path(raw) if os.path.isabs(raw) else Path(payload.get("cwd") or root) / raw
    if not needs_decision(target, root):
        return None
    note = decision_path(root, str(payload.get("session_id") or ""))
    problems = missing(note.read_text(encoding="utf-8")) if note.exists() else ["o arquivo ainda não existe"]
    if not problems:
        return None
    return (
        "Antes de mudar código, escreva a decisão de camada desta sessão.\n"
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
