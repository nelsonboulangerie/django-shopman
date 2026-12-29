"""O pedido novo toca também com o Gestor travado pela tela de PIN (DEV-2026-1970).

Sem ninguém identificado, toda leitura do quadro é recusada, e o pedido chegava mudo com o
prazo do aceite correndo. A estação passa a saber que chegou um, e nada além disso.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.tests.support import trust_station
from shopman.shop.models import Channel

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

ALERT = "/api/v1/backstage/orders/locked-alert/"


def _order(ref, status="new"):
    order = Order.objects.create(
        ref=ref, channel_ref="web", session_key=f"s-{ref}", status=status, total_q=1500,
        data={"customer": {"name": "Ana"}, "fulfillment_type": "pickup", "payment": {"method": "cash"},
              "availability_decision": {"approved": True, "decisions": []}},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    return order


@pytest.fixture(autouse=True)
def manual_channel():
    Channel.objects.filter(ref="web").update(config={
        "confirmation": {"mode": "manual"},
        "payment": {"method": ["pix", "card", "cash"], "timing": "at_commit", "timeout_minutes": 10},
    })


def test_a_estacao_travada_sabe_que_chegou_pedido_e_nada_dele(client):
    trust_station(client)
    _order("WEB-1")
    _order("WEB-2", "preparing")

    read = client.get(ALERT)

    assert read.status_code == 200
    assert set(read.json()) == {"new_attention", "service_day"}
    marks = read.json()["new_attention"]
    assert len(marks) == 1  # só o novo pede alguém
    assert not {"WEB-1", "Ana", "15,00", "PAO"} & set(marks) and "WEB" not in read.content.decode()
    assert client.get(ALERT).json()["new_attention"] == marks  # a marca é estável: toca uma vez


def test_travada_segue_sem_ler_o_quadro_e_quem_nao_e_da_loja_nao_le_nada(client):
    assert client.get(ALERT).status_code == 403  # dispositivo desconhecido

    trust_station(client)
    assert client.get(ALERT).status_code == 200
    assert client.get("/api/v1/backstage/orders/rail-counts/").status_code == 403
