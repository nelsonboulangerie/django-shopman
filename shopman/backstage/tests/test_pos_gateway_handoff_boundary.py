"""Real commit callbacks: gateway capture precedes handoff and fiscal snapshot."""

from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from shopman.cashman import services as cash
from shopman.offerman.models import Product
from shopman.orderman.models import Directive, Order
from shopman.payman.models import PaymentIntent
from shopman.stockman import HoldStatus, PositionKind
from shopman.stockman.models import Position, Quant

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.tests.pos_test_runtime import run_worker
from shopman.backstage.tests.test_pos_link_sale_expiry_integration import POS_TRANSITIONS, _hold_rows
from shopman.shop.directives import FISCAL_EMIT_NFCE, PAYMENT_TIMEOUT
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
from shopman.shop.models import Channel, Shop
from shopman.shop.projections.payment_status import build_payment_status
from shopman.shop.services import payment, pos

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def close_counter(settings):
    settings.SHOPMAN_PAYMENT_ADAPTERS = {
        "pix": "shopman.shop.adapters.payment_mock",
        "card": "shopman.shop.adapters.payment_stripe",
        "link": "shopman.shop.adapters.payment_mock",
        "cash": None,
        "credit": None,
        "debit": None,
    }
    settings.SHOPMAN_FISCAL_ADAPTER = "shopman.backstage.tests.test_pos_counter_handoff_integration.StubFiscalBackend"
    settings.SHOPMAN_FISCAL_EMISSION_RESOLVER = "shopman.shop.fiscal_resolvers.on_request_or_tax_id,shopman.shop.fiscal_resolvers.on_requested_receipt,shopman.shop.fiscal_resolvers.eletronic_payment"
    fiscal_pool.reset()
    Shop.objects.create(name="Test", brand_name="Test")
    Channel.objects.create(
        ref="pdv",
        name="PDV",
        config={
            "confirmation": {"mode": "immediate"},
            "payment": {"method": "cash", "timing": "external"},
            "stock": {"check_on_commit": False, "allow_untracked": False, "sells_nonconforming": True},
            "lifecycle": {"transitions": POS_TRANSITIONS},
        },
    )
    operator = get_user_model().objects.create_user(username="counter")
    shift = cash.open_shift(operator=operator, float_q=0)
    Product.objects.create(sku="BREAD", name="Bread", base_price_q=100, is_published=True, is_sellable=True)
    position = Position.objects.create(ref="shelf", name="Shelf", kind=PositionKind.PHYSICAL, is_saleable=True)
    Quant.objects.create(sku="BREAD", position=position, _quantity=Decimal("10"))
    KDSInstance.objects.create(ref="picking", name="Picking", type="picking", is_active=True)

    def close(method, **overrides):
        payload = {
            "items": [{"sku": "BREAD", "name": "Bread", "qty": 2, "unit_price_q": 100}],
            "fulfillment_type": "pickup",
            "payment_method": method,
            "payment_collection": "terminal",
            "cash_shift_id": shift.pk,
            "client_request_id": f"capture-boundary-{method}",
            "fiscal_tax_id": "52998224725",
            "receipt_channels": ["print"],
            **overrides,
        }
        payload["receipt_identity_choices"] = [
            {
                "field": field,
                "value": value,
                "customer_ref": "",
                "owner_ref": "",
                "choice": "receipt_only",
                "client_request_id": payload["client_request_id"],
            }
            for field, value in [("tax_id", payload.get("fiscal_tax_id")), ("email", payload.get("receipt_email"))]
            if value
        ]
        review = pos.review_sale(channel_ref="pdv", payload=payload, operator_username="counter")
        payload["expected_total_q"] = review.total_q
        result = pos.close_sale(channel_ref="pdv", actor="pos:counter", operator_username="counter", payload=payload)
        return Order.objects.get(ref=result.order_ref), result

    from shopman.shop.adapters import payment_stripe

    checkout_session = MagicMock(
        id="cs_test_counter", url="https://checkout.stripe.com/c/pay/cs_test_counter", payment_intent=None
    )
    sdk = MagicMock(**{"checkout.Session.create.return_value": checkout_session})
    with patch.object(payment_stripe, "_get_stripe", return_value=sdk):
        yield close
    fiscal_pool.reset()


