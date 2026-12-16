"""Cancelamento da NFC-e com o emissor fora do ar (D1 do balcão, DEV-2026-1240).

O handler de cancelamento caía na régua padrão do despacho (5 tentativas em
~30 s) e, esgotada, a directive ficava ``failed`` sem o aviso
``fiscal_cancel_failed``: a nota da venda cancelada seguia valendo na SEFAZ, em
silêncio. Aqui o despacho de verdade (``_process_directive``) roda até o fim,
com o emissor sempre fora do ar.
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
from shopman.shop.handlers.fiscal import NFCeCancelHandler
from shopman.shop.models import Channel
from shopman.shop.services import fiscal as fiscal_service
from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note

pytestmark = pytest.mark.django_db


class _EmitterDown:
    def __init__(self):
        self.cancel_calls = 0

    def cancel(self, *, reference, reason):
        self.cancel_calls += 1
        return FiscalCancellationResult(
            success=False, error_code="focus_nfe_http_error", error_message="Connection refused",
        )


@pytest.fixture
def cancelling(monkeypatch):
    Channel.objects.create(ref="pdv", name="PDV")
    order = Order.objects.create(
        ref="ORD-CANCEL-REGUA", channel_ref="pdv", status=Order.Status.CANCELLED, total_q=5000, data={},
    )
    # Autorizada agora: a janela inteira do art. 35 pela frente.
    authorized_note(order, access_key=access_key_for(order.ref), authorized_at=timezone.now().isoformat())
    backend = _EmitterDown()
    handler = NFCeCancelHandler(backend)
    monkeypatch.setattr(
        registry, "get_directive_handler", lambda topic: handler if topic == handler.topic else None,
    )
    directive = Directive.objects.create(
        topic=handler.topic, payload={"order_ref": order.ref, "reason": "Venda desfeita no balcão"},
    )
    return order, backend, directive


def _run_until_failed(directive) -> int:
    """Roda o despacho tentativa a tentativa; devolve os segundos de espera agendados."""
    waited = 0
    for _ in range(50):
        directive.refresh_from_db()
        if directive.status != "queued":
            break
        before = timezone.now()
        dispatch._process_directive(directive)
        directive.refresh_from_db()
        if directive.status == "queued":
            waited += round((directive.available_at - before).total_seconds())
            # O relógio do teste não espera: a próxima tentativa fica disponível já.
            Directive.objects.filter(pk=directive.pk).update(available_at=timezone.now() - timedelta(seconds=1))
    return waited


def test_emissor_fora_do_ar_tem_a_janela_inteira_e_o_esgotamento_avisa(cancelling, settings):
    order, backend, directive = cancelling
    settings.SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES = 30

    waited = _run_until_failed(directive)

    directive.refresh_from_db()
    assert directive.status == "failed"
    # A régua cobre a janela de cancelamento: o emissor tem os 30 min para voltar.
    assert waited >= fiscal_service.cancellation_window_minutes() * 60
    assert backend.cancel_calls == directive.attempts
    alert = OperatorAlert.objects.filter(type="fiscal_cancel_failed", order_ref=order.ref).first()
    assert alert is not None, "esgotou a régua sem avisar: a nota segue valendo em silêncio"
    assert alert.severity == "critical"
    assert "continua valendo na SEFAZ" in alert.message


def test_nota_ja_cancelada_nao_alerta_no_esgotamento(cancelling):
    order, _backend, directive = cancelling
    fiscal_documents.record_cancelled(order.ref, FiscalCancellationResult(success=True, protocol_number="P1"))
    Directive.objects.filter(pk=directive.pk).update(status="failed", attempts=7)
    directive.refresh_from_db()

    dispatch.notify_terminal_failure(NFCeCancelHandler(_EmitterDown()), directive)

    assert not OperatorAlert.objects.filter(type="fiscal_cancel_failed", order_ref=order.ref).exists()
