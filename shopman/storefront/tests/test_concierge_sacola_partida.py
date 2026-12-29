# ruff: noqa: F401, F811
"""A sacola com linha partida registra na primeira confirmação (cega 532, Q6).

R$ 1,00 de desconto em 3 unidades não divide por 3: a casa parte a linha em duas (1 e 2).
O resumo lia as quantidades da memória (``1``) e o registro as lia do banco (``1.000``); a
assinatura guardava o texto, achava que a sacola tinha mudado e recusava toda confirmação.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session

from shopman.shop.models import Coupon, Promotion
from shopman.shop.services import cart as cart_service
from shopman.storefront.concierge import tools
from shopman.storefront.tests.test_concierge_discount import priced
from shopman.storefront.tests.test_concierge_engine import (
    CHANNEL,
    SKU,
    _accept_review,
    _tomorrow,
    conversation,
    ctx,
    customer,
    surface,
)

pytestmark = pytest.mark.django_db


def _split_bag(ctx) -> dict:
    """3 unidades com R$ 1,00 de desconto, combinadas e com o resumo aceito pelo cliente."""
    now = timezone.now()
    promotion = Promotion.objects.create(
        ref="um-real", name="Um real", type=Promotion.FIXED, value=100,
        valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=1),
    )
    Coupon.objects.create(code="UMREAL", promotion=promotion)
    assert tools.set_item(ctx, SKU, 3)["ok"]
    assert tools.set_fulfillment(ctx, "pickup", _tomorrow(), "slot-12", "")["ok"]
    cart_service.validate_and_apply_coupon(
        session_key=ctx.conversation.session_key, channel_ref=CHANNEL, code="UMREAL",
    )
    review = tools.review_order(ctx, "pix")
    assert review["ready"], review
    assert sorted(item["qty"] for item in _stored(ctx).items) == [1, 2], "o caso é o da linha partida"
    return review


def _stored(ctx) -> Session:
    return Session.objects.get(session_key=ctx.conversation.session_key)


def test_a_split_line_bag_registers_on_the_first_confirmation(ctx, priced, django_capture_on_commit_callbacks):
    review = _split_bag(ctx)
    _accept_review(ctx, review)

    with django_capture_on_commit_callbacks(execute=True):
        placed = tools.place_order(ctx, review["quote_token"], "pix", "")

    assert placed["ok"], placed
    assert Order.objects.get(ref=placed["order_ref"]).total_q == 3 * 2560 - 100


def test_a_split_line_bag_that_really_changed_is_still_refused(ctx, priced):
    review = _split_bag(ctx)
    _accept_review(ctx, review)
    # Só a quantidade muda por outra porta: revisão, valor da linha e total seguem iguais.
    stored = _stored(ctx)
    line = stored.session_items.order_by("qty").first()
    type(line).objects.filter(pk=line.pk).update(qty=Decimal("1.500"))

    refused = tools.place_order(ctx, review["quote_token"], "pix", "")

    assert refused["error"] == "revision_conflict", refused
    assert not Order.objects.exists()


def test_the_signature_reads_the_quantity_as_a_number(ctx, priced):
    _split_bag(ctx)
    bag = _stored(ctx)

    def signed(*quantities) -> str:
        bag._items_cache = [{"sku": SKU, "qty": qty, "line_total_q": 100} for qty in quantities]
        return tools._quote_token(bag)

    assert signed(Decimal("1"), Decimal("2")) == signed(Decimal("1.000"), Decimal("2.000"))
    assert signed(Decimal("0.355"), Decimal("2")) == signed(Decimal("0.3550"), "2.000")
    assert signed(Decimal("0.355"), Decimal("2")) != signed(Decimal("0.356"), Decimal("2"))
    assert signed(Decimal("10")) != signed(Decimal("1"))
