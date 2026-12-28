"""O cartão recebido na porta ou na retirada é esperado no turno que o recebeu.

A jornada X14 do ensaio (28/12/2026) mostrou: entrega de R$ 44,00 paga no débito na
porta, relatório da maquininha com R$ 44,00, e o dono lia "esperado R$ 0,00, diferença
+R$ 44,00. Fora da tolerância". O acerto só escrevia no livro a parte em dinheiro.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.backstage.projections.cash_session import _shift_sales
from shopman.backstage.services.cash_noncash import expected_by_method
from shopman.shop.models import Shop
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db


@pytest.fixture
def shift():
    Shop.objects.create(name="Test Shop", brand_name="Test")
    return cash.open_shift(operator=get_user_model().objects.create_user("marina", password="x"), float_q=20000)


def _order(ref, *, method, fulfillment="delivery", tenders=None, total_q=4400):
    payment = {"method": method, "collection": "on_delivery"}
    if tenders:
        payment["tenders"] = [
            {"method": m, "amount_q": q, "collection": "on_delivery", "status": "pending"} for m, q in tenders
        ]
    return Order.objects.create(
        ref=ref, channel_ref="pdv", total_q=total_q,
        status=Order.Status.DISPATCHED if fulfillment == "delivery" else Order.Status.READY,
        data={"fulfillment_type": fulfillment, "payment": payment},
    )


def _by_method(shift):
    _count, total_q, rows = _shift_sales(list(shift.entries.all()))
    return total_q, {method: row["amount_q"] for method, row in rows.items()}


@pytest.mark.parametrize("fulfillment", ["delivery", "pickup"])
def test_debito_no_acerto_e_esperado_no_relatorio_da_maquininha(shift, fulfillment):
    order = _order("PORTA-1", method="debit", fulfillment=fulfillment)

    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="pos:marina")

    assert expected_by_method(shift) == {"card": 4400, "pix": 0}
    assert _by_method(shift) == (4400, {"debit": 4400})
    # A gaveta não mudou: o cartão não é dinheiro.
    assert cash.expected_before_count(shift) == 20000


def test_acerto_misto_separa_o_dinheiro_da_gaveta_do_cartao_da_maquininha(shift):
    order = _order("PORTA-2", method="mixed", tenders=[("cash", 1400), ("credit", 2000), ("credit", 1000)])

    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="pos:marina")

    assert expected_by_method(shift) == {"card": 3000, "pix": 0}
    assert _by_method(shift) == (4400, {"cash": 1400, "credit": 3000})
    assert cash.expected_before_count(shift) == 21400


def test_acerto_so_em_dinheiro_nao_ganha_linha_a_mais(shift):
    order = _order("PORTA-3", method="cash")

    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="pos:marina")

    assert list(shift.entries.filter(order_ref=order.ref).values_list("kind", "amount_q")) == [
        (Entry.Kind.COD_SETTLED, 4400)
    ]
    assert expected_by_method(shift) == {"card": 0, "pix": 0}
