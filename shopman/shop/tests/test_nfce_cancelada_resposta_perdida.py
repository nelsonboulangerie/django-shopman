"""O cancelamento da NFC-e cuja resposta se perdeu (TFISC, 28/12/2026).

A Focus cancelou a nota e a conexão caiu antes da resposta. A tentativa seguinte colhe
422 ``already_processed``, "A nota fiscal foi cancelada"
(https://doc.focusnfe.com.br/reference/cancelar_nfce). O 422 virava recusa: a nota seguia
"autorizada" aqui e o aviso crítico dizia que ela continuava valendo na SEFAZ. O HTTP é o
único dublê: o adapter e o despacho são os de verdade.
"""

from __future__ import annotations

import io
import json
from datetime import timedelta
from urllib.error import HTTPError

import pytest
from django.utils import timezone
from shopman.fiscalman import services as fiscal_documents
from shopman.orderman import dispatch, registry
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import fiscal_focusnfe
from shopman.shop.handlers.fiscal import NFCeCancelHandler
from shopman.shop.models import Channel
from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note

pytestmark = pytest.mark.django_db

REF = "ORD-CANCEL-PERDIDO"


class _Focus:
    """A Focus pela porta HTTP: o DELETE cancela, e a primeira resposta se perde."""

    def __init__(self, *, status: str = "autorizado", cancels: bool = True, lost: int = 1, consult_down: int = 0):
        self.status, self.cancels, self.lost, self.consult_down = status, cancels, lost, consult_down
        self.calls: list[str] = []

    def __call__(self, request, timeout=None):
        method = request.get_method()
        self.calls.append(method)
        if method == "GET":
            if self.consult_down:
                self.consult_down -= 1
                raise ConnectionResetError("a conexão caiu na consulta")
            return self._ok({"ref": REF, "status": self.status, "chave_nfe": "NFe" + access_key_for(REF)})
        if self.lost:
            self.lost -= 1
            if self.cancels:
                self.status = "cancelado"
            raise ConnectionResetError("a conexão caiu antes da resposta")
        if self.status == "cancelado":
            raise self._refused(request, "already_processed", "A nota fiscal foi cancelada")
        raise self._refused(request, "nfe_nao_autorizada", "Nota fiscal não autorizada")

    @staticmethod
    def _ok(body: dict):
        return io.BytesIO(json.dumps(body).encode())

    @staticmethod
    def _refused(request, code: str, message: str) -> HTTPError:
        body = io.BytesIO(json.dumps({"codigo": code, "mensagem": message}).encode())
        return HTTPError(request.full_url, 422, "Unprocessable Entity", {}, body)


@pytest.fixture
def cancelling(monkeypatch, settings):
    settings.SHOPMAN_FOCUS_NFE = {"token": "teste", "cnpj_emitente": "11222333000181"}
    settings.SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES = 30
    Channel.objects.create(ref="pdv", name="PDV")
    order = Order.objects.create(ref=REF, channel_ref="pdv", status=Order.Status.CANCELLED, total_q=5000, data={})
    authorized_note(order, access_key=access_key_for(REF), authorized_at=timezone.now().isoformat())
    directive = Directive.objects.create(
        topic="fiscal.cancel_nfce", payload={"order_ref": REF, "reason": "Venda cancelada pela loja."},
    )
    handler = NFCeCancelHandler(fiscal_focusnfe.FocusNFeBackend())
    monkeypatch.setattr(registry, "get_directive_handler", lambda topic: handler if topic == handler.topic else None)

    def run(focus: _Focus) -> str:
        monkeypatch.setattr(fiscal_focusnfe, "urlopen", focus)
        Directive.objects.filter(pk=directive.pk).update(available_at=timezone.now() - timedelta(seconds=1))
        directive.refresh_from_db()
        dispatch._process_directive(directive)
        directive.refresh_from_db()
        return directive.status

    return run


def _alerts(kind: str):
    return OperatorAlert.objects.filter(type=kind, order_ref=REF)


def test_nota_cancelada_com_a_resposta_perdida_fica_cancelada_aqui_e_nao_avisa(cancelling):
    focus = _Focus()

    assert cancelling(focus) == "queued", "a queda antes da resposta é transiente"
    cancelling(focus)

    assert fiscal_documents.document_for(REF).status == "cancelled", "a Focus cancelou e aqui a nota segue autorizada"
    assert not _alerts("fiscal_cancel_failed").exists(), "o aviso diz que a nota continua valendo, e ela está cancelada"


def test_422_de_nota_nao_cancelada_continua_recusa_com_aviso(cancelling):
    focus = _Focus(cancels=False, lost=0)

    assert cancelling(focus) == "failed"

    assert fiscal_documents.document_for(REF).status == "authorized"
    assert _alerts("fiscal_cancel_failed").exists()


def test_422_com_a_consulta_fora_do_ar_tenta_de_novo_em_vez_de_avisar(cancelling):
    focus = _Focus(status="cancelado", lost=0, consult_down=1)

    assert cancelling(focus) == "queued", "sem a consulta não se sabe se a nota está cancelada"
    assert not _alerts("fiscal_cancel_failed").exists()
    assert cancelling(focus) == "done"
    assert fiscal_documents.document_for(REF).status == "cancelled"


@pytest.mark.parametrize(("cancels", "return_notes"), [(True, 0), (False, 1)])
def test_fora_do_prazo_a_nota_de_estorno_so_se_abre_para_nota_que_segue_valendo(
    cancelling, settings, cancels, return_notes,
):
    focus = _Focus(cancels=cancels)
    cancelling(focus)
    settings.SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES = 0

    assert cancelling(focus) == "done"

    assert _alerts("fiscal_return_note_due").count() == return_notes
    assert focus.calls.count("DELETE") == 1, "fora do prazo não se pede cancelamento"
    assert fiscal_documents.document_for(REF).status == ("cancelled" if cancels else "authorized")
