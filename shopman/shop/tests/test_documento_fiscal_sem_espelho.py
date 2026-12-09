"""A nota mora só no ``FiscalDocument``: nenhum código lê ou grava a nota em ``Order.data`` (#3448).

Até a #3448 as chaves ``nfce_*`` do pedido eram espelho do documento, e dois
lugares com a mesma nota divergem (o espelho podia sumir sob uma gravação
concorrente do ``data``). Esta trava lê o código de produção pela AST: nenhuma
constante de texto é uma das chaves da nota nem um filtro ``data__nfce_``.

As duas exceções são nomes de campo de contrato que já existiam, e não leem nem
gravam ``Order.data``: o ``nfce_number`` da projection de Últimas vendas do PDV
e o ``nfce_access_key`` do conteúdo da impressão da DANFE.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

NOTE_KEYS = frozenset({
    "nfce_access_key",
    "nfce_authorized_at",
    "nfce_number",
    "nfce_series",
    "nfce_protocol",
    "nfce_xml_url",
    "nfce_danfe_url",
    "nfce_qrcode_url",
    "nfce_status",
    "nfce_cancelled",
    "nfce_cancellation_protocol",
})

# Campo de contrato com o mesmo nome, que não é chave de ``Order.data``: só como
# chave do dicionário que o arquivo devolve.
EXCEPTIONS = {
    ("shopman/backstage/projections/pos.py", "nfce_number"),
    ("shopman/backstage/services/order_danfe.py", "nfce_access_key"),
}


def _production_files():
    for top in ("shopman", "packages", "config"):
        for path in (ROOT / top).rglob("*.py"):
            parts = path.relative_to(ROOT).parts
            if any(part in {"tests", "migrations", "node_modules", ".venv"} for part in parts):
                continue
            if path.name.startswith("test_") or path.name == "conftest.py":
                continue
            yield path


def _is_output(parent, literal) -> bool:
    """O dicionário literal sai como resposta, e não vai para dentro de um ``data``."""
    if isinstance(parent, ast.Return):
        return True
    if isinstance(parent, ast.Assign) and parent.value is literal:
        return all(isinstance(t, ast.Name) and t.id != "data" for t in parent.targets)
    if isinstance(parent, ast.Call) and literal in parent.args:
        return isinstance(parent.func, ast.Attribute) and parent.func.attr == "append"
    return False


def _offenders():
    found = []
    for path in _production_files():
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        # A exceção vale só para a chave de um dicionário literal que sai como
        # resposta (``return {...}``, ``lista.append({...})`` ou ``nome = {...}``),
        # nunca para uma leitura (``data["..."]``, ``data.get("...")``) nem para um
        # dicionário entregue a ``update`` ou ``setdefault`` no mesmo arquivo.
        output_keys = {
            id(key)
            for node in ast.walk(tree)
            for child in ast.iter_child_nodes(node)
            if isinstance(child, ast.Dict) and _is_output(node, child)
            for key in child.keys if key is not None
        }
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            text = node.value
            allowed = (rel, text) in EXCEPTIONS and id(node) in output_keys
            if (text in NOTE_KEYS and not allowed) or text.startswith("data__nfce_"):
                found.append(f"{rel}:{node.lineno} {text!r}")
    return found


def test_nenhum_codigo_le_ou_grava_a_nota_no_pedido():
    offenders = _offenders()

    assert not offenders, (
        "a nota mora no FiscalDocument; leia por shopman.shop.services.fiscal.note(order): "
        + ", ".join(offenders)
    )


def test_a_trava_enxerga_o_que_procura():
    """Sem isto, um caminho errado passaria a trava em silêncio."""
    rels = {path.relative_to(ROOT).as_posix() for path in _production_files()}

    assert "shopman/shop/services/fiscal.py" in rels
    assert "shopman/backstage/projections/pos.py" in rels
    assert not any("/tests/" in rel or "/migrations/" in rel for rel in rels)


def test_a_excecao_nao_aceita_gravar_no_pedido(tmp_path, monkeypatch):
    """O nome de campo excepcional, entregue ao ``update`` do ``data``, reprova."""
    import sys

    path = tmp_path / "shopman/backstage/projections/pos.py"
    path.parent.mkdir(parents=True)
    path.write_text('def bad(order):\n    order.data.update({"nfce_number": 123})\n')
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)

    assert _offenders() == ["shopman/backstage/projections/pos.py:2 'nfce_number'"]
