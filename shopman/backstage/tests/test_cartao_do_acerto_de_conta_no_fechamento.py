"""O cartão e o Pix do acerto da conta da casa entram no valor esperado do fechamento.

O cliente acerta a conta no débito e o cartão passa na maquininha do turno, mas o
fechamento só conhecia as vendas, a porta e a retirada: o relatório certo virava
"sobra" para o dono. Decisão dele, 28/12/2026; muda a regra de 07/11/2026, que
deixava o acerto fora do dinheiro sem conferência.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.doorman.models import PinCredential
from shopman.guestman.models import Customer
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.cash_session import _shift_sales
from shopman.backstage.services import pos as pos_service
from shopman.backstage.services.cash_noncash import expected_by_method, parse_count, record_count
from shopman.backstage.tests.test_financial_reconciliation_cash_ledger import _Counter
from shopman.shop.services import house_account, operator_orders

pytestmark = pytest.mark.django_db

NOTHING = {"card": 0, "pix": 0}


@pytest.fixture
def counter():
    counter = _Counter()
    Customer.objects.create(ref="CLI-ANA", first_name="Ana", phone="+5543999990001", metadata={"house_account": True})
    for number in (1, 2):
        counter.close(client_request_id=f"c-{number}", payment_method="account", customer_ref="CLI-ANA")
    return counter


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("debit", {"card": 2400, "pix": 0}),
        ("credit", {"card": 2400, "pix": 0}),
        ("pix", {"card": 0, "pix": 2400}),
        ("external", NOTHING),
    ],
)
def test_o_acerto_com_o_pin_do_gerente_entra_no_esperado(counter, method, expected):
    manager = get_user_model().objects.create_user(username="joyce", password="x", is_staff=True)
    manager.user_permissions.add(Permission.objects.get(codename="adjust_shift"))
    PinCredential.set_for(manager, "4321")
    drawer_q = cash.expected_before_count(counter.shift)
    assert expected_by_method(counter.shift) == NOTHING  # a venda em conta não é cartão nem Pix

    pos_service.settle_account(
        operator=counter.operator, customer_ref="CLI-ANA", amount_raw="24,00", method=method,
        manager_approval={"username": "joyce", "pin": "4321"},
    )

    assert expected_by_method(counter.shift) == expected
    assert cash.expected_before_count(counter.shift) == drawer_q


def test_o_acerto_em_dinheiro_segue_so_na_gaveta(counter):
    drawer_q = cash.expected_before_count(counter.shift)

    house_account.settle_account("CLI-ANA", 1200, "cash", shift=counter.shift, actor=counter.operator)

    assert expected_by_method(counter.shift) == NOTHING
    assert cash.expected_before_count(counter.shift) == drawer_q + 1200
    assert not counter.shift.entries.filter(kind="note").exists()


def test_o_cartao_e_do_turno_que_recebeu_e_a_venda_e_do_turno_que_vendeu(counter):
    sold = counter.shift
    cash.close_shift(sold, counted_q=cash.expected_before_count(sold), actor=counter.operator)
    received = cash.open_shift(operator=counter.operator, float_q=0)

    house_account.settle_account("CLI-ANA", 2400, "credit", shift=received, actor=counter.operator)

    assert expected_by_method(received) == {"card": 2400, "pix": 0}
    assert expected_by_method(sold) == NOTHING
    # No relatório, a venda é do turno que a fez, e conta uma vez só.
    assert _shift_sales(list(received.entries.all()))[:2] == (0, 0)
    assert _shift_sales(list(sold.entries.all()))[:2] == (2, 2400)


def test_a_retirada_paga_parte_em_pix_se_confere_no_campo_do_pix_do_balcao(counter):
    """O campo se chamava "Pix da venda mista": quem fechava não sabia que o Pix da retirada ia ali."""
    sale = counter.close(
        client_request_id="r-1", payment_method="debit", payment_collection="on_delivery", fulfillment_type="pickup",
        sales_mode="order", customer_ref="CLI-ANA", customer_phone="+5543999990001", fiscal_tax_id="",
        delivery_date=timezone.localdate().isoformat(),
    )
    operator_orders.hand_over_at_counter(
        Order.objects.get(ref=sale.order_ref), cash_shift=counter.shift, actor="pos:marina",
        tenders=[{"method": "debit", "amount_q": 400}, {"method": "pix", "amount_q": 800, "pix_confirmed": True}],
    )

    record_count(counter.shift, actor=counter.operator, count=parse_count({"card": ["4,00"], "pix": "0"}))

    message = OperatorAlert.objects.get(type="noncash_out_of_tolerance").message
    assert "Pix conferido no balcão: falta de R$ 8,00" in message
    assert "Cartão:" not in message
