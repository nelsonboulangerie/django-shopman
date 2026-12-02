"""Cancelar e acrescentar a um pedido já feito pelo motor, do lado da Nice (O7 (a), regra "Não regrida!!!").

A cotação é da porta do Shopman (``ShopmanCommerceRead.quote_change``), pela régua da casa (``order_changes``: o
cancelamento pela régua do site, o acréscimo pelo plano do balcão), e o efeito é o executor de hoje (``effect_site``).
O turno pelo motor no ar pergunta antes ("Cancelo o pedido X?"), e só o "sim" àquela pergunta cancela.
"""

from __future__ import annotations

import json

import pytest
from conversational_commerce.contracts import Unknown
from conversational_commerce.ports import ChangeQuote, TrustedContext
from django.test import override_settings
from shopman.orderman.models import Order

from shopman.shop.conversational.commerce_read import ShopmanCommerceRead
from shopman.shop.models import Shop
from shopman.storefront.concierge import service
from shopman.storefront.concierge.order_changes import NiceOrderChanges
from shopman.storefront.concierge.ports import ConversationOwnership, subject_of
from shopman.storefront.tests.test_concierge_cancellation import placed  # noqa: F401 (fixture)
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)

pytestmark = pytest.mark.django_db


def _port(conversation):  # noqa: F811
    conversation._commercial_authority = True
    read = ShopmanCommerceRead(channel_ref="whatsapp", ownership=ConversationOwnership(),
                               order_changes=NiceOrderChanges(conversation))
    return read, TrustedContext(tenant="t", environment="test", subject=subject_of(conversation.pk))


def test_the_port_quotes_the_cancel_of_her_open_order(placed, conversation):  # noqa: F811
    read, trusted = _port(conversation)
    quote = read.quote_change(trusted, "cancel_order", trusted.subject, {})
    assert isinstance(quote, ChangeQuote)
    assert quote.target == placed.ref
    assert quote.terms.total.amount_minor == placed.total_q
    assert quote.terms.hash


def test_an_order_the_site_no_longer_cancels_is_forbidden(placed, conversation, monkeypatch):  # noqa: F811
    from shopman.shop.services import customer_orders

    monkeypatch.setattr(customer_orders, "can_cancel", lambda order: False)
    read, trusted = _port(conversation)
    assert read.quote_change(trusted, "cancel_order", trusted.subject, {}) == Unknown(reason="forbidden")


def test_someone_else_cannot_quote_her_order(placed, conversation):  # noqa: F811
    from conversational_commerce.ports import PortError

    read, trusted = _port(conversation)
    with pytest.raises(PortError):
        read.quote_change(trusted, "cancel_order", "conversation:999999", {})


# ── o turno pelo motor no ar ─────────────────────────────────────────────────────────────────────────


@pytest.fixture
def order_class_on(monkeypatch):
    """A chave "pedido" da loja ligada, e a leitura por uma IA falsa trocável a cada turno."""
    from shopman.storefront.concierge import model_reader
    from shopman.storefront.tests.test_concierge_model_reader import FakeAI

    shop = Shop.load()
    shop.conversational_live_order = shop.conversational_live_inform = True
    shop.save()
    real = model_reader.NiceReader
    said = {"acts": []}
    monkeypatch.setattr(model_reader, "NiceReader",
                        lambda: real(client=FakeAI(raw=json.dumps(said)), model="m", gate=lambda t: ""))
    return said


def _turn(conversation, said, act, text, event_id):  # noqa: F811
    said["acts"] = [{"act": act, "span": text, "product": "", "qty": 0, "change": "", "day": "", "mode": "",
                     "time": "", "payment": ""}]
    with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
        _receive(conversation, text, event_id)
        return service.run_turn(conversation.pk, _binding(conversation).pk)


@pytest.mark.django_db(transaction=True)  # o executor é a transação de fora (commerce_execute)
def test_she_asks_first_and_cancels_only_on_yes(placed, conversation, outbox, order_class_on):  # noqa: F811
    _turn(conversation, order_class_on, "cancel_order", "quero cancelar meu pedido", "mud-1")
    assert outbox.sent[-1].startswith(f"Cancelo o pedido {placed.ref}"), outbox.sent
    assert Order.objects.get(pk=placed.pk).status != Order.Status.CANCELLED, "perguntar não cancela"

    _turn(conversation, order_class_on, "affirm", "sim", "mud-2")
    assert Order.objects.get(pk=placed.pk).status == Order.Status.CANCELLED
    assert outbox.sent[-1] == f"Pronto, cancelei o pedido {placed.ref}, como você pediu."


