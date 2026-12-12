"""#4407: a regra do pacote regular vale para cada componente do nome, não só para o primeiro."""

from __future__ import annotations

from test_local_ci import _escolhidos, _repo_falso


def test_regular_package_wins_at_every_component(tmp_path):
    """`shopman.foo` regular na raiz esconde o `bar.py` de packages/; sem par na raiz, o módulo de packages/ escolhe."""
    root = _repo_falso(tmp_path / "repo", {
        "scripts/tests/test_a.py": "import shopman.foo.bar\n",
        "scripts/tests/test_b.py": "import shopman.zeta.mod\n",
        "shopman/foo/__init__.py": "",
        "packages/z/shopman/foo/__init__.py": "", "packages/z/shopman/foo/bar.py": "",
        "packages/zeta/shopman/zeta/mod.py": "",
    })
    assert _escolhidos(root, "packages/z/shopman/foo/bar.py") == []
    assert _escolhidos(root, "packages/zeta/shopman/zeta/mod.py") == ["scripts/tests/test_b.py"]


def test_intermediate_module_shadows_later_package(tmp_path):
    """`shopman/foo.py` na raiz vence o pacote `shopman.foo` de packages/: mexer nele escolhe o teste, o de packages/ não."""
    root = _repo_falso(tmp_path / "repo", {
        "scripts/tests/test_a.py": "try:\n    import shopman.foo.bar\nexcept ModuleNotFoundError:\n    pass\n",
        "shopman/foo.py": "",
        "packages/z/shopman/foo/__init__.py": "", "packages/z/shopman/foo/bar.py": "",
    })
    assert _escolhidos(root, "shopman/foo.py") == ["scripts/tests/test_a.py"]
    assert _escolhidos(root, "packages/z/shopman/foo/bar.py") == []
