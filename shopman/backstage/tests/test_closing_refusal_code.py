"""A recusa nomeada do fechamento fala o payload canônico da casa (O1).

A lacuna 2 da auditoria #4805, decidida na ficha DEV-2026-304, manda o
fechamento devolver `closing_refused` quando a exceção nasce com o código
genérico `operator_refusal`. O caminho do `PosIntentError` devolvia
`as_dict()` direto e mantinha `operator_refusal`; o código específico do
desafio do gerente (`manager_approval_*`) continua preservado.
"""

from __future__ import annotations

from types import SimpleNamespace

from django.test import RequestFactory

from shopman.backstage.api.operations import DayClosingView
from shopman.shop.services.pos_intent import PosIntentError

RECOVERY = "Peça a um gerente autorizado para aprovar com o crachá ou o PIN."


def _request():
    request = RequestFactory().post("/api/v1/backstage/closing/", {})
    request.user = SimpleNamespace(get_username=lambda: "gerente")
    return request


def _closing():
    from types import SimpleNamespace

    return SimpleNamespace(already_closed=False, items=[])


def _recusa(monkeypatch, *, code: str):
    from shopman.backstage.api import operations

    monkeypatch.setattr(operations.closing_service, "closing_day", lambda raw: None)
    monkeypatch.setattr(operations, "build_day_closing", lambda **kwargs: _closing())

    def levanta(**kwargs):
        raise PosIntentError(
            code=code,
            message="Autorização recusada.",
            field="manager_approval",
            focus="approval",
            recovery=RECOVERY,
        )

    monkeypatch.setattr(operations.closing_service, "perform_day_closing", levanta)


def test_recusa_generica_do_fechamento_vira_closing_refused(monkeypatch):
    _recusa(monkeypatch, code="operator_refusal")

    response = DayClosingView().post(_request())

    assert response.status_code == 422
    error = response.data["error"]
    assert error["code"] == "closing_refused"
    assert error["message"] == "Autorização recusada."
    assert error["recovery"] == RECOVERY
    assert error["field"] == "manager_approval"
    assert error["focus"] == "approval"


def test_codigo_especifico_do_desafio_do_gerente_e_preservado(monkeypatch):
    _recusa(monkeypatch, code="manager_approval_required")

    response = DayClosingView().post(_request())

    assert response.status_code == 422
    assert response.data["error"]["code"] == "manager_approval_required"
    assert response.data["error"]["recovery"] == RECOVERY
