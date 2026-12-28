from __future__ import annotations

from django.test import RequestFactory, override_settings
from django.utils import timezone

from shopman.shop.projections import customer as customer_projection
from shopman.shop.projections import payment_status as payment_data
from shopman.shop.services import customer_orders, payment_status


class StubCartService:
    calls: list[dict] = []

    @classmethod
    def add_item(cls, request, **kwargs):
        cls.calls.append(kwargs)


def test_customer_order_history_summaries_filter_and_label(customer):
    from shopman.orderman.models import Order

    Order.objects.create(
        ref="ORD-HIST-ACTIVE",
        channel_ref="web",
        status="new",
        total_q=1200,
        handle_type="phone",
        handle_ref=customer.phone,
        data={},
    )
    Order.objects.create(
        ref="ORD-HIST-DONE",
        channel_ref="web",
        status="completed",
        total_q=2400,
        handle_type="phone",
        handle_ref=customer.phone,
        data={},
    )

    summaries = customer_projection.history_summaries_for_phone(
        customer.phone,
        filter_param="anteriores",
    )

    assert [summary.ref for summary in summaries] == ["ORD-HIST-DONE"]
    assert summaries[0].status == "completed"
    assert summaries[0].total_q == 2400


def test_customer_order_history_uses_same_identity_contract_for_ref_and_phone(customer):
    from shopman.orderman.models import Order

    by_ref = Order.objects.create(
        ref="ORD-HIST-BY-REF",
        channel_ref="web",
        status="completed",
        total_q=1500,
        data={"customer_ref": customer.ref},
    )
    by_phone = Order.objects.create(
        ref="ORD-HIST-BY-PHONE",
        channel_ref="web",
        status="completed",
        total_q=2100,
        handle_type="phone",
        handle_ref=customer.phone,
        data={},
    )

    summaries = customer_projection.history_summaries_for_customer(
        customer_ref=customer.ref,
        phone=customer.phone,
    )

    refs = {summary.ref for summary in summaries}
    assert refs == {by_ref.ref, by_phone.ref}


def test_reorder_service_uses_listing_price(order_items, listing_item):
    from decimal import Decimal

    from shopman.offerman.models import ListingItem

    ListingItem.objects.create(
        listing=listing_item.listing,
        product=listing_item.product,
        price_q=1,
        min_qty=Decimal("10"),
        is_published=False,
        is_sellable=True,
    )
    request = RequestFactory().post("/")
    StubCartService.calls = []

    skipped = customer_orders.add_reorder_items(
        request,
        order_items,
        cart_service=StubCartService,
        channel_ref=listing_item.listing.ref,
    )

    assert skipped == []
    price_by_sku = {call["sku"]: call["unit_price_q"] for call in StubCartService.calls}
    name_by_sku = {call["sku"]: call["name"] for call in StubCartService.calls}
    assert price_by_sku[listing_item.product.sku] == listing_item.price_q
    assert name_by_sku[listing_item.product.sku] == listing_item.product.name


def test_reorder_skips_delivery_fee_line_and_names_unsellable_items(order_items, listing_item):
    """SMS-03: a linha de taxa não é item; o que ficou de fora sai pelo nome."""
    from shopman.orderman.models import OrderItem

    OrderItem.objects.create(
        order=order_items, line_id="fee", sku="__DELIVERY_FEE__", name="__DELIVERY_FEE__",
        qty=1, unit_price_q=800, line_total_q=800, meta={"type": "delivery_fee"},
    )
    OrderItem.objects.create(
        order=order_items, line_id="gone", sku="FORMA-SAIU", name="Pão de forma",
        qty=1, unit_price_q=900, line_total_q=900,
    )
    request = RequestFactory().post("/")
    StubCartService.calls = []

    skipped = customer_orders.add_reorder_items(
        request,
        order_items,
        cart_service=StubCartService,
        channel_ref=listing_item.listing.ref,
    )

    assert skipped == ["Pão de forma"]
    assert "__DELIVERY_FEE__" not in {call["sku"] for call in StubCartService.calls}


def test_payment_status_invalid_expiry_degrades_to_pending(order_with_payment):
    order_with_payment.data["payment"]["expires_at"] = "not-a-datetime"
    order_with_payment.save(update_fields=["data"])

    projection = payment_data.build_payment_status(order_with_payment)

    assert projection.is_expired is False
    assert projection.is_terminal is False


def test_payment_status_expired_pix_waits_for_the_deadline(order_with_payment):
    order_with_payment.data["payment"]["expires_at"] = (
        timezone.now().replace(microsecond=0) - timezone.timedelta(minutes=5)
    ).isoformat()
    order_with_payment.save(update_fields=["data"])

    projection = payment_data.build_payment_status(order_with_payment)

    assert projection.is_expired is True
    assert projection.is_terminal is False


def test_payment_is_due_true_for_accepted_unpaid_digital(order_with_payment):
    order_with_payment.status = "accepted"
    order_with_payment.save(update_fields=["status"])

    assert customer_orders.payment_is_due(order_with_payment) is True


def test_payment_is_due_false_for_non_digital_method(order_with_payment):
    order_with_payment.status = "accepted"
    order_with_payment.data["payment"]["method"] = "cash"
    order_with_payment.save(update_fields=["status", "data"])

    assert customer_orders.payment_is_due(order_with_payment) is False


