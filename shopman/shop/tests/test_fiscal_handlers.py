"""Handlers fiscais (NFC-e): transiente vs terminal, reconciliação e guardas.

Regressões do audit pré-go-live (não havia NENHUM teste de handler fiscal):
- timeout/5xx do Focus virava falha TERMINAL (retry existia e não era usado);
- retry re-POSTava com o mesmo ref → 422 eterno e nota autorizada ÓRFÃ na
  SEFAZ (query_status existia e nunca era chamado);
- era possível emitir NFC-e para pedido CANCELADO;
- falha terminal de cancelamento era invisível ao operador.
"""

from __future__ import annotations

import pytest
from shopman.fiscalman.contracts import FiscalCancellationResult, FiscalDocumentResult
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.fiscal import NFCeCancelHandler, NFCeEmitHandler
from shopman.shop.models import Channel
from shopman.shop.services import fiscal as fiscal_service
from shopman.shop.tests.fiscal_document_support import authorized_note

pytestmark = pytest.mark.django_db

AUTHORIZED = FiscalDocumentResult(
    success=True,
    access_key="4125" + "0" * 40,
    document_number=42,
    document_series=3,
    protocol_number="135250000000000",
    status="authorized",
)


class FakeBackend:
    def __init__(self, *, emit_result=None, query_result=None, cancel_result=None):
        self.emit_result = emit_result
        self.query_result = query_result
        self.cancel_result = cancel_result
        self.emit_calls = 0
        self.query_calls = 0
        self.cancel_calls = 0

    def emit(self, **kwargs):
        self.emit_calls += 1
        return self.emit_result

    def query_status(self, *, reference):
        self.query_calls += 1
        return self.query_result

    def cancel(self, *, reference, reason):
        self.cancel_calls += 1
        return self.cancel_result


def _error(code, message="boom"):
    return FiscalDocumentResult(success=False, status="denied", error_code=code, error_message=message)


@pytest.fixture
def order(db):
    Channel.objects.create(ref="pdv", name="PDV")
    return Order.objects.create(
        ref="ORD-FISCAL-1",
        channel_ref="pdv",
        status=Order.Status.ACCEPTED,
        total_q=5000,
        data={"fiscal": {"issue_document": True}},
    )


def _emit_directive(order, attempts=0):
    return Directive.objects.create(
        topic="fiscal.emit_nfce",
        payload={"order_ref": order.ref, "items": [], "payment": {"method": "cash", "amount_q": 5000}},
        attempts=attempts,
    )


def test_timeout_is_transient_not_terminal(order):
    backend = FakeBackend(emit_result=_error("focus_nfe_http_error"))
    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})


def test_5xx_is_transient_and_4xx_is_terminal(order):
    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(FakeBackend(emit_result=_error("focus_nfe_http_503"))).handle(
            message=_emit_directive(order), ctx={}
        )
    # O 503 deixou a linha ``pending`` (o POST pode ter chegado): o envio
    # seguinte consulta antes de reenviar, e só reenvia porque a consulta diz
    # que não há nota.
    with pytest.raises(DirectiveTerminalError):
        NFCeEmitHandler(
            FakeBackend(emit_result=_error("focus_nfe_http_400"), query_result=_error("focus_nfe_http_404"))
        ).handle(message=_emit_directive(order), ctx={})


def test_recusa_grava_a_resposta_do_emissor_num_campo(order):
    """O Gestor lê o motivo de ``emitter_answer``, não de um prefixo de ``last_error`` (#2705)."""
    directive = _emit_directive(order)
    with pytest.raises(DirectiveTerminalError) as refused:
        NFCeEmitHandler(FakeBackend(emit_result=_error("focus_nfe_http_400", "Rejeição 778: NCM inexistente"))).handle(
            message=directive, ctx={}
        )
    directive.refresh_from_db()
    assert directive.payload["emitter_answer"] == "Rejeição 778: NCM inexistente"
    # O payload de emissão continua inteiro, e o log segue com a frase completa.
    # É ela que o worker grava em ``last_error``, com o código na frente
    # ("[terminal] NFC-e emission failed: …"): o recorte pelo prefixo nunca casava.
    assert directive.payload["order_ref"] == order.ref
    assert str(refused.value) == "[terminal] NFC-e emission failed: Rejeição 778: NCM inexistente"


