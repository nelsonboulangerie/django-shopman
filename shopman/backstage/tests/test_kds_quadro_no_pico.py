"""O quadro da estação custa o mesmo com 3 ou 15 cards na fila (DEV-2026-1266).

No pico, toda tela da estação relê o quadro a cada evento. Antes, a origem de
cada ticket (pedido ou comanda) era uma ou duas consultas por card, e na
separação o estoque de cada card era outra rodada: o custo crescia com a fila,
justo quando a cozinha está cheia. A medida é a do pedido real da tela (GET do
quadro), comparando uma fila curta com uma longa.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.orderman.models import Order, Session

from shopman.backstage.models import KDSInstance, KDSTicket

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web", "pdv")]


@pytest.fixture
def cozinha(client, django_user_model):
    user = django_user_model.objects.create_user(username="cozinha-pico", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="operate_kds", content_type__app_label="backstage"))
    client.force_login(user)
    return client


def _estacao(ref: str, station_type: str, cards: int) -> KDSInstance:
    """Uma fila realista: pedidos da loja e do balcão, comanda aberta, um Pronto recente."""
    from shopman.stockman.models import Position, Quant

    station = KDSInstance.objects.create(ref=ref, name=f"Estação {ref}", type=station_type)
    position, _ = Position.objects.get_or_create(ref="pico-loja", defaults={"name": "Loja"})
    for i in range(cards):
        key = f"sk-{ref}-{i}"
        sku = f"{ref.upper()}-{i}"
        if i % 3 == 2:
            Session.objects.create(session_key=key, channel_ref="pdv", state="open", handle_ref=f"{i:04d}")
        else:
            Order.objects.create(
                ref=f"{ref.upper()}-P{i}",
                channel_ref="web",
                session_key=key,
                status=Order.Status.PREPARING if i % 2 else Order.Status.ACCEPTED,
                total_q=1000,
                data={
                    "customer": {"name": f"Cliente {i}"},
                    "fulfillment_type": "delivery" if i % 2 else "pickup",
                    "payment": {"method": "pix"},
                    "volumes": 2,
                },
            )
        Quant.objects.create(sku=sku, position=position, _quantity=3)
        KDSTicket.objects.create(
            session_key=key, kds_instance=station, items=[{"sku": sku, "name": "Item", "qty": 1, "line_id": str(i)}],
        )
        if i % 4 == 0:
            KDSTicket.objects.create(
                session_key=key,
                kds_instance=station,
                items=[{"sku": sku, "name": "Item", "qty": 1, "line_id": f"feito-{i}"}],
                status="done",
                completed_at=timezone.now(),
            )
    return station


def _consultas_do_quadro(client, station: KDSInstance, cards: int) -> int:
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(f"/api/v1/backstage/kds/{station.ref}/")
    assert response.status_code == 200, response.content
    assert len(response.json()["board"]["tickets"]) == cards
    return len(ctx.captured_queries)


@pytest.mark.parametrize("station_type", ["prep", "picking"])
def test_o_quadro_nao_cresce_com_a_fila(cozinha, station_type):
    curta = _estacao(f"{station_type}-curta", station_type, cards=3)
    longa = _estacao(f"{station_type}-longa", station_type, cards=15)
    # A primeira leitura aquece o que é do processo (cadastro da loja, canais);
    # a medida é a de uma tela que já está aberta.
    _consultas_do_quadro(cozinha, curta, 3)

    na_curta = _consultas_do_quadro(cozinha, curta, 3)
    na_longa = _consultas_do_quadro(cozinha, longa, 15)

    assert na_longa == na_curta, (
        f"o quadro faz {na_curta} consultas com 3 cards e {na_longa} com 15: o custo cresce com a fila"
    )


def test_cancelado_de_comanda_descartada_nao_cresce_com_a_fila(cozinha):
    """Comanda descartada no PDV: o cancelado fica no quadro até o Visto, sem pedido nem comanda aberta."""
    curta = KDSInstance.objects.create(ref="descartada-curta", name="Curta", type="prep")
    longa = KDSInstance.objects.create(ref="descartada-longa", name="Longa", type="prep")
    for station, cards in ((curta, 3), (longa, 15)):
        for i in range(cards):
            key = f"sk-{station.ref}-{i}"
            Session.objects.create(session_key=key, channel_ref="pdv", state="abandoned", handle_ref=f"{i:04d}")
            KDSTicket.objects.create(
                session_key=key,
                kds_instance=station,
                items=[{"sku": "CAFE", "name": "Café", "qty": 1, "line_id": str(i)}],
                status="cancelled",
                cancelled_at=timezone.now(),
            )

    def consultas(station, cards):
        with CaptureQueriesContext(connection) as ctx:
            response = cozinha.get(f"/api/v1/backstage/kds/{station.ref}/")
        assert response.status_code == 200, response.content
        assert len(response.json()["board"]["cancelled_tickets"]) == cards
        return len(ctx.captured_queries)

    consultas(curta, 3)
    na_curta = consultas(curta, 3)
    na_longa = consultas(longa, 15)

    assert na_longa == na_curta, (
        f"o quadro faz {na_curta} consultas com 3 cancelados e {na_longa} com 15: o custo cresce com a fila"
    )
