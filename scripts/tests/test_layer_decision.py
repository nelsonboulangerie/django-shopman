"""A decisão de camada nas duas portas: o hook antes do primeiro edit e a seção do PR."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from check_camada import is_code, problems_in_text  # noqa: E402
from layer_decision import missing  # noqa: E402
from layer_decision_guard import check  # noqa: E402

GOOD = """Camada: framework (packages/conversational-commerce), movimento inform
A base já resolve: a porta commerce_read.promise já lê o estoque; falta só o molde
Por que não é remendo: a regra vale para qualquer casa e o caminho antigo não cresce
"""


def _edit(root: Path, path: str, session: str = "s1") -> dict:
    return {"tool_name": "Edit", "session_id": session, "cwd": str(root),
            "tool_input": {"file_path": str(root / path)}}


def test_three_lines_written_is_a_decision():
    assert missing(GOOD) == []


def test_placeholder_or_short_line_is_not_a_decision():
    problems = missing("Camada: <onde>\nA base já resolve: nada\nPor que não é remendo: porque sim, é o certo")
    assert any("Camada" in p for p in problems) and any("A base já resolve" in p for p in problems)


def test_first_code_edit_is_blocked_until_the_decision_exists(tmp_path):
    message = check(_edit(tmp_path, "shopman/x.py"), tmp_path)
    assert message and "decisão de camada" in message and "Camada:" in message
    note = tmp_path / ".claude" / "layer-decisions" / "s1.md"
    note.parent.mkdir(parents=True)
    note.write_text(GOOD, encoding="utf-8")
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is None


def test_the_decision_is_per_session(tmp_path):
    note = tmp_path / ".claude" / "layer-decisions" / "s1.md"
    note.parent.mkdir(parents=True)
    note.write_text(GOOD, encoding="utf-8")
    assert check(_edit(tmp_path, "shopman/x.py", session="s2"), tmp_path) is not None


def test_docs_the_decision_itself_and_files_outside_the_repo_are_free(tmp_path):
    assert check(_edit(tmp_path, "docs/plans/x.md"), tmp_path) is None
    assert check(_edit(tmp_path, "CLAUDE.md"), tmp_path) is None
    assert check(_edit(tmp_path, ".claude/layer-decisions/s1.md"), tmp_path) is None
    outside = {"tool_name": "Write", "session_id": "s1", "tool_input": {"file_path": "/tmp/rascunho.py"}}
    assert check(outside, tmp_path) is None


def test_other_tools_pass(tmp_path):
    assert check({"tool_name": "Read", "tool_input": {"file_path": str(tmp_path / "a.py")}}, tmp_path) is None


def test_pr_body_needs_the_section_with_the_three_lines():
    assert problems_in_text("## O que muda\nalgo") == ["o corpo não tem a seção '## Camada'"]
    assert problems_in_text(f"## Camada\n{GOOD}\n## Ficou de fora\nnada") == []


def test_only_documentation_is_not_code():
    assert not is_code("docs/plans/x.md") and not is_code("README.md")
    assert is_code("shopman/storefront/concierge/intents.py") and is_code(".claude/settings.json")


def _repo(tmp_path: Path) -> Path:
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "shopman").mkdir()
    (tmp_path / "shopman" / "x.py").write_text("x = 1\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("a\n")
    return tmp_path


def _bash(root: Path, command: str, session: str = "s1") -> dict:
    return {"tool_name": "Bash", "session_id": session, "cwd": str(root), "tool_input": {"command": command}}


def test_commit_with_code_staged_is_blocked_whatever_edited_it(tmp_path):
    import subprocess

    root = _repo(tmp_path)
    subprocess.run(["git", "-C", str(root), "add", "shopman/x.py"], check=True)
    message = check(_bash(root, 'git commit -m "x"'), root)
    assert message and "commit com código" in message
    note = root / ".claude" / "layer-decisions" / "s1.md"
    note.parent.mkdir(parents=True)
    note.write_text(GOOD, encoding="utf-8")
    assert check(_bash(root, 'git commit -m "x"'), root) is None


def test_commit_of_docs_only_and_other_commands_pass(tmp_path):
    import subprocess

    root = _repo(tmp_path)
    subprocess.run(["git", "-C", str(root), "add", "docs/a.md"], check=True)
    assert check(_bash(root, 'git commit -m "docs"'), root) is None
    assert check(_bash(root, "git status --short"), root) is None


def test_commit_through_cd_or_dash_c_reads_that_repository(tmp_path):
    import subprocess

    root = _repo(tmp_path / "repo")
    subprocess.run(["git", "-C", str(root), "add", "shopman/x.py"], check=True)
    elsewhere = tmp_path
    assert check(_bash(elsewhere, f'cd {root} && git commit -m "x"'), root) is not None
    assert check(_bash(elsewhere, f'git -C {root} commit -m "x"'), root) is not None


def _chefe(root: Path, session: str = "s1", role: str = "chefe") -> None:
    """O papel da sessão, onde a skill grava: no git-dir comum, fora de toda árvore de trabalho."""
    common = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            capture_output=True, text=True, check=True).stdout.strip()
    note = Path(common) / "shopman-papeis" / session
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(f"{role}\n", encoding="utf-8")


def _decided(root: Path, session: str = "s1") -> None:
    note = root / ".claude" / "layer-decisions" / f"{session}.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(GOOD, encoding="utf-8")


_CHEFE_MSG = "o Chefe não edita código: distribua por `make brief`"


def test_chefe_does_not_edit_code_even_with_a_layer_decision(tmp_path):
    _repo(tmp_path)
    _chefe(tmp_path)
    _decided(tmp_path)
    for path in ("shopman/x.py", ".claude/skills/x/SKILL.md", ".claude/settings.json", ".CLAUDE/skills/x/SKILL.md",
                 ".claude/worktrees/w1/shopman/x.py"):
        message = check(_edit(tmp_path, path), tmp_path)
        assert message and message.startswith(_CHEFE_MSG), path


def test_chefe_may_edit_docs_and_a_subagent_of_the_chefe_may_edit_code(tmp_path):
    _repo(tmp_path)
    _chefe(tmp_path)
    _decided(tmp_path)
    assert check(_edit(tmp_path, "docs/x.md"), tmp_path) is None
    assert check({**_edit(tmp_path, "shopman/x.py"), "agent_id": "a1"}, tmp_path) is None


def test_other_role_or_no_role_behaves_as_before(tmp_path):
    _repo(tmp_path)
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is not None  # sem decisão: barra pela decisão
    _decided(tmp_path)
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is None
    _chefe(tmp_path, "s2")  # o papel é da sessão s2; s1 segue livre
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is None
    _chefe(tmp_path, "s1", "executor")
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is None


def test_the_session_role_written_in_one_worktree_holds_in_another_of_the_same_repository(tmp_path):
    main = _repo(tmp_path / "main")
    subprocess.run(["git", "-C", str(main), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "i", "--allow-empty"], check=True)
    one, two = tmp_path / "um", tmp_path / "dois"
    for work in (one, two):
        subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "--detach", str(work)], check=True)
    _chefe(one)  # gravado de dentro da worktree um
    for where in (two, main):
        message = check(_edit(where, "shopman/x.py"), where)
        assert message and message.startswith(_CHEFE_MSG), where


def test_an_old_role_file_in_dot_claude_papeis_makes_no_one_chefe(tmp_path):
    root = _repo(tmp_path)  # o app copia o `.claude/` não rastreado para toda worktree nova: lá o papel é lixo
    old = root / ".claude" / "papeis" / "s1"
    old.parent.mkdir(parents=True)
    old.write_text("chefe\n", encoding="utf-8")
    _decided(root)
    assert check(_edit(root, "shopman/x.py"), root) is None


def test_chefe_bash_commit_is_the_git_hooks_business_not_the_pretooluse(tmp_path):
    root = _repo(tmp_path)
    _chefe(root)  # sem decisão de camada: o Chefe não escreve código, então a decisão não se aplica
    subprocess.run(["git", "-C", str(root), "add", "shopman/x.py"], check=True)
    assert check(_bash(root, 'git commit -m "x"'), root) is None
    assert check(_bash(root, 'git commit -m "x"', "outra"), root) is not None  # sessão sem papel: regra de sempre


def test_non_chefe_git_mv_commit_reads_only_the_stage_as_before(tmp_path):
    import subprocess

    root = _repo(tmp_path)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "i"], check=True)
    subprocess.run(["git", "-C", str(root), "mv", "shopman/x.py", "docs/x.py"], check=True)
    assert check(_bash(root, 'git commit -m "x"'), root) is None  # o rename conta como docs, como no main


# O hook do git (``prepare-commit-msg``): repositórios temporários, nunca o real.

_SCRIPTS = Path(__file__).resolve().parents[1]


def _g(where: Path, *args: str):
    import subprocess

    return subprocess.run(["git", "-C", str(where), "-c", "user.email=a@b", "-c", "user.name=a", *args],
                          capture_output=True, text=True)


def _hooked(tmp_path: Path, marked: bool = True) -> tuple[Path, Path]:
    """Um repositório com o hook instalado e uma worktree marcada ``chefe``. Devolve (principal, worktree)."""
    import shutil

    main = tmp_path / "repo com espaço"  # o espaço faz parte do caso
    (main / "scripts").mkdir(parents=True)
    _g(main, "init", "-q", "-b", "main")
    for name in ("layer_decision_guard.py", "layer_decision.py"):
        shutil.copy(_SCRIPTS / name, main / "scripts" / name)
    shutil.copytree(_SCRIPTS / "git-hooks", main / "scripts" / "git-hooks")  # a skill instala dali
    (main / "shopman").mkdir()
    (main / "shopman" / "x.py").write_text("x = 1\n")
    (main / "docs").mkdir()
    (main / "docs" / "a.md").write_text("a\n")
    _g(main, "add", ".")
    _g(main, "commit", "-q", "-m", "base")
    hook = main / ".git" / "hooks" / "prepare-commit-msg"
    shutil.copy(_SCRIPTS / "git-hooks" / "prepare-commit-msg", hook)
    hook.chmod(0o755)
    work = tmp_path / "wt com espaço"  # `-C`/`cd` com espaço: o hook roda dentro do commit, sem ler caminho
    _g(main, "worktree", "add", "-q", str(work), "-b", "wt")
    if marked:
        git_dir = _g(work, "rev-parse", "--absolute-git-dir").stdout.strip()
        (Path(git_dir) / "papel").write_text("chefe\n")
    return main, work


def _refused(result) -> None:
    assert result.returncode != 0 and "o Chefe não edita código" in result.stderr, result


def test_git_hook_refuses_the_chefe_committing_code_however_it_was_written(tmp_path):
    main, work = _hooked(tmp_path)
    (work / "shopman" / "x.py").write_text("x = 2\n")  # escrito por Bash, sed, script: tanto faz
    _refused(_g(work, "commit", "-a", "--no-verify", "-m", "# nada a ver"))  # --no-verify não pula este hook
    _refused(_g(work, "commit", "shopman/x.py", "-m", "caminho no comando"))
    _g(work, "checkout", "-q", "shopman/x.py")
    assert _g(work, "mv", "shopman/x.py", "docs/x.md").returncode == 0  # git mv de código para docs, árvore limpa
    _refused(_g(work, "commit", "-m", "mv"))
    assert (work / "shopman" / "x.py").exists() is False  # o commit foi abortado, o índice segue como estava
    _g(work, "reset", "-q", "--hard")


def test_git_hook_refuses_cherry_picked_code_and_hand_resolved_code_conflict(tmp_path):
    main, work = _hooked(tmp_path)
    _g(main, "checkout", "-q", "-b", "outro")
    (main / "shopman" / "x.py").write_text("x = 3\n")
    _g(main, "commit", "-qam", "codigo do executor")  # o checkout principal não tem papel: livre
    _g(main, "checkout", "-q", "main")
    _refused(_g(work, "cherry-pick", "outro"))
    _g(work, "cherry-pick", "--abort")
    free = tmp_path / "free"  # sem papel: o executor commita código; o branch dele vira o do Chefe sem commit
    _g(main, "worktree", "add", "-q", str(free), "-b", "ex")
    (free / "shopman" / "x.py").write_text("x = 4\n")
    _g(free, "commit", "-qam", "x")
    _g(work, "reset", "-q", "--hard", "ex")
    (main / "shopman" / "x.py").write_text("x = 5\n")
    _g(main, "commit", "-qam", "outra mudança")
    assert _g(work, "merge", "main", "--no-commit").returncode != 0  # conflito de código
    (work / "shopman" / "x.py").write_text("x = 6\n")
    _g(work, "add", "shopman/x.py")
    result = _g(work, "commit", "--no-edit")
    _refused(result)
    assert "resolva o conflito no branch do executor" in result.stderr
    assert "falhar fechado" in result.stderr and "-X ours" in result.stderr


def test_git_hook_lets_docs_a_worktree_without_role_merges_of_main_and_docs_rebases_pass(tmp_path):
    main, work = _hooked(tmp_path)
    (work / "docs" / "a.md").write_text("b\n")
    assert _g(work, "commit", "-qam", "docs").returncode == 0
    assert _g(work, "commit", "--amend", "-qm", "docs de novo").returncode == 0
    # worktree sem papel: código livre, o hook é nulo
    free = tmp_path / "free"
    _g(main, "worktree", "add", "-q", str(free), "-b", "free")
    (free / "shopman" / "x.py").write_text("x = 7\n")
    assert _g(free, "commit", "-qam", "código do executor").returncode == 0
    # merge do main que traz código passa: o arquivo não difere dos dois pais
    (main / "shopman" / "x.py").write_text("x = 8\n")
    _g(main, "commit", "-qam", "código no main")
    assert _g(work, "merge", "main", "--no-edit").returncode == 0
    # rebase de commits de docs
    (work / "docs" / "b.md").write_text("1\n")
    _g(work, "add", "docs/b.md")
    assert _g(work, "commit", "-qm", "b").returncode == 0
    (main / "docs" / "c.md").write_text("2\n")
    _g(main, "add", "docs/c.md")
    _g(main, "commit", "-qm", "c")
    assert _g(work, "rebase", "main").returncode == 0


def test_git_hook_clean_merge_of_main_passes_even_in_a_file_the_branch_already_changed(tmp_path):
    main, work = _hooked(tmp_path)
    code = main / "shopman" / "x.py"
    code.write_text("a = 1\nb = 2\nc = 3\n")
    _g(main, "commit", "-qam", "três linhas")
    _g(work, "merge", "-q", "main")  # o branch do Chefe herda a base nova
    free = tmp_path / "free"
    _g(main, "worktree", "add", "-q", str(free), "-b", "ex")
    _g(free, "merge", "-q", "main")
    (free / "shopman" / "x.py").write_text("a = 10\nb = 2\nc = 3\n")
    _g(free, "commit", "-qam", "código do executor")
    _g(work, "reset", "-q", "--hard", "ex")
    code.write_text("a = 1\nb = 2\nc = 30\n")  # o main mexe em outro trecho do mesmo arquivo
    (main / "shopman" / "novo.py").write_text("n = 1\n")  # e traz um arquivo de código novo
    _g(main, "add", ".")
    _g(main, "commit", "-qm", "main muda")
    result = _g(work, "merge", "main", "--no-edit")
    assert result.returncode == 0, result.stderr
    assert (work / "shopman" / "x.py").read_text() == "a = 10\nb = 2\nc = 30\n"


def _call(cwd: Path, **extra) -> dict:
    return {"tool_name": "Read", "session_id": "s1", "cwd": str(cwd), "tool_input": {}, **extra}


_SKILL = _SCRIPTS.parent / ".claude" / "skills" / "chefe" / "SKILL.md"


def _skill(where: Path, session: str = "s1"):
    """Roda o bloco ``sh`` da skill ``/chefe``, como o Chefe o roda, dentro de ``where``."""
    block = re.search(r"```sh\n(.*?)```", _SKILL.read_text(encoding="utf-8"), re.S)
    assert block, "a skill /chefe não tem o bloco sh que grava o papel"
    return subprocess.run(["bash", "-c", block.group(1)], cwd=where, capture_output=True, text=True,
                          env={**os.environ, "CLAUDE_CODE_SESSION_ID": session})


def _git_dir(where: Path) -> Path:
    return Path(_g(where, "rev-parse", "--absolute-git-dir").stdout.strip())


def _marked(main: Path) -> list[str]:
    return sorted(p.parent.name for p in (main / ".git").rglob("papel"))


def test_the_chefe_looking_inside_another_sessions_worktree_does_not_mark_it(tmp_path):
    main, work = _hooked(tmp_path, marked=False)  # "wt com espaço": nome livre, não `agent-*`
    _chefe(main)
    message = check(_edit(work, "shopman/x.py"), work)
    assert message and message.startswith(_CHEFE_MSG)  # é o Chefe, e o cwd dele está na worktree da outra sessão
    for root in (main, work):
        for call in (_call(work), _bash(work, "git status"), _edit(work, "docs/a.md")):
            assert check(call, root) is None
    assert _marked(main) == []
    (work / "shopman" / "x.py").write_text("x = 2\n")
    assert _g(work, "commit", "-qam", "código da outra sessão").returncode == 0


def test_the_skill_marks_the_worktree_where_it_is_called_and_refuses_the_main_checkout(tmp_path):
    main, work = _hooked(tmp_path, marked=False)
    (main / ".git" / "hooks" / "prepare-commit-msg").unlink()  # a skill instala
    refused = _skill(main)
    assert refused.returncode != 0 and "entre numa worktree" in refused.stderr, refused
    assert _marked(main) == [] and not (main / ".git" / "shopman-papeis").exists()
    done = _skill(work)
    assert done.returncode == 0, done.stderr
    assert (_git_dir(work) / "papel").read_text().strip() == "chefe"
    assert (main / ".git" / "shopman-papeis" / "s1").read_text().strip() == "chefe"
    assert (main / ".git" / "hooks" / "prepare-commit-msg").exists()
    message = check(_edit(work, "shopman/x.py"), work)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_does_not_commit_code(tmp_path):
    main, work = _hooked(tmp_path, marked=False)
    assert _skill(work).returncode == 0
    (work / "shopman" / "x.py").write_text("x = 2\n")
    _refused(_g(work, "commit", "-qam", "código do Chefe"))


def _entered(path: Path, root: Path, **extra):
    """O ``PostToolUse`` do ``EnterWorktree``, pelo comando que o settings roda."""
    payload = {"hook_event_name": "PostToolUse", "tool_name": "EnterWorktree", "session_id": "s1", "cwd": str(path),
               "tool_input": {"name": path.name},
               "tool_response": {"worktreePath": str(path), "worktreeBranch": path.name, "message": "Entered"}, **extra}
    return subprocess.run([sys.executable, str(root / "scripts" / "layer_decision_guard.py"), "--entered-worktree"],
                          input=json.dumps(payload), capture_output=True, text=True,
                          env={**os.environ, "CLAUDE_PROJECT_DIR": str(root)})


def test_post_tool_use_of_enter_worktree_marks_the_chefes_new_worktree_and_not_a_subagents(tmp_path):
    main, work = _hooked(tmp_path, marked=False)
    _chefe(main)
    sub = tmp_path / "sub"
    _g(main, "worktree", "add", "-q", str(sub), "-b", "sub")
    for result in (_entered(sub, main, agent_id="a1"), _entered(main, main), _entered(work, main, session_id="outra")):
        assert result.returncode == 0, result.stderr
    assert _marked(main) == []  # subagente, checkout principal e sessão sem papel: nada
    assert _entered(work, main).returncode == 0
    assert _marked(main) == [_git_dir(work).name]
    (work / "shopman" / "x.py").write_text("x = 2\n")
    _refused(_g(work, "commit", "-qam", "código"))
    (sub / "shopman" / "x.py").write_text("x = 3\n")
    assert _g(sub, "commit", "-qam", "código do subagente").returncode == 0


def test_git_hook_passes_a_docs_commit_with_an_accented_name_and_the_executors_agent_worktree_is_not_marked(tmp_path):
    main, work = _hooked(tmp_path, marked=False)
    (work / "docs" / "café.md").write_text("c\n")
    assert _g(work, "add", "docs/café.md").returncode == 0
    assert _g(work, "commit", "-qm", "docs com acento").returncode == 0
    _chefe(main)
    agent = tmp_path / "agent-x"  # nome que o harness dá à worktree do subagente
    _g(main, "worktree", "add", "-q", str(agent), "-b", "agent-x")
    assert check(_call(agent), main) is None
    assert _entered(agent, main).returncode == 0  # nem quando o EnterWorktree a cria
    assert _entered(agent, main, tool_input={"path": str(agent)}).returncode == 0
    assert _skill(agent).returncode != 0 and _marked(main) == []  # por caminho nenhum
    assert _entered(work, main).returncode == 0  # a do Chefe, de nome comum, criada pela ferramenta, marca
    assert _marked(main) == [_git_dir(work).name]


def test_entering_an_existing_worktree_by_path_never_marks_it(tmp_path):
    main, work = _hooked(tmp_path, marked=False)
    _chefe(main)
    assert _entered(work, main, tool_input={"path": str(work)}).returncode == 0
    assert _marked(main) == []


def test_marking_never_writes_in_another_repository_and_a_failed_write_keeps_the_edit_wall(tmp_path, monkeypatch):
    import layer_decision_guard as guard

    main, work = _hooked(tmp_path / "um", marked=False)
    other, other_work = _hooked(tmp_path / "outro", marked=False)
    _chefe(main)
    assert _entered(other_work, main).returncode == 0  # worktree de outro repositório: não grava lá
    assert _marked(other) == []
    real = Path.write_text

    def deny(self, *a, **k):
        if self.name == "papel":
            raise PermissionError("negado")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", deny)
    entered = {"tool_name": "EnterWorktree", "session_id": "s1", "tool_response": {"worktreePath": str(work)}}
    assert guard.entered_worktree(entered, main) is None  # git-dir não gravável: não marca e não derruba
    assert _marked(main) == []
    message = check(_edit(main, "shopman/x.py"), main)
    assert message and message.startswith(_CHEFE_MSG)



def test_the_role_is_read_without_a_subprocess_in_a_linked_worktree_and_in_the_main_checkout(tmp_path, monkeypatch):
    import layer_decision_guard as guard

    main, work = _hooked(tmp_path, marked=False)
    _chefe(main)

    def forbidden(*a, **k):
        raise AssertionError(f"o caminho quente chamou subprocesso: {a}")

    monkeypatch.setattr(guard.subprocess, "run", forbidden)
    for where in (work, main):
        message = check(_edit(where, "shopman/x.py"), where)
        assert message and message.startswith(_CHEFE_MSG), where
    assert check(_edit(work, "shopman/x.py", "outra"), work) is not None  # sessão sem papel: regra de sempre
    assert check(_bash(work, 'git commit -m "x"'), work) is None  # o commit do Chefe é do hook do git


def test_a_git_timeout_in_the_commit_check_blocks_the_commit_and_leaves_a_record(tmp_path, monkeypatch):
    import layer_decision_guard as guard

    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    monkeypatch.chdir(_repo(tmp_path / "repo"))

    def slow(cmd, *a, **k):
        raise subprocess.TimeoutExpired(cmd, 10)

    monkeypatch.setattr(guard.subprocess, "run", slow)
    message = guard.commit_check()
    assert message and message.startswith("a trava não conseguiu consultar o git (") and "tente de novo" in message
    records = list((tmp_path / "casa" / ".shopman-trava").glob("*.jsonl"))
    assert len(records) == 1
    line = json.loads(records[0].read_text(encoding="utf-8").splitlines()[0])
    assert set(line) == {"hora", "worktree", "comando", "motivo", "duracao_s"}
    assert line["comando"].startswith("git diff --cached") and line["motivo"] == "passou de 10s"
    assert Path(line["worktree"]).resolve() == (tmp_path / "repo").resolve()


@pytest.mark.parametrize("fails, merge", [("diff --cached", False), ("--git-path", False), ("merge-tree", True)])
def test_a_git_that_exits_nonzero_in_the_commit_check_blocks_the_commit_and_leaves_a_record(tmp_path, fails, merge):
    import shutil

    main, work = _hooked(tmp_path)
    fake = tmp_path / "bin" / "git"  # o git de verdade, menos `fails`, que sai 128
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\ncase " $* " in *" {fails} "*) echo "fatal: índice ilegível" >&2; exit 128;; esac\n'
                    f'exec "{shutil.which("git")}" "$@"\n')
    fake.chmod(0o755)
    (main / "shopman" / "x.py").write_text("x = 9\n")
    _g(main, "commit", "-qam", "código no main")
    if merge:
        assert _g(work, "merge", "main", "--no-commit", "--no-ff").returncode == 0  # limpo: sem a falha, passa
    else:
        (work / "shopman" / "x.py").write_text("x = 2\n")
        _g(work, "add", "shopman/x.py")
    # o que o `prepare-commit-msg` roda; pelo commit, o git põe o exec-path dele à frente do PATH
    env = {**os.environ, "HOME": str(tmp_path / "casa"), "PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}
    result = subprocess.run([sys.executable, str(main / "scripts" / "layer_decision_guard.py"), "--commit"],
                            cwd=work, env=env, capture_output=True, text=True)
    assert result.returncode != 0 and "a trava não conseguiu consultar o git" in result.stderr, result
    line = json.loads(next((tmp_path / "casa" / ".shopman-trava").glob("*.jsonl")).read_text(encoding="utf-8"))
    assert fails in line["comando"] and line["motivo"] == "saiu 128: fatal: índice ilegível"
