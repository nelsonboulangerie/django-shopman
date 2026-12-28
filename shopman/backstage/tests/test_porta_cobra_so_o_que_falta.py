"""Pedido já pago no balcão que vira entrega: na porta se cobra só o que falta.

A venda de R$ 12,00 paga no balcão ganha frete de R$ 8,00 a receber na entrega. A
observação da corrida mandava o entregador cobrar R$ 20,00 (o que já estava pago
outra vez), pedia maquininha sem cartão a passar, e o card do Gestor dizia "Pago".
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.projections import order_queue
from shopman.shop.adapters.delivery_devices import needs_card_machine
from shopman.shop.services import courier, operator_orders, order_edit, payment
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao
from shopman.shop.tests.test_order_edit import ENDERECO

pytestmark = pytest.mark.django_db


def _paga_no_balcao_vira_entrega(pago: str, na_porta: str) -> Order:
    order = _Balcao().vender(
        client_request_id="porta", payment_method=pago, tendered_q=1200 if pago == "cash" else None,
    )
    Order.objects.filter(pk=order.pk).update(status=Order.Status.ACCEPTED)
    order.refresh_from_db()
    order_edit.edit(
        order, actor="pos:marina",
        fulfillment={
            "type": "delivery", "delivery_address_structured": ENDERECO,
            "delivery_fee_override_q": 800, "delivery_payment_method": na_porta,
        },
    )
    Order.objects.filter(pk=order.pk).update(status=Order.Status.READY)
    order.refresh_from_db()
    assert payment.balance_due_q(order) == 800
    return order


@pytest.mark.parametrize("pago", ["cash", "debit"])
@pytest.mark.parametrize(("na_porta", "cobranca"), [("cash", "em dinheiro · sem troco"), ("debit", "no cartão (maquininha)")])
def test_o_entregador_cobra_so_o_frete_que_falta(pago, na_porta, cobranca):
    order = _paga_no_balcao_vira_entrega(pago, na_porta)

    _pedido, _, combinado = courier.door_charge_note(order).partition(" · ")
    assert combinado == f"Cobrar R$ 8,00 {cobranca}"
    assert needs_card_machine(order) is (na_porta == "debit")


@pytest.mark.parametrize("pago", ["cash", "debit"])
def test_o_card_do_gestor_diz_quanto_falta_em_vez_de_pago(pago):
    card = order_queue.build_order_card(_paga_no_balcao_vira_entrega(pago, "cash"))

    assert card.payment_status_label == "Falta receber R$ 8,00 na entrega"
    assert card.payment_tone == "neutral"


def test_o_troco_a_levar_conta_so_a_parte_da_porta():
    order = _paga_no_balcao_vira_entrega("cash", "cash")
    order.data["payment"]["change_for_q"] = 2000

    assert operator_orders.change_out_suggested_q(order) == 1200
