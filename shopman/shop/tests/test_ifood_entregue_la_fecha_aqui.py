"""Entregue lá fecha aqui: o código de entrega validado conclui o pedido do iFood.

Alpha, 17/12/2026: IFOOD-261205-2013, IFOOD-261205-6358 e IFOOD-261211-4067
seguem "Aceito" com CFM, DSP e o código de entrega validado gravados; o CON se
perdeu e nada mais os fechava. Ensaio real (``test_ifood_lifecycle_e2e``).
"""

from io import StringIO

import pytest
from django.core.management import call_command
from shopman.orderman.models import Order

from shopman.backstage.models import KDSTicket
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
    trail = [e.payload["new_status"] for e in order.events.filter(type="status_changed").order_by("seq")]
    assert trail == ["accepted", "preparing", "ready", "dispatched", "delivered", "completed"]
    assert not KDSTicket.objects.filter(session_key=order.session_key).exclude(status="done").exists()
