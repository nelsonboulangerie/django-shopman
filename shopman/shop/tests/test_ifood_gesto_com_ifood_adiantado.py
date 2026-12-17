"""O "Iniciar preparo" de um pedido do iFood que o iFood já levou adiante não falha.

Medido no alpha em 17/12/2026 (IFOOD-261205-2013): o pedido seguia "Aceito"
aqui, com a coleta do entregador do iFood (DSP) já gravada. O operador tocou
"Iniciar preparo" e recebeu "[invalid_transition] Transição dispatched →
preparing não permitida"; o pedido continuou "Aceito". O início do ticket da
Cozinha pôs o pedido em preparo, a reconciliação do iFood (pelo
``order_changed``) o levou a pronto e saiu, e o passo do operador tentou gravar
"em preparo" por cima. A transação caiu e o gesto inteiro se perdeu.

O ensaio é o do pedido de verdade (``test_ifood_lifecycle_e2e``): estoque,
Cozinha e nota reais, só o iFood e o provedor fiscal substituídos. O gesto entra
pelo mesmo serviço do Gestor.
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
