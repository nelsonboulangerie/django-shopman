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


_CHEFE_MSG = "o Chefe não edita código: distribua por `make brief`"


def test_chefe_does_not_edit_code_even_with_a_layer_decision(tmp_path):
    _chefe(tmp_path)
    _decided(tmp_path)
    for path in ("shopman/x.py", ".claude/skills/x/SKILL.md", ".claude/settings.json", ".CLAUDE/skills/x/SKILL.md",
                 ".claude/worktrees/w1/shopman/x.py"):
        message = check(_edit(tmp_path, path), tmp_path)
        assert message and message.startswith(_CHEFE_MSG), path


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


def test_chefe_role_is_read_from_the_main_checkout_in_any_worktree(tmp_path):
    import subprocess

    main = _repo(tmp_path / "main")
    subprocess.run(["git", "-C", str(main), "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "i", "--allow-empty"], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(work)], check=True)
    _chefe(main)  # o papel só existe no checkout principal
    message = check(_edit(work, "shopman/x.py"), work)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_role_in_root_is_read_even_when_root_sits_inside_another_git_repo(tmp_path):
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    inner = tmp_path / "inner"
    inner.mkdir()
    _chefe(inner)
    message = check(_edit(inner, "shopman/x.py"), inner)
    assert message and message.startswith(_CHEFE_MSG)


def test_chefe_bash_commit_is_the_git_hooks_business_not_the_pretooluse(tmp_path):
    import subprocess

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


def test_pretooluse_marks_the_chefes_worktree_and_only_it(tmp_path):
    main, work = _hooked(tmp_path, marked=False)
    _chefe(main)  # o papel da sessão, que a skill grava
    (work / "shopman" / "x.py").write_text("x = 2\n")
    assert _g(work, "commit", "-qam", "livre").returncode == 0  # sem marca, o hook é nulo
    _g(work, "reset", "-q", "--hard", "HEAD~1")
    assert check(_call(main), main) is None  # (c) cwd no checkout principal: não marca
    assert not (main / ".git" / "papel").exists()
    assert check(_call(work, agent_id="a1"), main) is None  # (b) subagente: a worktree fica livre
    assert not list((main / ".git" / "worktrees").glob("*/papel"))
    assert check(_call(work), main) is None  # (a) o Chefe numa worktree sem marca: marca
    (work / "shopman" / "x.py").write_text("x = 3\n")
    _refused(_g(work, "commit", "-qam", "código"))


def test_git_hook_passes_a_docs_commit_with_an_accented_name_and_the_executors_agent_worktree_is_not_marked(tmp_path):
    main, work = _hooked(tmp_path)
    (work / "docs" / "café.md").write_text("c\n")
    assert _g(work, "add", "docs/café.md").returncode == 0
    assert _g(work, "commit", "-qm", "docs com acento").returncode == 0
    (Path(_g(work, "rev-parse", "--absolute-git-dir").stdout.strip()) / "papel").unlink()  # volta a worktree à de antes da marca
    _chefe(main)
    agent = tmp_path / "agent-x"  # nome que o harness dá à worktree do subagente
    _g(main, "worktree", "add", "-q", str(agent), "-b", "agent-x")
    assert check(_call(agent), main) is None
    assert not list((main / ".git" / "worktrees").glob("agent-x/papel"))
    assert check(_call(tmp_path / "wt com espaço"), main) is None  # a do Chefe, de nome comum, marca
    assert list((main / ".git" / "worktrees").glob("wt*/papel"))


def test_marking_never_writes_in_a_surrounding_repository_and_a_failed_write_keeps_the_edit_wall(tmp_path, monkeypatch):
    main, work = _hooked(tmp_path / "um", marked=False)
    other, other_work = _hooked(tmp_path / "outro", marked=False)
    _chefe(main)
    assert check(_call(other_work), main) is None  # cwd em outro repositório: não grava lá
    assert not list((other / ".git" / "worktrees").glob("*/papel"))
    enclosed = main / "sub"  # root que não é a raiz do repositório que o envolve
    enclosed.mkdir()
    _chefe(enclosed)
    assert check(_call(work), enclosed) is None
    assert not list((main / ".git" / "worktrees").glob("*/papel"))
    real = Path.write_text

    def deny(self, *a, **k):
        if self.name == "papel":
            raise PermissionError("negado")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", deny)
    assert check(_call(work), main) is None  # git-dir não gravável: não marca e não derruba
    message = check(_edit(main, "shopman/x.py"), main)
    assert message and message.startswith(_CHEFE_MSG)
