"""As mensagens de integridade da entrega do Marketing falam a língua do operador.

O gerente lê o `detail` do erro de contrato na tela do Marketing. "payload",
"token" e "directive" são nomes de dentro do código e não dizem o que fazer.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from shopman.shop.services.marketing_contracts import MarketingContractError
from shopman.shop.services.marketing_delivery_attempts import _token_hash
from shopman.shop.services.marketing_delivery_runtime import stage_outbox_directive

pytestmark = pytest.mark.varredura

REPO = Path(__file__).resolve().parents[3]
SERVICES = REPO / "shopman" / "shop" / "services"
FORBIDDEN = ("payload", "token", "directive")


def detalhes_de_contrato() -> list[tuple[Path, int, str]]:
    """Todo literal passado como `detail=` nos módulos `marketing_delivery_*`."""
    achados: list[tuple[Path, int, str]] = []
    for path in sorted(SERVICES.glob("marketing_delivery_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg == "detail" and isinstance(keyword.value, ast.Constant):
                    if isinstance(keyword.value.value, str):
                        achados.append((path, node.lineno, keyword.value.value))
    return achados


def test_nenhuma_mensagem_de_integridade_usa_jargao() -> None:
    achados = detalhes_de_contrato()
    assert achados, "a varredura não achou nenhuma mensagem de integridade"
    ruins = [
        (path.relative_to(REPO).as_posix(), linha, texto)
        for path, linha, texto in achados
        if any(palavra in texto.lower() for palavra in FORBIDDEN)
    ]
    assert ruins == []


def test_token_invalido_explica_sem_dizer_token() -> None:
    with pytest.raises(MarketingContractError) as exc:
        _token_hash("curto")
    assert "token" not in exc.value.detail.lower()
    assert "identificação" in exc.value.detail.lower()


def test_ordem_de_entrega_invalida_explica_sem_dizer_directive() -> None:
    with pytest.raises(MarketingContractError) as exc:
        stage_outbox_directive(payload=None, topic="marketing.publish")
    assert "directive" not in exc.value.detail.lower()
    assert "payload" not in exc.value.detail.lower()
