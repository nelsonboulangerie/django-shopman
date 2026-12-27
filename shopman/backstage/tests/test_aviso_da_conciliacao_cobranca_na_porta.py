"""O aviso da conciliação diz o que falta na cobrança da porta e o gesto que resolve (DEV-2026-1721)."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.backstage.tests.test_aviso_da_conciliacao_diz_o_pedido_e_fecha import _cycle, _only, _open
from shopman.backstage.tests.test_financial_reconciliation import _paid_order
from shopman.shop.models import Channel, Shop
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db


def _door(ref, *, status="completed", method="debit", fulfillment_type="delivery"):
    return Order.objects.create(ref=ref, channel_ref="web", status=status, total_q=2900, data={
        "customer": {"name": "Ana"}, "fulfillment_type": fulfillment_type,
        "payment": {"method": method, "collection": "on_delivery"},
    })


def _text() -> str:
    return _only().message.split("\n\nDedupe:")[0]


@pytest.mark.parametrize("status", ["dispatched", "delivered", "completed"])
@pytest.mark.parametrize("method", ["debit", "credit"])
def test_diz_que_falta_registrar_e_o_gesto_e_o_gesto_fecha_o_aviso(client, status, method):
    Shop.objects.create(name="Loja")
    Channel.objects.create(ref="web", name="Loja", is_active=True, config={})
    user = User.objects.create_user("marina", password="pw", is_staff=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    client.force_login(user)
    shift = cash.open_shift(operator=user, float_q=10000)
    order = _door("PDV-261226-N24", status=status, method=method)
    _cycle()

    assert "Falta registrar o pagamento recebido na entrega de PDV-261226-N24" in _text()
    assert "Acertar entrega" in _text()
    assert "Confira no Gestor" not in _text() and "detalhe técnico" not in _text()
    # O gesto que o aviso manda fazer existe na tela do pedido, com o nome que ele diz.
    detail = client.get(reverse("api-backstage-order-detail", args=[order.ref])).json()["order"]
    settle = next(action for action in detail["actions"] if action["ref"] == "settle-delivery-cash")
    assert (settle["label"], settle["enabled"]) == ("Acertar entrega", True)

    operator_orders.settle_delivery_cash(order, cash_shift=shift, actor="marina")
    _cycle(days_ago=1)
    assert _open() == []


def test_o_que_ainda_nao_saiu_ou_nao_e_da_porta_segue_na_frase_de_conferir():
    _door("WEB-PORTA")
    _door("WEB-PREPARO", status="preparing")
    _door("WEB-RETIRADA", status="ready", fulfillment_type="pickup")
    _paid_order(ref="WEB-CANCELADO", status=Order.Status.CANCELLED)
    _cycle()

    door, check = _text().split("Confira no Gestor o pagamento de ")
    assert "WEB-PORTA" in door
    assert all(ref in check and ref not in door for ref in ("WEB-PREPARO", "WEB-RETIRADA", "WEB-CANCELADO"))
    assert "WEB-PORTA" not in check
    assert "detalhe técnico" in check
