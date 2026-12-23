"""A nota mora só no ``FiscalDocument``: nenhum código lê ou grava a nota em ``Order.data`` (#3448).

A trava lê o código de produção pela AST: todo nome ``nfce_`` é de uma lista fechada, e a
chave da nota só aparece como campo de contrato numa função que não grava ``data``.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

ROOT = Path(__file__).resolve().parents[3]

NOTE_KEYS = frozenset("""
    nfce_access_key nfce_authorized_at nfce_number nfce_series nfce_protocol nfce_xml_url
    nfce_danfe_url nfce_qrcode_url nfce_status nfce_cancelled nfce_cancellation_protocol
""".split())
# Os outros nomes ``nfce_`` que existem e não são a nota (BI do Yooga, ação do
# Gestor, envio do e-mail, notas de devolução).
OTHER_NAMES = frozenset({"nfce_id", "nfce_cancel", "nfce_email_sent_at", "nfce_return_notes"})
# Campo de contrato com o nome de uma chave da nota: o ``nfce_number`` das Últimas
# vendas do PDV e o ``nfce_access_key`` da impressão da DANFE.
EXCEPTIONS = {
    ("shopman/backstage/projections/pos.py", "nfce_number"),
    ("shopman/backstage/services/order_danfe.py", "nfce_access_key"),
}


_EXCEPTION_FILES = frozenset(rel for rel, _key in EXCEPTIONS)


def _production_files():
    for top in ("shopman", "packages", "config"):
        for path in (ROOT / top).rglob("*.py"):
            parts = path.relative_to(ROOT).parts
            if any(part in {"tests", "migrations", "node_modules", ".venv"} for part in parts):
                continue
            if path.name.startswith("test_") or path.name == "conftest.py":
                continue
            yield path


def _is_data(node) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "data"


def _writes_data(function) -> bool:
    """A função grava o ``data`` de alguém (``x.data = ``, ``x.data[...] = ``, ``x.data.update``)."""
    for node in ast.walk(function):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"update", "setdefault"} and _is_data(node.func.value):
                return True
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        for target in targets if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) else []:
            if _is_data(target) or (isinstance(target, ast.Subscript) and _is_data(target.value)):
                return True
    return False


def _offenders():
    found = []
    for path in _production_files():
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        # A exceção é só a chave de um dicionário literal numa função que não grava ``data``.
        # Só o arquivo de uma exceção a consulta, então só ele a calcula (#5798).
        clean = {
            id(key)
            for function in ast.walk(tree)
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and not _writes_data(function)
            for literal in ast.walk(function) if isinstance(literal, ast.Dict)
            for key in literal.keys
        } if rel in _EXCEPTION_FILES else set()
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg:
                text = node.arg  # o filtro ``data__nfce_...=`` é nome de argumento, não texto
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
            else:
                continue
            if text in NOTE_KEYS and (rel, text) in EXCEPTIONS and id(node) in clean:
                continue
            if text.startswith(("nfce_", "data__nfce_")) and text not in OTHER_NAMES:
                found.append(f"{rel}:{node.lineno} {text!r}")
    return found


def test_nenhum_codigo_le_ou_grava_a_nota_no_pedido():
    offenders = _offenders()

    assert not offenders, (
        "a nota mora no FiscalDocument; leia por shopman.shop.services.fiscal.note(order): "
        + ", ".join(offenders)
    )


def test_a_trava_enxerga_o_que_procura():
    rels = {path.relative_to(ROOT).as_posix() for path in _production_files()}

    assert "shopman/shop/services/fiscal.py" in rels
    assert "shopman/backstage/projections/pos.py" in rels
    assert not any("/tests/" in rel or "/migrations/" in rel for rel in rels)


@pytest.mark.parametrize("body", [
    'order.data.update({"nfce_number": 123})',
    'payload = {"nfce_number": 123}\n    order.data.update(payload)',
    'return order.data.get("nfce_" + "access_key")',
    'return order.data.get("nfce_number")',
    'return order.objects.filter(data__nfce_access_key__isnull=True)',
])
def test_a_excecao_nao_aceita_o_espelho(tmp_path, monkeypatch, body):
    path = tmp_path / "shopman/backstage/projections/pos.py"
    path.parent.mkdir(parents=True)
    path.write_text(f"def bad(order):\n    {body}\n")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)

    assert _offenders()
