# ruff: noqa: F401, F811
"""Quem pede "2 de cada" leva os dois produtos que acabou de citar (DEV-2026-1789).

A casa respondia que os dois estavam disponíveis, e o "2 de cada" ouvia "Isso eu não consigo fazer por aqui".
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Session

from shopman.storefront.tests.test_concierge_desiste import brioche
from shopman.storefront.tests.test_concierge_volta_e_vende import (
    BUY,
    _act,
    conversation,
    customer,
    order_on_air,
    outbox,
    surface,
    talk,
)

pytestmark = pytest.mark.django_db(transaction=True)


def _both(qty):
    return [_act("change_quantity", product=name, qty=qty, change="set") for name in ("brioche", "pão francês")]


def _cart():
    session = Session.objects.order_by("-pk").first()
    return {line["sku"]: int(line["qty"]) for line in session.items} if session else {}


@pytest.mark.parametrize(("said", "qty"), [("2 de cada", 2), ("quero os dois", 1)])
def test_two_of_each_is_two_of_what_the_customer_named(talk, brioche, said, qty):
    talk("tem brioche e pão francês?", _act("ask_item", product="brioche"), _act("ask_item", product="pão francês"))
    talk(said, *_both(qty))
    assert sorted(_cart().values()) == [qty, qty]


def test_the_ai_still_cannot_add_a_product_nobody_named(talk, brioche):
    talk("tem pão francês?", _act("ask_item", product="pão francês"))
    talk("2 de cada", *_both(2))
    assert "BRI" not in _cart()
    talk("quero 2", *_both(2))
    assert "BRI" not in _cart()
