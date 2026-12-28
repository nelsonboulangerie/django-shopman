"""O cartão recebido na porta ou na retirada é esperado no turno que o recebeu.

A jornada X14 do ensaio (28/12/2026) mostrou: entrega de R$ 44,00 paga no débito na
porta, relatório da maquininha com R$ 44,00, e o dono lia "esperado R$ 0,00, diferença
+R$ 44,00. Fora da tolerância". O acerto só escrevia no livro a parte em dinheiro.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.guestman.models import Customer
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.backstage.projections.cash_session import _shift_sales
from shopman.backstage.services.cash_noncash import expected_by_method
from shopman.backstage.tests.test_financial_reconciliation_cash_ledger import _Counter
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


# ── A venda do PDV de verdade: a retirada conta, e o mesmo valor conta uma vez só ──


@pytest.fixture
def counter():
    return _Counter()


def _preorder(counter, request_id, **payload):
    """A encomenda de hoje, para retirar, fechada pelo PDV."""
    customer = Customer.objects.create(ref="CLI-RETIRA", first_name="Ana", phone="+5543999990001")
    sale = counter.close(
        client_request_id=request_id, payment_method="debit", fulfillment_type="pickup", sales_mode="order",
        customer_ref=customer.ref, customer_phone=customer.phone, fiscal_tax_id="",
        delivery_date=timezone.localdate().isoformat(), **payload,
    )
    return Order.objects.get(ref=sale.order_ref)


def test_encomenda_do_pdv_paga_no_cartao_na_retirada_e_esperada_uma_vez(counter):
    order = _preorder(counter, "retira-1", payment_collection="on_delivery")
    # Registrada e ainda não paga: nada a esperar da maquininha.
    assert expected_by_method(counter.shift) == {"card": 0, "pix": 0}

    received = operator_orders.hand_over_at_counter(
        order, cash_shift=counter.shift, actor="pos:marina",
        tenders=[{"method": "credit", "amount_q": 1200}],
    )

    assert received == 1200
    # A linha da venda e a do acerto são do mesmo turno, e o cartão entra uma vez.
    assert expected_by_method(counter.shift) == {"card": 1200, "pix": 0}
    assert _by_method(counter.shift) == (1200, {"credit": 1200})
    assert cash.expected_before_count(counter.shift) == 10000


def test_encomenda_ja_paga_no_cartao_no_pdv_nao_conta_de_novo_ao_entregar(counter):
    order = _preorder(counter, "retira-2")
    assert expected_by_method(counter.shift) == {"card": 1200, "pix": 0}

    received = operator_orders.hand_over_at_counter(
        order, cash_shift=counter.shift, actor="pos:marina",
    )

    assert received == 0
    assert expected_by_method(counter.shift) == {"card": 1200, "pix": 0}
    assert _by_method(counter.shift) == (1200, {"debit": 1200})


def test_o_que_a_venda_ja_recebeu_no_cartao_fica_fora_da_linha_do_acerto(shift):
    """Pago R$ 30,00 no PDV, pedido que cresceu, R$ 14,00 na porta: R$ 44,00, e não R$ 74,00."""
    order = _order("PORTA-4", method="mixed", tenders=[("debit", 1400)])
    paid = PaymentService.settle(order.ref, 3000, "debit", idempotency_key="t:PORTA-4", gateway_data={"collection": "terminal"})
    order.data["payment"]["tenders"].insert(
        0, {"method": "debit", "amount_q": 3000, "collection": "terminal", "status": "received", "intent_ref": paid.ref})
    order.save(update_fields=["data"])
    cash.record("sale", shift=shift, operator=shift.opened_by, order_ref=order.ref,
                payment_ref=paid.ref, payload={"method": "debit", "intents": {"debit": paid.ref}})

    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="pos:marina")

    assert expected_by_method(shift) == {"card": 4400, "pix": 0}
    assert _by_method(shift) == (4400, {"debit": 4400})
