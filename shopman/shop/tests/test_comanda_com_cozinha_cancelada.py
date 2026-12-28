"""O que foi à Cozinha e foi cancelado antes de pagar não prende a venda em preparo (DEV-2026-1739).

A comanda manda o lanche, o cliente desiste, a Caixa tira a linha e o ticket vira o comprovante do cancelamento.
O resto da comanda sai pela porta no pagamento: não há Pronto a esperar, e a venda conclui.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.shop import lifecycle
from shopman.shop.config import ChannelConfig
from shopman.shop.services import reschedule
from shopman.shop.tests.test_comanda_cozinha_pronta_antes_de_fechar import _comanda
from shopman.shop.tests.test_counter_handoff import _shop_and_channel  # noqa: F401

pytestmark = pytest.mark.django_db


def _so_cancelado(ref: str, **extra) -> Order:
    order = _comanda(ref, ticket_statuses=("cancelled",), **extra)
    order.items.filter(line_id="L-1").delete()  # a linha saiu da comanda junto com o ticket
    return order


def test_a_venda_conclui_ao_fechar():
    order = _so_cancelado("PDV-DESISTIU")
    lifecycle._on_accepted(order, ChannelConfig.for_channel("pdv"))
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED, "sem ticket vivo, nenhum toque da Cozinha tira a venda do preparo"


def test_a_venda_no_pix_conclui_quando_o_pagamento_confirma(monkeypatch):
    from shopman.shop.services import payment

    monkeypatch.setattr(payment, "has_sufficient_captured_payment", lambda order, **_: True)
    order = _so_cancelado("PDV-DESISTIU-PIX", data_extra={"payment": {
        "method": "pix", "collection": "terminal", "amount_q": 1000,
        "tenders": [{"method": "pix", "amount_q": 1000, "status": "received", "pix_confirmed": True}]}})
    lifecycle._on_paid(order, ChannelConfig.for_channel("pdv"))
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED


@pytest.mark.parametrize(("tickets", "esperado"), [
    (("cancelled", "pending"), Order.Status.PREPARING),
    (("cancelled", "done"), Order.Status.COMPLETED),
])
def test_o_ticket_vivo_continua_valendo(tickets, esperado):
    order = _comanda(f"PDV-MISTO-{tickets[1]}", ticket_statuses=tickets)
    order.items.filter(line_id="L-1").delete()
    lifecycle._on_accepted(order, ChannelConfig.for_channel("pdv"))
    order.refresh_from_db()
    assert order.status == esperado


def test_so_o_ticket_vivo_impede_remarcar_a_encomenda():
    assert reschedule.physical_work_started(_so_cancelado("PDV-REMARCA")) is False
    assert reschedule.physical_work_started(_comanda("PDV-NA-COZINHA", ticket_statuses=("pending",))) is True