def test_transiente_nao_grava_resposta_do_emissor(order):
    directive = _emit_directive(order)
    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(FakeBackend(emit_result=_error("focus_nfe_http_503"))).handle(message=directive, ctx={})
    directive.refresh_from_db()
    assert "emitter_answer" not in directive.payload


def test_first_emit_does_not_query_status(order):
    # O dispatcher entrega a 1ª execução já com attempts=1. Ela NÃO pode
    # gastar um query_status (custo/latência à toa) — emite direto.
    backend = FakeBackend(emit_result=AUTHORIZED)
    NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=1), ctx={})

    assert backend.query_calls == 0
    assert backend.emit_calls == 1
    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key


def test_retry_queries_before_reposting_and_adopts_orphan(order):
    # RETRY de verdade (attempts=2, re-claim após transiente): o POST anterior
    # pode ter emitido e a resposta se perdido. Consulta e adota — nunca
    # re-POSTa (422 eterno).
    backend = FakeBackend(query_result=AUTHORIZED)
    NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})

    assert backend.query_calls == 1
    assert backend.emit_calls == 0
    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key
    assert fiscal_service.note(order).status == "authorized"


def test_live_order_retry_while_note_processing_keeps_asking_without_reposting(order):
    # Laudo 23/10 (F1): a consulta do retry dizia "processando" e o handler
    # re-POSTava a mesma ref; a Focus respondia 422 (referência já utilizada),
    # a nova consulta dizia "processando" de novo e a directive virava falha
    # TERMINAL com a nota viva na SEFAZ e o pedido sem chave.
    processing = FiscalDocumentResult(success=False, status="processing", error_code="focus_nfe_processing")
    backend = FakeBackend(query_result=processing, emit_result=_error("focus_nfe_http_422", "ja processada"))

    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})

    assert backend.query_calls == 1
    assert backend.emit_calls == 0


@pytest.mark.parametrize("code", ["focus_nfe_http_503", "focus_nfe_http_error", "focus_nfe_http_429"])
def test_live_order_retry_with_focus_unreachable_keeps_asking_without_reposting(order, code):
    backend = FakeBackend(query_result=_error(code), emit_result=AUTHORIZED)

    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})

    assert backend.emit_calls == 0


@pytest.mark.parametrize("code", ["focus_nfe_http_404", "sefaz_778"])
def test_live_order_retry_reposts_only_when_the_query_proves_no_note(order, code):
    # Não encontrada, ou rejeitada (nota rejeitada não fica na SEFAZ e a Focus
    # aceita o reenvio da ref): aí, e só aí, o retry reenvia.
    backend = FakeBackend(query_result=_error(code), emit_result=AUTHORIZED)

    NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})

    assert backend.emit_calls == 1
    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key


def test_reference_conflict_with_note_still_processing_is_transient(order):
    processing = FiscalDocumentResult(success=False, status="processing", error_code="focus_nfe_processing")
    backend = FakeBackend(emit_result=_error("focus_nfe_http_422"), query_result=processing)

    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})


def test_reference_conflict_falls_back_to_query(order):
    backend = FakeBackend(emit_result=_error("focus_nfe_http_422"), query_result=AUTHORIZED)
    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})

    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key


def test_cancelled_order_never_emits(order):
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
    backend = FakeBackend(emit_result=AUTHORIZED)

    with pytest.raises(DirectiveTerminalError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})
    assert backend.emit_calls == 0


# ── venda desfeita com a emissão em retry: a nota pode estar autorizada ──────


@pytest.fixture
def fiscal_backend_configured(settings):
    """``fiscal.cancel`` só age com backend configurado — como em produção,
    onde o handler só existe porque há backend."""
    from shopman.shop.fiscal import fiscal_pool

    settings.SHOPMAN_FISCAL_ADAPTER = "shopman.shop.tests.test_fiscal_handlers.FakeBackend"
    fiscal_pool.reset()
    yield
    fiscal_pool.reset()


def _cancel_directives(order):
    return Directive.objects.filter(topic="fiscal.cancel_nfce", payload__order_ref=order.ref)


