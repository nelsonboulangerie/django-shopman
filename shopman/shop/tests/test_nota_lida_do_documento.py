"""A nota do pedido se lê do documento fiscal, nunca do espelho (#3448, DEV-2026-279).

A autoridade da nota é o ``fiscalman.FiscalDocument`` (D-037). O espelho
``nfce_*`` em ``Order.data`` sai na tarefa seguinte; antes disso, todo leitor
passa a perguntar ao documento (``services.fiscal.note``), e a nota antiga
gravada só no espelho ganha o documento pela migração 0150.
"""

from __future__ import annotations

import dataclasses
import importlib

import pytest
from django.apps import apps
from django.db import connection
from django.test.utils import CaptureQueriesContext
from shopman.fiscalman import services as fiscal_documents
from shopman.fiscalman.contracts import FiscalDocumentResult
from shopman.fiscalman.models import FiscalDocument
from shopman.orderman.models import Directive, Order

from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]

MIGRATION = "shopman.shop.migrations.0150_nota_do_pedido_no_documento_fiscal"


def _order(ref: str, *, status: str = Order.Status.COMPLETED, channel_ref: str = "web", **data) -> Order:
    return Order.objects.create(ref=ref, channel_ref=channel_ref, status=status, total_q=1200, data=data)


def _mirror(ref: str, **extra) -> dict:
    return {
        "nfce_access_key": access_key_for(ref),
        "nfce_number": 77,
        "nfce_series": 1,
        "nfce_protocol": "141260000012345",
        "nfce_danfe_url": f"https://focus.example/danfe/{ref}.html",
        "nfce_status": "authorized",
        **extra,
    }


def _reads(order) -> tuple[str, bool, bool]:
    from shopman.backstage.services import order_danfe
    from shopman.shop.projections.order_tracking import build_tracking
    from shopman.shop.services import fiscal

    order = Order.objects.get(pk=order.pk)
    return fiscal.fiscal_state(order), order_danfe.danfe_state(order).printable, build_tracking(order).fiscal_note is not None


def test_the_mirror_alone_is_not_a_note():
    order = _order("NOTA-ESPELHO", **_mirror("NOTA-ESPELHO"))

    state, printable, tracked = _reads(order)

    assert state != "authorized"
    assert printable is False
    assert tracked is False


def test_the_document_alone_is_the_note():
    order = _order("NOTA-DOC")
    authorized_note(order, access_key=access_key_for(order.ref))

    assert _reads(order) == ("authorized", True, True)


def test_undone_order_with_only_the_document_gets_the_cancellation(monkeypatch):
    from shopman.shop.fiscal import fiscal_pool
    from shopman.shop.services import fiscal

    monkeypatch.setattr(fiscal_pool, "get_backend", lambda *a, **k: object())
    order = _order("NOTA-DESFEITA", status=Order.Status.CANCELLED, channel_ref="pdv")
    authorized_note(order, access_key=access_key_for(order.ref))

    fiscal.cancel(order)

    assert Directive.objects.filter(topic="fiscal.cancel_nfce", payload__order_ref=order.ref).count() == 1


# ── A migração ──────────────────────────────────────────────────────────────


def _migrate():
    assert importlib.util.find_spec(MIGRATION) is not None, "a migração 0150 da nota antiga não existe"
    importlib.import_module(MIGRATION).copy_notes(apps, None)


def test_the_old_note_gets_its_document():
    _order("NOTA-ANTIGA", **_mirror("NOTA-ANTIGA", nfce_authorized_at="2026-11-20T10:00:00-03:00"))
    _order("NOTA-ANTIGA-CANCELADA", **_mirror(
        "NOTA-ANTIGA-CANCELADA", nfce_cancelled=True, nfce_cancellation_protocol="141260000099999",
    ))

    _migrate()

    live = FiscalDocument.objects.get(reference="NOTA-ANTIGA")
    assert live.status == FiscalDocument.Status.AUTHORIZED
    assert live.access_key == access_key_for("NOTA-ANTIGA")
    assert (live.number, live.series, live.protocol_number) == (77, 1, "141260000012345")
    assert live.danfe_url == "https://focus.example/danfe/NOTA-ANTIGA.html"
    assert live.authorized_at.isoformat() == "2026-11-20T13:00:00+00:00"
    cancelled = FiscalDocument.objects.get(reference="NOTA-ANTIGA-CANCELADA")
    assert cancelled.status == FiscalDocument.Status.CANCELLED
    assert cancelled.cancellation_protocol == "141260000099999"


def test_the_pending_document_without_key_is_completed():
    _order("NOTA-PENDENTE", **_mirror("NOTA-PENDENTE"))
    fiscal_documents.open_pending("NOTA-PENDENTE")

    _migrate()

    document = FiscalDocument.objects.get(reference="NOTA-PENDENTE")
    assert document.status == FiscalDocument.Status.AUTHORIZED
    assert document.access_key == access_key_for("NOTA-PENDENTE")


