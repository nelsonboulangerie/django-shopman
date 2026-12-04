#!/usr/bin/env python3
"""Hook PreToolUse: nenhum código muda antes da decisão de camada da sessão.

Lê o pedido do Claude Code no stdin. Para ``Edit``/``Write``/``MultiEdit``/``NotebookEdit``
num arquivo de código deste repositório, exige o arquivo
``.claude/layer-decisions/<session_id>.md`` com as três linhas de ``layer_decision.FIELDS``.
Sem ele, sai com código 2: a ferramenta não roda e o agente lê o porquê e o molde.

Sessão de papel ``chefe`` (arquivo ``<git-common-dir>/shopman-papeis/<session_id>``, gravado pela
skill ``/chefe``; fora da árvore de trabalho, porque o app copia o ``.claude/`` não rastreado para
toda worktree nova) não edita código: o hook barra, e o trabalho vai a um executor. Subagente
(``agent_id`` no stdin) não é o Chefe e segue a regra comum. O commit de código do Chefe é barrado
pelo git, não aqui: ``scripts/git-hooks/prepare-commit-msg`` chama ``--commit`` e vale na worktree
que tem o arquivo ``papel`` com ``chefe`` no git-dir. Essa marca só nasce de gesto do próprio Chefe
sobre a worktree: a skill ``/chefe`` chamada dentro dela, ou o ``PostToolUse`` do ``EnterWorktree``
(``--entered-worktree``). Olhar dentro da worktree de outra sessão nunca a marca.

O caminho quente (``Edit``/``Write``, em toda sessão) não chama o git: o papel é lido de arquivo,
achando o git-dir comum pelo ``.git`` do próprio caminho. Só o ``--commit``, que já roda dentro do
git, consulta o git; se ele falhar ou passar do prazo, o commit é barrado e a barragem vira uma
linha em ``~/.shopman-trava/<data>.jsonl``.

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
import time
from datetime import datetime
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


def _git_dirs(start: Path) -> tuple[Path, Path, Path] | None:
    """(raiz da árvore, git-dir, git-dir comum) do repositório que contém ``start``, sem subprocesso.

    Sobe até o ``.git``: pasta é o git-dir comum; arquivo traz ``gitdir: X`` e, numa worktree ligada,
    ``X/commondir`` diz o comum, relativo a ``X``. Qualquer erro de leitura: ``None``."""
    try:
        for top in (start, *start.parents):
            dot = top / ".git"
            if dot.is_dir():
                return top.resolve(), dot.resolve(), dot.resolve()
            if dot.is_file():
                text = dot.read_text(encoding="utf-8").strip()
                if not text.startswith("gitdir:"):
                    return None
                git_dir = top / text[len("gitdir:"):].strip()
                link = git_dir / "commondir"
                common = git_dir / link.read_text(encoding="utf-8").strip() if link.is_file() else git_dir
                return top.resolve(), git_dir.resolve(), common.resolve()
    except (OSError, ValueError):
        return None
    return None


def _is_chefe(start: Path, payload: dict) -> bool:
    """A sessão principal (sem ``agent_id``) com o papel ``chefe`` em ``<git-dir comum>/shopman-papeis/``.

    Um lugar só, comum a todas as worktrees do repositório e fora de todas elas; o repositório é o de
    ``start`` (o arquivo editado ou o ``cwd``). Erro de leitura: não é Chefe, e isso é seguro, porque o
    papel só existe se a skill ``/chefe`` o gravou."""
    session = str(payload.get("session_id") or "")
    if payload.get("agent_id") or not session or "/" in session or (dirs := _git_dirs(start)) is None:
        return False
    try:
        return (dirs[2] / "shopman-papeis" / session).read_text(encoding="utf-8").strip() == "chefe"
    except OSError:
        return False


def _chefe_blocked(what: str) -> str:
    return f"o Chefe não edita código: distribua por `make brief` ({what})."


def entered_worktree(payload: dict, root: Path) -> None:
    """``PostToolUse`` do ``EnterWorktree``: a worktree em que a sessão do Chefe acabou de entrar ganha ``papel``.

    O caminho é o ``tool_response.worktreePath`` que o Claude Code entrega, nunca o ``cwd``. Só marca a
    worktree que a ferramenta criou: entrar numa que já existe (``path`` em ``tool_input``) nunca marca,
    nem a ``agent-*`` do executor. Nada para subagente (``agent_id``), sessão sem papel, checkout
    principal (git-dir igual ao comum) ou outro repositório. Erro ao gravar não marca e segue."""
    response = payload.get("tool_response")
    path = response.get("worktreePath") if isinstance(response, dict) else None
    if (payload.get("tool_name") != "EnterWorktree" or not path or (payload.get("tool_input") or {}).get("path")
            or Path(path).name.startswith("agent-") or not _is_chefe(root, payload)):
        return
    here, mine = _git_dirs(Path(path)), _git_dirs(root)
    if here is None or mine is None or here[0] != Path(path).resolve() or here[1] == here[2] or here[2] != mine[2]:
        return
    try:
        (here[1] / "papel").write_text("chefe\n", encoding="utf-8")
    except OSError:
        pass


def check(payload: dict, root: Path) -> str | None:
    """A mensagem que barra a ferramenta, ou ``None`` quando ela pode rodar."""
    tool_input = payload.get("tool_input") or {}
    cwd = Path(payload.get("cwd") or root)
    if payload.get("tool_name") == "Bash":
        if _is_chefe(cwd, payload):
            return None  # o commit do Chefe é do hook do git (``--commit``); o merge do main que traz código passa
        staged = committed_files(str(tool_input.get("command") or ""), cwd)
        code = [f for f in staged if _is_code(f)]
        return _blocked(root, payload, f"commit com código ({', '.join(code[:3])})") if code else None
    if payload.get("tool_name") not in TOOLS:
        return None
    raw = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not raw:
        return None
    target = Path(raw) if os.path.isabs(raw) else cwd / raw
    if needs_decision(target, root, _is_code_for_chefe) and _is_chefe(target.parent, payload):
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


class GitUnavailable(Exception):
    """O git falhou: exceção, prazo estourado ou saída fora de ``ok``. O ``--commit`` barra (falha fechada)."""

    def __init__(self, command: str, reason: str, seconds: float):
        super().__init__(f"`{command}`: {reason}")
        self.command, self.reason, self.seconds = command, reason, seconds


def _git(*args: str, ok: tuple[int, ...] = (0,)) -> list[str]:
    """As linhas da saída do git. Único juiz de falha: o que não for saída em ``ok`` lança ``GitUnavailable``."""
    started, command = time.monotonic(), f"git {' '.join(args)}"
    try:
        done = subprocess.run(["git", "-c", "core.quotePath=off", *args], capture_output=True, text=True, timeout=10)
    except subprocess.TimeoutExpired:
        raise GitUnavailable(command, "passou de 10s", time.monotonic() - started) from None
    except (OSError, subprocess.SubprocessError) as error:
        raise GitUnavailable(command, str(error), time.monotonic() - started) from None
    if done.returncode not in ok:
        reason = f"saiu {done.returncode}: {done.stderr.strip()[:300] or 'sem stderr'}"
        raise GitUnavailable(command, reason, time.monotonic() - started)
    return [line for line in done.stdout.splitlines() if line]


def _record(error: GitUnavailable) -> None:
    """Uma linha por barragem por falha do git, em ``~/.shopman-trava/<data>.jsonl``; gravar é melhor esforço."""
    now = datetime.now().astimezone()
    try:
        line = {"hora": now.isoformat(timespec="seconds"), "worktree": os.getcwd(), "comando": error.command,
                "motivo": error.reason, "duracao_s": round(error.seconds, 3)}
        folder = Path.home() / ".shopman-trava"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{now.date().isoformat()}.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def commit_check() -> str | None:
    """Chamado pelo hook ``prepare-commit-msg`` (``scripts/git-hooks/``) da worktree do Chefe.

    Quem sabe o que entra no commit é o git, no instante dele: lê o índice verdadeiro, sem ler
    comando. Num merge só conta o arquivo que o merge automático do git não produziria (o conflito
    de código resolvido à mão); trazer o ``main`` passa, mesmo mexendo no que o branch já mexeu.
    Git que falha (inclusive sem ``merge-tree --write-tree``, git < 2.38) barra o commit (falha
    fechada) e deixa o registro."""
    try:
        return _commit_check()
    except GitUnavailable as error:
        _record(error)
        return f"a trava não conseguiu consultar o git ({error}): tente de novo; se persistir, confira o repositório."


def _commit_check() -> str | None:
    files = _git("diff", "--cached", "--name-only", "--no-renames")
    merge_head = _git("rev-parse", "--path-format=absolute", "--git-path", "MERGE_HEAD")
    merging = bool(merge_head) and Path(merge_head[0]).is_file()
    if merging:
        auto = _git("merge-tree", "--write-tree", "HEAD", "MERGE_HEAD", ok=(0, 1))  # 1 = conflito, e ainda dá a árvore
        if not auto or not re.fullmatch(r"[0-9a-f]{40,64}", auto[0]):
            raise GitUnavailable("git merge-tree --write-tree HEAD MERGE_HEAD", f"saída sem árvore: {auto[:1]}", 0.0)
        files = _git("diff", "--cached", "--name-only", "--no-renames", auto[0])
    if not (hit := [f for f in files if _is_code_for_chefe(f)]):
        return None
    where = ("resolva o conflito no branch do executor; merge com estratégia ou opção fora do padrão (`-X ours`, "
             "`-s ...`) pode diferir do automático sem edição à mão, e barrar aí é falhar fechado: refaça o merge "
             "padrão ou resolva no branch do executor") if merging else "o código é do executor"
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
    if "--entered-worktree" in sys.argv[1:]:
        entered_worktree(payload, root)
        return 0
    message = check(payload, root)
    if message is None:
        return 0
    print(message, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
