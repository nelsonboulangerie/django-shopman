"""Encomenda paga por link de pagamento emite NFC-e, e forma desconhecida avisa.

A regra "Pix ou cartão emite" listava as formas à mão e não tinha ``link``, que é cartão
no gateway: a encomenda saía sem nota e sem aviso.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.models import Directive, Order, OrderItem
from shopman.payman.models import PaymentIntent

from shopman.backstage.models import OperatorAlert
from shopman.shop.directives import FISCAL_EMIT_NFCE
from shopman.shop.services import fiscal

pytestmark = pytest.mark.django_db

HOUSE_RULE = override_settings(
    SHOPMAN_FISCAL_EMISSION_RESOLVER=",".join(
        f"shopman.shop.fiscal_resolvers.{name}"
        for name in ("on_request_or_tax_id", "eletronic_payment", "deferred_settlement", "on_requested_receipt")
    )
)


@pytest.fixture(autouse=True)
def _backend_present():
    with patch("shopman.shop.services.fiscal.fiscal_pool.get_backend", return_value=object()):
        yield


def _picked_up(method: str) -> Order:
    """Encomenda sem CPF, paga por ``method``, já retirada."""
    order = Order.objects.create(
        ref=f"ENC-{method}", channel_ref="pdv", status="completed", total_q=1000,
        data={
            "origin_channel": "pos", "fulfillment_type": "pickup",
            "payment": {"method": method, "amount_q": 1000,
                        "tenders": [{"method": method, "amount_q": 1000, "status": "received"}]},
        },
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1000, line_total_q=1000)
    fiscal.emit(order)
    return order


#: Toda forma do Payman, com a decisão da casa. Forma nova quebra o teste até alguém decidir.
EMITS = {
    "pix": True, "card": True, "credit": True, "debit": True, "link": True,
    # Conta na casa: a mercadoria sai antes do dinheiro (``deferred_settlement``).
    "account": True,
    "cash": False, "external": False,
}


@HOUSE_RULE
@pytest.mark.parametrize("method", PaymentIntent.Method.values)
def test_a_forma_de_pagamento_decide_a_nota(method):
    order = _picked_up(method)

    assert Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref).exists() is EMITS[method]
    # Dinheiro sem pedido de nota é a regra da casa, não defeito: sem aviso.
    assert not OperatorAlert.objects.exists()


@HOUSE_RULE
def test_forma_desconhecida_avisa_uma_vez_em_vez_de_calar():
    order = _picked_up("voucher")
    fiscal.emit(order)

    alerts = OperatorAlert.objects.filter(type="integration_config_drift")
    assert alerts.count() == 1
    assert order.ref in alerts.get().message and "voucher" in alerts.get().message