def fiscal_rows(order):
    return Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref)


def assert_waiting_for_payment(order):
    assert order.status == Order.Status.ACCEPTED
    holds = _hold_rows(order)
    assert holds
    assert all(hold.status != HoldStatus.FULFILLED for hold in holds)
    assert Quant.objects.get(sku="BREAD")._quantity == Decimal("10")
    assert not KDSTicket.objects.filter(session_key=order.session_key).exists()
    assert not fiscal_rows(order).exists()


@pytest.mark.parametrize("method", ["pix", "card"])
def test_gateway_capture_releases_counter_once(close_counter, method):
    with patch("shopman.shop.services.loyalty.earn") as earn:
        order, result = close_counter(method)
        assert_waiting_for_payment(order)
        assert result.payment["intent_ref"]
        earn.assert_not_called()
        assert payment.mock_confirm(order) is True
        order.refresh_from_db()
        assert order.status == Order.Status.COMPLETED
        assert all(hold.status == HoldStatus.FULFILLED for hold in _hold_rows(order))
        assert Quant.objects.get(sku="BREAD")._quantity == Decimal("8")
        assert not KDSTicket.objects.filter(session_key=order.session_key).exists()
        assert fiscal_rows(order).get().payload["customer"]["tax_id"] == "52998224725"
        earn.assert_called_once()
        assert payment.mock_confirm(order) is False
        assert fiscal_rows(order).count() == 1
        assert Quant.objects.get(sku="BREAD")._quantity == Decimal("8")


def test_unpaid_pix_timeout_still_cancels_and_releases(close_counter):
    order, _ = close_counter("pix")
    assert_waiting_for_payment(order)
    deadline = datetime.fromisoformat(order.data["payment"]["expires_at"])
    # A directive do QR; a do prazo do estoque (``charge_not_created``) é descartada com o QR (DEV-2026-1264).
    directive = Directive.objects.get(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__intent_ref=order.data["payment"]["intent_ref"],
    )
    with patch("django.utils.timezone.now", return_value=deadline + timedelta(minutes=1)):
        PaymentTimeoutHandler().handle(message=directive, ctx={})
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert all(hold.status == HoldStatus.RELEASED for hold in _hold_rows(order))
    assert Quant.objects.get(sku="BREAD")._quantity == Decimal("10")
    assert not fiscal_rows(order).exists()


def test_unpaid_pix_is_only_over_when_the_order_says_how_it_ended(close_counter):
    """Vencido, o PDV espera o cancelamento: "receba e acerte no pedido" por um pedido cancelado é dinheiro sem venda."""
    order, _ = close_counter("pix")
    late = datetime.fromisoformat(order.data["payment"]["expires_at"]) + timedelta(minutes=1)
    directive = Directive.objects.get(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__intent_ref=order.data["payment"]["intent_ref"],
    )
    with patch("django.utils.timezone.now", return_value=late):
        waiting = build_payment_status(order)
        assert (waiting.is_expired, waiting.is_cancelled, waiting.is_terminal) == (True, False, False)
        PaymentTimeoutHandler().handle(message=directive, ctx={})
        order.refresh_from_db()
        ended = build_payment_status(order)
    assert (ended.is_cancelled, ended.is_terminal) == (True, True)
    assert asdict(ended).get("cancelled_after_payment") is False


def test_order_cancelled_after_the_pix_was_paid_never_reads_as_uncharged(close_counter):
    order, _ = close_counter("pix")
    with patch("shopman.shop.services.loyalty.earn"):
        payment.mock_confirm(order)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()
    assert asdict(build_payment_status(order)).get("cancelled_after_payment") is True
    # Pedido antigo, sem cobrança no Payman: vale o estado gravado nele.
    order.ref, order.data = "PDV-ANTIGO", {"payment": {"method": "pix", "status": "captured"}}
    assert asdict(build_payment_status(order)).get("cancelled_after_payment") is True


