"""A abertura de comanda devolve a recusa nomeada com message e recovery (O1).

A decisão da lacuna 1 da #4805, na ficha DEV-2026-304, manda toda resposta de
recusa nomeada levar `error.code`, `error.message` e, quando há saída,
`error.recovery`. O `GET` de `POSTabOpenView` devolvia só `{"code": "invalid_tab_ref"}`.
"""

from __future__ import annotations

from shopman.backstage.api import operations
from shopman.shop.services.refusals import OperatorRefusal


def test_recusa_de_abrir_comanda_usa_o_payload_nomeado(monkeypatch):
    def recusar(_ref):
        raise OperatorRefusal(
            "Referência inválida.",
            recovery="Use um hífen, por exemplo 77-2.",
        )

    monkeypatch.setattr(operations.pos_tabs_service, "normalize_tab_ref", recusar)

    response = operations.POSTabOpenView().get(None, "x")

    assert response.status_code == 422
    assert response.data["error"] == {
        "code": "invalid_tab_ref",
        "message": "Referência inválida.",
        "recovery": "Use um hífen, por exemplo 77-2.",
    }


def test_recusa_de_abrir_comanda_sem_saida_ganha_a_saida_da_casa(monkeypatch):
    def recusar(_ref):
        raise OperatorRefusal("Referência inválida.")

    monkeypatch.setattr(operations.pos_tabs_service, "normalize_tab_ref", recusar)

    response = operations.POSTabOpenView().get(None, "x")

    assert response.status_code == 422
    assert response.data["error"] == {
        "code": "invalid_tab_ref",
        "message": "Referência inválida.",
        "recovery": "Use um hífen, por exemplo 77-2.",
    }
