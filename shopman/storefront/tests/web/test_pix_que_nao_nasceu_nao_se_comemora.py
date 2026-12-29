"""Pedido cujo Pix falhou deve pagamento: sem confete e sem "Aguardando a loja" (DEV-2026-1884).

A cobrança recusada pelo gateway deixa ``payment.error`` e nenhum ``intent_ref``. As
leituras liam a falta do ``intent_ref`` como "ainda não é hora de cobrar", e o
acompanhamento comemorava, com o rótulo de quem espera a loja, um pedido que ninguém
conseguiu pagar.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.shop.projections.order_tracking import display_status_key

pytestmark = pytest.mark.django_db


@pytest.fixture
def pix_order(order_with_payment):
    def _with(**payment):
        order_with_payment.data["payment"] = {"method": "pix", "amount_q": 2500, **payment}
        order_with_payment.save(update_fields=["data"])
        return order_with_payment

    return _with


def _tracking(client, ref: str) -> dict:
    response = client.get(f"/api/v1/tracking/{ref}/")
    assert response.status_code == 200, response.content
    return response.json()


def test_o_pix_que_falhou_nao_solta_confete_e_a_tela_confere(client, pix_order):
    data = _tracking(client, pix_order(error="gateway fora").ref)
    assert data["placement_secured"] is False, "comemorou um pedido sem Pix"
    assert data["payment_due"] is True
    assert data["promise"]["state"] == "payment_retry"


def test_o_rotulo_do_pedido_e_o_do_pagamento_em_aberto(pix_order):
    assert display_status_key(pix_order(error="gateway fora")) == "payment_pending"


def test_quem_ainda_nao_foi_cobrado_continua_esperando_a_loja(client, pix_order):
    order = pix_order()
    assert display_status_key(order) == "waiting_store_confirmation"
    data = _tracking(client, order.ref)
    assert data["placement_secured"] is True
    assert data["payment_due"] is False


def test_o_pedido_cancelado_nao_deve_nada(client, pix_order):
    order = pix_order(error="gateway fora")
    Order.objects.filter(pk=order.pk).update(status="cancelled")
    data = _tracking(client, order.ref)
    assert data["payment_due"] is False
    assert data["placement_secured"] is False
