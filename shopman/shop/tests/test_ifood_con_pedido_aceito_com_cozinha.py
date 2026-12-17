"""CON do iFood fecha o pedido aceito que já tem ticket na Cozinha.

Medido no alpha em 16/12/2026: os pedidos reais 2013 e 6358 (05/12) e 4067
(11/12), entregues pelo entregador do iFood, seguiam "Aceito" aqui. O CFM
chegou, a Cozinha ganhou o ticket, o entregador coletou (DSP) e entregou; o CON
falhou no processamento (``completed → preparing`` não permitida), ficou sem ACK
e o iFood parou de reentregar. O aviso "pedido atrasado" tocava a cada ciclo.

O ensaio é o do pedido de verdade (``test_ifood_lifecycle_e2e``): estoque,
Cozinha e nota reais, só o iFood e o provedor fiscal substituídos.
"""

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import KDSTicket
from shopman.shop.tests.test_ifood_lifecycle_e2e import rehearsal  # noqa: F401

pytestmark = pytest.mark.django_db


def test_con_fecha_pedido_aceito_com_ticket_na_cozinha(rehearsal):  # noqa: F811
    assert rehearsal.event("PLC")["ingested"] == 1
    assert rehearsal.event("CFM")["ingested"] == 1
    order = Order.objects.get(external_ref=rehearsal.raw["id"])
    assert order.status == Order.Status.ACCEPTED
    assert KDSTicket.objects.filter(session_key=order.session_key, status="pending").exists()

    # O entregador do iFood coleta com o pedido ainda aceito: o fato espera.
    assert rehearsal.event("DSP")["ingested"] == 1
    order.refresh_from_db()
    assert order.status == Order.Status.ACCEPTED

    # O iFood conclui: o pedido anda pelos passos de sempre até Concluído.
    assert rehearsal.event("CON")["ingested"] == 1
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    assert order.data["ifood"]["remote_concluded"]["event_id"] == "local-CON"
    trail = [e.payload["new_status"] for e in order.events.filter(type="status_changed").order_by("seq")]
    assert trail == ["accepted", "preparing", "ready", "dispatched", "delivered", "completed"]
    assert not KDSTicket.objects.filter(session_key=order.session_key).exclude(status="done").exists()
