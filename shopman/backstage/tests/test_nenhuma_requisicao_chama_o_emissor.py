"""Nenhuma requisição chama o emissor da nota: todo caminho que a pede a deixa com o worker (DEV-2026-2005).

O emissor daqui levanta erro fora do worker, e o despacho é o de verdade (sinal, ``on_commit`` e worker).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone
from shopman.fiscalman.contracts import FiscalCancellationResult, FiscalDocumentResult
from shopman.orderman import registry
from shopman.orderman.models import Directive, Order

from shopman.backstage.services import orders
from shopman.shop import directives, fact_context, lifecycle
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.handlers import fiscal as fiscal_handlers
from shopman.shop.models import Channel
from shopman.shop.services import fiscal
from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note

pytestmark = pytest.mark.django_db
NOTE = directives.FISCAL_EMIT_NFCE


class Emissor:
    def __init__(self):
        self.worker, self.in_request, self.posts, self.cancelled, self.authorized = False, [], [], [], {}

    def _only_the_worker(self, reference):
        if not self.worker:
            self.in_request.append(reference)
            raise RuntimeError(f"a requisição chamou o emissor para {reference}")

    def emit(self, *, reference, **note):
        self._only_the_worker(reference)
        self.posts.append(reference)
        self.authorized[reference] = FiscalDocumentResult(
            success=True, status="authorized", access_key=access_key_for(reference), protocol_number="1",
            document_number=len(self.posts), document_series=1, authorization_date=timezone.now().isoformat(),
        )
        return self.authorized[reference]

    def query_status(self, *, reference):
        self._only_the_worker(reference)
        return self.authorized.get(reference) or FiscalDocumentResult(success=False, error_code="focus_nfe_http_404")

    def cancel(self, *, reference, reason):
        self._only_the_worker(reference)
        self.cancelled.append(reference)
        return FiscalCancellationResult(success=True, protocol_number="2", cancellation_date=timezone.now().isoformat())

    def worker_runs(self):
        Directive.objects.filter(topic__startswith="fiscal.", status="queued").update(available_at=timezone.now())
        self.worker = True
        call_command("process_directives", topics=[NOTE, directives.FISCAL_CANCEL_NFCE], limit=50, verbosity=0)
        self.worker = False


@pytest.fixture
def emissor(settings, monkeypatch):
    backend = Emissor()
    settings.SHOPMAN_FISCAL_EMISSION_RESOLVER = ""
    monkeypatch.setattr(lifecycle, "_payment_is_captured", lambda order: True)
    monkeypatch.setattr(fiscal_pool, "_backends", [backend])
    for handler in (fiscal_handlers.NFCeEmitHandler(backend), fiscal_handlers.NFCeCancelHandler(backend)):
        monkeypatch.setitem(registry._registry._directive_handlers, handler.topic, handler)
    fact_context.follow_directives()
    Channel.objects.create(ref="pdv", name="PDV")
    return backend


def pedido(ref: str = "PDV-NOTA", *, asked: bool = True, status=Order.Status.COMPLETED, **data) -> Order:
    data |= {"origin_channel": "pos", "fiscal": {"issue_document": asked}, "payment": {"method": "cash", "amount_q": 1200}}
    return Order.objects.create(ref=ref, channel_ref="pdv", status=status, total_q=1200, data=data)


def _reprocess_the_failed(order) -> None:
    payload = fiscal.build_emission_payload(order)
    Directive.objects.create(topic=NOTE, status="failed", attempts=8, dedupe_key=f"nfce:{order.ref}", payload=payload)
    orders.requeue_fiscal_emission(order, actor="ana")
    # O Core puxa de carona, no despacho de outra nota, a que já venceu na fila.
    fiscal.emit(pedido("PDV-CARONA"), worker_at=timezone.now() - timedelta(seconds=1))


CAMINHOS = {
    "fechamento": lambda o: fiscal.emit_on_payment(o, worker_at=timezone.now()),
    "Pix confirmado depois": lambda o: lifecycle.dispatch(o, "on_paid"),
    "sacola pronta": lambda o: lifecycle.dispatch(o, "on_ready"),
    "despacho": lambda o: lifecycle.dispatch(o, "on_dispatched"),
    "conclusão": lambda o: lifecycle.dispatch(o, "on_completed"),
    "Solicitar NFC-e": lambda o: orders.emit_fiscal_on_demand(o, actor="ana", approved_by_username="bia"),
    "Reprocessar sem tarefa": lambda o: orders.requeue_fiscal_emission(o, actor="ana"),
    "Reprocessar a que falhou": _reprocess_the_failed,
}


@pytest.mark.parametrize("caminho", CAMINHOS)
def test_quem_pede_a_nota_nao_chama_o_emissor_e_o_worker_a_emite(emissor, django_capture_on_commit_callbacks, caminho):
    kind = "delivery" if caminho in ("sacola pronta", "despacho") else "pickup"
    order = pedido(asked=caminho != "Solicitar NFC-e", fulfillment_type=kind)
    with django_capture_on_commit_callbacks(execute=True):
        CAMINHOS[caminho](order)
    note = Directive.objects.get(topic=NOTE, payload__order_ref=order.ref)
    assert (emissor.in_request, note.status) == ([], "queued")

    emissor.worker_runs()
    emissor.worker_runs()
    assert emissor.posts.count(order.ref) == 1
    assert fiscal.has_note(order)


def test_cancelar_a_venda_nao_chama_o_emissor(emissor, django_capture_on_commit_callbacks):
    order = pedido(status=Order.Status.ACCEPTED)
    authorized_note(order, access_key=access_key_for(order.ref), authorized_at=timezone.now().isoformat())
    with django_capture_on_commit_callbacks(execute=True):
        fiscal.cancel(order)
    assert emissor.in_request == []
    emissor.worker_runs()
    assert emissor.cancelled == [order.ref]


def test_todo_topico_que_fala_com_o_emissor_e_do_worker():
    topics = {h.topic for h in vars(fiscal_handlers).values() if isinstance(getattr(h, "topic", None), str)}
    assert topics == getattr(directives, "WORKER_ONLY_TOPICS", None)