def test_empty_key_and_existing_document_are_left_alone():
    _order("NOTA-VAZIA", nfce_access_key="", nfce_status="pending")
    _order("NOTA-TORTA", nfce_access_key="123", nfce_status="authorized")
    kept = _order("NOTA-JA-TEM", **_mirror("NOTA-JA-TEM"))
    authorized_note(kept, access_key=access_key_for("NOTA-JA-TEM"), protocol="135250000000001")

    _migrate()
    _migrate()

    assert not FiscalDocument.objects.filter(reference__in=["NOTA-VAZIA", "NOTA-TORTA"]).exists()
    assert FiscalDocument.objects.filter(reference="NOTA-JA-TEM").count() == 1
    assert FiscalDocument.objects.get(reference="NOTA-JA-TEM").protocol_number == "135250000000001"


def test_a_key_owned_by_another_order_stops_without_writing():
    owner = _order("NOTA-DONA")
    authorized_note(owner, access_key=access_key_for("NOTA-DONA"))
    _order("NOTA-ANTES", **_mirror("NOTA-ANTES"))
    _order("NOTA-COPIA", **_mirror("NOTA-COPIA", nfce_access_key=access_key_for("NOTA-DONA")))

    with pytest.raises(RuntimeError, match="NOTA-COPIA"):
        _migrate()

    assert not FiscalDocument.objects.filter(reference__in=["NOTA-ANTES", "NOTA-COPIA"]).exists()


# ── As listas leem a nota numa consulta ─────────────────────────────────────


def _document_queries(build) -> int:
    with CaptureQueriesContext(connection) as captured:
        build()
    return sum(1 for query in captured.captured_queries if "fiscalman_fiscaldocument" in query["sql"])


def _cards(node, attr: str, found=None) -> dict:
    """``ref -> valor de attr`` de todo cartão da projection (dataclass, lista ou dicionário)."""
    found = {} if found is None else found
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        if hasattr(node, "ref") and hasattr(node, attr):
            found[node.ref] = getattr(node, attr)
        for field in dataclasses.fields(node):
            _cards(getattr(node, field.name), attr, found)
    elif isinstance(node, dict):
        for value in node.values():
            _cards(value, attr, found)
    elif isinstance(node, (list, tuple)):
        for value in node:
            _cards(value, attr, found)
    return found


def test_the_manager_board_reads_the_notes_once():
    from shopman.backstage.projections.order_queue import build_two_zone_queue

    for i in range(5):
        order = _order(f"NOTA-QUADRO-{i}", status=Order.Status.PREPARING)
        authorized_note(order, access_key=access_key_for(order.ref))

    board = []
    assert _document_queries(lambda: board.append(build_two_zone_queue())) == 1
    cards = _cards(board[0], "fiscal_status")
    assert {cards.get(f"NOTA-QUADRO-{i}") for i in range(5)} == {"authorized"}


def test_the_deliveries_read_the_notes_once():
    from shopman.backstage.projections.deliveries import build_deliveries
    from shopman.shop.tests.test_courier_service import _delivery_order

    for i in range(5):
        order = _delivery_order(ref=f"NOTA-ENTREGA-{i}", payment={"method": "pix", "status": "captured"})
        authorized_note(order, access_key=access_key_for(order.ref))

    deliveries = []
    assert _document_queries(lambda: deliveries.append(build_deliveries())) == 1
    cards = _cards(deliveries[0], "fiscal_status")
    assert {cards.get(f"NOTA-ENTREGA-{i}") for i in range(5)} == {"authorized"}


def test_the_pos_recent_sales_read_the_notes_once():
    from shopman.backstage.projections.pos import build_pos_recent_sales

    for i in range(5):
        order = _order(f"NOTA-PDV-{i}", channel_ref="pdv")
        fiscal_documents.record_authorized(order.ref, FiscalDocumentResult(
            success=True, access_key=access_key_for(order.ref), document_number=150 + i,
            protocol_number="135250000000000", status="authorized",
        ))

    sales = {}

    def build():
        sales.update({sale["order_ref"]: sale for sale in build_pos_recent_sales()["sales"]})

    assert _document_queries(build) == 1
    assert {sales.get(f"NOTA-PDV-{i}", {}).get("nfce_number") for i in range(5)} == {"150", "151", "152", "153", "154"}


def test_the_focus_prefix_on_the_old_key_is_dropped():
    _order("NOTA-PREFIXO", **_mirror("NOTA-PREFIXO", nfce_access_key="NFe" + access_key_for("NOTA-PREFIXO")))

    _migrate()

    assert FiscalDocument.objects.get(reference="NOTA-PREFIXO").access_key == access_key_for("NOTA-PREFIXO")


@pytest.mark.parametrize("status", ["cancelado", "cancelada", "cancelled", "CANCELADO"])
def test_the_old_note_cancelled_only_by_its_status_stays_cancelled(status):
    _order("NOTA-STATUS-CANCELADO", **_mirror("NOTA-STATUS-CANCELADO", nfce_status=status))

    _migrate()

    assert FiscalDocument.objects.get(reference="NOTA-STATUS-CANCELADO").status == FiscalDocument.Status.CANCELLED
