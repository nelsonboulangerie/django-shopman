"""A fornada só fecha por ``shopman/shop/services/production.py``, atômico com a tarefa do aviso (DEV-2026-1517, #5649)."""

from __future__ import annotations

import ast
from pathlib import Path

_REPO, _UNICO = Path(__file__).resolve().parents[3], "shopman/shop/services/production.py"


def _cadeia(node) -> set[str]:
    if isinstance(node, (ast.Attribute, ast.Call)):
        return {getattr(node, "attr", "")} | _cadeia(node.value if isinstance(node, ast.Attribute) else node.func)
    return {getattr(node, "id", "")}


def fechamentos_fora_do_shop(raiz: Path) -> list[str]:
    """Sem seguir apelido: arquivo que traz o craftsman (import ou ``import_module``) não toca em ``finish``."""
    achados = []
    for path in sorted(p for pasta in ("shopman", "config") for p in (raiz / pasta).rglob("*.py")):
        rel = path.relative_to(raiz).as_posix()
        if rel == _UNICO or "tests" in path.parts or path.name.startswith("test_") or path.name == "conftest.py":
            continue
        nos = list(ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
        pacote = rel[:-3].split("/")[:-1]  # o import relativo resolve contra o pacote do próprio arquivo
        do_core = {".".join(p for p in [*(pacote[:len(pacote) - n.level + 1] if getattr(n, "level", 0) else []), getattr(n, "module", None), a.name] if p)
                   for n in nos if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        traz = any(str(nome).startswith("shopman.craftsman") for nome in do_core | {n.value for n in nos if isinstance(n, ast.Constant)})
        fins = [n for n in nos if getattr(n, "attr", None) == "finish" or getattr(getattr(n, "func", None), "id", "") == "getattr"
                and "finish" in [getattr(a, "value", None) for a in n.args]]
        achados += [f"{rel}:{n.lineno}" for n in fins if traz or _cadeia(n) & {"CraftExecution", "CraftService", "craft"}]
    return achados


def test_a_fornada_so_fecha_pelo_shop():
    assert fechamentos_fora_do_shop(_REPO) == []


def test_a_guarda_pega_a_chamada_plantada(tmp_path):
    alias = "from shopman.craftsman.service import CraftService as e\nfechar = e\nfechar.finish(wo, finished=1)\n"
    plantados = {"shopman/backstage/admin/lote.py": alias, "config/fecha.py": "import x\nCraftExecution.finish(wo)\n", _UNICO: alias,
                 "shopman/a/b.py": "import shopman.craftsman.service\nshopman.craftsman.service.CraftService.finish(wo)\n", "shopman/x/tests/t.py": alias, "shopman/d/e.py": alias.replace("shopman.craftsman", "..craftsman"),
                 "shopman/c.py": "import importlib\nf: object = importlib.import_module('shopman.craftsman.service')\ngetattr(f, 'finish')(wo)\n"}
    for rel, codigo in plantados.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(codigo)
    assert fechamentos_fora_do_shop(tmp_path) == ["config/fecha.py:2", "shopman/a/b.py:2", "shopman/backstage/admin/lote.py:3", "shopman/c.py:3", "shopman/d/e.py:3"]
