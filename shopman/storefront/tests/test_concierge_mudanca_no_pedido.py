"""Cancelar e acrescentar a um pedido já feito pelo motor, do lado da Nice (O7 (a), regra "Não regrida!!!").

A cotação é da porta do Shopman (``ShopmanCommerceRead.quote_change``), pela régua da casa (``order_changes``: o
cancelamento pela régua do site, o acréscimo pelo plano do balcão), e o efeito é o executor de hoje (``effect_site``).
O turno pelo motor no ar pergunta antes ("Cancelo o pedido X?"), e só o "sim" àquela pergunta cancela.
"""

from __future__ import annotations

import pytest
from conversational_commerce.contracts import Unknown
from conversational_commerce.ports import ChangeQuote, TrustedContext

from shopman.shop.conversational.commerce_read import ShopmanCommerceRead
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

PIX_OPEN = "O Pix deste pedido já foi gerado com o valor de agora, então não consigo mudar o pedido por aqui."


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


# ── o roteiro de 02/12: o mesmo item, o motivo da recusa e a sacola no degrau em que se monta ─────────────


def test_adding_an_item_the_order_already_has_quotes_one_line_with_the_sum(conversation):  # noqa: F811
    """"Acrescenta mais 1" do que o pedido já tem: um item só nos termos, com a quantidade e o total somados (o
    contrato do framework pede um item por referência; antes, a cotação caía e a conversa ia para a equipe)."""
    from shopman.shop.conversational.commerce_read import OrderChange

    class Changes:
        def find(self, _ctx, action, parameters):
            return OrderChange(order_ref="NB-1", mode="pickup", version=1, total_q=3900,
                               lines=({"sku": "CRO", "qty": 2, "unit_price_q": 1300, "line_total_q": 2600},
                                      {"sku": "CRO", "qty": "1", "unit_price_q": 1300, "line_total_q": 1300}),
                               added=({"sku": "CRO", "qty": "1"},), balance_q=1300)

    read = ShopmanCommerceRead(channel_ref="whatsapp", ownership=ConversationOwnership(), order_changes=Changes())
    trusted = TrustedContext(tenant="t", environment="test", subject=subject_of(conversation.pk))
    quote = read.quote_change(trusted, "amend_order", trusted.subject, {"item": "CRO", "quantity": "1"})
    [line] = quote.terms.items
    assert (line.ref, line.quantity.value, line.unit_price.amount_minor, line.line_total.amount_minor) == (
        "CRO", "3", 1300, 3900)
    assert [(added.ref, added.quantity) for added in quote.added] == [("CRO", "1")]


def test_adding_to_an_order_with_a_pix_waiting_carries_the_domain_reason(placed, conversation):  # noqa: F811
    """O pedido com Pix esperando não muda de valor por aqui: a porta devolve o motivo do domínio, não só "não"."""
    from conversational_commerce.ports import ChangeRefusal

    from shopman.storefront.tests.test_concierge_engine import SKU

    read, trusted = _port(conversation)
    quote = read.quote_change(trusted, "amend_order", trusted.subject, {"item": SKU, "quantity": "1"})
    assert quote == ChangeRefusal(action="amend_order", reason=PIX_OPEN)
