"""A decisão de camada nas duas portas: o hook antes do primeiro edit e a seção do PR."""

from __future__ import annotations

import sys
from pathlib import Path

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


def _chefe(root: Path, session: str = "s1") -> None:
    note = root / ".claude" / "papeis" / session
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("chefe\n", encoding="utf-8")


def _decided(root: Path, session: str = "s1") -> None:
    note = root / ".claude" / "layer-decisions" / f"{session}.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(GOOD, encoding="utf-8")


def test_chefe_does_not_edit_code_even_with_a_layer_decision(tmp_path):
    _chefe(tmp_path)
    _decided(tmp_path)
    for path in ("shopman/x.py", ".claude/skills/x/SKILL.md", ".claude/settings.json"):
        message = check(_edit(tmp_path, path), tmp_path)
        assert message and message.startswith("o Chefe não edita código: distribua por `make brief`")


def test_chefe_does_not_commit_code(tmp_path):
    import subprocess

    root = _repo(tmp_path)
    _chefe(root)
    _decided(root)
    subprocess.run(["git", "-C", str(root), "add", "shopman/x.py"], check=True)
    message = check(_bash(root, 'git commit -m "x"'), root)
    assert message and "o Chefe não edita código" in message


def test_chefe_may_edit_docs_and_a_subagent_of_the_chefe_may_edit_code(tmp_path):
    _chefe(tmp_path)
    _decided(tmp_path)
    assert check(_edit(tmp_path, "docs/x.md"), tmp_path) is None
    assert check({**_edit(tmp_path, "shopman/x.py"), "agent_id": "a1"}, tmp_path) is None


def test_other_role_or_no_role_behaves_as_before(tmp_path):
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is not None  # sem decisão: barra pela decisão
    _decided(tmp_path)
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is None
    _chefe(tmp_path, "s2")  # o papel é da sessão s2; s1 segue livre
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is None
    (tmp_path / ".claude" / "papeis" / "s1").write_text("executor\n", encoding="utf-8")
    assert check(_edit(tmp_path, "shopman/x.py"), tmp_path) is None


def test_chefe_commit_through_quoted_paths_and_edit_with_other_case_are_blocked(tmp_path):
    import subprocess

    root = _repo(tmp_path / "repo")
    _chefe(root)
    subprocess.run(["git", "-C", str(root), "add", "shopman/x.py"], check=True)
    for command in (f'git -C "{root}" commit -m "x"', f"cd '{root}' && git commit -m x"):
        message = check(_bash(tmp_path, command), root)
        assert message and message.startswith("o Chefe não edita código: distribua por `make brief`")
    message = check(_edit(root, ".CLAUDE/skills/x/SKILL.md"), root)
    assert message and message.startswith("o Chefe não edita código: distribua por `make brief`")


_CHEFE_MSG = "o Chefe não edita código: distribua por `make brief`"


def test_chefe_edit_inside_a_worktree_path_counts_as_the_path_in_the_worktree(tmp_path):
    _chefe(tmp_path)
    message = check(_edit(tmp_path, ".claude/worktrees/w1/shopman/x.py"), tmp_path)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_role_is_read_from_the_main_checkout_in_any_worktree(tmp_path):
    import subprocess

    main = _repo(tmp_path / "main")
    subprocess.run(["git", "-C", str(main), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "i", "--allow-empty"], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(work)], check=True)
    _chefe(main)  # o papel só existe no checkout principal
    message = check(_edit(work, "shopman/x.py"), work)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_add_and_commit_in_one_command_is_blocked(tmp_path):
    root = _repo(tmp_path)
    _chefe(root)
    message = check(_bash(root, 'git add shopman/x.py && git commit -m "x"'), root)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_git_mv_of_code_out_is_blocked(tmp_path):
    import subprocess

    root = _repo(tmp_path)
    _chefe(root)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "i"], check=True)
    subprocess.run(["git", "-C", str(root), "mv", "shopman/x.py", "docs/x.py"], check=True)
    message = check(_bash(root, 'git commit -m "x"'), root)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_add_of_directory_dot_or_all_flag_and_commit_is_blocked(tmp_path):
    root = _repo(tmp_path)
    _chefe(root)
    (root / ".claude" / "skills").mkdir(parents=True)
    (root / ".claude" / "skills" / "SKILL.md").write_text("s\n")
    for add in ("git add .claude/skills", "git add .", "git add -A"):
        message = check(_bash(root, f'{add} && git commit -m "x"'), root)
        assert message and message.startswith(_CHEFE_MSG), add


def test_chefe_role_in_root_is_read_even_when_root_sits_inside_another_git_repo(tmp_path):
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    inner = tmp_path / "inner"
    inner.mkdir()
    _chefe(inner)
    message = check(_edit(inner, "shopman/x.py"), inner)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_commit_is_blocked_by_any_code_in_the_tree_whatever_the_command_says(tmp_path):
    import subprocess

    root = _repo(tmp_path)
    _chefe(root)
    for command in ('git add "$PWD/shopman/x.py" && git commit -m x', "git commit -m x  # nada a ver"):
        message = check(_bash(root, command), root)
        assert message and message.startswith(_CHEFE_MSG), command
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "i"], check=True)
    assert check(_bash(root, 'git commit -m "x"'), root) is None  # árvore limpa
    subprocess.run(["git", "-C", str(root), "mv", "shopman/x.py", "docs/x.py"], check=True)
    assert check(_bash(root, 'git commit -m "x"'), root).startswith(_CHEFE_MSG)


def test_chefe_git_mv_and_commit_in_one_line_is_blocked_when_the_tree_has_code(tmp_path):
    root = _repo(tmp_path)
    _chefe(root)
    (root / "shopman" / "y.py").write_text("y = 1\n")
    message = check(_bash(root, 'git mv shopman/x.py docs/x.py && git commit -m "x"'), root)
    assert message and message.startswith(_CHEFE_MSG)


def test_non_chefe_git_mv_commit_reads_only_the_stage_as_before(tmp_path):
    import subprocess

    root = _repo(tmp_path)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "i"], check=True)
    subprocess.run(["git", "-C", str(root), "mv", "shopman/x.py", "docs/x.py"], check=True)
    assert check(_bash(root, 'git commit -m "x"'), root) is None  # o rename conta como docs, como no main
