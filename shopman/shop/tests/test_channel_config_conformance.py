"""
ChannelConfig conformance tests — verifica que o runtime obedece a config.

Um teste por aspecto configurável. Cada teste patches os services relevantes
e verifica que dispatch() chama (ou não) o serviço esperado conforme a config.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError

from shopman.shop.config import ChannelConfig


@pytest.fixture(autouse=True)
def _isolate_marker_for_config_routing_tests():
    # These are MagicMock routing tests. Persistence is covered by the real-DB
    # lifecycle phase durability/recovery suites, never by a mock order.
    with patch("shopman.shop.lifecycle._mark_phase_complete"):
        yield


# ── fixture helpers ──


def _make_order(**overrides):
    order = MagicMock()
    order.ref = overrides.get("ref", "ORD-CONF-001")
    order.total_q = overrides.get("total_q", 5000)
    order.status = overrides.get("status", "new")
    order.channel_ref = overrides.get("channel_ref", "web")
    order.data = overrides.get("data", {})
    order.snapshot = overrides.get("snapshot", {"items": []})
    # Sem sessão, sem ticket: o "cozinha já toda no Pronto?" do preparo responde não sem ir ao banco.
    order.session_key = overrides.get("session_key", "")
    order.can_transition_to.return_value = True
    return order


def _config(**kwargs) -> ChannelConfig:
    """Build a ChannelConfig from flat kwargs, e.g. confirmation_mode='immediate'."""
    c = ChannelConfig()
    for key, value in kwargs.items():
        aspect, _, field = key.partition("_")
        obj = getattr(c, aspect)
        setattr(obj, field, value)
    return c


#: A régua da fila (#2730). Lê as reservas do pedido no banco; com pedido de
#: mentira, o teste que afirma o que o commit faz com a cobrança diz a resposta.
CHARGE_WAITS_FOR_THE_QUEUE = "shopman.shop.policies.waitlist_charge.charge_waits_for_the_queue"


def _patch_config(cfg: ChannelConfig):
    """Patch ChannelConfig.for_channel to return cfg."""
    return patch("shopman.shop.lifecycle.ChannelConfig.for_channel", return_value=cfg)


# ── Aspect 1: Confirmation ──


class TestConfirmationConformance:
    def test_immediate_auto_confirms_on_commit(self):
        """confirmation.mode='immediate' → order.transition_status('accepted') on commit."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.confirmation.mode = "immediate"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        dispatch(order, "on_commit")

        order.transition_status.assert_called_with("accepted", actor="auto_confirm")

    @patch(CHARGE_WAITS_FOR_THE_QUEUE, new=lambda order: False)
    def test_immediate_waits_for_upfront_payment(self):
        """Digital payment cannot be auto-confirmed before capture."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order(data={"payment": {"method": "pix", "status": "pending"}})
        cfg = _config()
        cfg.confirmation.mode = "immediate"
        cfg.payment.method = "pix"
        cfg.payment.timing = "at_commit"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.payment.initiate") as mock_init:
                            with patch("shopman.shop.lifecycle.notification.send") as mock_send:
                                with patch("shopman.shop.lifecycle._create_alert") as mock_alert:
                                    dispatch(order, "on_commit")

        mock_init.assert_called_once_with(order)
        order.transition_status.assert_not_called()
        # Sem dinheiro, nada a aceitar: o alerta nasce no pagamento (DEV-2026-091).
        mock_alert.assert_not_called()
        mock_send.assert_called_once_with(order, "order_received")

    def test_manual_does_not_auto_confirm(self):
        """confirmation.mode='manual' → no auto-confirm, operator must confirm."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.confirmation.mode = "manual"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.notification.send"):
                            dispatch(order, "on_commit")

        order.transition_status.assert_not_called()

    def test_auto_confirm_creates_confirmation_timeout_directive(self, db):
        """confirmation.mode='auto_confirm' → Directive com topic=confirmation.timeout."""
        from shopman.orderman.models import Directive

        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.confirmation.mode = "auto_confirm"
        cfg.confirmation.timeout_minutes = 5

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        dispatch(order, "on_commit")

        order.transition_status.assert_not_called()
        assert Directive.objects.filter(topic="confirmation.timeout").exists()


