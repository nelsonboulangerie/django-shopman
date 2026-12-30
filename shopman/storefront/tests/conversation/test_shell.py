"""O que a casca (quem recebe a mensagem e roda o turno) deve à loja. Ela ainda não existe: a trava já espera por ela."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SHOPMAN = Path(__file__).resolve().parents[3]
RUNS_THE_TURN = {"shopman.shop.conversational.kernel.turn", "shopman.storefront.conversation.closing"}


def forgets_the_document(source: str) -> bool:
    """O módulo roda o turno, ou monta a loja que fecha, e não chama ``typed_document``: o CPF iria à IA e ao registro."""
    tree = ast.parse(source)
    imported = {name for node in ast.walk(tree) for name in (
        [f"{node.module}.{alias.name}" for alias in node.names] + [node.module or ""] if isinstance(node, ast.ImportFrom)
        else [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])}
    called = {getattr(node.func, "id", getattr(node.func, "attr", "")) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    return bool(imported & RUNS_THE_TURN) and "typed_document" not in called


@pytest.mark.parametrize("source, forgets", [
    ("from shopman.shop.conversational.kernel.turn import turn\nturn('1')", True),
    ("from shopman.shop.conversational.kernel import turn\nturn.turn('1')", True),
    ("from shopman.storefront.conversation import closing\nclosing.ClosingStore()", True),
    ("from shopman.storefront.conversation.closing import ClosingStore", True),
    ("from shopman.storefront.conversation.document import typed_document\nfrom shopman.shop.conversational.kernel.turn import turn", True),
    ("from shopman.shop.conversational.kernel.turn import turn\ntyped_document('oi')\nturn('1')", False),
    ("from shopman.storefront.conversation import reading", False),
])
def test_the_lock_sees_a_shell_that_forgets(source, forgets):
    assert forgets_the_document(source) is forgets


def test_whoever_runs_the_turn_takes_the_document_out_before_the_model():
    modules = [path for path in SHOPMAN.rglob("*.py") if "tests" not in path.parts and "migrations" not in path.parts]
    assert SHOPMAN / "storefront/conversation/closing.py" in modules
    assert not [str(path.relative_to(SHOPMAN)) for path in modules if forgets_the_document(path.read_text(encoding="utf-8"))]