def test_undone_sale_in_retry_adopts_authorized_note_and_queues_its_cancellation(order, fiscal_backend_configured):
    """O POST anterior deu timeout e a nota saiu; a venda foi desfeita no meio.

    Antes: Terminal sem consultar — nota válida na SEFAZ, sem chave no pedido
    e sem cancelamento (``fiscal.cancel`` não age sem a chave).
    """
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
    backend = FakeBackend(emit_result=AUTHORIZED, query_result=AUTHORIZED)

    NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})

    assert backend.emit_calls == 0  # pedido desfeito nunca POSTa
    assert backend.query_calls == 1
    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key
    assert _cancel_directives(order).count() == 1


def test_undone_sale_with_note_still_processing_keeps_asking(order, fiscal_backend_configured):
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
    processing = FiscalDocumentResult(success=False, status="processing", error_code="focus_nfe_processing")
    backend = FakeBackend(query_result=processing)

    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})
    assert backend.emit_calls == 0
    assert not _cancel_directives(order).exists()


def test_undone_sale_without_note_is_refused_without_posting(order, fiscal_backend_configured):
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])
    backend = FakeBackend(query_result=_error("focus_nfe_http_404"))

    with pytest.raises(DirectiveTerminalError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})
    assert backend.emit_calls == 0
    assert not _cancel_directives(order).exists()


def test_sale_undone_while_post_in_flight_gets_its_note_cancelled(order, fiscal_backend_configured):
    """O cancel commitou com o POST em voo: ``_on_cancelled`` não viu chave, e a
    nota que chega depois precisa pedir o próprio cancelamento."""

    class UndoneMidFlight(FakeBackend):
        def emit(self, **kwargs):
            Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
            return super().emit(**kwargs)

    backend = UndoneMidFlight(emit_result=AUTHORIZED)
    NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=1), ctx={})

    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key
    assert _cancel_directives(order).count() == 1


def test_cancel_reopens_failed_emission_for_a_query(order, fiscal_backend_configured):
    """Emissão que parou em ``failed`` depois de POSTar pode ter deixado nota:
    desfazer a venda reabre a directive — só para consultar, nunca para POSTar."""
    from shopman.shop.services import fiscal

    failed = _emit_directive(order, attempts=8)
    failed.status = "failed"
    failed.save(update_fields=["status"])
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])

    fiscal.cancel(order)

    failed.refresh_from_db()
    assert failed.status == "queued"
    assert failed.attempts == 1

    # O claim do dispatcher leva attempts a 2: o handler consulta e adota.
    failed.attempts = 2
    backend = FakeBackend(emit_result=AUTHORIZED, query_result=AUTHORIZED)
    NFCeEmitHandler(backend).handle(message=failed, ctx={})
    assert backend.emit_calls == 0
    assert _cancel_directives(order).count() == 1


def test_cancel_leaves_emission_that_never_tried_alone(order, fiscal_backend_configured):
    from shopman.shop.services import fiscal

    never = _emit_directive(order, attempts=0)
    never.status = "failed"
    never.save(update_fields=["status"])
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])

    fiscal.cancel(order)

    never.refresh_from_db()
    assert never.status == "failed"


def test_existing_access_key_is_noop(order):
    authorized_note(order, access_key="4" * 44)
    backend = FakeBackend(emit_result=AUTHORIZED)

    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})
    assert backend.emit_calls == 0


# ── e-mail da nota (o Focus envia DANFE + XML) ────────────────────────────────


class EmailingBackend(FakeBackend):
    """Backend com ``send_email`` — o do Focus. Sem ele o envio é no-op."""

    def __init__(self, *, ok=True, message="", raises=None, **kwargs):
        super().__init__(**kwargs)
        self.ok = ok
        self.message = message
        self.raises = raises
        self.email_calls: list[tuple[str, list[str]]] = []

    def send_email(self, *, reference, emails):
        self.email_calls.append((reference, list(emails)))
        if self.raises is not None:
            raise self.raises
        return self.ok, self.message


def _wants_email(order, address="cliente@example.org"):
    order.data["receipt"] = {"channels": ["email"], "email": address}
    order.save(update_fields=["data"])


