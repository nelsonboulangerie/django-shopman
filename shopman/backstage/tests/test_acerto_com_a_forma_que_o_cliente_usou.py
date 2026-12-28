"""O acerto da entrega registra a forma em que o cliente pagou de fato (DEV-2026-1866).

Combinou débito e pagou em dinheiro: a API só aceitava a forma combinada, e a nota de
dinheiro entrava na gaveta sem linha no livro. O serviço já sabia trocar; a porta não repassava.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.backstage.tests._order_intent import context_payload
from shopman.backstage.tests.test_api_courier_change import _delivery_cash_order, operator  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

REF = "FORMA-1"


@pytest.fixture
def shift(client, operator):  # noqa: F811
    client.force_login(operator)
    order = _delivery_cash_order(REF, status="dispatched")
    order.data["payment"]["method"] = "debit"
    order.save(update_fields=["data"])
    return cash.open_shift(operator=operator, float_q=10000)


def _settle(client, **inputs):
    return client.post(
        reverse("api-backstage-order-settle-delivery-cash", args=[REF]),
        context_payload(client, REF, "settle-delivery-cash", **inputs), content_type="application/json",
    )


def _registered() -> list[tuple[str, int]]:
    return sorted((intent.method, intent.amount_q) for intent in PaymentService.get_by_order(REF))


@pytest.mark.parametrize(
    ("tenders", "method", "drawer_q"),
    [
        ([{"method": "cash", "amount_q": 3000}], "cash", 3000),
        ([{"method": "credit", "amount_q": 3000}], "credit", 0),
        ([{"method": "cash", "amount_q": 1000}, {"method": "debit", "amount_q": 2000}], "mixed", 1000),
        (None, "debit", 0),
    ],
    ids=["virou dinheiro", "virou crédito", "parte em cada", "como combinou"],
)
def test_o_livro_e_a_gaveta_ficam_com_a_forma_usada(client, shift, tenders, method, drawer_q):
    response = _settle(client, **({} if tenders is None else {"tenders": tenders}))

    assert response.status_code == 200, response.content
    payment = Order.objects.get(ref=REF).data["payment"]
    assert payment["method"] == method
    expected = tenders or [{"method": "debit", "amount_q": 3000}]
    assert _registered() == sorted((t["method"], t["amount_q"]) for t in expected)
    entered = Entry.objects.filter(kind="cod_settled", order_ref=REF).values_list("amount_q", flat=True)
    assert list(entered) == ([drawer_q] if drawer_q else [])
    assert cash.balance(shift) == 10000 + drawer_q


@pytest.mark.parametrize(
    "tenders",
    [
        [{"method": "cash", "amount_q": 2000}],
        [{"method": "voucher", "amount_q": 3000}],
        [{"method": "pix", "amount_q": 3000, "pix_confirmed": True}],
        [],
        "cash",
    ],
    ids=["soma menor", "forma que a casa não recebe", "pix sozinho", "lista vazia", "não é lista"],
)
def test_forma_que_nao_fecha_recusa_e_nada_grava(client, shift, tenders):
    response = _settle(client, tenders=tenders)

    assert response.status_code == 400, response.content
    assert response.json()["detail"]
    assert _registered() == []
    assert cash.balance(shift) == 10000
    assert "cod_settled_at" not in Order.objects.get(ref=REF).data["payment"]