def test_payment_is_due_implies_open_status(order_with_payment):
    # Invariante: quando o pagamento é devido, o pedido está em new/accepted —
    # nunca compete com preparo/expedição. Ver test_invariants. Usa .update()
    # para varrer todos os status sem esbarrar na validação de transição.
    from shopman.orderman.models import Order

    for status_value in ("new", "accepted", "preparing", "ready", "dispatched", "completed", "cancelled"):
        Order.objects.filter(pk=order_with_payment.pk).update(status=status_value)
        order_with_payment.refresh_from_db()
        if customer_orders.payment_is_due(order_with_payment):
            assert status_value in {"new", "accepted"}


def test_customer_cancel_gate_follows_preparation_not_payment(order_with_payment):
    # Regra do dono (06/11/2026): antes do preparo cancela, pago ou não; depois, não.
    from shopman.payman import PaymentService

    intent = PaymentService.create_intent(
        order_ref=order_with_payment.ref,
        amount_q=order_with_payment.total_q,
        method="pix",
        gateway="mock",
    )
    order_with_payment.data["payment"]["intent_ref"] = intent.ref
    order_with_payment.save(update_fields=["data"])
    PaymentService.authorize(intent.ref, gateway_id="test-gw-cancel")
    PaymentService.capture(intent.ref)

    assert customer_orders.can_cancel(order_with_payment) is True
    assert payment_status.can_cancel(order_with_payment) is True

    type(order_with_payment).objects.filter(pk=order_with_payment.pk).update(status="preparing")
    order_with_payment.refresh_from_db()
    assert customer_orders.can_cancel(order_with_payment) is False
    assert payment_status.can_cancel(order_with_payment) is False


def test_customer_rating_eligibility_requires_a_terminal_unrated_order(order_with_payment):
    assert customer_orders.can_rate(order_with_payment) is False

    type(order_with_payment).objects.filter(pk=order_with_payment.pk).update(status="completed")
    order_with_payment.refresh_from_db()
    assert customer_orders.can_rate(order_with_payment) is True

    customer_orders.save_customer_rating(order_with_payment, rating=5, comment="Ótimo")
    assert customer_orders.can_rate(order_with_payment) is False


@override_settings(
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_mock",
        "card": "shopman.shop.adapters.payment_mock",
    }
)
def test_customer_cancel_cancels_pending_payment_intent(order_with_payment, django_capture_on_commit_callbacks):
    # Pin the mock adapter: cancelling a PIX intent must not reach a real
    # gateway. The dev .env may point SHOPMAN_PIX_ADAPTER at payment_efi, whose
    # cancel makes a network call that times out under test.
    from shopman.payman import PaymentService

    intent = PaymentService.create_intent(
        order_ref=order_with_payment.ref,
        amount_q=order_with_payment.total_q,
        method="pix",
        gateway="mock",
    )
    order_with_payment.data["payment"]["intent_ref"] = intent.ref
    order_with_payment.save(update_fields=["data"])

    assert customer_orders.can_cancel(order_with_payment) is True

    with django_capture_on_commit_callbacks(execute=True):
        customer_orders.cancel(order_with_payment)

    order_with_payment.refresh_from_db()
    intent.refresh_from_db()
    assert order_with_payment.status == "cancelled"
    assert order_with_payment.data["cancellation_reason"] == "customer_requested"
    assert order_with_payment.data["cancelled_by"] == "customer.self_cancel"
    assert intent.status == "cancelled"
    assert intent.cancel_reason == "customer_requested"


def test_edited_order_has_the_same_total_and_items_in_history_and_tracking(customer):
    """G20: o total selado não é o total vigente depois da edição."""
    from shopman.orderman.models import Order, OrderItem

    from shopman.shop.projections.order_tracking import build_tracking
    from shopman.shop.services import order_composition
    from shopman.storefront.presentation.account import build_account, order_history_for_customer
    from shopman.storefront.presentation.order_history import build_order_history

    order = Order.objects.create(
        ref="ORD-HIST-EDITED", channel_ref="web", status="preparing", total_q=800,
        handle_type="phone", handle_ref=customer.phone,
        data={"customer_ref": customer.ref},
    )
    OrderItem.objects.create(
        order=order, line_id="coffee", sku="ESP", name="Espresso",
        qty=1, unit_price_q=800, line_total_q=800,
    )
    adjustment = order_composition.record(
        order,
        items=[
            {"line_id": "coffee", "sku": "ESP", "name": "Espresso", "qty": 1,
             "unit_price_q": 800, "line_total_q": 800},
            {"line_id": "bread", "sku": "PAO", "name": "Pão", "qty": 1,
             "unit_price_q": 900, "line_total_q": 900},
        ],
        total_q=1700,
        source="pos", event_id="edit-history-regression",
    )
    order.data = {**order.data, order_composition.KEY: adjustment}
    order.save(update_fields=["data"])
    order.refresh_from_db()

    summary, = customer_projection.history_summaries_for_customer(customer_ref=customer.ref)
    history = build_order_history(customer)
    tracking = build_tracking(order)

    assert summary.total_q == tracking.total_q == 1700
    assert summary.item_count == len(tracking.items) == 2
    assert history.orders[0].total_display == "R$ 17,00"
    assert build_account(customer).recent_orders[0].total_display == "R$ 17,00"
    [active_row] = order_history_for_customer(customer_ref=customer.ref, filter_param="ativos")
    assert active_row["total_display"] == "R$ 17,00"
    assert order.total_q == 800
    assert order.items.count() == 1
