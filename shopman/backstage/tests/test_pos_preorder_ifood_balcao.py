"""iFood com saldo pendente na retirada: o PDV recebe e entrega (#2345).

O detalhe da encomenda dizia o motivo e não oferecia gesto nenhum: a régua do
balcão recusava o iFood, e o acerto também. A prova é o mesmo "Receber e
entregar" da encomenda da loja: o saldo entra no turno e o pedido conclui.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.projections import ifood, preorders
from shopman.shop.services import operator_orders
from shopman.shop.services import payment as payment_service

pytestmark = pytest.mark.django_db


def _ifood(ref: str, *, status: str = "ready", total_q: int = 3600) -> Order:
    data = {
        "customer": {"name": "Ana Souza", "phone": "+5543999887766"},
        "fulfillment_type": "pickup",
        "delivery_date": timezone.localdate().isoformat(),
        "payment": {"method": "external", "gateway": "ifood", "status": "pending"},
        "ifood": {"payments": {"prepaid_q": 0, "pending_q": total_q, "methods": []}},
    }
    order = Order.objects.create(ref=ref, channel_ref="ifood", status=status, total_q=total_q, data=data)
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=2,
                             unit_price_q=total_q // 2, line_total_q=total_q)
    return order


@pytest.fixture
def operator():
    user = User.objects.create_user("marina", password="x", is_staff=True)
    for codename in ("operate_pos", "manage_orders"):
        user.user_permissions.add(Permission.objects.get(codename=codename))
    return user


@pytest.fixture
def shift(operator):
    return cash.open_shift(operator=operator, float_q=10000)


def test_o_detalhe_do_ifood_com_saldo_oferece_receber_e_entregar():
    order = _ifood("IFOOD-SALDO")

    hand_over = preorders.build_counter_block(order).hand_over

    assert (hand_over.allowed, hand_over.needs_payment, hand_over.amount_q) == (True, True, 3600)
    assert hand_over.block_reason == ""


def test_o_pix_do_saldo_do_ifood_fica_no_portal():
    order = _ifood("IFOOD-PIX")

    hand_over = preorders.build_counter_block(order).hand_over

    assert "portal do iFood" in hand_over.pix_block_reason


def test_o_pix_do_saldo_do_ifood_nao_nasce_no_balcao(shift):
    from shopman.shop.services import counter_pix

    order = _ifood("IFOOD-PIX-START")

    with pytest.raises(counter_pix.CounterPixRefused) as refused:
        counter_pix.start(order, actor="pos:marina", terminal_ref=shift.terminal.ref)

    assert "portal do iFood" in str(refused.value)


def test_o_balcao_recebe_o_saldo_do_ifood_e_entrega(shift):
    order = _ifood("IFOOD-RECEBE")

    assert operator_orders.counter_hand_over_block(order) == ""
    received = operator_orders.hand_over_at_counter(
        order,
        cash_shift=shift,
        actor="pos:marina",
        tenders=[{"method": "cash", "amount_q": 3600}],
        cash_tendered_q=4000,
    )

    order.refresh_from_db()
    assert (received, order.status) == (3600, "completed")
    assert payment_service.balance_due_q(order) == 0
    assert ifood.payment_headline(order) == "Recebido no balcão: R$ 36,00"


def test_o_pix_misto_do_ifood_tambem_fica_no_portal(shift):
    order = _ifood("IFOOD-PIX-MISTO")

    with pytest.raises(operator_orders.OperatorRefusal) as refused:
        operator_orders.hand_over_at_counter(
            order,
            cash_shift=shift,
            actor="pos:marina",
            tenders=[
                {"method": "cash", "amount_q": 1800},
                {"method": "pix", "amount_q": 1800, "pix_confirmed": True},
            ],
            cash_tendered_q=1800,
        )

    assert "portal do iFood" in str(refused.value)


def test_o_pix_do_ifood_sem_atestado_tambem_fica_no_portal(shift):
    order = _ifood("IFOOD-PIX-SEM-ATESTADO")

    with pytest.raises(operator_orders.OperatorRefusal) as refused:
        operator_orders.hand_over_at_counter(
            order,
            cash_shift=shift,
            actor="pos:marina",
            tenders=[
                {"method": "cash", "amount_q": 1800},
                {"method": "pix", "amount_q": 1800},
            ],
            cash_tendered_q=1800,
        )

    assert "portal do iFood" in str(refused.value)
