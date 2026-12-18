"""
Tests for shopman.lifecycle — declarative dispatch by ChannelConfig.

Uses mocking for services to test dispatch coordination in isolation.
All behavior is driven by ChannelConfig (payment.timing, fulfillment.timing,
confirmation.mode, stock.check_on_commit) — no lifecycle classes.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from shopman.orderman.exceptions import InvalidTransition
from shopman.orderman.models import Directive, Order
from shopman.stockman.protocols.sku import PromiseReasonCode

from shopman.shop.config import ChannelConfig
from shopman.shop.lifecycle import dispatch, ensure_confirmable

#: A régua da fila (#2730). Lê as reservas do pedido no banco; com pedido de
#: mentira, o teste que afirma o que o commit faz com a cobrança diz a resposta.
CHARGE_WAITS_FOR_THE_QUEUE = "shopman.shop.policies.waitlist_charge.charge_waits_for_the_queue"


@pytest.fixture(autouse=True)
def isolate_phase_marker_for_coordination_tests():
    # These tests use MagicMock orders to assert service routing. Durable writes
    # have their own real-Order tests in test_lifecycle_phase_durability/recovery.
    with patch("shopman.shop.lifecycle._mark_phase_complete"):
        yield


# ── helpers ──


def _make_order(**overrides):
    """Create a mock Order with channel_ref."""
    order = MagicMock()
    order.ref = overrides.get("ref", "ORD-001")
    order.total_q = overrides.get("total_q", 5000)
    order.status = overrides.get("status", "new")
    order.data = overrides.get("data", {})
    order.snapshot = overrides.get("snapshot", {"items": [], "data": {}})
    order.channel_ref = overrides.get("channel_ref", "web")
    # Sem sessão, sem ticket: o "cozinha já toda no Pronto?" do preparo responde não sem ir ao banco.
    order.session_key = overrides.get("session_key", "")

    return order


def _config(**overrides):
    """Build a ChannelConfig with overrides."""
    kwargs = {}
    if "confirmation_mode" in overrides:
        kwargs["confirmation"] = ChannelConfig.Confirmation(
            mode=overrides["confirmation_mode"],
            timeout_minutes=overrides.get("confirmation_timeout", 5),
            stale_new_alert_minutes=overrides.get("confirmation_stale_new_alert_minutes", 0),
        )
    if "payment_timing" in overrides or "payment_method" in overrides:
        kwargs["payment"] = ChannelConfig.Payment(
            method=overrides.get("payment_method", "cash"),
            timing=overrides.get("payment_timing", "post_commit"),
        )
    if "fulfillment_timing" in overrides or "prep_start" in overrides:
        kwargs["fulfillment"] = ChannelConfig.Fulfillment(
            timing=overrides.get("fulfillment_timing", "post_commit"),
            prep_start=overrides.get("prep_start", "auto"),
        )
    if "check_on_commit" in overrides:
        kwargs["stock"] = ChannelConfig.Stock(
            check_on_commit=overrides["check_on_commit"],
        )
    return ChannelConfig(**kwargs)


# ── Dispatch basics ──


class TestDispatch:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_dispatch_calls_correct_phase(
        self, mock_stock, mock_customer, mock_loyalty, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(confirmation_mode="manual")
        order = _make_order()
        dispatch(order, "on_commit")
        mock_customer.ensure.assert_called_once_with(order)
        mock_stock.hold.assert_called_once_with(order)

    @patch("shopman.shop.lifecycle.ChannelConfig")
    def test_dispatch_unknown_phase_logs_warning(self, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        # Should not raise
        dispatch(order, "on_nonexistent_phase")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    def test_dispatch_exception_propagates(self, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        mock_notification.send.side_effect = RuntimeError("boom")
        order = _make_order()
        with pytest.raises(RuntimeError, match="boom"):
            dispatch(order, "on_dispatched")


class TestConfirmability:
    def test_ensure_confirmable_requires_positive_availability_decision(self):
        order = _make_order(data={})

        with pytest.raises(InvalidTransition, match="disponibilidade"):
            ensure_confirmable(order, channel_config=_config())

    def test_ensure_confirmable_accepts_positive_availability_decision(self):
        order = _make_order(
            data={"availability_decision": {"approved": True, "decisions": [{"sku": "PAO-001"}]}}
        )

        ensure_confirmable(order)

class TestPaymentGuard:
    """`ensure_payment_captured` is applied on the operator confirm action."""

    def test_blocks_pending_upfront_payment(self):
        from shopman.shop.lifecycle import ensure_payment_captured
        order = _make_order(data={"payment": {"method": "pix", "status": "pending"}})
        with patch("shopman.shop.lifecycle.ChannelConfig.for_channel", return_value=_config(payment_timing="at_commit", payment_method="pix")):
            with pytest.raises(InvalidTransition, match="Pagamento"):
                ensure_payment_captured(order)

    def test_blocks_selected_upfront_payment_without_intent(self):
        from shopman.shop.lifecycle import ensure_payment_captured
        order = _make_order(data={"payment": {"method": "pix"}})
        with patch("shopman.shop.lifecycle.ChannelConfig.for_channel", return_value=_config(payment_timing="at_commit", payment_method="pix")):
            with pytest.raises(InvalidTransition, match="Pagamento"):
                ensure_payment_captured(order)

    def test_accepts_captured_payment(self):
        from shopman.shop.lifecycle import ensure_payment_captured
        order = _make_order(data={"payment": {"method": "pix", "status": "captured"}})
        with patch("shopman.shop.lifecycle.ChannelConfig.for_channel", return_value=_config(payment_timing="at_commit", payment_method="pix")):
            ensure_payment_captured(order)

    def test_accepts_cash_on_delivery(self):
        from shopman.shop.lifecycle import ensure_payment_captured
        order = _make_order(data={"payment": {"method": "cash", "status": "pending"}})
        ensure_payment_captured(order, channel_config=_config())

    def test_accepts_canonical_offline_methods(self):
        from shopman.shop.lifecycle import ensure_payment_captured
        for method in ("cash", "credit", "debit"):
            order = _make_order(data={"payment": {"method": method, "status": "pending"}})
            ensure_payment_captured(order, channel_config=_config())

    def test_accepts_empty_payment(self):
        from shopman.shop.lifecycle import ensure_payment_captured
        order = _make_order(data={})
        ensure_payment_captured(order, channel_config=_config())

    @pytest.mark.parametrize(
        "payment",
        [
            {"method": "pix", "status": "pending"},
            {"method": "cash", "status": "pending"},
            {"method": "pix", "status": "captured"},
        ],
    )
    def test_config_failure_aborts_confirmation_without_runtime_policy_fallback(self, payment):
        """Config ilegível não vira uma política construída no código."""
        from shopman.shop.lifecycle import ensure_payment_captured

        order = _make_order(data={"payment": payment})
        with patch("shopman.shop.lifecycle.ChannelConfig.for_channel", side_effect=RuntimeError("corrupt")):
            with pytest.raises(RuntimeError, match="corrupt"):
                ensure_payment_captured(order)


# ── on_commit ──


class TestOnCommit:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_calls_customer_ensure_and_stock_hold(
        self, mock_stock, mock_customer, mock_loyalty, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(confirmation_mode="manual")
        order = _make_order()
        dispatch(order, "on_commit")
        mock_customer.ensure.assert_called_once_with(order)
        mock_stock.hold.assert_called_once_with(order)

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_immediate_confirmation(
        self, mock_stock, mock_customer, mock_loyalty, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(confirmation_mode="immediate")
        order = _make_order()
        dispatch(order, "on_commit")
        order.transition_status.assert_called_once_with(
            Order.Status.ACCEPTED, actor="auto_confirm",
        )

    @patch(CHARGE_WAITS_FOR_THE_QUEUE, new=lambda order: False)
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._create_alert")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_immediate_confirmation_waits_for_upfront_payment(
        self, mock_stock, mock_customer, mock_loyalty, mock_payment,
        mock_notification, mock_alert, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="immediate",
            payment_timing="at_commit",
            payment_method="pix",
        )
        order = _make_order(data={"payment": {"method": "pix", "status": "pending"}})
        dispatch(order, "on_commit")

        mock_payment.initiate.assert_called_once_with(order)
        order.transition_status.assert_not_called()
        # Sem dinheiro, nada a aceitar: o alerta nasce no pagamento (DEV-2026-091).
        mock_alert.assert_not_called()
        mock_notification.send.assert_called_once_with(order, "order_received")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    @pytest.mark.django_db
    def test_auto_confirm_creates_directive(
        self, mock_stock, mock_customer, mock_loyalty, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="auto_confirm", confirmation_timeout=5,
        )
        order = _make_order()
        dispatch(order, "on_commit")
        directive = Directive.objects.filter(topic="confirmation.timeout").first()
        assert directive is not None
        assert directive.payload["order_ref"] == "ORD-001"
        assert directive.payload["action"] == "confirm"

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    @pytest.mark.django_db
    def test_auto_confirm_timer_waits_for_next_opening_when_store_is_closed(
        self, mock_stock, mock_customer, mock_loyalty, mock_cc,
    ):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from shopman.shop.models import Shop

        tz = ZoneInfo("America/Sao_Paulo")
        Shop.objects.create(
            name="Closed Sunday",
            timezone="America/Sao_Paulo",
            opening_hours={
                "monday": {"open": "09:00", "close": "18:00"},
                "tuesday": {"open": "09:00", "close": "18:00"},
                "wednesday": {"open": "09:00", "close": "18:00"},
                "thursday": {"open": "09:00", "close": "18:00"},
                "friday": {"open": "09:00", "close": "18:00"},
                "saturday": {"open": "09:00", "close": "18:00"},
            },
        )
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="auto_confirm", confirmation_timeout=5,
        )
        order = _make_order(ref="ORD-CLOSED-SUNDAY")

        with patch(
            "shopman.shop.services.business_calendar.timezone.now",
            return_value=datetime(2026, 5, 3, 12, 0, tzinfo=tz),
        ):
            dispatch(order, "on_commit")

        directive = Directive.objects.filter(
            topic="confirmation.timeout",
            payload__order_ref="ORD-CLOSED-SUNDAY",
        ).first()
        assert directive is not None
        assert directive.available_at == datetime(2026, 5, 4, 9, 5, tzinfo=tz)
        assert directive.payload["outside_business_hours"] is True
        assert directive.payload["deferred_until"] == datetime(
            2026, 5, 4, 9, 0, tzinfo=tz,
        ).isoformat()

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    @pytest.mark.django_db
    def test_auto_confirm_waits_for_upfront_digital_payment_before_timer(
        self, mock_stock, mock_customer, mock_loyalty, mock_payment, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="auto_confirm",
            confirmation_timeout=5,
            payment_timing="at_commit",
            payment_method="pix",
        )
        order = _make_order(data={"payment": {"method": "pix", "intent_ref": "PAY-PENDING"}})
        dispatch(order, "on_commit")
        assert not Directive.objects.filter(topic="confirmation.timeout").exists()

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    @pytest.mark.django_db
    def test_auto_cancel_confirmation_creates_cancel_directive(
        self, mock_stock, mock_customer, mock_loyalty, mock_cc,
    ):
        """confirmation.mode='auto_cancel' schedules a timeout directive
        whose action is 'cancel' — the operator must explicitly confirm
        within the window or the order is auto-cancelled."""
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="auto_cancel", confirmation_timeout=5,
        )
        order = _make_order()
        dispatch(order, "on_commit")
        directive = Directive.objects.filter(topic="confirmation.timeout").first()
        assert directive is not None
        assert directive.payload["order_ref"] == "ORD-001"
        assert directive.payload["action"] == "cancel"
        # No synchronous confirmation — order stays NEW for operator to decide.
        order.transition_status.assert_not_called()

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_manual_confirmation_no_auto_action(
        self, mock_stock, mock_customer, mock_loyalty, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(confirmation_mode="manual")
        order = _make_order()
        dispatch(order, "on_commit")
        order.transition_status.assert_not_called()

    @patch(CHARGE_WAITS_FOR_THE_QUEUE, new=lambda order: False)
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_payment_at_commit(
        self, mock_stock, mock_customer, mock_loyalty, mock_payment, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="manual", payment_timing="at_commit",
        )
        order = _make_order()
        dispatch(order, "on_commit")
        mock_payment.initiate.assert_called_once_with(order)

    @patch(CHARGE_WAITS_FOR_THE_QUEUE, new=lambda order: True)
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_payment_at_commit_waits_for_the_queue(
        self, mock_stock, mock_customer, mock_loyalty, mock_payment, mock_notification, mock_cc,
    ):
        """Fornada de hoje não cobra para garantir vaga (#2730): na fila, o commit
        reserva e avisa, mas não inicia o pagamento."""
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="manual", payment_timing="at_commit",
        )
        order = _make_order()
        dispatch(order, "on_commit")
        mock_stock.hold.assert_called_once_with(order)
        mock_payment.initiate.assert_not_called()
        mock_notification.send.assert_called_once_with(order, "order_received")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_no_payment_at_commit_when_post_commit(
        self, mock_stock, mock_customer, mock_loyalty, mock_payment, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="manual", payment_timing="post_commit",
        )
        order = _make_order()
        dispatch(order, "on_commit")
        mock_payment.initiate.assert_not_called()

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_selected_pix_payment_waits_for_store_confirmation_with_post_commit(
        self, mock_stock, mock_customer, mock_loyalty, mock_payment, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="manual",
            payment_timing="post_commit",
            payment_method=["pix", "card"],
        )
        order = _make_order(data={"payment": {"method": "pix"}})

        dispatch(order, "on_commit")

        mock_payment.initiate.assert_not_called()


class TestOnCommitAvailabilityCheck:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.cancellation")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.availability")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_check_on_commit_rejects_unavailable(
        self, mock_stock, mock_customer, mock_availability, mock_loyalty, mock_cancellation, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="immediate", check_on_commit=True,
            payment_timing="external", payment_method="cash",
        )
        mock_availability.decide.return_value = {
            "approved": False,
            "reason_code": PromiseReasonCode.INSUFFICIENT_SUPPLY,
            "available_qty": 0,
        }
        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": 5}], "data": {}},
        )
        dispatch(order, "on_commit")

        # Pela porta única de cancelamento, com o código que vira "Acabou um item".
        mock_cancellation.cancel.assert_called_once_with(
            order, "auto_reject_unavailable", actor="auto_reject_unavailable",
            extra_data={"cancellation_reason_key": "out_of_stock"},
        )
        order.transition_status.assert_not_called()
        mock_stock.hold.assert_not_called()

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.availability")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_check_on_commit_proceeds_when_available(
        self, mock_stock, mock_customer, mock_availability, mock_loyalty, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="immediate", check_on_commit=True,
            payment_timing="external", payment_method="cash",
        )
        mock_availability.decide.return_value = {
            "approved": True,
            "sku": "PAO-001",
            "requested_qty": 2,
            "available_qty": 2,
            "reason_code": None,
            "is_paused": False,
            "is_planned": False,
            "target_date": None,
            "failed_sku": None,
            "source": "stock.promise_decision",
        }
        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": 2}], "data": {}},
            data={"hold_ids": [{"sku": "PAO-001", "hold_id": "hold:1"}]},
        )
        dispatch(order, "on_commit")

        mock_stock.hold.assert_called_once_with(order)
        order.transition_status.assert_called_once_with(
            Order.Status.ACCEPTED, actor="auto_confirm",
        )

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_no_check_when_check_on_commit_false(
        self, mock_stock, mock_customer, mock_loyalty, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="manual",
        )
        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": 2}], "data": {}},
        )
        dispatch(order, "on_commit")
        # availability.check should NOT be called
        mock_stock.hold.assert_called_once_with(order)


# ── on_accepted ──


class TestOnConfirmed:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.services.kds.dispatch")
    def test_post_commit_initiates_payment(self, mock_kds_dispatch, mock_payment, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config(
            payment_timing="post_commit", payment_method="pix",
        )
        order = _make_order()
        dispatch(order, "on_accepted")
        mock_payment.initiate.assert_called_once_with(order)
        mock_kds_dispatch.assert_not_called()
        mock_notification.send.assert_called_once_with(order, "payment_requested")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.stock")
    @patch("shopman.shop.services.kds.dispatch")
    def test_external_cash_fulfills_stock(
        self, mock_kds_dispatch, mock_stock, mock_payment, mock_notification, mock_cc,
    ):
        """Cash payment (external timing) fulfills stock on confirmed.

        Pedido REMOTO (sem ``origin_channel="pos"``): a esteira existe para ele,
        então o aviso de confirmação é verdadeiro e sai.
        """
        mock_cc.for_channel.return_value = _config(
            payment_timing="external", payment_method="cash",
        )
        order = _make_order()
        dispatch(order, "on_accepted")
        mock_payment.initiate.assert_not_called()
        mock_stock.fulfill.assert_called_once_with(order)
        mock_notification.send.assert_called_once_with(order, "order_accepted")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.stock")
    @patch("shopman.shop.services.kds.dispatch")
    def test_external_marketplace_no_fulfill(
        self, mock_kds_dispatch, mock_stock, mock_payment, mock_notification, mock_cc,
    ):
        """Marketplace payment (external timing, external method) does NOT fulfill on confirmed.

        Também REMOTO — marketplace tem trajeto pela frente, e o aviso vale.
        """
        mock_cc.for_channel.return_value = _config(
            payment_timing="external", payment_method="external",
        )
        order = _make_order()
        dispatch(order, "on_accepted")
        mock_payment.initiate.assert_not_called()
        mock_stock.fulfill.assert_not_called()
        mock_notification.send.assert_called_once_with(order, "order_accepted")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.stock")
    @patch("shopman.shop.lifecycle._dispatch_physical_work", return_value=False)
    def test_counter_sale_is_never_told_its_order_was_accepted(
        self, mock_dispatch_work, mock_stock, mock_payment, mock_notification, mock_cc,
    ):
        """Balcão: o cliente saiu com o pão na mão — nada de "pedido confirmado".

        O dono vendeu no PDV e o cliente recebeu "Seu pedido foi confirmado",
        como se tivesse comprado na loja online. A copy de ``order_accepted`` é
        da esteira remota e aqui é falsa por construção: não há pedido a
        acompanhar, não há nada a esperar. O ``send`` rodava INCONDICIONALMENTE,
        antes do gate de balcão que fecha o pedido em COMPLETED no mesmo fôlego.
        """
        mock_cc.for_channel.return_value = _config(
            payment_timing="external", payment_method="cash",
        )
        order = _make_order(data={"origin_channel": "pos", "fulfillment_type": "pickup"})
        dispatch(order, "on_accepted")

        mock_notification.send.assert_not_called()
        # E a venda segue fechando no ato — o gate de balcão continua de pé.
        order.transition_status.assert_called_once_with(
            Order.Status.COMPLETED, actor="system:counter_handoff",
        )

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.stock")
    @patch("shopman.shop.lifecycle._dispatch_physical_work", return_value=False)
    def test_counter_delivery_still_walks_the_remote_conveyor(
        self, mock_dispatch_work, mock_stock, mock_payment, mock_notification, mock_cc,
    ):
        """Controle: origem "pos" não basta para calar o aviso.

        Venda anotada no balcão para ENTREGA tem trajeto pela frente — a
        mercadoria não está na mão de ninguém, a esteira existe para ela, e é
        exatamente aí que a copy de confirmação é verdadeira.
        """
        mock_cc.for_channel.return_value = _config(
            payment_timing="external", payment_method="cash",
        )
        order = _make_order(data={
            "origin_channel": "pos",
            "fulfillment_type": "delivery",
        })
        dispatch(order, "on_accepted")

        mock_notification.send.assert_called_once_with(order, "order_accepted")
        order.transition_status.assert_not_called()


# ── on_paid ──


class TestOnPaid:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._dispatch_physical_work")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    def test_fulfills_stock_and_notifies(self, mock_stock, mock_notification, mock_dispatch_work, mock_cc):
        mock_cc.for_channel.return_value = _config()
        mock_dispatch_work.return_value = False
        order = _make_order(status="accepted")
        dispatch(order, "on_paid")
        mock_stock.fulfill.assert_called_once_with(order)
        mock_notification.send.assert_called_once_with(order, "payment_confirmed")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._dispatch_physical_work", return_value=True)
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    def test_confirmed_paid_order_enters_preparing_when_kds_work_is_dispatched(
        self, mock_stock, mock_notification, mock_dispatch_work, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(status=Order.Status.ACCEPTED)
        order.can_transition_to.return_value = True

        dispatch(order, "on_paid")

        mock_dispatch_work.assert_called_once_with(order)
        order.transition_status.assert_called_once_with(
            Order.Status.PREPARING,
            actor="system:kds_dispatch",
        )

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._dispatch_physical_work", return_value=True)
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    def test_operator_mode_paid_order_stays_accepted_until_operator_starts(
        self, mock_stock, mock_notification, mock_dispatch_work, mock_cc,
    ):
        """prep_start="operator": pago vai para a Cozinha, mas NÃO vira "preparando".

        Os tickets nascem agora e esperam o "Iniciar preparo" do posto (dono,
        06/11/2026: a verdade é da cozinha); o pedido fica em "Aceito" e o
        cliente lê "Pagamento confirmado".
        """
        mock_cc.for_channel.return_value = _config(prep_start="operator")
        order = _make_order(status=Order.Status.ACCEPTED)
        order.can_transition_to.return_value = True

        dispatch(order, "on_paid")

        mock_dispatch_work.assert_called_once_with(order)
        order.transition_status.assert_not_called()
        mock_stock.fulfill.assert_called_once_with(order)
        mock_notification.send.assert_called_once_with(order, "payment_confirmed")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._dispatch_physical_work", return_value=True)
    @patch("shopman.shop.lifecycle.notification")
    def test_on_preparing_dispatches_the_kitchen(
        self, mock_notification, mock_dispatch_work, mock_cc,
    ):
        """A transição para "preparando" garante os tickets do KDS (idempotente:
        os do aceite já existem, e só a linha ainda não firada nasce aqui)."""
        mock_cc.for_channel.return_value = _config(prep_start="operator")
        order = _make_order(status=Order.Status.PREPARING)

        dispatch(order, "on_preparing")

        mock_dispatch_work.assert_called_once_with(order)
        mock_notification.send.assert_called_once_with(order, "order_preparing")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._create_alert")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    def test_new_order_payment_waits_for_operator_confirmation(
        self, mock_stock, mock_notification, mock_alert, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(status=Order.Status.NEW)
        dispatch(order, "on_paid")
        mock_stock.fulfill.assert_not_called()
        mock_alert.assert_called_once_with(order, "payment_awaiting_confirmation")
        mock_notification.send.assert_called_once_with(order, "payment_confirmed")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._create_alert")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    @pytest.mark.django_db
    def test_new_paid_auto_confirm_order_schedules_store_confirmation_timer(
        self, mock_stock, mock_notification, mock_alert, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="auto_confirm",
            confirmation_timeout=5,
            payment_timing="at_commit",
            payment_method="pix",
        )
        order = _make_order(status=Order.Status.NEW, data={"payment": {"method": "pix", "intent_ref": "PAY-1"}})
        dispatch(order, "on_paid")

        directive = Directive.objects.filter(topic="confirmation.timeout", payload__order_ref=order.ref).first()
        assert directive is not None
        assert directive.payload["action"] == "confirm"
        assert directive.payload["source"] == "payment_confirmed"
        mock_stock.fulfill.assert_not_called()
        mock_alert.assert_called_once_with(order, "payment_awaiting_confirmation")
        mock_notification.send.assert_called_once_with(order, "payment_confirmed")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._create_alert")
    @patch("shopman.shop.lifecycle.payment")
    def test_race_condition_cancelled_order_refunds(self, mock_payment, mock_alert, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(status=Order.Status.CANCELLED)
        dispatch(order, "on_paid")
        mock_payment.refund.assert_called_once_with(order)
        mock_alert.assert_called_once_with(order, "payment_after_cancel")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    def test_race_condition_does_not_fulfill(self, mock_stock, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(status=Order.Status.CANCELLED)
        dispatch(order, "on_paid")
        mock_stock.fulfill.assert_not_called()
        mock_notification.send.assert_not_called()


# ── Other phases ──


class TestOnPreparing:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._dispatch_physical_work", return_value=True)
    @patch("shopman.shop.lifecycle.notification")
    def test_dispatches_kitchen_and_notifies(self, mock_notification, mock_dispatch_work, mock_cc):
        """on_preparing garante a cozinha (KDS) + notifica. Idempotente em todo
        canal: os tickets nasceram no aceite/pago, e o "Iniciar preparo" (da
        Cozinha ou o atalho do Gestor) só põe o pedido em preparo."""
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        dispatch(order, "on_preparing")
        mock_dispatch_work.assert_called_once_with(order)
        mock_notification.send.assert_called_once_with(order, "order_preparing")


class TestOnReady:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.fulfillment")
    def test_creates_fulfillment_and_notifies(self, mock_fulfillment, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        dispatch(order, "on_ready")
        mock_fulfillment.create.assert_called_once_with(order)
        mock_notification.send.assert_called_once_with(order, "order_ready")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.fulfillment")
    def test_no_fulfillment_when_external(self, mock_fulfillment, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config(fulfillment_timing="external")
        order = _make_order()
        dispatch(order, "on_ready")
        mock_fulfillment.create.assert_not_called()
        mock_notification.send.assert_called_once_with(order, "order_ready")


class TestOnCompleted:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.fiscal")
    @patch("shopman.shop.lifecycle.loyalty")
    def test_earns_loyalty_and_emits_fiscal(self, mock_loyalty, mock_fiscal, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        dispatch(order, "on_completed")
        mock_loyalty.earn.assert_called_once_with(order)
        mock_fiscal.emit.assert_called_once_with(order)


class TestOnDispatchedFiscal:
    """Cobrar na entrega: a NFC-e sai COM a sacola, não na conclusão."""

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.fiscal")
    @patch("shopman.shop.services.payment_gate.collects_on_delivery", return_value=True)
    def test_cod_emits_the_nfce_at_dispatch(self, _cod, mock_fiscal, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(data={"payment": {"method": "cash", "collection": "on_delivery"}})
        dispatch(order, "on_dispatched")
        mock_fiscal.emit.assert_called_once_with(order)
        mock_notification.send.assert_called_once_with(order, "order_dispatched")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.fiscal")
    @patch("shopman.shop.services.payment_gate.collects_on_delivery", return_value=False)
    def test_prepaid_keeps_the_existing_emission_points(self, _cod, mock_fiscal, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(data={"payment": {"method": "pix"}})
        dispatch(order, "on_dispatched")
        mock_fiscal.emit.assert_not_called()
        mock_notification.send.assert_called_once_with(order, "order_dispatched")


class TestOnCancelled:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.stock")
    @patch("shopman.shop.services.kds.cancel_tickets")
    def test_cancels_kds_releases_stock_settles_payment_and_notifies(
        self, mock_kds_cancel, mock_stock, mock_payment, mock_loyalty,
        mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(data={"cancellation_reason": "customer_requested"})
        dispatch(order, "on_cancelled")
        mock_kds_cancel.assert_called_once_with(order)
        mock_stock.release.assert_called_once_with(order)
        mock_payment.cancel.assert_called_once_with(order, reason="customer_requested")
        mock_payment.refund.assert_called_once_with(order)
        mock_loyalty.revoke.assert_called_once_with(order, reason="cancelled")
        mock_loyalty.restore.assert_called_once_with(order, reason="cancelled")
        mock_notification.send.assert_called_once_with(
            order, "order_cancelled",
            status_note="Conforme sua solicitação.", reason_key="customer_request",
        )


class TestOnReturned:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.fiscal")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.stock")
    def test_reverts_stock_refunds_cancels_fiscal_notifies(
        self, mock_stock, mock_payment, mock_fiscal, mock_loyalty,
        mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        dispatch(order, "on_returned")
        mock_stock.revert.assert_called_once_with(order)
        mock_payment.refund.assert_called_once_with(order)
        mock_fiscal.cancel.assert_called_once_with(order)
        mock_loyalty.revoke.assert_called_once_with(order, reason="returned")
        mock_loyalty.restore.assert_called_once_with(order, reason="returned")
        mock_notification.send.assert_called_once_with(order, "order_returned")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.fiscal")
    @patch("shopman.shop.lifecycle.stock")
    def test_notifies_return_before_refunding(self, _stock, _fiscal, _loyalty, mock_cc):
        """O "registramos a devolução" vem antes do "devolvemos R$ X" (P1-9)."""
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        calls: list[str] = []
        with (
            patch("shopman.shop.lifecycle.notification") as mock_notification,
            patch("shopman.shop.lifecycle.payment") as mock_payment,
        ):
            mock_notification.send.side_effect = lambda *a, **k: calls.append(f"send:{a[1]}")
            mock_payment.refund.side_effect = lambda *a, **k: calls.append("refund")
            dispatch(order, "on_returned")
        assert calls == ["send:order_returned", "refund"]


class TestNotificationPhases:
    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    def test_on_dispatched_sends_notification(self, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        dispatch(order, "on_dispatched")
        mock_notification.send.assert_called_once_with(order, "order_dispatched")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    def test_on_delivered_sends_notification(self, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order()
        dispatch(order, "on_delivered")
        mock_notification.send.assert_called_once_with(order, "order_delivered")

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    def test_on_delivered_auto_completes_post_handoff(self, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config()
        order = _make_order(status=Order.Status.DELIVERED)
        order.can_transition_to.return_value = True

        dispatch(order, "on_delivered")

        mock_notification.send.assert_called_once_with(order, "order_delivered")
        order.transition_status.assert_called_once_with(
            Order.Status.COMPLETED,
            actor="system:post_handoff",
        )


# ── Channel-specific scenarios (config-driven) ──


class TestLocalChannelScenario:
    """Local channel: payment.timing=external, payment.method=cash,
    confirmation.mode=immediate, stock.check_on_commit=True."""

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.availability")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_commit_immediate_confirm(
        self, mock_stock, mock_customer, mock_availability, mock_loyalty, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="immediate",
            payment_timing="external", payment_method="cash",
            check_on_commit=True,
        )
        mock_availability.check.return_value = {"ok": True}
        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": 1}], "data": {}},
            data={"hold_ids": [{"sku": "PAO-001", "hold_id": "hold:1"}]},
        )
        dispatch(order, "on_commit")
        order.transition_status.assert_called_once_with(
            Order.Status.ACCEPTED, actor="auto_confirm",
        )

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    @patch("shopman.shop.services.kds.dispatch")
    def test_confirmed_fulfills_stock_no_payment(
        self, mock_kds_dispatch, mock_stock, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            payment_timing="external", payment_method="cash",
        )
        order = _make_order()
        dispatch(order, "on_accepted")
        mock_stock.fulfill.assert_called_once_with(order)


class TestRemoteChannelScenario:
    """Isolated hooks for channels that initiate payment after confirmation."""

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.services.kds.dispatch")
    def test_confirmed_initiates_payment(self, mock_kds_dispatch, mock_payment, mock_notification, mock_cc):
        mock_cc.for_channel.return_value = _config(
            payment_timing="post_commit", payment_method="pix",
        )
        order = _make_order()
        dispatch(order, "on_accepted")
        mock_payment.initiate.assert_called_once_with(order)

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._dispatch_physical_work")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    def test_paid_fulfills_stock(self, mock_stock, mock_notification, mock_dispatch_work, mock_cc):
        mock_cc.for_channel.return_value = _config(
            payment_timing="post_commit", payment_method="pix",
        )
        order = _make_order(status="accepted")
        dispatch(order, "on_paid")
        mock_stock.fulfill.assert_called_once_with(order)


class TestMarketplaceChannelScenario:
    """Marketplace: payment.timing=external, payment.method=external,
    confirmation.mode=manual, stock.check_on_commit=True."""

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.availability")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_commit_manual_no_auto_action(
        self, mock_stock, mock_customer, mock_availability, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            confirmation_mode="manual",
            payment_timing="external", payment_method="external",
            check_on_commit=True,
        )
        mock_availability.check.return_value = {"ok": True}
        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": 2}], "data": {}},
            data={"hold_ids": [{"sku": "PAO-001", "hold_id": "hold:1"}]},
        )
        dispatch(order, "on_commit")
        mock_stock.hold.assert_called_once_with(order)
        order.transition_status.assert_not_called()

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.payment")
    @patch("shopman.shop.lifecycle.stock")
    @patch("shopman.shop.services.kds.dispatch")
    def test_confirmed_no_payment_no_fulfill(
        self, mock_kds_dispatch, mock_stock, mock_payment, mock_notification, mock_cc,
    ):
        mock_cc.for_channel.return_value = _config(
            payment_timing="external", payment_method="external",
        )
        order = _make_order()
        dispatch(order, "on_accepted")
        mock_payment.initiate.assert_not_called()
        mock_stock.fulfill.assert_not_called()

    @patch("shopman.shop.lifecycle.ChannelConfig")
    @patch("shopman.shop.lifecycle._dispatch_physical_work")
    @patch("shopman.shop.lifecycle.notification")
    @patch("shopman.shop.lifecycle.stock")
    def test_paid_fulfills_stock(self, mock_stock, mock_notification, mock_dispatch_work, mock_cc):
        mock_cc.for_channel.return_value = _config(
            payment_timing="external", payment_method="external",
        )
        order = _make_order(status="accepted")
        dispatch(order, "on_paid")
        mock_stock.fulfill.assert_called_once_with(order)


# ── ChannelConfig integration ──


@pytest.mark.django_db
class TestChannelConfigIntegration:
    """Tests that dispatch() correctly reads the typed ChannelConfig
    cascade (channel ← shop ← defaults).
    """

    def _make_real_channel(self, ref="test-web"):
        from shopman.shop.models import Channel
        return Channel.objects.create(ref=ref, name=f"Test {ref}")

    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_default_config_immediate_confirmation(
        self, mock_stock, mock_customer, mock_loyalty,
    ):
        """Default ChannelConfig has confirmation.mode=immediate → auto-confirms."""
        channel = self._make_real_channel()
        order = MagicMock()
        order.ref = "ORD-CFG-1"
        order.snapshot = {"items": []}
        order.data = {}
        order.channel_ref = channel.ref

        dispatch(order, "on_commit")
        order.transition_status.assert_called_once_with(
            Order.Status.ACCEPTED, actor="auto_confirm",
        )

    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_auto_confirm_uses_timeout_minutes_from_schema(
        self, mock_stock, mock_customer, mock_loyalty,
    ):
        from shopman.shop.models import Shop
        Shop.objects.get_or_create(
            name="Test Shop",
            defaults={"defaults": {"confirmation": {"mode": "auto_confirm", "timeout_minutes": 7}}},
        )
        shop = Shop.load()
        shop.defaults = {"confirmation": {"mode": "auto_confirm", "timeout_minutes": 7}}
        shop.save()

        channel = self._make_real_channel()
        order = MagicMock()
        order.ref = "ORD-CFG-2"
        order.snapshot = {"items": []}
        order.data = {}
        order.channel_ref = channel.ref

        dispatch(order, "on_commit")

        directive = Directive.objects.filter(
            topic="confirmation.timeout", payload__order_ref="ORD-CFG-2",
        ).first()
        assert directive is not None
        from datetime import timedelta  # noqa: I001

        from django.utils import timezone
        delta = directive.available_at - timezone.now()
        assert timedelta(minutes=6) < delta < timedelta(minutes=8)

    @patch("shopman.shop.lifecycle.loyalty")
    @patch("shopman.shop.lifecycle.customer")
    @patch("shopman.shop.lifecycle.stock")
    def test_shop_defaults_manual_no_auto_action(
        self, mock_stock, mock_customer, mock_loyalty,
    ):
        from shopman.shop.models import Shop
        Shop.objects.get_or_create(
            name="Test Shop",
            defaults={"defaults": {"confirmation": {"mode": "manual"}}},
        )
        shop = Shop.load()
        shop.defaults = {"confirmation": {"mode": "manual"}}
        shop.save()

        channel = self._make_real_channel()
        order = MagicMock()
        order.ref = "ORD-CFG-4"
        order.snapshot = {"items": []}
        order.data = {}
        order.channel_ref = channel.ref

        dispatch(order, "on_commit")
        order.transition_status.assert_not_called()


class TestStaleNewAlertHandler:
    """Handler que disparar OperatorAlert('stale_new_order') para pedidos manuais esquecidos."""

    @pytest.mark.django_db
    def test_schedules_directive_when_manual_mode_has_stale_minutes(self):
        from shopman.orderman.models import Directive

        mock_cfg = MagicMock()
        mock_cfg.for_channel.return_value = _config(
            confirmation_mode="manual", confirmation_stale_new_alert_minutes=30,
        )
        with patch("shopman.shop.lifecycle.ChannelConfig", mock_cfg), \
             patch("shopman.shop.lifecycle.notification"), \
             patch("shopman.shop.lifecycle.loyalty"), \
             patch("shopman.shop.lifecycle.customer"), \
             patch("shopman.shop.lifecycle.stock"):
            order = _make_order()
            dispatch(order, "on_commit")

        directive = Directive.objects.filter(topic="order.stale_new_alert").first()
        assert directive is not None
        assert directive.payload["order_ref"] == "ORD-001"

    @pytest.mark.django_db
    def test_does_not_schedule_when_stale_minutes_is_zero(self):
        from shopman.orderman.models import Directive

        mock_cfg = MagicMock()
        mock_cfg.for_channel.return_value = _config(
            confirmation_mode="manual", confirmation_stale_new_alert_minutes=0,
        )
        with patch("shopman.shop.lifecycle.ChannelConfig", mock_cfg), \
             patch("shopman.shop.lifecycle.notification"), \
             patch("shopman.shop.lifecycle.loyalty"), \
             patch("shopman.shop.lifecycle.customer"), \
             patch("shopman.shop.lifecycle.stock"):
            order = _make_order()
            dispatch(order, "on_commit")

        assert not Directive.objects.filter(topic="order.stale_new_alert").exists()

    @pytest.mark.django_db
    def test_handler_creates_alert_when_order_still_new(self):
        from datetime import timedelta

        from django.utils import timezone
        from shopman.orderman.models import Directive, Order

        from shopman.backstage.models import OperatorAlert
        from shopman.shop.handlers.confirmation import StaleNewOrderAlertHandler
        from shopman.shop.models import Channel

        Channel.objects.get_or_create(ref="ifood", defaults={"name": "iFood"})
        order = Order.objects.create(
            ref="ORD-STALE-1", channel_ref="ifood", status="new",
            total_q=1000, handle_type="ifood", handle_ref="X",
            data={},
        )
        past = timezone.now() - timedelta(minutes=1)
        directive = Directive.objects.create(
            topic="order.stale_new_alert",
            payload={"order_ref": order.ref, "alert_at": past.isoformat()},
            available_at=past,
        )
        StaleNewOrderAlertHandler().handle(message=directive, ctx={})

        alert = OperatorAlert.objects.filter(type="stale_new_order", order_ref=order.ref).first()
        assert alert is not None
        # Note: directive.status is managed by the directive processor (orderman),
        # not by the handler itself. Direct invocation leaves status unchanged.

    @pytest.mark.django_db
    def test_handler_noops_when_order_already_resolved(self):
        from datetime import timedelta

        from django.utils import timezone
        from shopman.orderman.models import Directive, Order

        from shopman.backstage.models import OperatorAlert
        from shopman.shop.handlers.confirmation import StaleNewOrderAlertHandler
        from shopman.shop.models import Channel

        Channel.objects.get_or_create(ref="ifood", defaults={"name": "iFood"})
        order = Order.objects.create(
            ref="ORD-STALE-2", channel_ref="ifood", status="accepted",
            total_q=1000, handle_type="ifood", handle_ref="Y",
            data={},
        )
        past = timezone.now() - timedelta(minutes=1)
        directive = Directive.objects.create(
            topic="order.stale_new_alert",
            payload={"order_ref": order.ref, "alert_at": past.isoformat()},
            available_at=past,
        )
        StaleNewOrderAlertHandler().handle(message=directive, ctx={})

        assert not OperatorAlert.objects.filter(order_ref=order.ref).exists()
        # directive.status managed by processor, not handler — no status assertion here
