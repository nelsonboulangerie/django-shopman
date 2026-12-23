"""Nenhum módulo de teste da casa fica em skip incondicional (issue #2364).

O `test_webhook.py` do ManyChat antigo ficou inteiro em `pytest.mark.skip` depois
que o webhook saiu de `shopman.shop.webhooks` (WP-H0d) e o ManyChat vivo passou
para `packages/guestman/contrib/manychat`, com testes próprios. Um módulo
pulado inteiro não protege nada e ainda aparece verde no relatório. O teste lê
os arquivos por AST, então não depende de banco nem de coleta.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.varredura

RAIZ = Path(__file__).resolve().parents[3]


def _e_skip_incondicional(valor: ast.AST) -> bool:
    """`pytest.mark.skip`, com ou sem chamada, sozinho ou na lista/tupla de `pytestmark`."""
    if isinstance(valor, ast.Call):
        return _e_skip_incondicional(valor.func)
    if isinstance(valor, ast.Attribute):
        return valor.attr == "skip"
    if isinstance(valor, (ast.List, ast.Tuple)):
        return any(_e_skip_incondicional(item) for item in valor.elts)
    return False


def _modulos_em_skip_incondicional(raiz: Path = RAIZ) -> list[str]:
    culpados: list[str] = []
    for caminho in sorted((raiz / "shopman").rglob("tests/test_*.py")):
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for no in arvore.body:
            if not isinstance(no, ast.Assign):
                continue
            if not any(
                isinstance(alvo, ast.Name) and alvo.id == "pytestmark"
                for alvo in no.targets
            ):
                continue
            if _e_skip_incondicional(no.value):
                culpados.append(str(caminho.relative_to(raiz)))
    return culpados


def test_nenhum_modulo_de_teste_fica_em_skip_incondicional() -> None:
    assert _modulos_em_skip_incondicional() == []


def test_skip_em_lista_de_marcadores_e_detectado(tmp_path) -> None:
    caminho = tmp_path / "shopman" / "exemplo" / "tests" / "test_morto.py"
    caminho.parent.mkdir(parents=True)
    caminho.write_text(
        'import pytest\n'
        'pytestmark = [pytest.mark.skip(reason="morto")]\n'
        'def test_nunca_roda(): assert False\n',
        encoding="utf-8",
    )

    assert _modulos_em_skip_incondicional(tmp_path) == ["shopman/exemplo/tests/test_morto.py"]


def test_skip_sem_chamada_e_detectado(tmp_path) -> None:
    caminho = tmp_path / "shopman" / "exemplo" / "tests" / "test_morto.py"
    caminho.parent.mkdir(parents=True)
    caminho.write_text(
        "import pytest\n"
        "pytestmark = pytest.mark.skip\n"
        "def test_nunca_roda(): assert False\n",
        encoding="utf-8",
    )

    assert _modulos_em_skip_incondicional(tmp_path) == ["shopman/exemplo/tests/test_morto.py"]

