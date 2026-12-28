"""Tirar o último item que faltava deixa o pedido Pronto (DEV-2026-1740).

O pão já estava no Pronto e o cliente tirou o café, que era o que faltava. O ticket do
café virava cancelado, ninguém mais tinha card para tocar, e o pedido ficava em preparo
para sempre: não ia para a Saída nem avisava o cliente.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.shop.services import kds, order_composition, order_undo
from shopman.shop.tests.test_ifood_order_patched_reconciliation import (
    CAFE,
    PAO,
    _ingest,
    _line,
    _patch_event,
    _process,
    _world,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def order(db):
    """Pão no Pronto numa estação, café ainda por fazer na outra."""
    _world()
    order = _ingest()
    Order.objects.filter(pk=order.pk).update(status=Order.Status.PREPARING)
    order.refresh_from_db()
    line_ids = {line["sku"]: line["line_id"] for line in kds.order_lines(order)}
    for ref, sku, status in (("paes", PAO, "done"), ("cafes", CAFE, "pending")):
        KDSTicket.objects.create(
            session_key=order.session_key,
            kds_instance=KDSInstance.objects.create(ref=ref, name=ref, type="prep"),
            items=[{"sku": sku, "name": sku, "qty": 1, "line_id": line_ids[sku], "notes": ""}],
            status=status,
            completed_at=timezone.now() if status == "done" else None,
        )
    return order


def _patch(capture, final_items):
    with capture(execute=True):
        _process(_patch_event(), final_items=final_items)


def test_tirar_o_ultimo_item_que_faltava_deixa_o_pedido_pronto(order, django_capture_on_commit_callbacks):
    _patch(django_capture_on_commit_callbacks, [_line(PAO, "Pão francês", 2)])

    order.refresh_from_db()
    assert order.status == Order.Status.READY
    # O cancelado segue na tela até alguém dar ciência.
    dropped = KDSTicket.objects.get(session_key=order.session_key, kds_instance__ref="cafes")
    assert (dropped.status, dropped.acknowledged_at) == ("cancelled", None)


def test_com_outra_estacao_ainda_preparando_o_pedido_nao_fica_pronto(order, django_capture_on_commit_callbacks):
    KDSTicket.objects.filter(session_key=order.session_key, kds_instance__ref="paes").update(
        status="in_progress", completed_at=None,
    )

    _patch(django_capture_on_commit_callbacks, [_line(PAO, "Pão francês", 2)])

    order.refresh_from_db()
    assert order.status == Order.Status.PREPARING


def test_pedido_de_outro_dia_nao_fica_pronto_pela_retirada(order, django_capture_on_commit_callbacks):
    order.data = {**order.data, "delivery_date": (timezone.localdate() + timedelta(days=2)).isoformat()}
    order.save(update_fields=["data", "updated_at"])

    _patch(django_capture_on_commit_callbacks, [_line(PAO, "Pão francês", 2)])

    order.refresh_from_db()
    assert order.status == Order.Status.PREPARING


def test_desfazer_o_pronto_da_retirada_devolve_um_card_a_cozinha(order, django_capture_on_commit_callbacks):
    _patch(django_capture_on_commit_callbacks, [_line(PAO, "Pão francês", 2)])
    order.refresh_from_db()
    record = (order.data or {}).get("auto_ready") or {}
    # O Gestor diz que o pronto veio da retirada, não de um toque da Cozinha.
    assert record.get("via") == "item_removed"

    order_undo.undo_auto_ready(order, token=record["token"], actor="gestor:ana")

    order.refresh_from_db()
    assert order.status == Order.Status.PREPARING
    reopened = KDSTicket.objects.get(session_key=order.session_key, kds_instance__ref="paes")
    assert reopened.status == "in_progress"


def test_observacao_nova_na_mesma_quantidade_chega_ao_ticket_vivo(order):
    before = kds.order_lines(order)
    items = [
        {**order_composition.as_payload(item), "meta": {**item.meta, **({"notes": "sem açúcar"} if item.sku == CAFE else {})}}
        for item in order_composition.effective_items(order)
    ]
    order.data = {
        **order.data,
        order_composition.KEY: order_composition.record(
            order, items=items, total_q=order.total_q, source="teste", event_id="evt-nota",
        ),
    }
    order.save(update_fields=["data", "updated_at"])

    kds.reconcile_to_lines(order, previous_lines=before)

    live = KDSTicket.objects.filter(session_key=order.session_key).exclude(status="cancelled")
    notes = {item["sku"]: item["notes"] for ticket in live for item in ticket.items}
    assert notes[CAFE] == "sem açúcar"
    assert KDSTicket.objects.filter(kds_instance__ref="cafes", status="cancelled").exists()