def test_authorized_note_goes_to_the_email_the_counter_typed(order):
    """O canal "email" do balcão faz o Focus enviar DANFE + XML.

    Este caminho nunca teve cobertura, e era o único que o cliente via: a nota
    autorizada não vira nada na caixa de entrada dele sem esta chamada.
    """
    _wants_email(order)
    backend = EmailingBackend(emit_result=AUTHORIZED)

    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})

    assert backend.email_calls == [(order.ref, ["cliente@example.org"])]
    order.refresh_from_db()
    assert order.data["nfce_email_sent_at"]


def test_email_is_sent_once_even_when_the_directive_runs_again(order):
    _wants_email(order)
    backend = EmailingBackend(emit_result=AUTHORIZED)
    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})
    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})

    assert len(backend.email_calls) == 1


def test_note_emitted_by_another_path_still_gets_its_promised_email(order):
    """A guarda de idempotência da NOTA não pode engolir a promessa do E-MAIL.

    ``nfce_access_key`` presente significa "a nota já existe" — e nada mais. Sair
    aqui antes do envio deixava nota autorizada, cliente esperando o anexo e
    ninguém enviando: a directive nunca mais chega ao ``_send_receipt_email``.
    """
    _wants_email(order)
    authorized_note(order, access_key="5" * 44)
    backend = EmailingBackend(emit_result=AUTHORIZED)

    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})

    assert backend.emit_calls == 0  # a nota não é re-emitida
    assert backend.email_calls == [(order.ref, ["cliente@example.org"])]


def test_focus_refusing_the_email_reaches_the_operator(order):
    """Recusa do Focus vira ALERTA, não só ``logger.warning``.

    A nota está autorizada e o retry automático não pode existir (re-POSTar o
    ref daria 422 eterno): o reenvio é gesto humano nas "Últimas vendas". Um
    warning no log não chega a ninguém no balcão.
    """
    _wants_email(order)
    backend = EmailingBackend(emit_result=AUTHORIZED, ok=False, message="endereço inválido")

    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})

    order.refresh_from_db()
    assert "nfce_email_sent_at" not in order.data
    alert = OperatorAlert.objects.get(type="fiscal_email_failed")
    assert order.ref in alert.message
    assert "cliente@example.org" in alert.message


def test_email_transport_blowing_up_alerts_and_never_fails_the_directive(order):
    _wants_email(order)
    backend = EmailingBackend(emit_result=AUTHORIZED, raises=RuntimeError("timeout"))

    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})

    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key  # a nota vale
    assert OperatorAlert.objects.filter(type="fiscal_email_failed").exists()


def test_sale_without_the_email_channel_sends_nothing(order):
    backend = EmailingBackend(emit_result=AUTHORIZED)
    NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})

    assert backend.email_calls == []


def test_processing_status_is_transient(order):
    backend = FakeBackend(emit_result=_error("focus_nfe_processing"))
    with pytest.raises(DirectiveTransientError):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})


def _cancel_directive(order):
    authorized_note(order, access_key=AUTHORIZED.access_key)
    return Directive.objects.create(
        topic="fiscal.cancel_nfce",
        payload={"order_ref": order.ref, "reason": "cancelamento de teste com justificativa"},
    )


def test_cancel_transport_error_is_transient(order):
    backend = FakeBackend(
        cancel_result=FiscalCancellationResult(
            success=False, error_code="focus_nfe_http_error", error_message="down"
        )
    )
    with pytest.raises(DirectiveTransientError):
        NFCeCancelHandler(backend).handle(message=_cancel_directive(order), ctx={})


def test_cancel_terminal_failure_alerts_operator(order):
    backend = FakeBackend(
        cancel_result=FiscalCancellationResult(
            success=False, error_code="focus_nfe_cancel_failed", error_message="fora da janela"
        )
    )
    with pytest.raises(DirectiveTerminalError):
        NFCeCancelHandler(backend).handle(message=_cancel_directive(order), ctx={})

    alert = OperatorAlert.objects.filter(type="fiscal_cancel_failed").first()
    assert alert is not None
    assert order.ref in alert.message