def test_unpaid_pix_of_an_order_the_kitchen_started_stays_open(close_counter):
    order, _ = close_counter("pix")
    late = datetime.fromisoformat(order.data["payment"]["expires_at"]) + timedelta(minutes=1)
    directive = Directive.objects.get(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__intent_ref=order.data["payment"]["intent_ref"],
    )
    Order.objects.filter(pk=order.pk).update(status=Order.Status.PREPARING)
    with patch("django.utils.timezone.now", return_value=late):
        PaymentTimeoutHandler().handle(message=directive, ctx={})
        order.refresh_from_db()
        ended = build_payment_status(order)
    assert order.status == Order.Status.PREPARING
    assert (ended.is_cancelled, ended.is_terminal) == (False, True)


def test_gateway_failure_does_not_release_goods_or_emit(close_counter):
    from shopman.shop.services.pos_intent import PosCommittedSaleError

    with patch.object(payment, "initiate", side_effect=TimeoutError("gateway unavailable")):
        with pytest.raises(PosCommittedSaleError) as caught:
            close_counter("pix")
    order = Order.objects.get(ref=caught.value.order_ref)
    assert_waiting_for_payment(order)
    # O Pix sozinho que não nasceu diz isto (nada foi cobrado), não "em consulta".
    assert caught.value.code == "sale_charge_not_created"
    assert not PaymentIntent.objects.filter(order_ref=order.ref).exists()


@pytest.mark.parametrize("method", ["cash", "credit", "debit"])
def test_physical_payment_first_fiscal_snapshot_keeps_requested_identity(close_counter, method):
    order, _ = close_counter(method, receipt_channels=["print", "email"], receipt_email="receipt@example.org")
    run_worker()
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    assert fiscal_rows(order).get().payload["customer"]["tax_id"] == "52998224725"
    assert order.data["receipt"] == {"channels": ["print", "email"], "email": "receipt@example.org"}
    assert not KDSTicket.objects.filter(session_key=order.session_key).exists()


def test_partial_capture_does_not_release_counter(close_counter):
    from shopman.payman import PaymentService

    from shopman.shop import lifecycle
    from shopman.shop.config import ChannelConfig
    from shopman.shop.services.order_helpers import customer_holds_the_goods

    order, _ = close_counter("pix")
    intent_ref = order.data["payment"]["intent_ref"]
    PaymentService.authorize(intent_ref, gateway_id="partial-capture")
    PaymentService.capture(intent_ref, amount_q=100)
    assert customer_holds_the_goods(order) is False
    lifecycle._on_accepted(order, ChannelConfig.for_channel("pdv"))
    order.refresh_from_db()
    assert_waiting_for_payment(order)


def test_future_pickup_captures_without_note_and_emits_on_pickup(close_counter):
    """Encomenda paga antes: Via Recibo no pagamento, NFC-e na retirada (26/09/2026)."""
    from django.utils import timezone

    from shopman.shop.services import fiscal as fiscal_service

    tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
    order, _ = close_counter("pix", delivery_date=tomorrow, customer_name="Ana", customer_phone="43999990000")
    # A encomenda do PDV nasce aceita: quem registrou é o operador (27/10/2026).
    assert order.status == Order.Status.ACCEPTED
    assert not fiscal_rows(order).exists()
    assert payment.mock_confirm(order) is True
    order.refresh_from_db()
    # Paga, segue aceita: o preparo abre no dia combinado.
    assert order.status == Order.Status.ACCEPTED
    assert Quant.objects.get(sku="BREAD")._quantity == Decimal("10")
    assert not KDSTicket.objects.filter(session_key=order.session_key).exists()
    # Pago e sem nota: a nota espera a saída da mercadoria.
    assert not fiscal_rows(order).exists()
    assert fiscal_service.fiscal_state(order) == fiscal_service.FISCAL_STATE_AWAITING_PICKUP

    for status in (Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY, Order.Status.COMPLETED):
        order.refresh_from_db()
        if order.status != status and order.can_transition_to(status):
            order.transition_status(status, actor="test")
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    assert fiscal_rows(order).get().payload["customer"]["tax_id"] == "52998224725"
