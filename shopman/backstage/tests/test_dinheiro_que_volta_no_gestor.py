"""O Histórico e a prévia da devolução dizem o dinheiro que o pedido tem de fato.

N1 e N5 da verificação de 01/12/2026: o não retirado com valor retido lia "a
estornar" para sempre, a devolução parcial de um pedido concluído não aparecia, e a
prévia somava os itens sem olhar o que o cliente ainda tinha a receber.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Order, OrderItem
from shopman.payman import PaymentService

from shopman.shop.models import Shop

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def gestor(client, django_user_model):
    Shop.objects.create(name="Loja")
    user = django_user_model.objects.create_user(username="gestor-dinheiro", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="manage_orders", content_type__app_label="shop"))
    client.force_login(user)
    return client


def _order(status, *, method="pix", paid_q=4000, refunded_q=0, **data):
    now = timezone.now()
    order = Order.objects.create(
        ref="DINHEIRO-1", channel_ref="web", status=status, total_q=4000,
        data={"customer": {"name": "Ana"}, "fulfillment_type": "pickup", "payment": {"method": method}, **data},
        snapshot={"lifecycle": {"transitions": {"completed": ["returned"], "returned": []}}},
    )
    OrderItem.objects.create(order=order, line_id="L1", sku="BOLO", name="Bolo", qty=4, unit_price_q=1000, line_total_q=4000)
    Order.objects.filter(pk=order.pk).update(completed_at=now, cancelled_at=now, returned_at=now)
    if paid_q:
        intent = PaymentService.create_intent(order.ref, paid_q, method, ref="INT-DINHEIRO-1")
        PaymentService.authorize(intent.ref)
        PaymentService.capture(intent.ref)
        if refunded_q:
            PaymentService.refund(intent.ref, amount_q=refunded_q)
        order.data["payment"]["intent_ref"] = intent.ref
        order.save(update_fields=["data"])
    return order


def _outcome(client):
    [row] = client.get(reverse("api-backstage-order-history"), {"q": "DINHEIRO-1"}).json()["history"]["items"]
    return row["money_outcome"], row["money_outcome_pending"]


def _no_show(retained_q):
    return {"no_show": {"paid_q": 4000, "refund_q": 4000 - retained_q, "retained_q": retained_q}}


def _returned(value_q):
    return {"returns": [{"type": "partial", "refund_total_q": value_q, "items": [
        {"line_id": "L1", "sku": "BOLO", "qty": str(value_q // 1000), "refund_q": value_q}]}]}


@pytest.mark.parametrize("status, refunded_q, data, expected", [
    ("cancelled", 3000, _no_show(1000), ("R$ 30,00 de R$ 40,00 estornado, R$ 10,00 com a loja", False)),
    ("cancelled", 0, _no_show(1000), ("R$ 30,00 de R$ 40,00 a estornar, R$ 10,00 com a loja", True)),
    ("cancelled", 0, _no_show(4000), ("R$ 40,00 com a loja", False)),
    ("completed", 1000, _returned(1000), ("R$ 10,00 de R$ 40,00 estornado", False)),
    ("completed", 0, _returned(1000), ("R$ 10,00 de R$ 40,00 a estornar", True)),
    ("completed", 0, {}, ("", False)),
    ("cancelled", 1000, {}, ("R$ 10,00 de R$ 40,00 estornado, R$ 30,00 a estornar", True)),
], ids=["retido e devolvido", "retido, falta devolver", "tudo retido", "parcial devolvida", "parcial a devolver",
        "concluído comum", "cancelado comum"])
def test_historico_diz_o_que_voltou_o_que_falta_e_o_que_ficou(gestor, status, refunded_q, data, expected):
    _order(status, refunded_q=refunded_q, **data)

    assert _outcome(gestor) == expected


@pytest.mark.parametrize("paid_q, refunded_q, data, left_q, already_back", [
    (4000, 0, {}, 4000, False),
    (4000, 1500, {}, 2500, False),
    (4000, 4000, {}, 0, True),
    (4000, 0, _returned(1000), 3000, False),
    (4000, 1000, _returned(1000), 3000, False),
    (0, 0, {}, 0, False),
], ids=["nada voltou", "parte voltou por fora", "tudo voltou por fora", "devolução anterior por sair",
        "devolução anterior paga", "nada foi cobrado"])
def test_previa_da_devolucao_diz_quanto_ainda_pode_voltar(gestor, paid_q, refunded_q, data, left_q, already_back):
    _order("completed", paid_q=paid_q, refunded_q=refunded_q, **data)

    preview = gestor.get(reverse("api-backstage-order-return-preview", args=["DINHEIRO-1"])).json()

    assert (preview.get("money_left_q"), preview.get("money_already_back")) == (left_q, already_back)