def test_record_does_not_clobber_what_another_writer_saved_meanwhile(order):
    """Regressão do audit do Fiscalman (F8): `_record` fazia read-modify-write do
    `order.data` inteiro a partir do objeto lido no início do `handle`, sem lock.

    O dispatcher não cobre isso: o claim dele é da DIRECTIVE, não do pedido
    (`orderman/dispatch.py::_process_directive`). Pagamento e PDV gravam o mesmo
    JSON, e quem gravasse por último apagava as chaves do outro — inclusive as
    `nfce_*`, deixando nota autorizada na SEFAZ sem registro local.
    """

    class BackendThatRacesWithPayment:
        """Outro escritor grava em order.data DEPOIS que o handler leu o pedido."""

        def emit(self, **kwargs):
            concurrent = Order.objects.get(pk=order.pk)
            concurrent.data["payment"] = {"captured_at": "2026-08-19T10:00:00Z"}
            concurrent.save(update_fields=["data"])
            return AUTHORIZED

        def query_status(self, *, reference):
            return FiscalDocumentResult(success=False)

    NFCeEmitHandler(BackendThatRacesWithPayment()).handle(
        message=_emit_directive(order), ctx={}
    )

    order.refresh_from_db()
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key
    assert order.data["payment"] == {"captured_at": "2026-08-19T10:00:00Z"}


def test_invalid_delivery_payload_is_terminal_and_visible_to_operator(order):
    reason = "Entrega a domicílio: confira CPF/CNPJ solicitado para a nota, bairro."
    backend = FakeBackend(emit_result=_error("focus_nfe_invalid_payload", reason))
    with pytest.raises(DirectiveTerminalError, match="bairro"):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})
    alert = OperatorAlert.objects.get(type="integration_failed")
    assert order.ref in alert.message
    assert reason in alert.message


# ── alerta de emissão falha: ruído x risco de nota órfã ──────────────────────


def _failed_emit(order, *, attempts):
    directive = _emit_directive(order)
    Directive.objects.filter(pk=directive.pk).update(status="failed", attempts=attempts)
    directive.refresh_from_db()
    return directive


def test_sale_undone_before_first_attempt_does_not_page_the_operator(order):
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])

    NFCeEmitHandler(FakeBackend()).on_terminal_failure(message=_failed_emit(order, attempts=1))

    assert not OperatorAlert.objects.filter(type="fiscal_emit_failed", order_ref=order.ref).exists()


def test_sale_undone_after_a_post_still_pages_the_operator(order):
    order.status = Order.Status.CANCELLED
    order.save(update_fields=["status"])

    NFCeEmitHandler(FakeBackend()).on_terminal_failure(message=_failed_emit(order, attempts=2))

    assert OperatorAlert.objects.filter(type="fiscal_emit_failed", order_ref=order.ref).exists()


def test_live_order_failing_on_first_attempt_still_pages_the_operator(order):
    NFCeEmitHandler(FakeBackend()).on_terminal_failure(message=_failed_emit(order, attempts=1))

    assert OperatorAlert.objects.filter(type="fiscal_emit_failed", order_ref=order.ref).exists()


def test_cancel_does_not_clobber_what_another_writer_saved_meanwhile(order, fiscal_backend_configured):
    """Laudo 23/10 (F3): o cancelamento salvava o ``order.data`` lido ANTES da
    chamada à Focus e apagava o que outro escritor gravou no meio (estorno)."""
    from unittest import mock

    authorized_note(order, access_key=AUTHORIZED.access_key)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)

    class BackendThatRacesWithRefund(FakeBackend):
        def cancel(self, *, reference, reason):
            concurrent = Order.objects.get(pk=order.pk)
            concurrent.data["payment"] = {"refund_status": "refunded"}
            concurrent.save(update_fields=["data"])
            return FiscalCancellationResult(success=True, protocol_number="P1")

    with mock.patch.object(fiscal_service, "cancellation_path", return_value={"path": "cancel"}):
        NFCeCancelHandler(BackendThatRacesWithRefund()).handle(message=_cancel_directive(order), ctx={})

    order.refresh_from_db()
    assert fiscal_service.note(order).status == "cancelled"
    assert fiscal_service.note(order).cancellation_protocol == "P1"
    assert order.data["payment"] == {"refund_status": "refunded"}
    assert fiscal_service.note(order).access_key == AUTHORIZED.access_key


# ── Crash entre gravar a nota e os passos seguintes (#3463) ───────────────


class _Crash(RuntimeError):
    pass


