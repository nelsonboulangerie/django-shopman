"""Com a Focus pendurada, a venda do balcão fecha, a nota espera na fila e sai uma vez só.

A primeira tentativa da NFC-e roda dentro do request que fecha a venda. Antes, cada venda esperava
os 30 s da chamada, e o despacho ainda puxava as notas atrasadas da fila: até quatro esperas por
fechamento. Aqui a emissão passa pelo despacho de verdade (sinal, ``on_commit`` e worker), com um
emissor que não responde.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone
from shopman.fiscalman import services as fiscal_documents
from shopman.fiscalman.contracts import FiscalDocumentResult
from shopman.orderman import registry
from shopman.orderman.models import Directive, Order

from shopman.shop.fiscal import fiscal_pool
from shopman.shop.handlers.fiscal import NFCeEmitHandler
from shopman.shop.models import Channel
from shopman.shop.services import fiscal
from shopman.shop.tests.fiscal_document_support import access_key_for

pytestmark = pytest.mark.django_db

TOPIC = "fiscal.emit_nfce"


class _Focus:
    """O emissor: ``hangs`` não responde a tempo; ``authorizes_anyway`` autoriza e perde a resposta."""

    identifier = "focus-de-teste"

    def __init__(self):
        self.hangs = self.authorizes_anyway = False
        self.waits = 0
        self.posts: list[str] = []
        self.authorized: dict[str, FiscalDocumentResult] = {}

    def _timed_out(self) -> FiscalDocumentResult:
        self.waits += 1
        return FiscalDocumentResult(
            success=False, status="denied", error_code="focus_nfe_http_error", error_message="timed out",
        )

    def _authorize(self, reference: str) -> FiscalDocumentResult:
        assert reference not in self.authorized, f"a nota de {reference} saiu duas vezes"
        number = len(self.authorized) + 1
        self.authorized[reference] = FiscalDocumentResult(
            success=True, status="authorized", document_number=number, document_series=1,
            access_key=access_key_for(reference), authorization_date=timezone.now().isoformat(), protocol_number=str(number),
        )
        return self.authorized[reference]

    def emit(self, *, reference, **kwargs):
        self.posts.append(reference)
        if not self.hangs:
            return self._authorize(reference)
        if self.authorizes_anyway:
            self._authorize(reference)
        return self._timed_out()

    def query_status(self, *, reference):
        if self.hangs:
            return self._timed_out()
        return self.authorized.get(reference) or FiscalDocumentResult(
            success=False, status="denied", error_code="focus_nfe_http_404", error_message="Nota não encontrada",
        )


@pytest.fixture
def focus(settings, monkeypatch):
    backend = _Focus()
    settings.SHOPMAN_FISCAL_EMISSION_RESOLVER = ""
    monkeypatch.setattr(fiscal_pool, "_backends", [backend])
    handler = NFCeEmitHandler(backend)
    original = registry.get_directive_handler
    monkeypatch.setattr(registry, "get_directive_handler", lambda topic: handler if topic == TOPIC else original(topic))
    handlers = registry.get_directive_handlers
    monkeypatch.setattr(registry, "get_directive_handlers", lambda: {**handlers(), TOPIC: handler})
    Channel.objects.create(ref="pdv", name="PDV")
    return backend


@pytest.fixture
def close_sale(django_capture_on_commit_callbacks):
    def close(ref: str) -> Order:
        order = Order.objects.create(
            ref=ref, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=1200, completed_at=timezone.now(),
            data={"fiscal": {"issue_document": True}, "payment": {"method": "cash", "amount_q": 1200}},
        )
        with django_capture_on_commit_callbacks(execute=True):
            fiscal.emit_on_payment(order)
        return order

    return close


def _note(order: Order) -> Directive:
    return Directive.objects.get(topic=TOPIC, payload__order_ref=order.ref)


def _worker_catches_up() -> None:
    """O worker com a hora de cada nota já vencida."""
    Directive.objects.filter(topic=TOPIC, status="queued").update(available_at=timezone.now() - timedelta(seconds=1))
    call_command("process_directives", topics=[TOPIC], limit=50, verbosity=0)


def test_so_a_primeira_venda_espera_o_emissor_pendurado(focus, close_sale):
    focus.hangs = True
    orders = [close_sale(f"PDV-PENDURADA-{n}") for n in range(1, 5)]

    assert focus.waits == 1, f"os fechamentos esperaram o emissor {focus.waits} vezes"
    # Nenhuma nota se perdeu: todas na fila, e a tela diz que falta a nota.
    assert [_note(order).status for order in orders] == ["queued"] * 4
    assert [fiscal.fiscal_state(order) for order in orders] == [fiscal.FISCAL_STATE_QUEUED] * 4


def test_a_venda_seguinte_nao_puxa_as_notas_atrasadas(focus, close_sale):
    focus.hangs = True
    close_sale("PDV-ATRASADA-1")
    Directive.objects.filter(topic=TOPIC).update(available_at=timezone.now() - timedelta(minutes=1))
    focus.waits = 0

    close_sale("PDV-ATRASADA-2")

    assert focus.waits == 0


def test_o_emissor_que_volta_autoriza_todas_uma_vez_so(focus, close_sale):
    focus.hangs = focus.authorizes_anyway = True  # a primeira autorizou lá, e a resposta se perdeu
    orders = [close_sale(f"PDV-VOLTA-{n}") for n in range(1, 4)]
    focus.hangs = focus.authorizes_anyway = False

    _worker_catches_up()
    _worker_catches_up()

    assert [_note(order).status for order in orders] == ["done"] * 3
    assert sorted(focus.posts) == [order.ref for order in orders], "um envio por venda: a primeira foi adotada"
    assert [fiscal_documents.document_for(order.ref).access_key for order in orders] == [
        access_key_for(order.ref) for order in orders
    ]


def test_com_o_emissor_respondendo_a_nota_sai_no_ato(focus, close_sale):
    order = close_sale("PDV-NORMAL-1")

    assert _note(order).status == "done"
    assert focus.posts == [order.ref]


def test_a_queda_antiga_nao_tira_a_nota_do_ato(focus, close_sale):
    """Sem worker, a nota velha ficaria na fila para sempre e nenhuma sairia mais no fechamento."""
    focus.hangs = True
    old = close_sale("PDV-ANTIGA-1")
    long_ago = timezone.now() - timedelta(minutes=30)
    Directive.objects.filter(pk=_note(old).pk).update(updated_at=long_ago)
    focus.hangs = False

    assert _note(close_sale("PDV-ANTIGA-2")).status == "done"
