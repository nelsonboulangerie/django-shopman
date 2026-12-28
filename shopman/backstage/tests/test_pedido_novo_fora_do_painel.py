"""O pedido novo toca também com o Gestor noutra tela (DEV-2026-1760).

O som morava só no painel. No detalhe de um pedido, em Entregas, no Histórico ou no
Catálogo, o pedido novo chegava mudo, com o prazo do aceite correndo. A leitura leve
dessas telas passa a dizer QUAIS pedidos novos pedem alguém, na régua do painel.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.orderman.models import Order, OrderItem
from shopman.payman.models import PaymentIntent

from shopman.backstage.projections.order_queue import build_two_zone_queue
from shopman.shop.models import Channel

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _order(ref, status="new", **data):
    order = Order.objects.create(
        ref=ref, channel_ref="web", session_key=f"s-{ref}", status=status, total_q=1500,
        data={"customer": {"name": "Ana"}, "fulfillment_type": "pickup", "payment": {"method": "cash"},
              "availability_decision": {"approved": True, "decisions": []}, **data},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    return order


@pytest.fixture
def counts(client):
    Channel.objects.filter(ref="web").update(config={
        "confirmation": {"mode": "manual"},
        "payment": {"method": ["pix", "card", "cash"], "timing": "at_commit", "timeout_minutes": 10},
    })
    client.force_login(get_user_model().objects.create_superuser("marina", password="x"))
    return lambda: client.get("/api/v1/backstage/orders/rail-counts/").json()


def test_a_leitura_fora_do_painel_diz_quais_novos_pedem_alguem(counts):
    _order("WEB-1")
    _order("WEB-2")
    _order("WEB-3", "preparing")
    _order("WEB-PIX", payment={"method": "pix", "amount_q": 1500, "intent_ref": "INT-1"})
    PaymentIntent.objects.create(
        ref="INT-1", order_ref="WEB-PIX", method="pix", amount_q=1500, status="pending",
        expires_at=timezone.now() + timedelta(minutes=10),
    )

    read = counts()

    on_board = [card.ref for card in build_two_zone_queue().intake if card.attention]
    assert read.get("new_attention") == on_board
    assert on_board == ["WEB-1", "WEB-2"]  # o que só espera o Pix cair não toca
    assert read.get("service_day") == timezone.localdate().isoformat()
    assert (read["intake"], read["exit"]) == (3, 0)


def test_a_leitura_segue_leve_com_muitos_pedidos_novos(counts):
    """Ela responde a cada aviso do canal de pedidos: o custo não cresce com a fila."""
    def cost():
        with CaptureQueriesContext(connection) as queries:
            counts()
        return len(queries)

    _order("WEB-0")
    counts()
    one = cost()
    for index in range(1, 10):
        _order(f"WEB-{index}")

    assert cost() == one


def test_o_pedido_aceito_deixa_de_pedir_alguem(counts):
    order = _order("WEB-1")
    assert counts().get("new_attention") == ["WEB-1"]

    Order.objects.filter(pk=order.pk).update(status="accepted")

    assert counts().get("new_attention") == []
