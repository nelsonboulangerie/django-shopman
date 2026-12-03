#!/usr/bin/env python3
"""Hook PreToolUse: nenhum código muda antes da decisão de camada da sessão.

Lê o pedido do Claude Code no stdin. Para ``Edit``/``Write``/``MultiEdit``/``NotebookEdit``
num arquivo de código deste repositório, exige o arquivo
``.claude/layer-decisions/<session_id>.md`` com as três linhas de ``layer_decision.FIELDS``.
Sem ele, sai com código 2: a ferramenta não roda e o agente lê o porquê e o molde.

Sessão de papel ``chefe`` (arquivo ``.claude/papeis/<session_id>``, gravado pela skill ``/chefe``)
não edita código nem commita código: o hook barra, e o trabalho vai a um executor. Subagente
(``agent_id`` no stdin) não é o Chefe e segue a regra comum.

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
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from layer_decision import PRINCIPLES, TEMPLATE, missing  # noqa: E402

TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
_COMMIT = re.compile(r"\bgit\b(?:\s+-C\s+(?P<dir>\S+))?[^;&|\n]*?\bcommit\b")
_ALL = re.compile(r"\bcommit\b[^;&|\n]*\s(?:-a\b|--all\b|-[a-zA-Z]*a[a-zA-Z]*\b)")
_ADD = re.compile(r"\bgit\b[^;&|\n]*?\badd\b(?P<args>[^;&|\n]*)")
_WORKTREE = re.compile(r"^\.claude/worktrees/[^/]+/", re.IGNORECASE)
_CD = re.compile(r"(?:^|[;&|]\s*)cd\s+(?P<dir>[^\s;&|]+)")


def _is_code(relative: str) -> bool:
    relative = _WORKTREE.sub("", relative)  # o caminho dentro de `.claude/worktrees/<nome>/` é o da worktree
    first = relative.split("/", 1)[0]
    return bool(relative) and first not in {".claude", "docs"} and not relative.endswith(".md")


def _is_code_for_chefe(relative: str) -> bool:
    """Código para o Chefe: o de ``_is_code`` mais o que configura agentes (alinhado à T4)."""
    low = _WORKTREE.sub("", relative).lower()  # APFS não diferencia caixa: `.CLAUDE/skills/x` é o mesmo arquivo
    return _is_code(relative) or low.startswith((".claude/agents/", ".claude/skills/")) or low == ".claude/settings.json"


def _unquote(path: str) -> str:
    return path[1:-1] if len(path) > 1 and path[0] == path[-1] and path[0] in "\"'" else path


def _added_by_command(command: str, where: Path) -> list[str]:
    """Os caminhos que um ``git add`` do mesmo comando poe no stage, relativos à raiz do repositório."""
    try:
        top = subprocess.run(["git", "-C", str(where), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return []
    added: list[str] = []
    for match in _ADD.finditer(command):
        try:  # quem sabe o que o `git add` poe no stage é o git: pergunta-se a ele, sem interpretar flag nem diretório
            args = shlex.split(match.group("args"))
            out = subprocess.run(["git", "-C", str(where), "add", "--dry-run", *args],
                                 capture_output=True, text=True, timeout=5).stdout
        except (ValueError, OSError, subprocess.SubprocessError):
            continue
        for line in out.splitlines():
            found = re.fullmatch(r"(?:add|remove) '(.+)'", line)
            if found:
                try:
                    added.append((where / found.group(1)).resolve().relative_to(Path(top).resolve()).as_posix())
                except ValueError:
                    continue
    return added


def committed_files(command: str, cwd: Path, with_added: bool = False) -> list[str]:
    """Os arquivos que o ``git commit`` do comando levaria: o stage, e com ``-a`` também o modificado.

    ``with_added`` soma o que um ``git add`` do mesmo comando poe no stage (ainda não rodou)."""
    match = _COMMIT.search(command)
    if match is None:
        return []
    where = cwd
    for cd in _CD.finditer(command[: match.start()]):
        target = _unquote(cd.group("dir"))
        where = (where / target).resolve() if not os.path.isabs(target) else Path(target)
    if match.group("dir"):
        target = _unquote(match.group("dir"))
        where = Path(target) if os.path.isabs(target) else where / target
    args = [["diff", "--cached", "--name-only", "--no-renames"]]
    if _ALL.search(command):
        args.append(["diff", "--name-only", "--no-renames"])
    files: list[str] = _added_by_command(command, where) if with_added else []
    for arg in args:
        try:
            out = subprocess.run(["git", "-C", str(where), *arg], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        files.extend(line for line in out.splitlines() if line)
    return files


def needs_decision(target: Path, root: Path, is_code=_is_code) -> bool:
    try:
        relative = target.resolve().relative_to(root.resolve())
    except ValueError:
        return False  # fora do repositório: memória, rascunho
    return is_code(relative.as_posix())


def decision_path(root: Path, session_id: str) -> Path:
    return root / ".claude" / "layer-decisions" / f"{session_id or 'sem-sessao'}.md"


def _is_chefe(root: Path, payload: dict) -> bool:
    """A sessão principal (sem ``agent_id``) com o papel ``chefe`` em ``.claude/papeis/<session_id>``."""
    session = str(payload.get("session_id") or "")
    if payload.get("agent_id") or not session or "/" in session:
        return False
    homes = [root]  # o papel vale no root e no checkout principal (qualquer worktree)
    try:
        common = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
        if common:
            homes.append(Path(common).parent)
    except (OSError, subprocess.SubprocessError):
        pass
    for home in homes:
        try:
            if (home / ".claude" / "papeis" / session).read_text(encoding="utf-8").strip() == "chefe":
                return True
        except OSError:
            continue
    return False


def _chefe_blocked(what: str) -> str:
    return f"o Chefe não edita código: distribua por `make brief` ({what})."


def check(payload: dict, root: Path) -> str | None:
    """A mensagem que barra a ferramenta, ou ``None`` quando ela pode rodar."""
    tool_input = payload.get("tool_input") or {}
    chefe = _is_chefe(root, payload)
    if payload.get("tool_name") == "Bash":
        staged = committed_files(str(tool_input.get("command") or ""), Path(payload.get("cwd") or root), chefe)
        if chefe and (hit := [f for f in staged if _is_code_for_chefe(f)]):
            return _chefe_blocked(f"commit com código: {', '.join(hit[:3])}")
        code = [f for f in staged if _is_code(f)]
        return _blocked(root, payload, f"commit com código ({', '.join(code[:3])})") if code else None
    if payload.get("tool_name") not in TOOLS:
        return None
    raw = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not raw:
        return None
    target = Path(raw) if os.path.isabs(raw) else Path(payload.get("cwd") or root) / raw
    if chefe and needs_decision(target, root, _is_code_for_chefe):
        return _chefe_blocked(f"edição de {raw}")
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
