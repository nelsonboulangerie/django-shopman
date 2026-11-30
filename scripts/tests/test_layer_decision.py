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