# ── Aspect 2: Payment ──


class TestPaymentConformance:
    def test_external_timing_skips_initiate(self):
        """payment.timing='external' → payment.initiate NOT called on commit."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.payment.timing = "external"
        cfg.payment.method = "external"
        cfg.confirmation.mode = "manual"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.notification.send"):
                            with patch("shopman.shop.lifecycle.payment.initiate") as mock_init:
                                dispatch(order, "on_commit")

        mock_init.assert_not_called()

    @patch(CHARGE_WAITS_FOR_THE_QUEUE, new=lambda order: False)
    def test_at_commit_timing_initiates_on_commit(self):
        """payment.timing='at_commit' → payment.initiate called on commit."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.payment.timing = "at_commit"
        cfg.payment.method = "pix"
        cfg.confirmation.mode = "manual"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.notification.send"):
                            with patch("shopman.shop.lifecycle.payment.initiate") as mock_init:
                                dispatch(order, "on_commit")

        mock_init.assert_called_once_with(order)

    def test_post_commit_initiates_on_accepted(self):
        """payment.timing='post_commit' → payment.initiate on confirmed, not on commit."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order(status="accepted")
        cfg = _config()
        cfg.payment.timing = "post_commit"
        cfg.payment.method = "pix"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.payment.initiate") as mock_init:
                with patch("shopman.shop.lifecycle.stock.fulfill"):
                    with patch("shopman.shop.lifecycle.notification.send"):
                        with patch("shopman.shop.services.kds.dispatch"):
                            dispatch(order, "on_accepted")

        mock_init.assert_called_once_with(order)


# ── Aspect 3: Fulfillment ──


class TestFulfillmentConformance:
    def test_at_commit_creates_fulfillment_on_commit(self):
        """fulfillment.timing='at_commit' → fulfillment.create called on commit."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.fulfillment.timing = "at_commit"
        cfg.confirmation.mode = "manual"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.notification.send"):
                            with patch("shopman.shop.lifecycle.fulfillment.create") as mock_create:
                                dispatch(order, "on_commit")

        mock_create.assert_called_once_with(order)

    def test_post_commit_creates_fulfillment_on_ready(self):
        """fulfillment.timing='post_commit' → fulfillment.create on ready, not commit."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order(status="ready")
        cfg = _config()
        cfg.fulfillment.timing = "post_commit"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.fulfillment.create") as mock_create:
                with patch("shopman.shop.lifecycle.notification.send"):
                    dispatch(order, "on_ready")

        mock_create.assert_called_once_with(order)

    def test_external_timing_skips_fulfillment_create(self):
        """fulfillment.timing='external' → fulfillment.create NOT called on commit or ready."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.fulfillment.timing = "external"
        cfg.confirmation.mode = "manual"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.notification.send"):
                            with patch("shopman.shop.lifecycle.fulfillment.create") as mock_create:
                                dispatch(order, "on_commit")

        mock_create.assert_not_called()


# ── Aspect 4: Stock ──


