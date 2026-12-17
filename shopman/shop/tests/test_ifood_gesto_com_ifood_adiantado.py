"""O "Iniciar preparo" de um pedido do iFood que o iFood já levou adiante não falha.

Alpha, 17/12/2026 (IFOOD-261205-2013): pedido "Aceito" com a coleta do
entregador do iFood (DSP) gravada. O início do ticket pôs o pedido em preparo,
a reconciliação do iFood o levou a saiu, e o passo do operador regravava "em
preparo" por cima ("dispatched → preparing"): o gesto inteiro caía. Ensaio real
(``test_ifood_lifecycle_e2e``), com o gesto pelo serviço do Gestor.
"""

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import KDSTicket
from shopman.backstage.services import orders as gestor
from shopman.backstage.services.exceptions import OrderError
from shopman.shop.tests.test_ifood_lifecycle_e2e import rehearsal  # noqa: F401

pytestmark = pytest.mark.django_db


def test_iniciar_preparo_com_coleta_do_ifood_gravada_leva_o_pedido_ate_onde_o_ifood_esta(rehearsal):  # noqa: F811
    assert rehearsal.event("PLC")["ingested"] == 1
    assert rehearsal.event("CFM")["ingested"] == 1
    # O entregador do iFood coleta com o pedido ainda aceito: o fato espera.
    assert rehearsal.event("DSP")["ingested"] == 1
    order = Order.objects.get(external_ref=rehearsal.raw["id"])
    assert order.status == Order.Status.ACCEPTED
    assert KDSTicket.objects.filter(session_key=order.session_key, status="pending").exists()

    refusal = None
    try:
        rehearsal.act(lambda: gestor.advance_order(order, actor="operator:balcao"))
    except OrderError as exc:
        refusal = str(exc)
    assert refusal is None, f"o gesto do operador foi recusado: {refusal}"

    order.refresh_from_db()
    assert order.status == Order.Status.DISPATCHED
    trail = [e.payload["new_status"] for e in order.events.filter(type="status_changed").order_by("seq")]
    assert trail == ["accepted", "preparing", "ready", "dispatched"]
    assert not KDSTicket.objects.filter(session_key=order.session_key).exclude(status="done").exists()
