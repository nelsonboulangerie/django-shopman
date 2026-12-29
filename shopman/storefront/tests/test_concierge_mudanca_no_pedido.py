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
def test_unread_payment_reaches_the_customer_and_the_team(placed, conversation, outbox, order_class_on, monkeypatch):  # noqa: F811
    """O cliente lê que a equipe confere o pagamento, e a equipe tem o cartão da conversa dele (#6466)."""
    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services import payment

    _turn(conversation, order_class_on, "cancel_order", "quero cancelar meu pedido", "mud-5")
    monkeypatch.setattr(payment, "held_by_order_q", lambda order: None)
    monkeypatch.setattr(payment, "captured_balance_q", lambda order, **_kwargs: None)
    _turn(conversation, order_class_on, "affirm", "sim", "mud-6")

    assert outbox.sent[-2:] == [
        f"Pronto, cancelei o pedido {placed.ref}, como você pediu.",
        "Não consegui conferir o pagamento agora; a equipe confere e te avisa aqui.",
    ]
    assert OperatorAlert.objects.filter(type="concierge_effect_unconfirmed", order_ref=placed.ref).count() == 1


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


@pytest.mark.django_db(transaction=True)
def test_she_says_the_domain_reason_when_the_addition_is_refused(placed, conversation, outbox,  # noqa: F811
                                                                 order_class_on):
    from shopman.offerman.models import Product

    from shopman.storefront.tests.test_concierge_engine import SKU

    reason = PIX_OPEN  # o Pix do pedido registrado está esperando: a forma que o sistema sabe
    name = Product.objects.get(sku=SKU).name
    text = f"acrescenta mais 1 {name}"
    order_class_on["acts"] = [{"act": "add_to_order", "span": text, "product": name, "qty": 1, "change": "",
                               "day": "", "mode": "", "time": "", "payment": ""}]
    with override_settings(SHOPMAN_CONCIERGE=CONCIERGE_SETTINGS):
        _receive(conversation, text, "mud-add-1")
        service.run_turn(conversation.pk, _binding(conversation).pk)
    assert outbox.sent[-1] == f"{reason} Quer que eu chame alguém da equipe?", outbox.sent


@pytest.mark.django_db(transaction=True)
def test_a_transported_customer_reads_back_the_cart_she_built(ctx, outbox, order_class_on):  # noqa: F811
    """A sacola que a conversa montou pelo número se lê pelo número ("o que pedi?"), sem subir o degrau."""
    from shopman.storefront.concierge import turn_framework
    from shopman.storefront.concierge.profile import ACTION_CLASSES

    _discount_cart(ctx)
    engine = turn_framework.build_engine(ctx.conversation, environment="shadow", classes=frozenset(ACTION_CLASSES))
    assert engine.profile.actions["inform.personal.cart"].min_identity == \
        engine.profile.actions["change_cart"].min_identity
    _turn(ctx.conversation, order_class_on, "ask_order", "o que pedi?", "sacola-1")
    assert "Não encontrei pedidos" not in outbox.sent[-1], outbox.sent
    assert "R$ 51,20" in outbox.sent[-1], outbox.sent
