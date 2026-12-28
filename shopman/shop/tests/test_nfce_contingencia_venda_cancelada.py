"""A venda cancelada com a NFC-e em contingência (TFISC, 28/12/2026).

Com a SEFAZ fora do ar, a nota sai em contingência e só recebe a Autorização de Uso
depois. O cancelamento da venda ia na hora ao emissor, que não cancela o que a SEFAZ
ainda não autorizou, e morria na primeira recusa. Minutos depois a nota efetivava e
ficava valendo para uma venda que não existe, dentro do prazo de cancelar. A emissão, a
conferência e o cancelamento passam pelo despacho de verdade; o dublê é o emissor.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.fiscalman import services as fiscal_documents
from shopman.fiscalman.contracts import FiscalCancellationResult
from shopman.orderman import dispatch, registry
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import fiscal_focusnfe
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.handlers import fiscal as handlers
from shopman.shop.models import Channel
from shopman.shop.services import fiscal
from shopman.shop.tests.fiscal_document_support import access_key_for

pytestmark = pytest.mark.django_db

REF = "ORD-CONTINGENCIA-CANCELADA"


class _Focus:
    """Emite em contingência, e só cancela a nota que a SEFAZ já autorizou."""

    def __init__(self):
        self.effective = False
        self.cancelled = False

    def _answer(self) -> dict:
        body = {
            "status": "autorizado", "ref": REF, "chave_nfe": "NFe" + access_key_for(REF),
            "contingencia_offline": True, "contingencia_offline_efetivada": self.effective,
        }
        if self.effective:
            body.update(protocolo="141260000000888", data_autorizacao=timezone.now().isoformat())
        return body

    def emit(self, **kwargs):
        return fiscal_focusnfe._document_result(self._answer())

    def query_status(self, *, reference):
        return fiscal_focusnfe._document_result(self._answer())

    def cancel(self, *, reference, reason):
        if not self.effective:
            return FiscalCancellationResult(
                success=False, error_code="focus_nfe_http_422", error_message="Nota fiscal não autorizada",
            )
        self.cancelled = True
        return FiscalCancellationResult(success=True, protocol_number="141260000000999")


@pytest.fixture
def focus(monkeypatch, settings):
    settings.SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES = 30
    focus = _Focus()
    monkeypatch.setattr(fiscal_pool, "get_backend", lambda: focus)
    by_topic = {
        handler.topic: handler
        for handler in (
            handlers.NFCeEmitHandler(focus), handlers.NFCeCancelHandler(focus),
            handlers.NFCeContingencyCheckHandler(focus),
        )
    }
    monkeypatch.setattr(registry, "get_directive_handler", by_topic.get)
    return focus


@pytest.fixture
def order(focus):
    Channel.objects.create(ref="pdv", name="PDV")
    order = Order.objects.create(ref=REF, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=1200, data={})
    Directive.objects.create(
        topic="fiscal.emit_nfce",
        payload={"order_ref": REF, "items": [], "payment": {"method": "cash", "amount_q": 1200}},
    )
    return order


def _run_queue() -> None:
    """Uma volta do despacho: o que está na fila agora roda uma vez, sem esperar a régua."""
    Directive.objects.filter(status="queued").update(available_at=timezone.now() - timedelta(seconds=1))
    for directive in list(Directive.objects.filter(status="queued", topic__startswith="fiscal.").order_by("pk")):
        dispatch._process_directive(directive)


def _cancel_sale(order) -> None:
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()
    fiscal.cancel(order)


def _cancel_alerts():
    return OperatorAlert.objects.filter(type="fiscal_cancel_failed", order_ref=REF)


def test_venda_cancelada_na_contingencia_cancela_a_nota_quando_a_sefaz_autoriza(order, focus):
    _run_queue()
    assert fiscal_documents.document_for(REF).access_key, "a nota não saiu em contingência"
    _cancel_sale(order)
    _run_queue()
    assert not _cancel_alerts().exists(), "a nota ainda não foi autorizada: não há o que cancelar nem o que avisar"

    focus.effective = True
    _run_queue()  # a conferência vê a autorização
    _run_queue()  # o cancelamento que ela pediu

    assert focus.cancelled, "a nota efetivou com a venda cancelada e ninguém a cancelou"
    assert fiscal_documents.document_for(REF).status == "cancelled"
    assert not _cancel_alerts().exists()


def test_venda_cancelada_antes_de_a_nota_sair_em_contingencia_tem_o_mesmo_fim(order, focus):
    # O POST estava em voo quando a venda foi cancelada: a emissão adota a nota e a cancela.
    Directive.objects.filter(topic="fiscal.emit_nfce").update(attempts=1)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    _run_queue()
    assert fiscal_documents.document_for(REF).access_key
    _run_queue()
    assert not _cancel_alerts().exists()

    focus.effective = True
    _run_queue()
    _run_queue()

    assert focus.cancelled
    assert fiscal_documents.document_for(REF).status == "cancelled"


def test_venda_de_pe_nao_e_cancelada_quando_a_contingencia_efetiva(order, focus):
    _run_queue()
    focus.effective = True
    _run_queue()
    _run_queue()

    assert not focus.cancelled
    assert fiscal_documents.document_for(REF).status == "authorized"
    order.refresh_from_db()
    assert "fiscal_contingency" not in order.data