@pytest.mark.django_db(transaction=True)
def test_no_keeps_the_order(placed, conversation, outbox, order_class_on):  # noqa: F811
    _turn(conversation, order_class_on, "cancel_order", "quero cancelar meu pedido", "mud-3")
    _turn(conversation, order_class_on, "deny", "não", "mud-4")
    assert Order.objects.get(pk=placed.pk).status != Order.Status.CANCELLED
    assert outbox.sent[-1] == f"Combinado, o pedido {placed.ref} segue como está."


# ── o desconto (R7): só se comunica, nunca se pergunta, e antes da instrução de pagamento (dono, 02/12) ──


def test_the_port_quotes_the_rounding_without_granting_it(conversation, ctx, monkeypatch):  # noqa: F811
    from shopman.offerman.models import ListingItem, Product

    from shopman.storefront.concierge import discount, tools
    from shopman.storefront.tests.test_concierge_discount import PRICE_Q, SKU, _session, _set_cap

    Product.objects.filter(sku=SKU).update(base_price_q=PRICE_Q)
    ListingItem.objects.filter(product__sku=SKU).update(price_q=PRICE_Q)
    _set_cap(2.5)
    assert tools.set_item(ctx, SKU, 2)["ok"]
    read, trusted = _port(ctx.conversation)
    read = ShopmanCommerceRead(channel_ref="whatsapp", ownership=ConversationOwnership(),
                               order_changes=NiceOrderChanges(ctx.conversation, "whatsapp"))
    quote = read.quote_change(trusted, "grant_discount", trusted.subject, {})
    assert isinstance(quote, ChangeQuote)
    assert (quote.previous_total.amount_minor, quote.terms.total.amount_minor) == (5120, 5000)
    assert not (_session(ctx).data or {}).get(discount.SESSION_KEY), "cotar não concede"


def _discount_cart(ctx):  # noqa: F811
    """A sacola do exemplo do dono: 2 unidades, R$ 51,20, que o teto de 2,5% arredonda para R$ 50,00."""
    from shopman.offerman.models import ListingItem, Product

    from shopman.storefront.concierge import tools
    from shopman.storefront.tests.test_concierge_discount import PRICE_Q, SKU, _set_cap

    Product.objects.filter(sku=SKU).update(base_price_q=PRICE_Q)
    ListingItem.objects.filter(product__sku=SKU).update(price_q=PRICE_Q)
    _set_cap(2.5)
    assert tools.set_item(ctx, SKU, 2)["ok"]
    from shopman.shop.models import Conversation, ConversationMessage

    ConversationMessage.objects.filter(conversation=ctx.conversation).update(consumed_by=1)
    Conversation.objects.filter(pk=ctx.conversation.pk).update(claim_until=None)


@pytest.mark.django_db(transaction=True)  # o executor é a transação de fora (commerce_execute)
def test_the_discount_is_applied_and_announced_in_the_same_turn_never_asked(ctx, outbox, order_class_on):  # noqa: F811
    from shopman.storefront.concierge import discount
    from shopman.storefront.tests.test_concierge_discount import _session

    _discount_cart(ctx)
    _turn(ctx.conversation, order_class_on, "ask_discount", "faz um desconto pra mim?", "desc-1")
    assert outbox.sent[-1] == "Pronto, o total passa de R$ 51,20 para R$ 50,00. 💛", outbox.sent
    assert "?" not in outbox.sent[-1], "desconto não se pergunta"
    assert _session(ctx).data[discount.SESSION_KEY]["discount_q"] == 120


@pytest.mark.django_db(transaction=True)
def test_the_discount_is_never_announced_after_the_payment_instruction(placed, conversation, outbox,  # noqa: F811
                                                                     order_class_on):
    """O desconto mora na sacola: com o pedido feito (o Pix já pedido), não há o que arredondar nem o que anunciar."""
    from shopman.shop.models import Coupon

    _turn(conversation, order_class_on, "ask_discount", "faz um desconto?", "desc-2")
    assert not Coupon.objects.filter(code__startswith="CONCIERGE-").exists()
    assert Order.objects.get(pk=placed.pk).total_q == placed.total_q
    assert not any("o total passa de" in sent for sent in outbox.sent), outbox.sent
