"""A saudação lê a régua de VIP que a casa já usa (issue #4389).

``_audience_for`` devolvia só novo ou recorrente, então a copy de público VIP
nunca aparecia. A régua de VIP já existe em ``shopman/shop/services/audience.py``
(RFM campeão/fiel ou tier ouro/platina) e o Marketing a lê; a saudação passa a
ler a mesma régua, sem inventar limiar.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.doorman.protocols.identity import IdentityView

from shopman.shop.omotenashi.context import (
    AUDIENCE_NEW,
    AUDIENCE_RETURNING,
    AUDIENCE_VIP,
    OmotenashiContext,
)

pytestmark = pytest.mark.django_db


def _customer(ref: str, **kwargs):
    from shopman.guestman.models import Customer

    return Customer.objects.create(ref=ref, first_name="Ana", phone=f"55439999{ref[-4:]}", **kwargs)


def _identity(customer) -> IdentityView:
    return IdentityView(customer.uuid, customer.name, (), True)


def _order(customer, *, days_ago: int = 1) -> None:
    from shopman.orderman.models import Order

    order = Order.objects.create(
        ref=f"ORD-{Order.objects.count() + 1:04d}",
        channel_ref="nelson",
        handle_type="customer",
        handle_ref=str(customer.uuid),
        snapshot={"items": [{"sku": "PAO-01", "qty": 1, "unit_price_q": 1000}]},
    )
    Order.objects.filter(pk=order.pk).update(
        created_at=timezone.now() - timedelta(days=days_ago)
    )


def _insight(customer, rfm_segment: str = ""):
    from shopman.guestman.contrib.insights.models import CustomerInsight

    return CustomerInsight.objects.create(customer=customer, rfm_segment=rfm_segment)


def _loyalty(customer, tier: str):
    from shopman.guestman.contrib.loyalty.models import LoyaltyAccount

    return LoyaltyAccount.objects.create(customer=customer, tier=tier)


def _audience(customer) -> str:
    request = type("Request", (), {"customer": _identity(customer)})()
    return OmotenashiContext.from_request(request).audience


def test_champion_is_vip():
    customer = _customer("CUS-VIP-01")
    _order(customer)
    _insight(customer, "champion")

    assert _audience(customer) == AUDIENCE_VIP


def test_loyal_customer_is_vip():
    customer = _customer("CUS-VIP-02")
    _order(customer)
    _insight(customer, "loyal_customer")

    assert _audience(customer) == AUDIENCE_VIP


def test_gold_tier_is_vip():
    customer = _customer("CUS-VIP-03")
    _order(customer)
    _loyalty(customer, "gold")

    assert _audience(customer) == AUDIENCE_VIP


def test_platinum_tier_is_vip():
    customer = _customer("CUS-VIP-06")
    _order(customer)
    _loyalty(customer, "platinum")

    assert _audience(customer) == AUDIENCE_VIP


def test_vip_without_recent_order_is_still_vip():
    customer = _customer("CUS-VIP-04")
    # Pedido antigo, fora do recorte de 90 dias: o insight guarda o histórico.
    _order(customer, days_ago=120)
    _insight(customer, "champion")

    assert _audience(customer) == AUDIENCE_VIP


def test_vip_copy_is_reachable():
    from shopman.shop.models import OmotenashiCopy
    from shopman.shop.omotenashi.copy import resolve_copy

    customer = _customer("CUS-VIP-05")
    _order(customer)
    _insight(customer, "champion")
    OmotenashiCopy.objects.create(
        key="CART_EMPTY", moment="*", audience=AUDIENCE_VIP, title="Bem-vindo de volta"
    )

    audience = _audience(customer)

    assert audience == AUDIENCE_VIP
    assert resolve_copy("CART_EMPTY", moment="*", audience=audience).title == "Bem-vindo de volta"


def test_regular_customer_stays_returning():
    customer = _customer("CUS-REG-01")
    _order(customer)

    assert _audience(customer) == AUDIENCE_RETURNING


def test_new_customer_stays_new():
    customer = _customer("CUS-NEW-01")

    assert _audience(customer) == AUDIENCE_NEW