class TestStockConformance:
    def test_check_on_commit_false_skips_availability(self):
        """stock.check_on_commit=False → availability.decide NOT called on commit."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order()
        cfg = _config()
        cfg.stock.check_on_commit = False
        cfg.confirmation.mode = "manual"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.notification.send"):
                            with patch("shopman.shop.lifecycle.availability.decide") as mock_decide:
                                dispatch(order, "on_commit")

        mock_decide.assert_not_called()

    def test_check_on_commit_true_checks_each_item(self):
        """stock.check_on_commit=True → availability.decide called for each snapshot item."""
        from decimal import Decimal

        from shopman.shop.lifecycle import dispatch

        order = _make_order(
            snapshot={"items": [{"sku": "PAIN-AU-CHOCOLAT", "qty": 2}]},
        )
        order.data = {}
        cfg = _config()
        cfg.stock.check_on_commit = True
        cfg.confirmation.mode = "manual"

        _avail_ok = {
            "approved": True,
            "sku": "PAIN-AU-CHOCOLAT",
            "requested_qty": Decimal("2"),
            "available_qty": None,
            "orderable_ceiling": None,
            "is_tracked": False,
            "reason_code": None,
            "is_paused": False,
            "is_planned": False,
            "target_date": None,
            "failed_sku": None,
            "source": "stock.promise_decision",
        }

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.customer.ensure"):
                with patch("shopman.shop.lifecycle.stock.hold"):
                    with patch("shopman.shop.lifecycle.loyalty.redeem"):
                        with patch("shopman.shop.lifecycle.notification.send"):
                            with patch(
                                "shopman.shop.lifecycle.availability.decide", return_value=_avail_ok
                            ) as mock_decide:
                                dispatch(order, "on_commit")

        mock_decide.assert_called_once_with("PAIN-AU-CHOCOLAT", 2, channel_ref="web", target_date=None)

    def test_lot_gates_default_to_the_safe_side(self):
        """Sem declaração, canal NÃO vende não conforme e não tem margem extra."""
        from shopman.shop.config import ChannelConfig

        cfg = ChannelConfig.from_dict({})
        assert cfg.stock.sells_nonconforming is False
        assert cfg.stock.expiry_margin_days == 0

    def test_lot_gates_parse_from_channel_config(self):
        from shopman.shop.config import ChannelConfig

        cfg = ChannelConfig.from_dict(
            {"stock": {"sells_nonconforming": True, "expiry_margin_days": 3}},
        )
        assert cfg.stock.sells_nonconforming is True
        assert cfg.stock.expiry_margin_days == 3
        cfg.validate()

    def test_lot_gates_reject_invalid_values(self):
        import pytest

        from shopman.shop.config import ChannelConfig

        cfg = ChannelConfig.from_dict({"stock": {"sells_nonconforming": "sim"}})
        with pytest.raises(ValueError, match="sells_nonconforming"):
            cfg.validate()

        cfg = ChannelConfig.from_dict({"stock": {"expiry_margin_days": -1}})
        with pytest.raises(ValueError, match="expiry_margin_days"):
            cfg.validate()

    def test_lot_gates_project_into_channel_scope(self):
        """O adapter projeta os gates do canal — é daqui que TODO leitor parte."""
        from unittest.mock import patch as _patch

        from shopman.shop.adapters import stock as stock_adapter
        from shopman.shop.config import ChannelConfig

        cfg = ChannelConfig.from_dict(
            {"stock": {"sells_nonconforming": True, "expiry_margin_days": 2}},
        )
        with _patch.object(ChannelConfig, "for_channel", return_value=cfg):
            scope = stock_adapter.get_channel_scope(settings.SHOPMAN_POS_CHANNEL_REF)

        assert scope["sells_nonconforming"] is True
        assert scope["allowed_quality_grade_refs"] is None
        assert scope["expiry_margin_days"] == 2

        full_quality = ChannelConfig.from_dict({"stock": {"sells_nonconforming": False}})
        with _patch.object(ChannelConfig, "for_channel", return_value=full_quality):
            scope = stock_adapter.get_channel_scope("web")
        assert scope["allowed_quality_grade_refs"] == ["excellent", "standard"]

    def test_remote_lot_grade_gate_cannot_be_relaxed_by_channel_override(self):
        """Remote never exposes markdown stock, even with stale/mistaken config."""
        from unittest.mock import patch as _patch

        from shopman.shop.adapters import stock as stock_adapter
        from shopman.shop.config import ChannelConfig

        unsafe_remote = ChannelConfig.from_dict(
            {"stock": {"sells_nonconforming": True}},
        )
        with _patch.object(ChannelConfig, "for_channel", return_value=unsafe_remote):
            scope = stock_adapter.get_channel_scope("web")

        assert scope["sells_nonconforming"] is False
        assert scope["allowed_quality_grade_refs"] == ["excellent", "standard"]


# ── Aspect 5: Notifications ──


class TestNotificationsConformance:
    def test_notifications_sent_on_accepted(self):
        """notification.send('order_accepted') called when order is confirmed."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order(status="accepted")
        cfg = _config()
        cfg.payment.timing = "external"
        cfg.payment.method = "external"

        with _patch_config(cfg):
            with patch("shopman.shop.lifecycle.stock.fulfill"):
                with patch("shopman.shop.lifecycle.notification.send") as mock_notify:
                    with patch("shopman.shop.services.kds.dispatch"):
                        dispatch(order, "on_accepted")

        mock_notify.assert_called_with(order, "order_accepted")

    def test_notifications_sent_on_cancelled(self):
        """notification.send('order_cancelled') called on cancellation."""
        from shopman.shop.lifecycle import dispatch

        order = _make_order(status="cancelled")
        cfg = _config()

        with _patch_config(cfg):
            with patch("shopman.shop.services.kds.cancel_tickets"):
                with patch("shopman.shop.lifecycle.stock.release"):
                    with patch("shopman.shop.lifecycle.payment.refund"):
                        with patch("shopman.shop.lifecycle.loyalty.revoke"):
                            with patch("shopman.shop.lifecycle.notification.send") as mock_notify:
                                dispatch(order, "on_cancelled")

        mock_notify.assert_called_with(
            order, "order_cancelled", status_note="Sentimos muito pelo imprevisto.", reason_key="other",
        )


