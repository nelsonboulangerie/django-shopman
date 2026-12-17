"""Entregue lá fecha aqui: o código de entrega validado pelo entregador do iFood conclui o pedido (alpha, 17/12/2026,
IFOOD-261205-2013 "Aceito" com CFM, DSP e o código gravados e o CON perdido). Ensaio real (``test_ifood_lifecycle_e2e``)."""

from io import StringIO

import pytest
from django.core.management import call_command
from shopman.orderman.models import Order

from shopman.backstage.models import KDSTicket
from shopman.shop.services import ifood_events
from shopman.shop.tests.test_ifood_lifecycle_e2e import rehearsal  # noqa: F401

pytestmark = pytest.mark.django_db


def test_reconciliacao_fecha_o_pedido_que_o_entregador_do_ifood_ja_entregou(rehearsal):  # noqa: F811
    assert rehearsal.event("PLC")["ingested"] == 1
    assert rehearsal.event("CFM")["ingested"] == 1
    assert rehearsal.event("DSP")["ingested"] == 1
    rehearsal.event("DELIVERY_DROP_CODE_VALIDATION_SUCCESS")
    order = Order.objects.get(external_ref=rehearsal.raw["id"])
    assert order.status == Order.Status.ACCEPTED
    assert "remote_concluded" not in order.data["ifood"]

    # O ciclo do maintenance-worker, sem evento novo do iFood.
    rehearsal.act(lambda: call_command("reconcile_ifood_orders", stdout=StringIO()))

    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    moves = list(order.events.filter(type="status_changed").order_by("seq"))
    assert [e.payload["new_status"] for e in moves] == ["accepted", "preparing", "ready", "dispatched", "delivered", "completed"]
    assert {e.actor for e in moves[1:]} == {"system:ifood:DELIVERED"}
    assert not KDSTicket.objects.filter(session_key=order.session_key).exclude(status="done").exists()


def test_codigo_validado_nao_fecha_a_entrega_da_casa():
    order = Order.objects.create(
        ref="IFOOD-CASA", channel_ref="ifood", external_ref="remote-casa", status=Order.Status.DISPATCHED,
        data={"fulfillment_type": "delivery", "ifood": {"delivered_by": "MERCHANT", "logistics": {
            "DELIVERY_DROP_CODE_VALIDATION_SUCCESS": {"event_id": "drop-1", "observed_at": "2026-12-17T12:00:00+00:00"}}}},
    )
    ifood_events.reconcile_remote(order)
    order.refresh_from_db()
    assert order.status == Order.Status.DISPATCHED
