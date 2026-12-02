"""A situação do pedido pela porta de leitura do Shopman (``subject_orders`` e ``read_order``, DEV-2026-137).

A titularidade é a regra única do Shopman (``customer_identity_filter``): pedido com dono só pelo cliente; pelo
telefone transportado, só o de convidado. São os mesmos três pedidos da consulta de hoje (``order_status``), o mais
novo primeiro, com a frase do momento da página do pedido.
"""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

import pytest
from conversational_commerce.contracts import Known, Unknown
from conversational_commerce.ports import PortError, TrustedContext
from conversational_commerce.testing.conformance.harness import HarnessEnv, run_checks
from conversational_commerce.testing.fakes import FakeClock
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order, Session

from shopman.shop.conversational.commerce_read import ORDERS_SHOWN, OrderOwner, ShopmanCommerceRead
from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db

CHANNEL = "whatsapp"
SKU = "PAO-TESTE"
PHONE = "+5543999990001"
CTX = TrustedContext(tenant="nelson-boulangerie", environment="test", subject="conversation:1")


class Owns:
    """A conversa 1 fala pelo telefone ``PHONE`` (e, se houver, pelo cliente ``customer``)."""

    def __init__(self, customer=None, phone=PHONE):
        self._customer, self._phone = customer, phone

    def cart(self, ctx):
        return "sess-1" if ctx.subject == CTX.subject else None

    def new_cart(self, ctx):
        return None

    def customer(self, ctx):
        return self._customer if ctx.subject == CTX.subject else None

    def owns_order(self, ctx, ref):
        mine = ShopmanCommerceRead(channel_ref=CHANNEL, ownership=self).subject_orders(ctx)
        return ref in mine

    def order_owner(self, ctx):
        if ctx.subject != CTX.subject:
            return None
        return OrderOwner(customer_ref=self._customer, phone=self._phone)


def present(order):
    return {"title": f"Pedido {order.status}", "message": "Acompanhe por aqui", "order_url": f"/pedido/{order.ref}"}


@pytest.fixture
def shop():
    Shop.objects.create(name="Nelson Boulangerie")
    Channel.objects.create(ref=CHANNEL, name="WhatsApp", config={})
    Product.objects.create(sku=SKU, name="Pão de teste", base_price_q=450, is_published=True, is_sellable=True)
    Session.objects.create(session_key="sess-1", channel_ref=CHANNEL, items=[{"sku": SKU, "qty": 1, "unit_price_q": 450}])


def order(ref, *, phone=PHONE, owner=None, minutes_ago=0, status="new"):
    data = {"customer_ref": owner} if owner else {}
    found = Order.objects.create(ref=ref, channel_ref=CHANNEL, handle_type="whatsapp", handle_ref=phone,
                                 status=status, total_q=2400, data=data)
    Order.objects.filter(pk=found.pk).update(created_at=timezone.now() - timedelta(minutes=minutes_ago))
    return found


def port(**kwargs) -> ShopmanCommerceRead:
    return ShopmanCommerceRead(channel_ref=CHANNEL, ownership=kwargs.pop("ownership", Owns()),
                               order_presenter=kwargs.pop("order_presenter", present), **kwargs)


def test_the_framework_shape_check_passes_with_the_subjects_order(shop):
    order("ORD-1")
    env = HarnessEnv(ctx=CTX, clock=FakeClock(), item_ref=SKU, cart_ref="sess-1", currency="BRL", order_ref="ORD-1")
    assert run_checks("commerce_read", port(), env) == []


def test_the_transported_phone_finds_the_guest_orders_newest_first_three_at_most(shop):
    for n in range(ORDERS_SHOWN + 1):
        order(f"ORD-{n}", minutes_ago=10 * n)
    order("ORD-OUTRO", phone="+5543999990002")
    assert port().subject_orders(CTX) == ("ORD-0", "ORD-1", "ORD-2")


def test_an_order_with_a_declared_owner_is_never_found_by_the_phone(shop):
    """Operadora recicla número: quem herda o telefone não herda os pedidos de quem tinha dono."""
    order("ORD-DONO", owner="cust-9")
    order("ORD-CONVIDADO", minutes_ago=5)
    assert port().subject_orders(CTX) == ("ORD-CONVIDADO",)
    assert port(ownership=Owns(customer="cust-9")).subject_orders(CTX) == ("ORD-DONO", "ORD-CONVIDADO")


def test_no_owner_reads_no_order(shop):
    order("ORD-1")
    other = TrustedContext(tenant="nelson-boulangerie", environment="test", subject="conversation:2")
    assert port().subject_orders(other) == ()
    assert port(ownership=Owns(phone=None)).subject_orders(CTX) == ()


def test_the_order_carries_the_moment_of_the_order_page(shop):
    order("ORD-1", status="ready")
    fact = port().read_order(CTX, "ORD-1")
    assert isinstance(fact, Known)
    assert {key: fact.value[key] for key in ("ref", "status", "title", "message", "order_url")} == {
        "ref": "ORD-1", "status": "ready", "title": "Pedido ready", "message": "Acompanhe por aqui",
        "order_url": "/pedido/ORD-1"}
    assert fact.value["total"] == {"price_minor": 2400, "currency": "BRL"}
    assert fact.value["created_at"].endswith("Z")


def test_an_order_of_another_subject_is_forbidden(shop):
    order("ORD-OUTRO", phone="+5543999990002")
    with pytest.raises(PortError) as error:
        port().read_order(CTX, "ORD-OUTRO")
    assert error.value.code == "object_forbidden"


def test_a_moment_that_fails_is_unknown_never_another_phrase(shop):
    order("ORD-1")

    def broken(found):
        raise RuntimeError("fora")

    assert port(order_presenter=broken).read_order(CTX, "ORD-1") == Unknown(reason="source_failed")


def test_a_failing_source_raises_never_an_empty_list(shop):
    order("ORD-1")
    with mock.patch.object(Order.objects, "filter", side_effect=RuntimeError("fora")), \
            pytest.raises(PortError) as error:
        port().subject_orders(CTX)
    assert error.value.code == "provider_unavailable"


def test_the_deadline_already_due_is_resolved_before_the_order_is_said(shop):
    """#3878: o Pix vencido sai cancelado, como a página do pedido o mostra ao abrir; nunca "falta pagar"."""
    order("ORD-1", status="new")
    calls = []

    def expire(found):
        calls.append(("payment", found.ref))
        Order.objects.filter(pk=found.pk).update(status="cancelled")
        return True

    with mock.patch("shopman.shop.services.customer_orders.resolve_payment_timeout_if_due", side_effect=expire), \
            mock.patch("shopman.shop.services.customer_orders.resolve_confirmation_timeout_if_due",
                       side_effect=lambda found: calls.append(("confirmation", found.ref)) or False), \
            mock.patch("shopman.shop.services.customer_orders.resolve_delivery_auto_complete_if_due",
                       side_effect=lambda found: calls.append(("delivery", found.ref)) or False):
        fact = port().read_order(CTX, "ORD-1")
    assert fact.value["status"] == "cancelled" and fact.value["title"] == "Pedido cancelled"
    assert sorted(calls) == [("confirmation", "ORD-1"), ("delivery", "ORD-1"), ("payment", "ORD-1")]


def test_a_deadline_that_fails_to_resolve_is_unknown_never_the_stale_order(shop):
    order("ORD-1")
    with mock.patch("shopman.shop.services.customer_orders.resolve_payment_timeout_if_due",
                    side_effect=RuntimeError("fora")):
        assert port().read_order(CTX, "ORD-1") == Unknown(reason="source_failed")