# ── Aspect 6: Pricing ──


class TestPricingConformance:
    def test_pricing_policy_reflected_in_config(self):
        """pricing.policy is accessible and has expected values."""
        cfg = ChannelConfig()
        assert cfg.pricing.policy == "internal"

        cfg.pricing.policy = "external"
        assert cfg.pricing.policy == "external"

    def test_pricing_policy_validates(self):
        """pricing.policy rejects invalid values."""
        cfg = ChannelConfig()
        cfg.pricing.policy = "invalid"
        with pytest.raises(ValueError, match="pricing.policy"):
            cfg.validate()


# ── Aspect 2b: métodos de pagamento declaráveis ──


class TestPaymentMethodConformance:
    @pytest.mark.parametrize(
        "method",
        ["cash", "pix", "card", "link", "credit", "debit", "account", "external"],
    )
    def test_channel_declares_every_method_the_system_knows(self, method):
        """Link, crédito, débito e conta na casa existem no PDV: o canal pode declará-los."""
        cfg = ChannelConfig.from_dict({"payment": {"method": [method], "timing": "external"}})
        cfg.validate()
        assert cfg.payment.available_methods == [method]

    @pytest.mark.parametrize("method", ["mixed", "boleto", ""])
    def test_channel_rejects_unknown_or_composite_method(self, method):
        cfg = ChannelConfig.from_dict({"payment": {"method": [method], "timing": "external"}})
        with pytest.raises(ValueError, match="payment.method inválido"):
            cfg.validate()


# ── Aspect 7: Editing ──


class TestEditingConformance:
    def test_editing_policy_defaults_open(self):
        """editing.policy defaults to 'open'."""
        cfg = ChannelConfig()
        assert cfg.editing.policy == "open"

    def test_editing_policy_validates(self):
        """editing.policy rejects invalid values."""
        cfg = ChannelConfig()
        cfg.editing.policy = "unknown"
        with pytest.raises(ValueError, match="editing.policy"):
            cfg.validate()


# ── Aspect 9: Display (rotação de páginas do menuboard) ──