def _crash_after_record(monkeypatch):
    """A 1ª execução morre depois do ``_record``: os passos seguintes não rodam."""
    real = NFCeEmitHandler._after_authorized
    calls = {"n": 0}

    def flaky(self, order):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _Crash("processo morreu depois de gravar a nota")
        return real(self, order)

    monkeypatch.setattr(NFCeEmitHandler, "_after_authorized", flaky)


def _first_run_dies(order, backend):
    with pytest.raises(_Crash):
        NFCeEmitHandler(backend).handle(message=_emit_directive(order), ctx={})


def _retry(order, backend):
    NFCeEmitHandler(backend).handle(message=_emit_directive(order, attempts=2), ctx={})


def _cancel_directives(order):
    return Directive.objects.filter(topic="fiscal.cancel_nfce", payload__order_ref=order.ref)


def test_crash_after_the_note_then_undone_order_queues_the_cancellation_once(order, monkeypatch, settings):
    from shopman.shop.fiscal import fiscal_pool

    _crash_after_record(monkeypatch)
    backend = FakeBackend(emit_result=AUTHORIZED)
    monkeypatch.setattr(fiscal_pool, "get_backend", lambda *a, **k: backend)
    _first_run_dies(order, backend)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)

    _retry(order, backend)
    _retry(order, backend)

    assert backend.emit_calls == 1
    assert _cancel_directives(order).count() == 1


def test_crash_after_the_note_then_live_delivery_prints_the_danfe_once(
    order, monkeypatch, django_capture_on_commit_callbacks,
):
    from datetime import timedelta

    from django.utils import timezone
    from shopman.cashman.models import Terminal

    from shopman.backstage.models import PrintAgentCredential, PrintJob
    from shopman.shop.tests.danfe_fixtures import xml_for_key

    monkeypatch.setattr("shopman.shop.services.danfe_xml.read_authorized_xml", xml_for_key)
    PrintAgentCredential.issue(terminal=Terminal.objects.create(ref="pdv-main", label="Balcão"))
    Order.objects.filter(pk=order.pk).update(
        channel_ref="web", status=Order.Status.DISPATCHED,
        dispatched_at=timezone.now() - timedelta(seconds=20),
        data={**order.data, "fulfillment_type": "delivery", "customer": {"name": "Ana"}},
    )
    order.refresh_from_db()
    _crash_after_record(monkeypatch)
    backend = FakeBackend(emit_result=AUTHORIZED)
    _first_run_dies(order, backend)

    with django_capture_on_commit_callbacks(execute=True):
        _retry(order, backend)
    with django_capture_on_commit_callbacks(execute=True):
        _retry(order, backend)

    assert PrintJob.objects.filter(kind=PrintJob.Kind.ORDER_DANFE, order_ref=order.ref).count() == 1


def test_crash_after_the_note_then_live_online_order_gets_the_notice_once(order, monkeypatch):
    Channel.objects.get_or_create(ref="web", defaults={"name": "Loja"})
    Order.objects.filter(pk=order.pk).update(
        channel_ref="web", status=Order.Status.COMPLETED, handle_type="phone", handle_ref="5543999990001",
        data={**order.data, "customer": {"name": "Ana", "phone": "+5543999990001"}},
    )
    order.refresh_from_db()
    _crash_after_record(monkeypatch)
    backend = FakeBackend(emit_result=FiscalDocumentResult(
        success=True, access_key=AUTHORIZED.access_key, protocol_number="135250000000000", status="authorized",
        danfe_url="https://api.focusnfe.com.br/notas_fiscais_consumidor/NFe1.html",
    ))
    _first_run_dies(order, backend)

    _retry(order, backend)
    _retry(order, backend)

    notices = Directive.objects.filter(
        topic="notification.send", payload__order_ref=order.ref, payload__template="fiscal_note_ready",
    )
    assert notices.count() == 1


def test_cancel_called_twice_keeps_one_cancellation_in_the_queue(order, monkeypatch):
    """O lifecycle e o handler de emissão chamam ``fiscal.cancel``: um vivo por pedido."""
    from shopman.shop.fiscal import fiscal_pool
    from shopman.shop.services import fiscal

    monkeypatch.setattr(fiscal_pool, "get_backend", lambda *a, **k: FakeBackend())
    NFCeEmitHandler._record(order, AUTHORIZED)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()

    fiscal.cancel(order)
    fiscal.cancel(order)

    assert _cancel_directives(order).count() == 1
