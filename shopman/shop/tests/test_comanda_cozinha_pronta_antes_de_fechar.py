"""Comanda cuja cozinha terminou antes de a venda fechar não fica em preparo para sempre.

Alerta #3080. A comanda fira o café e o lanche, a cozinha dá Pronto em tudo, e só depois
a venda fecha. No fechamento não há linha nova para firar, o pedido vai para "Em preparo"
(``system:kds_dispatch``) e ninguém mais toca o último ticket: o pedido fica em preparo, e
o aviso de estoque dele (``stock_hold_gap``, que fecha quando o pedido termina) fica aberto.

A regra é a do último toque da estação (``kds.on_all_tickets_done``): cozinha toda no
Pronto leva ao pronto e, no balcão pago, conclui a venda.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order, OrderItem

from shopman.shop import lifecycle
from shopman.shop.config import ChannelConfig
from shopman.shop.tests.test_counter_handoff import _counter_order, _shop_and_channel  # noqa: F401

pytestmark = pytest.mark.django_db


def _comanda(ref: str, *, ticket_statuses: tuple[str, ...], data_extra=None) -> Order:
    from shopman.backstage.models import KDSInstance, KDSTicket

    order = _counter_order(ref=ref, data_extra=data_extra)
    station = KDSInstance.objects.create(ref=f"prep-{ref}", name="Preparo", type="prep")
    for n, status in enumerate(ticket_statuses, start=1):
        line_id = f"L-{n}"
        OrderItem.objects.create(
            order=order, line_id=line_id, sku=f"CAFE{n}", name="Cappuccino", qty=1,
            unit_price_q=500, line_total_q=500,
        )
        KDSTicket.objects.create(
            session_key=order.session_key,
            kds_instance=station,
            items=[{"sku": f"CAFE{n}", "name": "Cappuccino", "qty": 1, "line_id": line_id}],
            status=status,
        )
    return order


def _transitions(order: Order) -> list[tuple[str, str]]:
    return list(
        order.events.filter(type="status_changed").order_by("seq").values_list("payload__new_status", "actor")
    )


def test_comanda_com_a_cozinha_toda_no_pronto_conclui_ao_fechar():
    order = _comanda("PDV-COMANDA-PRONTA", ticket_statuses=("done", "done"))

    lifecycle._on_accepted(order, ChannelConfig.for_channel("pdv"))

    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED, (
        f"a cozinha já tinha dado Pronto em tudo e a venda fechou, mas o pedido ficou em {order.status}: "
        "nenhum toque de estação vai tirá-lo dali"
    )
    # Os mesmos atores do último toque da estação: a cozinha leva ao pronto ("Cozinha" no
    # histórico) e a entrega no balcão conclui ("Entrega no balcão").
    assert _transitions(order) == [
        (Order.Status.PREPARING, "system:kds_dispatch"),
        (Order.Status.READY, "system:kds_dispatch"),
        (Order.Status.COMPLETED, "system:counter_kds_handoff"),
    ]


def test_comanda_paga_por_pix_depois_tambem_conclui(monkeypatch):
    from shopman.shop.services import payment as payment_service

    # O Pix da maquininha se liquidou: o Payman mostra a captura cobrindo o total.
    monkeypatch.setattr(payment_service, "has_sufficient_captured_payment", lambda order, **_: True)
    order = _comanda(
        "PDV-COMANDA-PIX",
        ticket_statuses=("done",),
        data_extra={"payment": {"method": "pix", "collection": "terminal", "amount_q": 1000,
                                "tenders": [{"method": "pix", "amount_q": 1000, "status": "received",
                                             "pix_confirmed": True}]}},
    )

    lifecycle._on_paid(order, ChannelConfig.for_channel("pdv"))

    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED, f"pago e com a cozinha pronta, o pedido ficou em {order.status}"
    assert _transitions(order) == [
        (Order.Status.PREPARING, "system:kds_dispatch"),
        (Order.Status.READY, "system:kds_dispatch"),
        (Order.Status.COMPLETED, "system:counter_kds_handoff"),
    ]


def test_comanda_com_ticket_ainda_na_cozinha_segue_em_preparo():
    order = _comanda("PDV-COMANDA-ABERTA", ticket_statuses=("done", "pending"))

    lifecycle._on_accepted(order, ChannelConfig.for_channel("pdv"))

    order.refresh_from_db()
    assert order.status == Order.Status.PREPARING