class TestDisplayRotationConformance:
    def test_defaults_are_off(self):
        cfg = ChannelConfig()
        assert cfg.display.rotate_seconds == 0
        assert cfg.display.items_per_page == 0
        cfg.validate()  # ambos 0 = rotação desligada, combinação válida

    def test_rotation_on_validates(self):
        cfg = ChannelConfig()
        cfg.display.rotate_seconds = 10
        cfg.display.items_per_page = 12
        cfg.validate()

    def test_rejects_negative_or_non_int(self):
        for field, value in (
            ("rotate_seconds", -1),
            ("rotate_seconds", "10"),
            ("rotate_seconds", True),
            ("items_per_page", -1),
            ("items_per_page", "12"),
            ("items_per_page", True),
        ):
            cfg = ChannelConfig()
            cfg.display.rotate_seconds = 10
            cfg.display.items_per_page = 12
            setattr(cfg.display, field, value)
            with pytest.raises(ValueError, match=f"display.{field}"):
                cfg.validate()

    def test_rejects_strobe_cadence(self):
        """Abaixo de 5s ninguém lê a página: a TV viraria estroboscópio."""
        cfg = ChannelConfig()
        cfg.display.rotate_seconds = 3
        cfg.display.items_per_page = 12
        with pytest.raises(ValueError, match="display.rotate_seconds deve ser >= 5"):
            cfg.validate()

    def test_rejects_one_without_the_other(self):
        """Rotação sem teto não tem página para trocar; teto sem rotação esconde."""
        cfg = ChannelConfig()
        cfg.display.rotate_seconds = 10
        with pytest.raises(ValueError, match="andam juntos"):
            cfg.validate()

        cfg = ChannelConfig()
        cfg.display.items_per_page = 12
        with pytest.raises(ValueError, match="andam juntos"):
            cfg.validate()


# ── Aspect 8: Rules ──


class TestRulesConformance:
    def test_rules_defaults(self):
        """Modifiers/validators default to None (run all). Checks default to [] (opt-in)."""
        cfg = ChannelConfig()
        assert cfg.rules.validators is None
        assert cfg.rules.modifiers is None
        assert cfg.rules.checks == []

    def test_rules_survive_cascade(self):
        """Rules set at channel level survive from_dict round-trip."""
        raw = ChannelConfig().to_dict()
        raw["rules"]["validators"] = ["min_order_value"]
        cfg = ChannelConfig.from_dict(raw)
        assert "min_order_value" in cfg.rules.validators


# ── Cascade correctness ──


class TestCascadeConformance:
    def test_channel_overrides_defaults(self):
        """Channel-level config overrides defaults via cascade."""
        from shopman.shop.config import deep_merge

        base = ChannelConfig().to_dict()
        override = {"confirmation": {"mode": "manual"}}
        merged = deep_merge(base, override)
        cfg = ChannelConfig.from_dict(merged)
        assert cfg.confirmation.mode == "manual"

    def test_deep_merge_does_not_wipe_sibling_fields(self):
        """Overriding one field in an aspect preserves sibling fields."""
        from shopman.shop.config import deep_merge

        base = ChannelConfig().to_dict()
        override = {"payment": {"method": "pix"}}
        merged = deep_merge(base, override)
        cfg = ChannelConfig.from_dict(merged)
        assert cfg.payment.method == "pix"
        assert cfg.payment.timing == "post_commit"  # sibling preserved


@pytest.mark.django_db
class TestResolvedConfigValidation:
    def test_for_channel_ref_requires_a_materialized_database_row(self):
        from shopman.shop.config import InstanceConfigurationError

        with pytest.raises(InstanceConfigurationError, match="not materialized in the database"):
            ChannelConfig.for_channel("missing")

    def test_for_channel_rejects_invalid_channel_config(self):
        """Runtime config resolution fails early instead of silently no-oping."""
        from shopman.shop.models import Channel

        channel = Channel.objects.create(
            ref="bad-payment",
            name="Bad Payment",
            config={"payment": {"method": "crypto"}},
        )

        with pytest.raises(ValueError, match="payment.method"):
            ChannelConfig.for_channel(channel)

    def test_channel_model_clean_rejects_invalid_config(self):
        from shopman.shop.models import Channel

        channel = Channel(
            ref="bad-stock",
            name="Bad Stock",
            config={"stock": {"safety_margin": -1}},
        )

        with pytest.raises(ValidationError) as exc_info:
            channel.full_clean()

        assert "config" in exc_info.value.message_dict

    def test_shop_model_clean_rejects_invalid_defaults(self):
        from shopman.shop.models import Shop

        shop = Shop(name="Bad Defaults", defaults={"confirmation": {"mode": "maybe"}})

        with pytest.raises(ValidationError) as exc_info:
            shop.full_clean()

        assert "defaults" in exc_info.value.message_dict
