#!/usr/bin/env python3
"""Hook PreToolUse: nenhum código muda antes da decisão de camada da sessão.

Lê o pedido do Claude Code no stdin. Para ``Edit``/``Write``/``MultiEdit``/``NotebookEdit``
num arquivo de código deste repositório, exige o arquivo
``.claude/layer-decisions/<session_id>.md`` com as três linhas de ``layer_decision.FIELDS``.
Sem ele, sai com código 2: a ferramenta não roda e o agente lê o porquê e o molde.

Sessão de papel ``chefe`` (arquivo ``.claude/papeis/<session_id>``, gravado pela skill ``/chefe``)
não edita código: o hook barra, e o trabalho vai a um executor. Subagente (``agent_id`` no stdin)
não é o Chefe e segue a regra comum. O commit de código do Chefe é barrado pelo git, não aqui:
``scripts/git-hooks/prepare-commit-msg`` chama ``--commit`` e vale na worktree que tem o arquivo
``papel`` com ``chefe`` no git-dir (a skill ``/chefe`` grava o da sessão e instala o hook; o da worktree é gravado aqui, a cada chamada do Chefe).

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


def committed_files(command: str, cwd: Path) -> list[str]:
    """Os arquivos que o ``git commit`` do comando levaria: o stage, e com ``-a`` também o modificado."""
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


def _mark_worktree(cwd: str, root: Path) -> None:
    """Grava ``papel`` no git-dir da worktree do Chefe, lido do ``cwd`` (nunca do comando).

    Nunca no checkout principal (git-dir igual ao comum). Só a sessão principal chega aqui, sem
    ``agent_id``: a worktree do executor fica livre. Só marca o repositório do próprio ``root`` (que é
    a raiz dele): um repositório que apenas envolve o ``cwd`` ou o ``root`` não é tocado. Erro ao
    gravar não marca e segue, para a trava de edição continuar rodando."""
    if not cwd or not Path(cwd).is_dir():
        return
    git_dir, common = (_git("-C", cwd, "rev-parse", "--path-format=absolute", flag) for flag in ("--git-dir", "--git-common-dir"))
    own = _git("-C", str(root), "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir")
    if len(own) != 2 or Path(own[0]).resolve() != root.resolve() or not common or Path(own[1]).resolve() != Path(common[0]).resolve():
        return
    top = _git("-C", cwd, "rev-parse", "--show-toplevel")
    if top and Path(top[0]).name.startswith("agent-"):
        return  # o harness dá `agent-*` à worktree isolada de subagente: a do executor nunca é marcada, mesmo com o `cwd` do Chefe nela
    if git_dir and common and git_dir[0] != common[0] and not (Path(git_dir[0]) / "papel").exists():
        try:
            (Path(git_dir[0]) / "papel").write_text("chefe\n", encoding="utf-8")
        except OSError:
            pass


def check(payload: dict, root: Path) -> str | None:
    """A mensagem que barra a ferramenta, ou ``None`` quando ela pode rodar."""
    tool_input = payload.get("tool_input") or {}
    chefe = _is_chefe(root, payload)
    if chefe:
        _mark_worktree(str(payload.get("cwd") or ""), root)
    if payload.get("tool_name") == "Bash":
        if chefe:
            return None  # o commit do Chefe é do hook do git (``--commit``); o merge do main que traz código passa
        staged = committed_files(str(tool_input.get("command") or ""), Path(payload.get("cwd") or root))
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


def _git(*args: str) -> list[str]:
    out = subprocess.run(["git", "-c", "core.quotePath=off", *args], capture_output=True, text=True, timeout=10).stdout
    return [line for line in out.splitlines() if line]


def commit_check() -> str | None:
    """Chamado pelo hook ``prepare-commit-msg`` (``scripts/git-hooks/``) da worktree do Chefe.

    Quem sabe o que entra no commit é o git, no instante dele: lê o índice verdadeiro, sem ler
    comando. Num merge só conta o arquivo que o merge automático do git não produziria (o conflito
    de código resolvido à mão); trazer o ``main`` passa, mesmo mexendo no que o branch já mexeu.
    Sem ``git merge-tree --write-tree`` (git < 2.38), vale a interseção dos dois pais."""
    files = _git("diff", "--cached", "--name-only", "--no-renames")
    merging = bool(_git("rev-parse", "-q", "--verify", "MERGE_HEAD"))
    fallback = False
    if merging:
        auto = _git("merge-tree", "--write-tree", "HEAD", "MERGE_HEAD")  # exit 1 com conflito, e ainda dá a árvore
        if auto and re.fullmatch(r"[0-9a-f]{40,64}", auto[0]):
            files = _git("diff", "--cached", "--name-only", "--no-renames", auto[0])
        else:
            fallback = True
            files = sorted(set(_git("diff", "--cached", "--name-only", "--no-renames", "HEAD"))
                           & set(_git("diff", "--cached", "--name-only", "--no-renames", "MERGE_HEAD")))
    if not (hit := [f for f in files if _is_code_for_chefe(f)]):
        return None
    where = ("resolva o conflito no branch do executor; merge com estratégia ou opção fora do padrão (`-X ours`, "
             "`-s ...`) pode diferir do automático sem edição à mão, e barrar aí é falhar fechado: refaça o merge "
             "padrão ou resolva no branch do executor") if merging else "o código é do executor"
    where += " (sem git merge-tree: regra dos dois pais)" if fallback else ""
    return _chefe_blocked(f"commit com código: {', '.join(hit[:3])}; {where}")


def main() -> int:
    if "--commit" in sys.argv[1:]:
        message = commit_check()
        if message:
            print(message, file=sys.stderr)
        return 1 if message else 0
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
