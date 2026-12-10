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

RAIZ = Path(__file__).resolve().parents[3]


def _modulos_em_skip_incondicional() -> list[str]:
    culpados: list[str] = []
    for caminho in sorted((RAIZ / "shopman").rglob("tests/test_*.py")):
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for no in arvore.body:
            if not isinstance(no, ast.Assign):
                continue
            if not any(
                isinstance(alvo, ast.Name) and alvo.id == "pytestmark"
                for alvo in no.targets
            ):
                continue
            chamada = no.value
            if not isinstance(chamada, ast.Call):
                continue
            funcao = chamada.func
            if isinstance(funcao, ast.Attribute) and funcao.attr == "skip":
                culpados.append(str(caminho.relative_to(RAIZ)))
    return culpados


def test_nenhum_modulo_de_teste_fica_em_skip_incondicional() -> None:
    assert _modulos_em_skip_incondicional() == []
