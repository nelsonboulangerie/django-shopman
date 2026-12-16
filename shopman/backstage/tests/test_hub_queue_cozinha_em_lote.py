"""A fila de Saída do Gestor lê a cozinha em lote (#5276).

A linha da Cozinha na fila (``hub_queue._kds``) resolvia a origem de cada ticket com uma consulta por ticket, e
o card de cada ticket atrasado de separação lia o estoque de novo. No pico, a fila custava consultas proporcionais
ao número de pedidos. A régua é a do quadro da estação (#5265): o mesmo número de consultas com 3 ou 15 pedidos.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections import hub_queue


@pytest.fixture(autouse=True)
def _canal_web(db):
    from shopman.shop.models import Channel

    Channel.objects.update_or_create(ref="web", defaults={"name": "Loja online", "config": {}})


def _stations() -> tuple[KDSInstance, KDSInstance]:
    forno = KDSInstance.objects.create(ref="forno", name="Forno", type="prep", target_time_minutes=10)
    vitrine = KDSInstance.objects.create(ref="vitrine", name="Vitrine", type="picking", target_time_minutes=5)
    return forno, vitrine


def _tickets(count: int, stations: tuple[KDSInstance, KDSInstance], *, start: int = 0) -> None:
    for n in range(start, start + count):
        order = Order.objects.create(
            ref=f"WEB-20261216-L{n:03d}",
            channel_ref="web",
            session_key=f"sk-lote-{n}",
            status=Order.Status.ACCEPTED,
            total_q=1500,
            data={"customer": {"name": f"Cliente {n}"}},
        )
        ticket = KDSTicket.objects.create(
            session_key=order.session_key,
            kds_instance=stations[n % 2],
            items=[{"sku": f"SKU-{n % 4}", "name": "Croissant", "qty": 1, "notes": ""}],
        )
        # Todos atrasados: cada um vira card, que é o caminho mais caro.
        KDSTicket.objects.filter(pk=ticket.pk).update(created_at=timezone.now() - timedelta(minutes=30))


def _queries_for_kitchen_line() -> tuple[int, hub_queue._Collected]:
    out = hub_queue._Collected()
    with CaptureQueriesContext(connection) as ctx:
        hub_queue._kds(None, "https://kds.example.test/", "Cozinha", timezone.now(), out)
    return len(ctx.captured_queries), out


@pytest.mark.django_db
def test_fila_da_cozinha_custa_o_mesmo_com_3_ou_15_pedidos():
    stations = _stations()
    _tickets(3, stations)
    poucos, out_poucos = _queries_for_kitchen_line()
    assert len(out_poucos.items) == 3

    _tickets(12, stations, start=3)

    muitos, out_muitos = _queries_for_kitchen_line()
    assert len(out_muitos.items) == 15
    assert muitos == poucos, f"3 pedidos: {poucos} consultas; 15 pedidos: {muitos} consultas"


@pytest.mark.django_db
def test_o_card_da_fila_nao_muda_com_a_leitura_em_lote():
    """O contrato da linha: título, detalhe, chave e contagem, como antes."""
    stations = _stations()
    _tickets(2, stations)
    _, out = _queries_for_kitchen_line()

    titles = sorted(item.title for item in out.items)
    assert all(title.endswith("atrasado: 1x Croissant") for title in titles)
    assert {item.detail for item in out.items} == {
        "Estação Forno · meta 10 min",
        "Estação Vitrine · meta 5 min",
    }
    assert all(item.kind == "ticket_late" and item.key.startswith("kds:ticket:") for item in out.items)
    # O gesto que resolve o atraso segue no card (O2): abrir a estação do ticket.
    assert {item.action_label for item in out.items} == {"Abrir estação"}
    assert {item.url for item in out.items} == {"https://kds.example.test/forno", "https://kds.example.test/vitrine"}
    status = out.statuses["kds"]
    assert status.attention == "2 pedidos atrasados"
    assert status.summary == "2 pedidos nas estações"
