"""
Tests for shopman.services — each service testable in isolation.

Uses mocking for Core services and adapters to ensure isolation.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from shopman.orderman.models import Directive

from shopman.shop.tests.fiscal_document_support import note_like_mirror

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

# ── helpers ──


def _make_order(**overrides):
    """Create a mock Order object."""
    order = MagicMock()
    order.ref = overrides.get("ref", "ORD-001")
    order.total_q = overrides.get("total_q", 5000)
    order.status = overrides.get("status", "new")
    order.handle_type = overrides.get("handle_type", "")
    order.handle_ref = overrides.get("handle_ref", "")
    order.data = overrides.get("data", {})
    order.snapshot = overrides.get("snapshot", {"items": [], "data": {}})

    channel = MagicMock()
    channel.ref = overrides.get("channel_ref", "web")
    channel.name = "Web"
    channel.config = overrides.get("channel_config", {})
    order.channel_ref = channel.ref

    # items manager
    items_qs = MagicMock()
    items_list = overrides.get("items_list", [])
    items_qs.all.return_value = items_list
    items_qs.__iter__ = lambda self: iter(items_list)
    items_qs.count.return_value = len(items_list)
    order.items = items_qs

    return order


def _make_item(sku="PAO-001", name="Pão Francês", qty=5, unit_price_q=100, line_total_q=500, meta=None):
    item = MagicMock()
    item.sku = sku
    item.name = name
    item.qty = Decimal(str(qty))
    item.unit_price_q = unit_price_q
    item.line_total_q = line_total_q
    item.meta = meta or {}
    return item


# ══════════════════════════════════════════════════════════════════════
# services/availability.py
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.django_db
class TestAvailabilityListingMembership:
    """`availability.check` honors per-channel listing membership.

    The check fails with `error_code=not_in_listing` when a SKU is not in
    the listing of the channel that's asking — even if Stockman has stock.
    """

    def _make_channel(self, ref="ifood"):
        """Channel.ref == Listing.ref by convention."""
        from shopman.shop.models import Channel
        return Channel.objects.create(
            ref=ref,
            name=ref.upper(),
        )

    def _make_product(self, sku="PAO-001", paused=False):
        from shopman.offerman.models import Product
        return Product.objects.create(
            sku=sku,
            name=sku,
            base_price_q=500,
            is_published=not paused,
            is_sellable=not paused,
        )

    def _make_listing(self, ref):
        """Create a listing with ref matching a channel ref (convention: listing.ref == channel.ref)."""
        from shopman.offerman.models import Listing
        return Listing.objects.create(
            ref=ref, name=ref, is_active=True, priority=10,
        )

    def _publish(self, listing, product, *, published=True, available=True):
        from shopman.offerman.models import ListingItem
        return ListingItem.objects.create(
            listing=listing,
            product=product,
            price_q=500,
            is_published=published,
            is_sellable=available,
        )

    def test_rejects_sku_absent_from_channel_listing(self):
        """Product exists, has stock, but is NOT in the channel's listing → reject."""
        from shopman.shop.services import availability

        self._make_channel(ref="ifood")
        self._make_product(sku="PAO-001")
        # listing.ref == channel.ref by convention; exists but no ListingItem for this product
        self._make_listing("ifood")

        result = availability.check("PAO-001", Decimal("1"), channel_ref="ifood")

        assert result["ok"] is False
        assert result["error_code"] == "not_in_listing"
        assert result["available_qty"] == Decimal("0")

    def test_hidden_listing_item_still_passes_checkout_gate_if_sellable(self):
        """Publication controls listing visibility, not direct purchase eligibility."""
        from shopman.shop.services import availability

        self._make_channel(ref="ifood")
        product = self._make_product(sku="PAO-001")
        listing = self._make_listing("ifood")
        self._publish(listing, product, published=False, available=True)

        result = availability.check("PAO-001", Decimal("1"), channel_ref="ifood")

        assert result["ok"] is True
        assert result.get("error_code") is None

    def test_paused_listing_item_rejects_as_paused(self):
        """Strategic sellability in Offerman can pause a SKU even if it is listed."""
        from shopman.shop.services import availability

        self._make_channel(ref="ifood")
        product = self._make_product(sku="PAO-001")
        listing = self._make_listing("ifood")
        self._publish(listing, product, published=True, available=False)

        result = availability.check("PAO-001", Decimal("1"), channel_ref="ifood")

        assert result["ok"] is False
        assert result["error_code"] == "paused"
        assert result["is_paused"] is True

    def test_passes_when_published_in_channel_listing(self):
        """ListingItem published+available → check proceeds to Stockman layer.

        Without seeded Quants the SKU is treated as `untracked` (ok=True),
        which is the documented behavior — what we're proving here is that
        the listing gate did NOT veto the call.
        """
        from shopman.shop.services import availability

        self._make_channel(ref="ifood")
        product = self._make_product(sku="PAO-001")
        listing = self._make_listing("ifood")
        self._publish(listing, product, published=True, available=True)

        result = availability.check("PAO-001", Decimal("1"), channel_ref="ifood")

        assert result["ok"] is True
        assert result.get("error_code") is None

    def test_skips_listing_check_when_channel_has_no_listing(self):
        """Channels without a Listing configured skip the listing gate."""
        from shopman.shop.services import availability

        self._make_channel(ref="pos-internal")
        self._make_product(sku="PAO-001")
        # No Listing with ref="pos-internal" exists → gate skipped

        result = availability.check("PAO-001", Decimal("1"), channel_ref="pos-internal")

        assert result["ok"] is True
        assert result.get("error_code") is None

    def test_min_qty_field_is_no_longer_enforced(self):
        """``ListingItem.min_qty`` persists as a model field but is NOT a gate
        (AVAILABILITY-PLAN §10 — ``below_min_qty`` extirpated as YAGNI).
        Tiny qty on a listing with high min_qty must pass the listing gate."""
        from shopman.offerman.models import ListingItem

        from shopman.shop.services import availability

        self._make_channel(ref="ifood")
        product = self._make_product(sku="PAO-001")
        listing = self._make_listing("ifood")
        ListingItem.objects.create(
            listing=listing,
            product=product,
            price_q=500,
            is_published=True,
            is_sellable=True,
            min_qty=Decimal("24"),
        )

        result = availability.check("PAO-001", Decimal("1"), channel_ref="ifood")

        assert result.get("error_code") != "below_min_qty"

    @patch("shopman.shop.services.availability.get_adapter")
    def test_check_forwards_target_date_to_stock_adapter(self, mock_get_adapter):
        from shopman.shop.services import availability

        future_date = date.today() + timedelta(days=2)
        stock_adapter = MagicMock()
        stock_adapter.get_channel_scope.return_value = {
            "safety_margin": 0,
            "allowed_positions": None,
        }
        stock_adapter.get_availability.return_value = {
            "total_promisable": Decimal("5"),
            "is_paused": False,
            "is_planned": True,
            "breakdown": {},
            "is_tracked": True,
            "positions": [{"position_ref": "vitrine"}],
        }
        catalog_adapter = MagicMock()
        catalog_adapter.listing_exists.return_value = False
        mock_get_adapter.side_effect = lambda name: (
            stock_adapter if name == "stock" else catalog_adapter
        )

        with patch("shopman.shop.services.availability._expand_if_bundle", return_value=None):
            result = availability.check(
                "PAO-001",
                Decimal("1"),
                channel_ref="ifood",
                target_date=future_date,
            )

        assert result["ok"] is True
        assert result["target_date"] == future_date
        stock_adapter.get_availability.assert_called_once_with(
            "PAO-001",
            target_date=future_date,
            safety_margin=0,
            allowed_positions=None,
            excluded_positions=None,
            # Gates de lote (C2) viajam com o scope; ausentes no scope, os
            # defaults são permissivos (o canal é quem restringe). A margem de
            # validade é a do ALVO: canal sem margem (0) mais um dia, porque a
            # data lida é futura e a sobra de hoje não lastreia encomenda
            # (``policies/promise_expiry_margin``, #2693).
            expiry_margin_days=1,
            include_nonconforming=True,
            allowed_quality_grade_refs=None,
        )

    @pytest.mark.channels("ifood")
    @patch("shopman.stockman.services.availability.decision_from_availability")
    @patch("shopman.shop.services.availability.get_adapter")
    def test_check_reuses_loaded_availability_for_stockman_decision(
        self, mock_get_adapter, mock_decision
    ):
        from shopman.stockman.protocols.sku import PromiseDecision

        from shopman.shop.services import availability

        stock_adapter = SimpleNamespace(
            get_channel_scope=MagicMock(return_value={
                "safety_margin": 0,
                "allowed_positions": None,
                "excluded_positions": None,
            }),
            get_availability=MagicMock(return_value={
                "total_promisable": Decimal("5"),
                "availability_policy": "stock_only",
                "is_paused": False,
                "is_planned": False,
                "is_tracked": True,
                "available": Decimal("5"),
                "expected": Decimal("5"),
                "planned": Decimal("0"),
                "positions": [{"position_ref": "vitrine"}],
            }),
        )
        mock_decision.return_value = PromiseDecision(
            approved=True,
            sku="PAO-001",
            requested_qty=Decimal("1"),
            available_qty=Decimal("5"),
            available=Decimal("5"),
            expected=Decimal("5"),
            orderable_ceiling=Decimal("5"),
            is_tracked=True,
            reason_code=None,
            is_paused=False,
            is_planned=False,
            target_date=None,
        )
        catalog_adapter = MagicMock()
        catalog_adapter.listing_exists.return_value = False
        mock_get_adapter.side_effect = lambda name: (
            stock_adapter if name == "stock" else catalog_adapter
        )

        with patch("shopman.shop.services.availability._expand_if_bundle", return_value=None):
            result = availability.check("PAO-001", Decimal("1"), channel_ref="ifood")

        assert result["ok"] is True
        mock_decision.assert_called_once()

    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability._sku_in_channel_listing", return_value=True)
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability.check")
    def test_reserve_simple_success_uses_hold_as_authoritative_write(
        self,
        mock_check,
        _mock_expand,
        _mock_listing,
        mock_get_adapter,
    ):
        from shopman.shop.services import availability

        stock_adapter = SimpleNamespace(
            create_hold=MagicMock(return_value={
                "success": True,
                "hold_id": "hold:cart-fast",
                "error_code": None,
            }),
        )
        mock_get_adapter.return_value = stock_adapter

        result = availability.reserve(
            "PAO-001",
            Decimal("1"),
            session_key="sess-fast",
            channel_ref="web",
        )

        assert result["ok"] is True
        assert result["hold_ids"] == ["hold:cart-fast"]
        mock_check.assert_not_called()
        stock_adapter.create_hold.assert_called_once()


# ══════════════════════════════════════════════════════════════════════
# services/stock.py
# ══════════════════════════════════════════════════════════════════════


class TestStockService:

    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_hold_simple_items_creates_hold(
        self, mock_get_adapter, mock_load,
    ):
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        adapter.create_hold.return_value = {"success": True, "hold_id": "hold:1"}
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {}  # no session holds to adopt

        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": "5"}], "data": {}},
        )

        hold(order)

        adapter.create_hold.assert_called_once()
        assert order.data["hold_ids"][0]["hold_id"] == "hold:1"
        order.save.assert_called()

    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_hold_expands_bundles(self, mock_get_adapter, mock_load):
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.return_value = [
            {"sku": "COMP-A", "qty": Decimal("2")},
            {"sku": "COMP-B", "qty": Decimal("3")},
        ]
        adapter.create_hold.side_effect = [
            {"success": True, "hold_id": "hold:1"},
            {"success": True, "hold_id": "hold:2"},
        ]
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {}

        order = _make_order(
            snapshot={"items": [{"sku": "BUNDLE-1", "qty": "1"}], "data": {}},
        )

        hold(order)

        assert adapter.create_hold.call_count == 2
        assert len(order.data["hold_ids"]) == 2

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_hold_adopts_session_holds(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        mock_get_adapter.return_value = adapter
        # Session has one hold of exactly the required qty — fully satisfies.
        mock_load.return_value = {"PAO-001": [("hold:42", Decimal("5"))]}

        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": "5"}], "data": {}},
        )
        order.session_key = "sess-1"

        hold(order)

        # Adopted, not freshly created
        adapter.create_hold.assert_not_called()
        mock_retag.assert_called_once_with("hold:42", order.ref, target_date=None)
        assert order.data["hold_ids"][0]["hold_id"] == "hold:42"

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_hold_adopts_multiple_session_holds_summing_qty(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        """Two holds of qty=2 each should both be adopted to cover qty=4."""
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {
            "PAO-001": [
                ("hold:10", Decimal("2")),
                ("hold:11", Decimal("2")),
            ],
        }

        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": "4"}], "data": {}},
        )
        order.session_key = "sess-1"

        hold(order)

        adapter.create_hold.assert_not_called()
        assert mock_retag.call_count == 2
        hold_entries = order.data["hold_ids"]
        assert len(hold_entries) == 2
        assert {e["hold_id"] for e in hold_entries} == {"hold:10", "hold:11"}
        assert sum(Decimal(str(e["qty"])) for e in hold_entries) == Decimal("4")

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_hold_adopts_session_holds_and_creates_fresh_for_remainder(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        """Session covers qty=2, required=5 → adopt 2 + create 3 fresh."""
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        adapter.create_hold.return_value = {"success": True, "hold_id": "hold:21"}
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {
            "PAO-001": [("hold:20", Decimal("2"))],
        }

        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": "5"}], "data": {}},
        )
        order.session_key = "sess-1"

        hold(order)

        adapter.create_hold.assert_called_once()
        # Fresh hold is for remainder = 5 - 2 = 3
        call_kwargs = adapter.create_hold.call_args.kwargs
        assert call_kwargs["qty"] == Decimal("3")

        hold_entries = order.data["hold_ids"]
        assert len(hold_entries) == 2

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_hold_future_order_skips_same_day_session_holds(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        adapter.create_hold.return_value = {"success": True, "hold_id": "hold:future"}
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {"PAO-001": [("hold:today", Decimal("5"))]}

        future_date = date.today() + timedelta(days=3)
        order = _make_order(
            snapshot={"items": [{"sku": "PAO-001", "qty": "5"}], "data": {}},
            data={"delivery_date": future_date.isoformat()},
        )
        order.session_key = "sess-1"

        hold(order)

        mock_retag.assert_not_called()
        adapter.create_hold.assert_called_once()
        assert adapter.create_hold.call_args.kwargs["target_date"] == future_date
        adapter.release_holds.assert_called_once_with(["hold:today"])
    @patch("shopman.shop.services.stock.get_adapter")
    def test_fulfill_calls_adapter(self, mock_get_adapter):
        from shopman.shop.services.stock import fulfill

        adapter = MagicMock()
        adapter.fulfill_hold.return_value = {"success": True}
        mock_get_adapter.return_value = adapter

        order = _make_order(data={
            "hold_ids": [
                {"hold_id": "hold:1", "sku": "PAO-001", "qty": 5},
                {"hold_id": "hold:2", "sku": "PAO-002", "qty": 3},
            ],
        })

        fulfill(order)

        assert adapter.fulfill_hold.call_count == 2

    @patch("shopman.shop.services.stock.get_adapter")
    def test_release_calls_adapter(self, mock_get_adapter):
        from shopman.shop.services.stock import release

        adapter = MagicMock()
        mock_get_adapter.return_value = adapter

        order = _make_order(data={
            "hold_ids": [{"hold_id": "hold:1", "sku": "PAO-001", "qty": 5}],
        })

        release(order)

        adapter.release_holds.assert_called_once_with(["hold:1"])

    @patch("shopman.shop.services.stock.get_adapter")
    def test_revert_calls_adapter(self, mock_get_adapter):
        from shopman.shop.services.stock import revert

        adapter = MagicMock()
        mock_get_adapter.return_value = adapter

        item = _make_item()
        order = _make_order(items_list=[item])

        revert(order)

        adapter.receive_return.assert_called_once()

    def test_hold_skips_empty_items(self):
        from shopman.shop.services.stock import hold

        order = _make_order(snapshot={"items": [], "data": {}})
        hold(order)
        order.save.assert_not_called()


# ══════════════════════════════════════════════════════════════════════
# services/payment.py
# ══════════════════════════════════════════════════════════════════════


class TestPaymentService:
    @pytest.fixture(autouse=True)
    def _payman_without_attempts(self):
        # Estes testes rodam sem banco: o Payman não responde. Desde o item 17
        # de docs/plans/fallbacks-perigosos-go-live.md, busca que falha recusa
        # a cobrança em vez de chutar a geração 0, então a ausência de
        # tentativas anteriores passa a ser DADO do teste, não acidente.
        with patch("shopman.shop.services.payment._burned_intent_generations", return_value=0):
            yield

    @patch("shopman.shop.services.payment.get_adapter")
    def test_initiate_pix(self, mock_get_adapter):
        from shopman.shop.adapters.payment_types import PaymentIntent
        from shopman.shop.services.payment import initiate

        adapter = MagicMock()
        adapter.create_intent.return_value = PaymentIntent(
            intent_ref="INT-001",
            status="pending",
            amount_q=5000,
            metadata={"qrcode": "QR123", "brcode": "PIX123"},
        )
        mock_get_adapter.return_value = adapter

        order = _make_order(data={"payment": {"method": "pix"}}, total_q=5000)

        initiate(order)

        adapter.create_intent.assert_called_once()
        call_kwargs = adapter.create_intent.call_args.kwargs
        assert call_kwargs["order_ref"] == order.ref
        assert call_kwargs["amount_q"] == 5000
        assert call_kwargs["method"] == "pix"
        assert order.data["payment"]["intent_ref"] == "INT-001"
        assert order.data["payment"]["qr_code"] == "QR123"
        order.save.assert_called()

    @patch("shopman.shop.services.payment.get_adapter")
    def test_initiate_pix_uses_gateway_image_for_qr_and_qrcode_for_copy_paste(self, mock_get_adapter):
        from shopman.shop.adapters.payment_types import PaymentIntent
        from shopman.shop.services.payment import initiate

        adapter = MagicMock()
        adapter.create_intent.return_value = PaymentIntent(
            intent_ref="INT-IMG-001",
            status="pending",
            amount_q=5000,
            metadata={
                "qrcode": "PIX-COPIA-E-COLA",
                "imagemQrcode": "data:image/png;base64,PNGDATA",
            },
        )
        mock_get_adapter.return_value = adapter

        order = _make_order(data={"payment": {"method": "pix"}}, total_q=5000)

        initiate(order)

        assert order.data["payment"]["qr_code"] == "data:image/png;base64,PNGDATA"
        assert order.data["payment"]["copy_paste"] == "PIX-COPIA-E-COLA"

    @pytest.mark.django_db
    @patch("shopman.shop.services.payment.get_adapter")
    def test_initiate_schedules_payment_timeout(self, mock_get_adapter):
        from django.utils import timezone

        from shopman.shop.adapters.payment_types import PaymentIntent
        from shopman.shop.directives import PAYMENT_TIMEOUT
        from shopman.shop.services.payment import initiate

        expires_at = timezone.now() + timedelta(minutes=15)
        adapter = MagicMock()
        adapter.create_intent.return_value = PaymentIntent(
            intent_ref="INT-TIMEOUT",
            status="pending",
            amount_q=5000,
            expires_at=expires_at,
            metadata={"qrcode": "QR123", "brcode": "PIX123"},
        )
        mock_get_adapter.return_value = adapter

        order = _make_order(ref="ORD-PAY-TIMEOUT", data={"payment": {"method": "pix"}}, total_q=5000)

        initiate(order)

        directive = Directive.objects.get(topic=PAYMENT_TIMEOUT)
        assert directive.payload["order_ref"] == "ORD-PAY-TIMEOUT"
        assert directive.payload["intent_ref"] == "INT-TIMEOUT"
        assert directive.available_at == expires_at

    @patch("shopman.shop.services.payment.get_adapter")
    def test_initiate_card(self, mock_get_adapter):
        from shopman.shop.adapters.payment_types import PaymentIntent
        from shopman.shop.services.payment import initiate

        adapter = MagicMock()
        adapter.create_intent.return_value = PaymentIntent(
            intent_ref="INT-002",
            status="pending",
            amount_q=5000,
            metadata={"checkout_url": "https://checkout.stripe.com/c/pay/cs_test_xyz"},
        )
        mock_get_adapter.return_value = adapter

        order = _make_order(data={"payment": {"method": "card"}}, total_q=5000)

        initiate(order)

        assert order.data["payment"]["checkout_url"] == "https://checkout.stripe.com/c/pay/cs_test_xyz"
        assert order.data["payment"]["intent_ref"] == "INT-002"

    def test_initiate_cash_without_terminal_collection_noop(self):
        # Sem ``collection == "terminal"`` o dinheiro ainda não trocou de mãos
        # (loja online, COD): nada a liquidar. O caminho do PDV está em
        # test_payment_without_gateway.py.
        from shopman.shop.services.payment import initiate

        order = _make_order(data={"payment": {"method": "cash"}})
        initiate(order)
        order.save.assert_not_called()

        order = _make_order(data={"payment": {"method": "cash", "collection": "on_delivery"}})
        initiate(order)
        order.save.assert_not_called()

    def test_initiate_idempotent(self):
        from shopman.shop.services.payment import initiate

        order = _make_order(data={"payment": {"method": "pix", "intent_ref": "INT-EXISTING"}})
        initiate(order)
        order.save.assert_not_called()

    @patch("shopman.shop.services.payment.get_adapter")
    def test_refund_smart_noop(self, mock_get_adapter):
        from shopman.shop.services.payment import refund

        order = _make_order(data={})
        refund(order)
        mock_get_adapter.assert_not_called()

    @patch("shopman.shop.services.payment._payman_intent_refunded", return_value=False)
    @patch("shopman.shop.services.payment._adapter_for_persisted_intent")
    def test_refund_with_intent(self, mock_adapter_for_intent, mock_payman_check):
        from shopman.shop.adapters.payment_types import PaymentResult
        from shopman.shop.services.payment import refund

        adapter = MagicMock()
        adapter.refund.return_value = PaymentResult(success=True)
        mock_adapter_for_intent.return_value = adapter

        order = _make_order(
            data={"payment": {"method": "pix", "intent_ref": "INT-001"}},
        )

        refund(order)

        adapter.refund.assert_called_once()
        # Status is NOT written to order.data — Payman (PaymentService) is canonical
        assert "status" not in order.data["payment"]

    @patch("shopman.shop.services.payment._payman_refundable_amount", return_value=3000)
    @patch("shopman.shop.services.payment._adapter_for_persisted_intent")
    def test_refund_after_partial_refund_uses_remaining_balance(self, mock_adapter_for_intent, mock_refundable):
        from shopman.shop.adapters.payment_types import PaymentResult
        from shopman.shop.services.payment import refund

        adapter = MagicMock()
        adapter.refund.return_value = PaymentResult(success=True)
        mock_adapter_for_intent.return_value = adapter

        order = _make_order(
            total_q=10000,
            data={"payment": {"method": "pix", "intent_ref": "INT-PARTIAL"}},
        )

        refund(order)

        adapter.refund.assert_called_once_with(
            "INT-PARTIAL",
            amount_q=3000,
            reason="order_cancelled",
            idempotency_key="order-refund:ORD-001",
        )

    @patch("shopman.shop.services.payment._payman_refundable_amount", return_value=0)
    @patch("shopman.shop.services.payment.get_adapter")
    def test_refund_noops_only_when_captured_balance_fully_refunded(self, mock_get_adapter, mock_refundable):
        from shopman.shop.services.payment import refund

        order = _make_order(
            total_q=10000,
            data={"payment": {"method": "pix", "intent_ref": "INT-FULLY-REFUNDED"}},
        )

        refund(order)

        mock_get_adapter.assert_not_called()

    @patch("shopman.shop.services.payment._payman_captured_balance_q", return_value=0)
    @patch("shopman.shop.services.payment.get_payment_status", return_value="refunded")
    def test_refunded_status_without_balance_is_not_sufficient_payment(self, mock_status, mock_balance):
        from shopman.shop.services.payment import has_sufficient_captured_payment

        order = _make_order(
            total_q=5000,
            data={"payment": {"method": "pix", "intent_ref": "INT-FULLY-REFUNDED"}},
        )

        assert has_sufficient_captured_payment(order) is False

    @patch("shopman.shop.services.payment._payman_captured_balance_q", return_value=5000)
    @patch("shopman.shop.services.payment.get_payment_status", return_value="refunded")
    def test_refunded_status_with_remaining_balance_can_still_cover_order(self, mock_status, mock_balance):
        from shopman.shop.services.payment import has_sufficient_captured_payment

        order = _make_order(
            total_q=5000,
            data={"payment": {"method": "pix", "intent_ref": "INT-PARTIAL"}},
        )

        assert has_sufficient_captured_payment(order) is True

    @patch("shopman.shop.services.payment._payman_intent_captured", return_value=False)
    @patch("shopman.shop.services.payment._adapter_for_persisted_intent")
    def test_capture(self, mock_adapter_for_intent, mock_payman_check):
        from shopman.shop.adapters.payment_types import PaymentResult
        from shopman.shop.services.payment import capture

        adapter = MagicMock()
        adapter.capture.return_value = PaymentResult(
            success=True,
            transaction_id="TXN-001",
        )
        mock_adapter_for_intent.return_value = adapter

        order = _make_order(
            data={"payment": {"method": "pix", "intent_ref": "INT-001"}},
        )

        capture(order)

        # Status is NOT written to order.data — transaction_id remains as reference
        assert "status" not in order.data["payment"]
        assert order.data["payment"]["transaction_id"] == "TXN-001"

    @patch("shopman.shop.lifecycle.dispatch")
    @patch("shopman.payman.PaymentService")
    @patch("shopman.shop.services.payment.get_payment_status", return_value=None)
    def test_mock_confirm_captures_and_dispatches_paid_flow_without_confirming_order(
        self, mock_status, mock_payment_service, mock_dispatch,
    ):
        from shopman.shop.services.payment import mock_confirm

        pending = MagicMock(status="pending")
        authorized = MagicMock(status="authorized")
        mock_payment_service.get.side_effect = [pending, authorized]

        order = _make_order(
            status="new",
            data={"payment": {"method": "pix", "intent_ref": "INT-001", "amount_q": 5000}},
        )

        result = mock_confirm(order)

        assert result is True
        mock_payment_service.authorize.assert_called_once_with(
            "INT-001",
            gateway_id="mock_confirm_INT-001",
        )
        mock_payment_service.capture.assert_called_once_with("INT-001")
        order.emit_event.assert_called_once()
        mock_dispatch.assert_called_once_with(order, "on_paid")
        order.transition_status.assert_not_called()

    @patch("shopman.payman.PaymentService")
    @patch("shopman.shop.services.payment.get_payment_status", return_value="captured")
    def test_mock_confirm_noop_when_already_captured(self, mock_status, mock_payment_service):
        from shopman.shop.services.payment import mock_confirm

        order = _make_order(data={"payment": {"method": "pix", "intent_ref": "INT-001"}})

        result = mock_confirm(order)

        assert result is False
        mock_payment_service.get.assert_not_called()
        order.save.assert_not_called()


# ══════════════════════════════════════════════════════════════════════
# services/notification.py
# ══════════════════════════════════════════════════════════════════════


class TestNotificationService:

    @pytest.mark.django_db
    def test_send_creates_directive(self):
        from shopman.shop.services.notification import send

        # Destinatário presente: o skip do F2 (pedido sem contato) não se aplica.
        order = _make_order(data={"customer_phone": "+5543999999999"})

        send(order, "order_accepted")

        directive = Directive.objects.last()
        assert directive is not None
        assert directive.topic == "notification.send"
        assert directive.payload["order_ref"] == "ORD-001"
        assert directive.payload["template"] == "order_accepted"
        # Crítico implica obrigatório (beta 06/11, W4).
        assert directive.payload["requires_active_notification"] is True
        assert directive.dedupe_key == "notification.send:ORD-001:order_accepted"

    @pytest.mark.django_db
    def test_send_includes_origin_channel(self):
        from shopman.shop.services.notification import send

        order = _make_order(data={"origin_channel": "whatsapp", "customer_phone": "+5543999999999"})

        send(order, "order_accepted")

        directive = Directive.objects.last()
        assert directive.payload["origin_channel"] == "whatsapp"

    @pytest.mark.django_db
    def test_send_dedupes_same_order_template(self):
        from shopman.shop.services.notification import send

        order = _make_order(data={"customer_phone": "+5543999999999"})

        send(order, "order_ready")
        send(order, "order_ready")

        directives = Directive.objects.filter(topic="notification.send")
        assert directives.count() == 1
        directive = directives.get()
        assert directive.payload["template"] == "order_ready"
        assert directive.payload["requires_active_notification"] is True

    @pytest.mark.django_db
    def test_send_queues_even_without_recipient_data(self):
        """F2 (contrato): o send SEMPRE enfileira — a Directive canônica existe.

        O defeito real (alerta notification_failed) mora na escalada do
        handler, que trata "sem destinatario" como condicao permanente e
        silenciosa; a emissao nao e o lugar do conserto.
        """
        from shopman.shop.services.notification import send

        order = _make_order(data={"origin_channel": "pos"})

        send(order, "order_cancelled")

        directives = Directive.objects.filter(topic="notification.send")
        assert directives.count() == 1
        assert directives.get().payload["template"] == "order_cancelled"

    @pytest.mark.django_db
    def test_send_queues_pos_with_customer(self):
        """Venda de balcao COM cliente cadastrado segue notificando."""
        from shopman.shop.services.notification import send

        order = _make_order(data={"origin_channel": "pos", "customer_phone": "+5543999999999"})

        send(order, "order_cancelled")

        directives = Directive.objects.filter(topic="notification.send")
        assert directives.count() == 1
        assert directives.get().payload["template"] == "order_cancelled"

    @pytest.mark.django_db
    def test_active_notification_without_recipient_fails_loudly(self):
        from shopman.shop.services.notification import deliver_order_notification

        order = _make_order(data={"customer_ref": "CLI-001"})
        payload = {"order_ref": order.ref, "customer_ref": "CLI-001"}

        with patch("shopman.shop.services.notification._resolve_backend_chain", return_value=["manychat"]):
            success, error = deliver_order_notification(
                order,
                "payment_requested",
                payload,
            )

        # Este teste afirmava "no active notification channel available" e
        # tratava o silêncio como o comportamento correto — era o defeito
        # promovido a asserção. Sem consentimento gravado o aviso do próprio
        # pedido AGORA sai (execução de contrato); o que sobra aqui é o pedido
        # sem nenhum destinatário, que continua falhando alto.
        assert success is False
        assert error == "no active notification recipient available"
        assert payload["notification_delivery"]["status"] == "failed"
        assert payload["notification_delivery"]["error"] == error

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        ("channel_ref", "origin_channel", "extra_data"),
        [
            ("pdv", "pos", {}),
            ("ifood", "ifood", {}),
            # O marketplace pode trazer um identificador externo sem fornecer
            # telefone/e-mail à loja; isso continua sendo hand-off gerenciado,
            # não falha de cadastro do canal próprio.
            ("ifood", "ifood", {"customer_ref": "IFOOD-CUSTOMER-42"}),
        ],
    )
    def test_active_notification_for_anonymous_managed_order_is_an_explicit_skip(
        self,
        channel_ref,
        origin_channel,
        extra_data,
    ):
        from shopman.shop.services.notification import deliver_order_notification

        order = _make_order(
            channel_ref=channel_ref,
            data={"origin_channel": origin_channel, **extra_data},
        )
        payload = {"order_ref": order.ref}

        with patch("shopman.shop.services.notification._resolve_backend_chain", return_value=["manychat"]):
            success, error = deliver_order_notification(order, "order_cancelled", payload)

        assert success is True
        assert error is None
        assert payload["notification_delivery"]["status"] == "skipped"
        assert payload["notification_delivery"]["reason"] == "expected_no_contact"

    @pytest.mark.django_db
    def test_active_notification_with_recipient_but_unavailable_backend_fails_loudly(self):
        from shopman.shop.services.notification import deliver_order_notification

        order = _make_order(data={"customer_phone": "+5543999999999"})
        payload = {"order_ref": order.ref}
        backend = SimpleNamespace(is_available=lambda: False)

        with patch("shopman.shop.services.notification._resolve_backend_chain", return_value=["manychat"]):
            with patch("shopman.shop.notifications.get_backend", return_value=backend):
                success, error = deliver_order_notification(order, "order_ready", payload)

        assert success is False
        assert error == "no active notification backend available"
        assert "backend" not in payload["notification_delivery"]
        assert "recipient_fingerprint" not in payload["notification_delivery"]
        assert "+5543999999999" not in str(payload["notification_delivery"])

    @pytest.mark.django_db
    def test_missing_backend_is_not_recorded_as_a_real_delivery_attempt(self):
        from shopman.shop.services.notification import deliver_order_notification

        order = _make_order(data={"customer_phone": "+5543999999999"})
        payload = {"order_ref": order.ref}

        with (
            patch(
                "shopman.shop.services.notification._resolve_backend_chain",
                return_value=["missing-provider"],
            ),
            patch("shopman.shop.notifications.get_backend", return_value=None),
            patch("shopman.shop.services.notification.notify") as mock_notify,
        ):
            success, error = deliver_order_notification(order, "order_ready", payload)

        assert success is False
        assert error == "no active notification backend available"
        assert "backend" not in payload["notification_delivery"]
        assert "recipient_fingerprint" not in payload["notification_delivery"]
        mock_notify.assert_not_called()

    @pytest.mark.django_db
    def test_failure_evidence_names_only_the_last_backend_actually_attempted(self):
        from shopman.shop.services.notification import deliver_order_notification

        order = _make_order(data={"customer_phone": "+5543999999999"})
        payload = {"order_ref": order.ref}
        backends = {
            "manychat": SimpleNamespace(is_available=lambda: True),
            "sms": SimpleNamespace(is_available=lambda: False),
        }

        with (
            patch(
                "shopman.shop.services.notification._resolve_backend_chain",
                return_value=["manychat", "sms"],
            ),
            patch(
                "shopman.shop.notifications.get_backend",
                side_effect=lambda name: backends[name],
            ),
            patch(
                "shopman.shop.services.notification.notify",
                return_value=SimpleNamespace(success=False, error="manychat rejected"),
            ) as mock_notify,
        ):
            success, error = deliver_order_notification(order, "order_ready", payload)

        assert success is False
        assert error == "manychat rejected"
        assert payload["notification_delivery"]["backend"] == "manychat"
        assert "recipient_fingerprint" in payload["notification_delivery"]
        mock_notify.assert_called_once()

    @pytest.mark.django_db
    def test_whatsapp_origin_is_transactional_active_channel(self):
        from shopman.shop.services.notification import deliver_order_notification

        order = _make_order(
            handle_type="manychat",
            handle_ref="123",
            data={"customer_ref": "CLI-001", "origin_channel": "whatsapp"},
        )
        backend = SimpleNamespace(is_available=lambda: True)
        payload = {
            "order_ref": order.ref,
            "customer_ref": "CLI-001",
            "origin_channel": "whatsapp",
        }

        with patch("shopman.shop.services.notification._resolve_backend_chain", return_value=["manychat"]):
            with patch("shopman.shop.notifications.get_backend", return_value=backend):
                with patch(
                    "shopman.shop.services.notification.notify",
                    return_value=SimpleNamespace(
                        success=True,
                        error=None,
                        message_id="mc-accepted-123",
                    ),
                ) as mock_notify:
                    success, error = deliver_order_notification(
                        order,
                        "payment_requested",
                        payload,
                    )

        assert success is True
        assert error is None
        assert payload["notification_delivery"]["status"] == "accepted"
        assert payload["notification_delivery"]["backend"] == "manychat"
        assert payload["notification_delivery"]["message_id"] == "mc-accepted-123"
        assert payload["notification_delivery"]["recipient_fingerprint"] != "123"
        assert len(payload["notification_delivery"]["recipient_fingerprint"]) == 16
        mock_notify.assert_called_once()

    @pytest.mark.django_db
    def test_debug_console_backend_can_simulate_active_notification(self, settings):
        from shopman.shop.services.notification import deliver_order_notification

        settings.DEBUG = True
        order = _make_order(
            handle_type="phone",
            handle_ref="+5543999001122",
            data={"customer_ref": "CLI-001"},
        )
        backend = SimpleNamespace(is_available=lambda: True)

        with patch("shopman.shop.services.notification._resolve_backend_chain", return_value=["console"]):
            with patch("shopman.shop.notifications.get_backend", return_value=backend):
                with patch(
                    "shopman.shop.services.notification.notify",
                    return_value=SimpleNamespace(success=True, error=None),
                ) as mock_notify:
                    success, error = deliver_order_notification(
                        order,
                        "payment_requested",
                        {"order_ref": order.ref, "customer_ref": "CLI-001"},
                    )

        assert success is True
        assert error is None
        mock_notify.assert_called_once()


class TestNotificationSendHandler:
    """Unit tests for notification service context building."""

    def test_build_context_reads_items_from_snapshot(self):
        """Items must come from order.snapshot, not order.data (CommitService never copies them)."""
        from shopman.shop.services.notification import _build_context

        items = [{"sku": "PAO-001", "name": "Pão Francês", "qty": 2, "line_total_q": 200}]
        order = _make_order(
            snapshot={"items": items, "data": {}},
            data={"fulfillment_type": "pickup"},
        )

        ctx = _build_context(order, {"order_ref": "ORD-001"}, "order_accepted")

        assert ctx["items"] == items, "items must be read from order.snapshot, not order.data"

    def test_build_context_items_empty_when_snapshot_has_none(self):
        """Empty snapshot returns empty items list without error."""
        from shopman.shop.services.notification import _build_context

        order = _make_order(snapshot={}, data={})

        ctx = _build_context(order, {"order_ref": "ORD-001"}, "order_accepted")

        assert ctx["items"] == []

    def test_build_context_status_note_names_the_reason_or_points_to_the_order(self):
        """`status_note` nunca fica vazia: o motivo, ou a frase-padrão (vai no template da Meta)."""
        from shopman.shop.services.notification import _build_context

        order = _make_order(snapshot={}, data={})

        with_note = _build_context(
            order, {"order_ref": "ORD-001", "status_note": "Um dos itens acabou."}, "order_cancelled"
        )
        assert with_note["status_note"] == "Um dos itens acabou."

        # Reenvio sem a frase no payload: sai a da chave gravada (sem chave, "Outro motivo").
        without_note = _build_context(order, {"order_ref": "ORD-001"}, "order_cancelled")
        assert without_note["status_note"] == "Sentimos muito pelo imprevisto."

        rejected = _build_context(order, {"order_ref": "ORD-001", "reason": "Item indisponível"}, "order_rejected")
        assert rejected["status_note"] == "Motivo: Item indisponível."

    @pytest.mark.django_db
    def test_stock_alert_context_resolves_name_without_hiding_sku(self):
        from shopman.offerman.models import Product

        from shopman.shop.adapters import notification_email
        from shopman.shop.adapters._notification_templates import (
            derive_context,
            render_template,
        )
        from shopman.shop.handlers.notification import _enrich_system_context

        Product.objects.create(
            sku="FOA",
            name="Focaccia Alecrim",
            base_price_q=3100,
        )

        context = _enrich_system_context(
            "stock_alert",
            {"sku": "FOA", "available": "0", "min_quantity": "4.000"},
        )
        rendered = derive_context(context)

        assert rendered["product_label"] == "Focaccia Alecrim (FOA)"
        assert render_template(notification_email.SUBJECT_TEMPLATES["stock_alert"], rendered) == (
            "Alerta de estoque: Focaccia Alecrim (FOA)"
        )
        assert "Produto: Focaccia Alecrim (FOA)" in render_template(
            notification_email.BODY_TEMPLATES["stock_alert"], rendered,
        )

    @pytest.mark.django_db
    def test_active_no_recipient_failure_retries_instead_of_becoming_done(self):
        """Ausência operacional de destinatário é falha, não sucesso silencioso."""
        from unittest.mock import patch

        from shopman.orderman.exceptions import DirectiveTransientError
        from shopman.orderman.models import Directive, Order

        from shopman.shop.handlers.notification import NotificationSendHandler

        Order.objects.create(
            ref="ORD-001",
            channel_ref="web",
            session_key="session-ORD-001",
            status="new",
            total_q=1500,
            data={},
        )
        directive = Directive.objects.create(
            topic="notification.send",
            dedupe_key="notification.send:ORD-001:order_cancelled",
            payload={"order_ref": "ORD-001", "template": "order_cancelled"},
        )
        with (
            patch(
                "shopman.shop.handlers.notification.notification_svc.deliver_order_notification",
                side_effect=lambda order, template, payload: (
                    payload.update(notification_delivery={"status": "failed", "outcome": "not_applied"}) or False,
                    "no active notification recipient available",
                ),
            ) as mock_deliver,
            patch.object(NotificationSendHandler, "_escalate") as mock_escalate,
        ):
            with pytest.raises(DirectiveTransientError):
                NotificationSendHandler().handle(message=directive, ctx={})

        mock_deliver.assert_called_once()
        mock_escalate.assert_not_called()

    @pytest.mark.django_db
    def test_handler_persists_delivery_proof_and_replay_does_not_send_twice(self):
        from shopman.orderman.models import Directive, Order

        from shopman.shop.handlers.notification import NotificationSendHandler

        Order.objects.create(
            ref="ORD-001",
            channel_ref="web",
            session_key="session-ORD-001",
            status="new",
            total_q=1500,
            data={"customer_phone": "+5543999999999"},
        )
        directive = Directive.objects.create(
            topic="notification.send",
            dedupe_key="notification.send:ORD-001:order_ready",
            payload={"order_ref": "ORD-001", "template": "order_ready"},
        )

        provider_send = MagicMock(
            return_value={"success": True, "message_id": "mc-123"}
        )
        backend = SimpleNamespace(
            is_available=lambda: True,
            send=provider_send,
        )
        with (
            patch(
                "shopman.shop.services.notification._resolve_backend_chain",
                return_value=["manychat"],
            ),
            patch("shopman.shop.notifications.get_backend", return_value=backend),
        ):
            handler = NotificationSendHandler()
            handler.handle(message=directive, ctx={})
            directive.refresh_from_db()
            handler.handle(message=directive, ctx={})

        proof = directive.payload["notification_delivery"]
        assert proof["status"] == "accepted"
        assert proof["backend"] == "manychat"
        assert proof["message_id"] == "mc-123"
        assert proof["recipient_fingerprint"] != "+5543999999999"
        assert "+5543999999999" not in str(proof)
        provider_send.assert_called_once()

    @pytest.mark.django_db
    @pytest.mark.parametrize(
        ("suffix", "order_data", "backend", "expected_error"),
        [
            (
                "recipient",
                {},
                SimpleNamespace(is_available=lambda: True),
                "no active notification recipient available",
            ),
            (
                "backend",
                {"customer_phone": "+5543999999999"},
                SimpleNamespace(is_available=lambda: False),
                "no active notification backend available",
            ),
        ],
    )
    def test_waitlist_available_without_delivery_route_retries_with_failed_evidence(
        self,
        suffix,
        order_data,
        backend,
        expected_error,
    ):
        from shopman.orderman import registry
        from shopman.orderman.dispatch import _process_directive
        from shopman.orderman.models import Directive, Order

        from shopman.shop.handlers.notification import NotificationSendHandler

        order_ref = f"ORD-WAITLIST-{suffix}"
        Order.objects.create(
            ref=order_ref,
            channel_ref="web",
            session_key=f"session-{order_ref}",
            status="new",
            total_q=1500,
            # O chamado só sai com a vaga esperando resposta.
            data={**order_data, "waitlist": {"state": "confirming"}},
        )
        directive = Directive.objects.create(
            topic="notification.send",
            dedupe_key=f"notification.send:{order_ref}:waitlist_available",
            payload={"order_ref": order_ref, "template": "waitlist_available"},
        )

        with (
            patch.object(
                registry,
                "get_directive_handler",
                return_value=NotificationSendHandler(),
            ),
            patch(
                "shopman.shop.services.notification._resolve_backend_chain",
                return_value=["manychat"],
            ),
            patch("shopman.shop.notifications.get_backend", return_value=backend),
        ):
            _process_directive(directive)

        directive.refresh_from_db()
        assert directive.status == Directive.Status.QUEUED
        assert directive.attempts == 1
        assert directive.error_code == "transient"
        assert directive.last_error == f"[transient] {expected_error}"
        assert directive.payload["notification_delivery"]["status"] == "failed"
        assert directive.payload["notification_delivery"]["error"] == expected_error

    @pytest.mark.django_db
    def test_exhausted_delivery_escalation_dedupes_the_open_cause(self):
        from shopman.backstage.models import OperatorAlert
        from shopman.shop.handlers.notification import NotificationSendHandler

        handler = NotificationSendHandler()
        handler._escalate("ORD-ALERT", "waitlist_available", "provider timeout")
        handler._escalate("ORD-ALERT", "waitlist_available", "provider timeout")

        alerts = OperatorAlert.objects.filter(
            type="notification_failed",
            order_ref="ORD-ALERT",
            resolved_at__isnull=True,
        )
        assert alerts.count() == 1
        # O operador lê o nome do aviso, nunca a chave (beta 06/11, W3).
        assert '"Vaga da fila disponível"' in alerts.get().message
        assert "waitlist_available" not in alerts.get().message

    @pytest.mark.django_db
    def test_escalation_names_the_generic_template_and_the_reason_in_portuguese(self):
        """Beta 06/11 (W3): o sino dizia "O aviso 'order_ready' ... Último erro: no
        active notification backend available"."""
        from shopman.backstage.models import OperatorAlert
        from shopman.shop.handlers.notification import NotificationSendHandler

        NotificationSendHandler()._escalate(
            "ORD-W3", "order_ready", "no active notification backend available"
        )

        message = OperatorAlert.objects.get(type="notification_failed", order_ref="ORD-W3").message
        assert '"Pedido pronto"' in message
        assert "order_ready" not in message
        assert "nenhum canal de envio está ligado" in message
        assert "no active notification backend" not in message

    @pytest.mark.django_db
    def test_real_backend_failure_still_escalates(self):
        """Falha REAL de backend continua esgotando tentativas e criando o
        alerta — o silêncio do F2 é só para a condição permanente sem
        destinatário/canal, não para qualquer erro.
        """
        from unittest.mock import patch

        import pytest
        from shopman.orderman.exceptions import DirectiveTerminalError
        from shopman.orderman.models import Directive, Order

        from shopman.shop.handlers.notification import NotificationSendHandler

        Order.objects.create(
            ref="ORD-001",
            channel_ref="web",
            session_key="session-ORD-001",
            status="new",
            total_q=1500,
            data={"customer_phone": "+5543999999999"},
        )
        directive = Directive.objects.create(
            topic="notification.send",
            dedupe_key="notification.send:ORD-001:order_cancelled",
            payload={"order_ref": "ORD-001", "template": "order_cancelled",
                     "notification_delivery": {"status": "failed", "outcome": "not_applied"}},
            # Última tentativa da régua do handler (5 esperas + a primeira).
            attempts=len(NotificationSendHandler.retry_delays_seconds) + 1,
        )
        with (
            patch(
                "shopman.shop.handlers.notification.notification_svc.deliver_order_notification",
                side_effect=lambda order, template, payload: (
                    payload.update(notification_delivery={"status": "failed", "outcome": "not_applied"}) or False,
                    "explicit rejection",
                ),
            ) as mock_deliver,
            patch.object(NotificationSendHandler, "_escalate") as mock_escalate,
        ):
            with pytest.raises(DirectiveTerminalError):
                NotificationSendHandler().handle(message=directive, ctx={})

        mock_deliver.assert_called_once()
        mock_escalate.assert_called_once()


# ══════════════════════════════════════════════════════════════════════
# services/fulfillment.py
# ══════════════════════════════════════════════════════════════════════


class TestFulfillmentService:

    @pytest.mark.django_db
    def test_create_is_idempotent(self):
        from shopman.shop.services.fulfillment import create

        order = _make_order(data={"fulfillment_created": True})

        result = create(order)

        assert result is None
        order.save.assert_not_called()

    def test_update_enriches_tracking_url(self):
        from shopman.shop.services.fulfillment import update

        fulfillment = MagicMock()
        fulfillment.carrier = ""
        fulfillment.tracking_code = ""
        fulfillment.tracking_url = ""
        fulfillment.order.ref = "ORD-001"

        update(fulfillment, "dispatched", tracking_code="BR123456", carrier="correios")

        assert "rastreamento.correios" in fulfillment.tracking_url
        fulfillment.save.assert_called_once()

    def test_update_preserves_existing_tracking_url(self):
        from shopman.shop.services.fulfillment import update

        fulfillment = MagicMock()
        fulfillment.carrier = "jadlog"
        fulfillment.tracking_code = "JD-001"
        fulfillment.tracking_url = "https://custom.url/track"
        fulfillment.order.ref = "ORD-001"

        update(fulfillment, "delivered")

        assert fulfillment.tracking_url == "https://custom.url/track"


def _dispatched_delivery_order():
    import uuid

    from shopman.orderman.models import Order
    ref = f"TEST-AC-{uuid.uuid4().hex[:6]}"
    order = Order.objects.create(
        ref=ref, channel_ref="web", session_key=f"sk-{ref}",
        status="accepted", total_q=2000,
        data={"fulfillment_type": "delivery", "delivery_distance_km": 3.4},
    )
    for next_status in ("preparing", "ready", "dispatched"):
        order.transition_status(next_status, actor="op")
    order.refresh_from_db()
    return order


@pytest.mark.django_db
class TestDeliveryAutoComplete:
    """Rede de segurança: auto-conclui pedido em entrega após ETA + folga, se nem
    o cliente nem o operador fecharem (trecho sem rastreio)."""

    def test_dispatch_schedules_future_directive(self):
        from django.utils import timezone
        from shopman.orderman.models import Directive

        from shopman.shop.services import operator_orders
        order = _dispatched_delivery_order()
        operator_orders.schedule_delivery_auto_complete(order)
        directive = Directive.objects.filter(
            topic="delivery.auto_complete", payload__order_ref=order.ref, status="queued",
        ).first()
        assert directive is not None
        assert directive.available_at > timezone.now()  # ETA + folga no futuro

    def test_resolve_closes_after_deadline_and_is_idempotent(self):
        from datetime import timedelta

        from django.utils import timezone
        from shopman.orderman.models import Directive

        from shopman.shop.services import operator_orders
        from shopman.storefront.services import orders as order_service
        order = _dispatched_delivery_order()
        operator_orders.schedule_delivery_auto_complete(order)

        # Antes do prazo: no-op.
        assert order_service.resolve_delivery_auto_complete_if_due(order) is False
        assert order.status == "dispatched"

        Directive.objects.filter(
            topic="delivery.auto_complete", payload__order_ref=order.ref,
        ).update(available_at=timezone.now() - timedelta(minutes=1))

        assert order_service.resolve_delivery_auto_complete_if_due(order) is True
        order.refresh_from_db()
        assert order.status in {"delivered", "completed"}
        # Directive consumido → segunda chamada não faz nada.
        assert order_service.resolve_delivery_auto_complete_if_due(order) is False

    def test_eta_and_grace_config(self):
        """Algoritmo do ETA (percurso + folga) e a folga de auto-conclusão são
        config-driven em Shop.defaults["delivery"]; sem config, usam os defaults."""
        from shopman.shop.services.order_helpers import (
            delivery_auto_complete_grace_minutes,
            delivery_eta_minutes,
        )

        class FakeShop:
            defaults = {"delivery": {
                "avg_speed_kmh": 20, "handoff_buffer_minutes": 10,
                "auto_complete_grace_minutes": 0,
            }}

        shop = FakeShop()
        # 4 km a 20 km/h (12 min) + 10 de folga = 22 min.
        assert round(delivery_eta_minutes(shop, {"delivery_distance_km": 4.0})) == 22
        # Sem distância → fallback (40).
        assert delivery_eta_minutes(shop, {}) == 40.0
        # Folga configurável (0 desliga a auto-conclusão).
        assert delivery_auto_complete_grace_minutes(shop) == 0

        class BareShop:
            defaults: dict = {}

        # Sem config → defaults (folga 30).
        assert delivery_auto_complete_grace_minutes(BareShop()) == 30


# ══════════════════════════════════════════════════════════════════════
# services/loyalty.py
# ══════════════════════════════════════════════════════════════════════


class TestLoyaltyService:

    @pytest.mark.django_db
    def test_earn_creates_directive(self):
        from shopman.shop.services.loyalty import earn

        order = _make_order(total_q=5000)

        earn(order)

        directive = Directive.objects.last()
        assert directive is not None
        assert directive.topic == "loyalty.earn"
        assert directive.payload["order_ref"] == "ORD-001"

    @pytest.mark.django_db
    def test_earn_skips_zero_total(self):
        from shopman.shop.services.loyalty import earn

        order = _make_order(total_q=0)

        earn(order)

        assert Directive.objects.count() == 0

    @pytest.mark.django_db
    def test_revoke_creates_deduped_directive(self):
        from shopman.shop.services.loyalty import revoke

        order = _make_order(total_q=5000)

        revoke(order, reason="cancelled")

        directive = Directive.objects.last()
        assert directive is not None
        assert directive.topic == "loyalty.revoke"
        assert directive.payload["order_ref"] == "ORD-001"
        assert directive.payload["reason"] == "cancelled"
        assert directive.dedupe_key == "loyalty.revoke:ORD-001"

    @pytest.mark.django_db
    def test_revoke_skips_zero_total(self):
        from shopman.shop.services.loyalty import revoke

        order = _make_order(total_q=0)

        revoke(order, reason="cancelled")

        assert Directive.objects.count() == 0

    @pytest.mark.django_db
    def test_revoke_twice_queues_once(self):
        from shopman.shop.services.loyalty import revoke

        order = _make_order(total_q=5000)

        revoke(order, reason="cancelled")
        revoke(order, reason="cancelled")

        assert Directive.objects.filter(topic="loyalty.revoke").count() == 1

    @pytest.mark.django_db
    def test_restore_creates_deduped_directive(self):
        from shopman.shop.services.loyalty import restore

        order = _make_order(data={"loyalty": {"applied_discount_q": 40}})

        restore(order, reason="cancelled")

        directive = Directive.objects.last()
        assert directive is not None
        assert directive.topic == "loyalty.restore"
        assert directive.payload["order_ref"] == "ORD-001"
        assert directive.payload["reason"] == "cancelled"
        assert directive.dedupe_key == "loyalty.restore:ORD-001"

    @pytest.mark.django_db
    def test_restore_skips_order_without_redemption(self):
        from shopman.shop.services.loyalty import restore

        order = _make_order(data={})

        restore(order, reason="cancelled")

        assert Directive.objects.count() == 0

    @pytest.mark.django_db
    def test_restore_twice_queues_once(self):
        from shopman.shop.services.loyalty import restore

        order = _make_order(data={"loyalty": {"applied_discount_q": 40}})

        restore(order, reason="cancelled")
        restore(order, reason="cancelled")

        assert Directive.objects.filter(topic="loyalty.restore").count() == 1


# ══════════════════════════════════════════════════════════════════════
# services/fiscal.py
# ══════════════════════════════════════════════════════════════════════


class TestFiscalService:

    @pytest.mark.django_db
    @patch("shopman.shop.services.fiscal.fiscal_pool")
    def test_emit_creates_directive(self, mock_pool):
        from shopman.shop.services.fiscal import emit

        mock_pool.get_backend.return_value = MagicMock()

        item = _make_item()
        order = _make_order(data={"fiscal": {"issue_document": True}}, items_list=[item])

        emit(order)

        directive = Directive.objects.last()
        assert directive is not None
        assert directive.topic == "fiscal.emit_nfce"

    @pytest.mark.django_db
    def test_build_fiscal_items_resolves_codes_from_profile(self):
        """Fiscalman resolves CFOP/CSOSN from the product's fiscal profile."""
        from shopman.offerman.models import Product

        from shopman.shop.services.fiscal import _build_fiscal_items

        Product.objects.create(
            sku="PAO-FISCAL", name="Pão", base_price_q=500,
            metadata={"fiscal": {"profile": "standard", "ncm": "19059010"}},
        )
        order = _make_order(items_list=[_make_item(sku="PAO-FISCAL")])

        fiscal = _build_fiscal_items(order)[0]["fiscal"]
        assert fiscal["ncm"] == "19059010"
        assert fiscal["cfop"] == "5102"  # não-ST intraestadual (parametrização do contador)
        assert fiscal["icms_situacao_tributaria"] == "102"

    @pytest.mark.django_db
    def test_build_fiscal_items_line_override_wins(self):
        """A per-line item.meta['fiscal'] override beats the resolved profile."""
        from shopman.offerman.models import Product

        from shopman.shop.services.fiscal import _build_fiscal_items

        Product.objects.create(
            sku="PAO-OV", name="Pão", base_price_q=500,
            metadata={"fiscal": {"profile": "standard", "ncm": "19059010"}},
        )
        order = _make_order(
            items_list=[_make_item(sku="PAO-OV", meta={"fiscal": {"ncm": "99999999"}})]
        )

        fiscal = _build_fiscal_items(order)[0]["fiscal"]
        assert fiscal["ncm"] == "99999999"  # override wins
        assert fiscal["cfop"] == "5102"     # profile-resolved codes still present

    @pytest.mark.django_db
    @patch("shopman.shop.services.fiscal.fiscal_pool")
    def test_emit_noop_without_fiscal_intent(self, mock_pool):
        from shopman.shop.services.fiscal import emit

        mock_pool.get_backend.return_value = MagicMock()

        item = _make_item()
        order = _make_order(data={}, items_list=[item])

        emit(order)

        assert Directive.objects.count() == 0

    @pytest.mark.django_db
    @patch("shopman.shop.services.fiscal.fiscal_pool")
    def test_emit_noop_without_backend(self, mock_pool):
        from shopman.shop.services.fiscal import emit

        mock_pool.get_backend.return_value = None

        order = _make_order()
        emit(order)

        assert Directive.objects.count() == 0

    @pytest.mark.django_db
    @patch("shopman.shop.services.fiscal.fiscal_pool")
    def test_emit_idempotent(self, mock_pool):
        from shopman.shop.services.fiscal import emit

        mock_pool.get_backend.return_value = MagicMock()

        order = _make_order(data={"nfce_access_key": "KEY123"})
        note_like_mirror(order, order.data)
        emit(order)

        assert Directive.objects.count() == 0

    @pytest.mark.django_db
    @patch("shopman.shop.services.fiscal.fiscal_pool")
    def test_cancel_creates_directive(self, mock_pool):
        from shopman.shop.services.fiscal import cancel

        mock_pool.get_backend.return_value = MagicMock()

        order = _make_order(data={"nfce_access_key": "KEY123"})
        note_like_mirror(order, order.data)
        cancel(order)

        directive = Directive.objects.last()
        assert directive is not None
        assert directive.topic == "fiscal.cancel_nfce"

    @pytest.mark.django_db
    @patch("shopman.shop.services.fiscal.fiscal_pool")
    def test_cancel_noop_without_nfce(self, mock_pool):
        from shopman.shop.services.fiscal import cancel

        mock_pool.get_backend.return_value = MagicMock()

        order = _make_order(data={})
        cancel(order)

        assert Directive.objects.count() == 0


# ══════════════════════════════════════════════════════════════════════
# services/cancellation.py
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.django_db
class TestCancellationService:
    @staticmethod
    def order(**kwargs):
        from shopman.orderman.models import Order

        return Order.objects.create(
            ref="CANCEL-SERVICE", channel_ref="web", total_q=5000,
            snapshot={"items": [], "data": {}}, **kwargs,
        )


    def test_cancel_transitions_status(self):
        from shopman.shop.services.cancellation import cancel

        order = self.order(status="accepted")

        result = cancel(order, reason="customer_request", actor="customer")

        order.refresh_from_db()
        assert order.status == "cancelled"
        assert order.data["cancellation_reason"] == "customer_request"
        assert order.data["cancelled_by"] == "customer"
        assert result is True

    def test_cancel_skips_already_cancelled(self):
        from shopman.orderman.models import Order

        from shopman.shop.services.cancellation import cancel

        order = self.order(status=Order.Status.CANCELLED)

        original_status = order.status
        result = cancel(order, reason="test")

        order.refresh_from_db()
        assert order.status == original_status
        assert result is False

    def test_cancel_skips_completed(self):
        from shopman.orderman.models import Order

        from shopman.shop.services.cancellation import cancel

        order = self.order(status=Order.Status.COMPLETED)

        original_status = order.status
        result = cancel(order, reason="test")

        order.refresh_from_db()
        assert order.status == original_status
        assert result is False

    def test_cancel_merges_extra_data(self):
        from shopman.shop.services.cancellation import cancel

        order = self.order(status="accepted", data={"foo": 1})

        cancel(
            order,
            reason="operator_reject",
            actor="operator:admin",
            extra_data={"rejected_by": "admin"},
        )

        assert order.data["cancellation_reason"] == "operator_reject"
        assert order.data["cancelled_by"] == "operator:admin"
        assert order.data["rejected_by"] == "admin"
        assert order.data["foo"] == 1


# ══════════════════════════════════════════════════════════════════════
# services/kds.py
# ══════════════════════════════════════════════════════════════════════


class TestKDSService:

    @patch("shopman.backstage.models.KDSTicket")
    @patch("shopman.backstage.models.KDSInstance")
    def test_dispatch_creates_tickets(self, mock_kds_inst, mock_ticket_cls):
        """Test that dispatch routes items to correct KDS instances."""
        from shopman.shop.services.kds import dispatch

        # Setup: KDSTicket.objects.filter(...).exists() returns False (idempotent check)
        mock_ticket_cls.objects.filter.return_value.exists.return_value = False

        # No active instances → returns empty
        mock_kds_inst.objects.filter.return_value.exclude.return_value.prefetch_related.return_value = []

        order = _make_order()

        result = dispatch(order)
        assert result == []

    @pytest.mark.django_db
    def test_on_all_tickets_done_transitions_to_ready(self):
        from shopman.orderman.models import Order

        from shopman.backstage.models import KDSInstance, KDSTicket
        from shopman.shop.models import Channel
        channel = Channel.objects.create(ref="kds-test", name="KDS Test")
        order = Order.objects.create(
            ref="KDS-ORD-001", channel_ref=channel.ref, session_key="sess-kds-ord-001", status=Order.Status.PREPARING, total_q=1000,
        )
        inst = KDSInstance.objects.create(ref="prep-1", name="Prep", type="prep")
        KDSTicket.objects.create(session_key=order.session_key, kds_instance=inst, items=[], status="done")

        from shopman.shop.services.kds import on_all_tickets_done

        result = on_all_tickets_done(order)

        order.refresh_from_db()
        assert result is True
        assert order.status == Order.Status.READY

    @pytest.mark.django_db
    def test_complete_ticket_from_confirmed_records_preparing_before_ready(self):
        from shopman.orderman.models import Order
        from shopman.payman import PaymentService

        from shopman.backstage.models import KDSInstance, KDSTicket
        from shopman.shop.models import Channel
        from shopman.shop.services.kds import complete_ticket

        channel = Channel.objects.create(ref="kds-confirmed-ready", name="KDS Confirmed Ready")
        order = Order.objects.create(
            ref="KDS-CONFIRMED-READY",
            session_key="sess-kds-confirmed-ready",
            channel_ref=channel.ref,
            status=Order.Status.ACCEPTED,
            total_q=1000,
            data={"payment": {"method": "pix"}},
        )
        intent = PaymentService.create_intent(
            order_ref=order.ref,
            amount_q=order.total_q,
            method="pix",
        )
        order.data["payment"]["intent_ref"] = intent.ref
        order.save(update_fields=["data", "updated_at"])
        PaymentService.authorize(intent.ref)
        PaymentService.capture(intent.ref)
        inst = KDSInstance.objects.create(ref="prep-confirmed-ready", name="Prep", type="prep")
        ticket = KDSTicket.objects.create(
            session_key=order.session_key,
            kds_instance=inst,
            items=[{"sku": "SKU-1", "name": "Item", "qty": 1}],
            status="pending",
        )

        result = complete_ticket(ticket, actor="kds:test")

        order.refresh_from_db()
        assert result is True
        assert order.status == Order.Status.READY
        assert order.preparing_at is not None
        assert order.ready_at is not None
        assert list(order.events.values_list("payload__new_status", flat=True))[-2:] == [
            Order.Status.PREPARING,
            Order.Status.READY,
        ]

    @pytest.mark.django_db
    def test_cancel_tickets_cancels_open_tickets(self):
        """cancel_tickets() sets status=cancelled on all open tickets."""
        from shopman.orderman.models import Order

        from shopman.backstage.models import KDSInstance, KDSTicket
        from shopman.shop.models import Channel
        channel = Channel.objects.create(ref="kds-cancel-1", name="KDS Cancel 1")
        order = Order.objects.create(
            ref="KDS-CANCEL-001", channel_ref=channel.ref, session_key="sess-kds-cancel-001", status=Order.Status.PREPARING, total_q=1000,
        )
        inst = KDSInstance.objects.create(ref="prep-cancel-1", name="Prep Cancel", type="prep")
        t1 = KDSTicket.objects.create(session_key=order.session_key, kds_instance=inst, items=[], status="pending")
        t2 = KDSTicket.objects.create(session_key=order.session_key, kds_instance=inst, items=[], status="in_progress")

        from shopman.shop.services.kds import cancel_tickets

        count = cancel_tickets(order)

        assert count == 2
        t1.refresh_from_db()
        t2.refresh_from_db()
        assert t1.status == "cancelled"
        assert t2.status == "cancelled"
        assert t1.cancelled_at is not None
        assert t2.cancelled_at is not None

    @pytest.mark.django_db
    def test_cancel_tickets_returns_zero_when_no_open_tickets(self):
        """cancel_tickets() returns 0 without error when no open tickets exist."""
        from shopman.orderman.models import Order

        from shopman.backstage.models import KDSInstance, KDSTicket
        from shopman.shop.models import Channel
        channel = Channel.objects.create(ref="kds-cancel-2", name="KDS Cancel 2")
        order = Order.objects.create(
            ref="KDS-CANCEL-002", channel_ref=channel.ref, session_key="sess-kds-cancel-002", status=Order.Status.PREPARING, total_q=1000,
        )
        inst = KDSInstance.objects.create(ref="prep-cancel-2", name="Prep Cancel 2", type="prep")
        # Ticket already done — not "open"
        KDSTicket.objects.create(session_key=order.session_key, kds_instance=inst, items=[], status="done")

        from shopman.shop.services.kds import cancel_tickets

        count = cancel_tickets(order)
        assert count == 0

    @pytest.mark.django_db
    def test_cancel_tickets_returns_zero_for_order_with_no_tickets(self):
        """cancel_tickets() is safe on orders with no tickets at all."""
        from shopman.orderman.models import Order

        from shopman.shop.models import Channel
        channel = Channel.objects.create(ref="kds-cancel-3", name="KDS Cancel 3")
        order = Order.objects.create(
            ref="KDS-CANCEL-003", channel_ref=channel.ref, status=Order.Status.ACCEPTED, total_q=1000,
        )

        from shopman.shop.services.kds import cancel_tickets

        count = cancel_tickets(order)
        assert count == 0

    @pytest.mark.django_db
    def test_on_all_tickets_done_noop_if_not_all_done(self):
        from shopman.orderman.models import Order

        from shopman.backstage.models import KDSInstance, KDSTicket
        from shopman.shop.models import Channel
        channel = Channel.objects.create(ref="kds-test2", name="KDS Test 2")
        order = Order.objects.create(
            ref="KDS-ORD-002", channel_ref=channel.ref, session_key="sess-kds-ord-002", status=Order.Status.PREPARING, total_q=1000,
        )
        inst = KDSInstance.objects.create(ref="prep-2", name="Prep 2", type="prep")
        KDSTicket.objects.create(session_key=order.session_key, kds_instance=inst, items=[], status="done")
        KDSTicket.objects.create(session_key=order.session_key, kds_instance=inst, items=[], status="pending")

        from shopman.shop.services.kds import on_all_tickets_done

        result = on_all_tickets_done(order)

        assert result is False
        order.refresh_from_db()
        assert order.status == Order.Status.PREPARING


# ══════════════════════════════════════════════════════════════════════
# services/checkout.py
# ══════════════════════════════════════════════════════════════════════


class TestCheckoutService:

    @patch("shopman.shop.services.checkout.Channel")
    @patch("shopman.shop.services.checkout.ChannelConfig")
    @patch("shopman.shop.services.checkout.sessions")
    @pytest.mark.django_db
    def test_process_applies_data_and_commits(
        self, mock_sessions, mock_cfg, mock_channel
    ):
        from shopman.orderman.services.commit import CommitResult

        from shopman.shop.config import ChannelConfig
        from shopman.shop.services.checkout import process
        mock_cfg.for_channel.return_value = ChannelConfig()
        mock_sessions.commit_session.return_value = CommitResult(order_ref="ORD-001", status="committed", total_q=1000, items_count=1)
        mock_sessions.modify_session.return_value.items = [{"line_total_q": 1000}]
        mock_sessions.modify_session.return_value.rev = 1

        result = process(
            session_key="sess-123",
            channel_ref="web",
            data={"fulfillment_type": "delivery", "customer": {"name": "João"}},
            idempotency_key="idem-123",
            expected_total_q=1000,
            expected_revision=0,
        )

        mock_sessions.modify_session.assert_called_once()
        mock_sessions.commit_session.assert_called_once()
        assert result.order_ref == "ORD-001"

    @patch("shopman.shop.services.checkout.Channel")
    @patch("shopman.shop.services.checkout.ChannelConfig")
    @patch("shopman.shop.services.checkout.sessions")
    @pytest.mark.django_db
    def test_process_reprices_even_with_no_data(
        self, mock_sessions, mock_cfg, mock_channel
    ):
        from shopman.orderman.services.commit import CommitResult

        from shopman.shop.config import ChannelConfig
        from shopman.shop.services.checkout import process
        mock_cfg.for_channel.return_value = ChannelConfig()
        mock_sessions.commit_session.return_value = CommitResult(order_ref="ORD-002", status="committed", total_q=500, items_count=1)
        mock_sessions.modify_session.return_value.items = [{"line_total_q": 500}]
        mock_sessions.modify_session.return_value.rev = 1

        process(
            session_key="sess-456",
            channel_ref="web",
            data={},
            idempotency_key="idem-456",
            expected_total_q=500,
            expected_revision=0,
        )

        mock_sessions.modify_session.assert_called_once()
        mock_sessions.commit_session.assert_called_once()


# ══════════════════════════════════════════════════════════════════════
# services/customer.py
# ══════════════════════════════════════════════════════════════════════


class TestCustomerService:

    @patch("shopman.shop.services.customer._customers_available", return_value=False)
    def test_ensure_noop_without_customers_app(self, mock_avail):
        from shopman.shop.services.customer import ensure

        order = _make_order()
        ensure(order)
        order.save.assert_not_called()

    @patch("shopman.shop.services.customer._update_insights")
    @patch("shopman.shop.services.customer._create_timeline_event")
    @patch("shopman.shop.services.customer._save_delivery_address")
    @patch("shopman.shop.services.customer.get_adapter")
    @patch("shopman.shop.services.customer._customers_available", return_value=True)
    def test_ensure_phone_strategy(self, mock_avail, mock_get_adapter, mock_addr, mock_timeline, mock_insights):
        from shopman.shop.services.customer import ensure

        customer = {"ref": "CLI-001", "first_name": "João", "last_name": "Silva", "phone": "+5543999999999"}
        adapter = MagicMock()
        adapter.get_customer_by_phone.return_value = customer
        mock_get_adapter.return_value = adapter

        order = _make_order(
            handle_ref="+5543999999999",
            snapshot={"data": {"customer": {"phone": "+5543999999999", "name": "João Silva"}}, "items": []},
        )

        ensure(order)

        assert order.data["customer_ref"] == "CLI-001"
        order.save.assert_called()

    @patch("shopman.shop.services.customer._update_insights")
    @patch("shopman.shop.services.customer._create_timeline_event")
    @patch("shopman.shop.services.customer._save_delivery_address")
    @patch("shopman.shop.services.customer._customers_available", return_value=True)
    def test_ensure_uses_registered_strategy(self, mock_avail, mock_addr, mock_timeline, mock_insights):
        """A strategy registered for a channel_ref is called instead of the default."""
        import shopman.shop.services.customer as svc_module
        from shopman.shop.services.customer import ensure, register_strategy

        customer = {"ref": "CUSTOM-001", "first_name": "", "last_name": "", "phone": ""}
        custom_fn = MagicMock(return_value=customer)

        original = svc_module._STRATEGIES.copy()
        try:
            register_strategy("test-channel", custom_fn)
            order = _make_order(channel_ref="test-channel")
            order.data = {}
            ensure(order)
            custom_fn.assert_called_once_with(order)
            assert order.data["customer_ref"] == "CUSTOM-001"
        finally:
            svc_module._STRATEGIES.clear()
            svc_module._STRATEGIES.update(original)

    @patch("shopman.shop.services.customer._update_insights")
    @patch("shopman.shop.services.customer._create_timeline_event")
    @patch("shopman.shop.services.customer._save_delivery_address")
    @patch("shopman.shop.services.customer.get_adapter")
    @patch("shopman.shop.services.customer._customers_available", return_value=True)
    def test_ensure_falls_back_to_phone_when_no_strategy(
        self, mock_avail, mock_get_adapter, mock_addr, mock_timeline, mock_insights
    ):
        """Unrecognised channel with no registered strategy falls back to phone."""
        import shopman.shop.services.customer as svc_module
        from shopman.shop.services.customer import ensure

        customer = {"ref": "CLI-002", "first_name": "Ana", "last_name": "", "phone": "+5543888888888"}
        adapter = MagicMock()
        adapter.get_customer_by_phone.return_value = customer
        mock_get_adapter.return_value = adapter

        original = svc_module._STRATEGIES.copy()
        try:
            # Remove all strategies to simulate unregistered channel
            svc_module._STRATEGIES.clear()
            order = _make_order(
                channel_ref="unknown-channel",
                handle_ref="+5543888888888",
                snapshot={"data": {"customer": {"phone": "+5543888888888"}}, "items": []},
            )
            order.data = {}
            ensure(order)
            assert order.data["customer_ref"] == "CLI-002"
        finally:
            svc_module._STRATEGIES.clear()
            svc_module._STRATEGIES.update(original)


# ══════════════════════════════════════════════════════════════════════
# services/availability.py — bundle expansion (WP-CL2-1)
# ══════════════════════════════════════════════════════════════════════


class TestAvailabilityBundles:
    """availability.check() expands bundles and validates each component."""

    def _make_check_result(
        self,
        *,
        ok=True,
        available_qty=Decimal("100"),
        orderable_ceiling=None,
        is_tracked=True,
        error_code=None,
        is_paused=False,
    ):
        return {
            "ok": ok,
            "available_qty": available_qty,
            "orderable_ceiling": orderable_ceiling,
            "is_tracked": is_tracked,
            "is_paused": is_paused,
            "is_planned": False,
            "breakdown": {},
            "error_code": error_code,
            "is_bundle": False,
            "failed_sku": None,
        }

    def test_bundle_all_components_available(self):
        """Bundle with all components available → ok=True, is_bundle=True, available_qty=min constructable."""
        from shopman.shop.services import availability

        bundle_qty = Decimal("1")
        components = [
            {"sku": "FARINHA-001", "qty": Decimal("2")},
            {"sku": "MANTEIGA-001", "qty": Decimal("1")},
        ]

        # FARINHA has 50 units → 50/2=25 bundles
        # MANTEIGA has 200 units → 200/1=200 bundles
        # min = 25
        def fake_check(sku, qty, *, channel_ref=None, target_date=None, session_key="", line_sku=""):
            if sku == "FARINHA-001":
                return {**self._make_check_result(available_qty=Decimal("50")), "is_bundle": False, "failed_sku": None}
            return {**self._make_check_result(available_qty=Decimal("200")), "is_bundle": False, "failed_sku": None}

        with patch("shopman.shop.services.availability.check", side_effect=fake_check):
            result = availability._check_bundle("BUNDLE-001", bundle_qty, components, channel_ref=None, target_date=None)

        assert result["ok"] is True
        assert result["is_bundle"] is True
        assert result["failed_sku"] is None
        assert result["available_qty"] == Decimal("25")

    def test_mixed_bundle_preserves_tracked_component_limit(self):
        """An untracked component neither erases nor fabricates tracked supply."""
        from shopman.shop.services import availability

        components = [
            {"sku": "TRACKED", "qty": Decimal("2")},
            {"sku": "UNTRACKED", "qty": Decimal("1")},
        ]

        def fake_check(sku, qty, *, channel_ref=None, target_date=None, session_key="", line_sku=""):
            if sku == "TRACKED":
                return self._make_check_result(
                    available_qty=Decimal("8"),
                    orderable_ceiling=Decimal("8"),
                    is_tracked=True,
                )
            return self._make_check_result(
                available_qty=None,
                orderable_ceiling=None,
                is_tracked=False,
            )

        with patch("shopman.shop.services.availability.check", side_effect=fake_check):
            result = availability._check_bundle(
                "MIXED", Decimal("1"), components,
                channel_ref=None, target_date=None,
            )

        assert result["ok"] is True
        assert result["available_qty"] == Decimal("4")
        assert result["orderable_ceiling"] == Decimal("4")
        assert result["is_tracked"] is True
        assert result["_component_tracking"] == {
            "TRACKED": True,
            "UNTRACKED": False,
        }

    def test_bundle_component_out_of_stock(self):
        """Bundle with 1 component insufficient stock → ok=False, failed_sku set."""
        from shopman.shop.services import availability

        bundle_qty = Decimal("1")
        components = [
            {"sku": "FARINHA-001", "qty": Decimal("2")},
            {"sku": "MANTEIGA-001", "qty": Decimal("1")},
        ]

        def fake_check(sku, qty, *, channel_ref=None, target_date=None, session_key="", line_sku=""):
            if sku == "FARINHA-001":
                return {
                    "ok": False, "available_qty": Decimal("0"),
                    "is_paused": False, "is_planned": False,
                    "breakdown": {}, "error_code": "insufficient_supply",
                    "is_bundle": False, "failed_sku": None,
                }
            return {
                "ok": True, "available_qty": Decimal("200"),
                "is_paused": False, "is_planned": False,
                "breakdown": {}, "error_code": None,
                "is_bundle": False, "failed_sku": None,
            }

        with patch("shopman.shop.services.availability.check", side_effect=fake_check):
            result = availability._check_bundle("BUNDLE-001", bundle_qty, components, channel_ref=None, target_date=None)

        assert result["ok"] is False
        assert result["is_bundle"] is True
        assert result["failed_sku"] == "FARINHA-001"
        assert result["error_code"] == "insufficient_supply"

    def test_bundle_components_are_checked_as_components(self):
        """Componente é conferido dentro do kit (``_dentro_do_kit``): fora da listagem
        não recusa o kit (a caixa física da caixa presente não é vendável
        avulsa e mesmo assim compõe o kit). Estoque e pausa continuam valendo."""
        from shopman.shop.services import availability

        calls = []

        def fake_check(sku, qty, *, channel_ref=None, target_date=None, session_key="", line_sku=""):
            calls.append(availability._DENTRO_DO_KIT.get())
            return {
                "ok": True, "available_qty": Decimal("5"),
                "is_paused": False, "is_planned": False,
                "breakdown": {}, "error_code": None,
                "is_bundle": False, "failed_sku": None,
            }

        with patch("shopman.shop.services.availability.check", side_effect=fake_check):
            result = availability._check_bundle(
                "BUNDLE-001", Decimal("1"), [{"sku": "COMP-A", "qty": Decimal("1")}],
                channel_ref="ifood", target_date=None,
            )

        assert result["ok"] is True
        assert calls == [True]
        assert availability._DENTRO_DO_KIT.get() is False

    def test_bundle_component_paused(self):
        """Bundle with 1 component paused → ok=False, error_code=paused."""
        from shopman.shop.services import availability

        bundle_qty = Decimal("1")
        components = [{"sku": "COMP-A", "qty": Decimal("1")}]

        def fake_check(sku, qty, *, channel_ref=None, target_date=None, session_key="", line_sku=""):
            return {
                "ok": False, "available_qty": Decimal("0"),
                "is_paused": True, "is_planned": False,
                "breakdown": {}, "error_code": "paused",
                "is_bundle": False, "failed_sku": None,
            }

        with patch("shopman.shop.services.availability.check", side_effect=fake_check):
            result = availability._check_bundle("BUNDLE-001", bundle_qty, components, channel_ref=None, target_date=None)

        assert result["ok"] is False
        assert result["error_code"] == "paused"
        assert result["failed_sku"] == "COMP-A"

    def test_simple_product_not_expanded(self):
        """Non-bundle SKU: _expand_if_bundle returns None, check proceeds normally."""
        from shopman.offerman.exceptions import CatalogError

        from shopman.shop.services.availability import _expand_if_bundle
        with patch("shopman.shop.adapters.catalog.expand_bundle", side_effect=CatalogError("NOT_A_BUNDLE", sku="PAO-001")):
            result = _expand_if_bundle("PAO-001", Decimal("1"))

        assert result is None

    def test_bundle_same_sku_guard(self):
        """If expand returns single element with same SKU, treat as simple product."""
        from shopman.shop.services.availability import _expand_if_bundle

        with patch("shopman.shop.adapters.catalog.expand_bundle", return_value=[{"sku": "PAO-001", "qty": Decimal("1")}]):
            result = _expand_if_bundle("PAO-001", Decimal("1"))

        assert result is None


class TestAvailabilityReserveBundles:
    """reserve() creates one hold per bundle component."""

    def _make_status_bundle_ok(self):
        return {
            "ok": True,
            "available_qty": Decimal("10"),
            "is_paused": False,
            "is_planned": False,
            "breakdown": {},
            "error_code": None,
            "is_bundle": True,
            "failed_sku": None,
        }

    @patch("shopman.shop.services.availability.substitutes")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability._expand_if_bundle")
    @patch("shopman.shop.services.availability.check")
    def test_reserve_bundle_creates_one_hold_per_component(
        self, mock_check, mock_expand, mock_get_adapter, mock_substitutes
    ):
        """reserve(bundle) success → N holds created, all with reference=session_key."""
        from shopman.shop.services.availability import reserve

        mock_check.return_value = self._make_status_bundle_ok()
        mock_expand.return_value = [
            {"sku": "COMP-A", "qty": Decimal("2")},
            {"sku": "COMP-B", "qty": Decimal("1")},
        ]

        adapter = MagicMock()
        adapter.create_hold.side_effect = [
            {"success": True, "hold_id": "hold:1"},
            {"success": True, "hold_id": "hold:2"},
        ]
        mock_get_adapter.return_value = adapter
        mock_substitutes.find.return_value = []

        result = reserve(
            "BUNDLE-001", Decimal("1"),
            session_key="sess-abc",
            channel_ref=None,
        )

        assert result["ok"] is True
        assert result["is_bundle"] is True
        assert result["hold_ids"] == ["hold:1", "hold:2"]
        assert adapter.create_hold.call_count == 2
        # Each hold uses session_key as reference
        for call in adapter.create_hold.call_args_list:
            assert call.kwargs["reference"] == "sess-abc"
            assert call.kwargs["cart_source_sku"] == "BUNDLE-001"
            assert call.kwargs["cart_bundle_sku"] == "BUNDLE-001"

    @patch("shopman.shop.services.availability.substitutes")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability._expand_if_bundle")
    @patch("shopman.shop.services.availability.check")
    def test_reserve_bundle_failure_releases_created_holds(
        self, mock_check, mock_expand, mock_get_adapter, mock_substitutes
    ):
        """reserve(bundle) with mid-flight failure → no holds remain, substitutes populated."""
        from shopman.shop.services.availability import reserve

        mock_check.return_value = self._make_status_bundle_ok()
        mock_expand.return_value = [
            {"sku": "COMP-A", "qty": Decimal("2")},
            {"sku": "COMP-B", "qty": Decimal("1")},
        ]

        adapter = MagicMock()
        adapter.create_hold.side_effect = [
            {"success": True, "hold_id": "hold:1"},
            {"success": False, "error_code": "insufficient_supply"},
        ]
        mock_get_adapter.return_value = adapter
        mock_substitutes.find.return_value = [{"sku": "ALT-001"}]

        result = reserve(
            "BUNDLE-001", Decimal("1"),
            session_key="sess-abc",
            channel_ref=None,
        )

        assert result["ok"] is False
        assert result["error_code"] == "insufficient_supply"
        # Rollback: released the hold already created
        adapter.release_holds.assert_called_once_with(["hold:1"])

    @patch("shopman.shop.services.availability.substitutes")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability._expand_if_bundle")
    @patch("shopman.shop.services.availability.check")
    def test_reserve_mixed_bundle_holds_only_tracked_components(
        self, mock_check, mock_expand, mock_get_adapter, mock_substitutes
    ):
        from shopman.shop.services.availability import reserve

        mock_check.return_value = {
            **self._make_status_bundle_ok(),
            "is_tracked": True,
            "_component_tracking": {"TRACKED": True, "UNTRACKED": False},
        }
        mock_expand.return_value = [
            {"sku": "TRACKED", "qty": Decimal("2")},
            {"sku": "UNTRACKED", "qty": Decimal("1")},
        ]
        adapter = MagicMock()
        adapter.create_hold.return_value = {"success": True, "hold_id": "hold:tracked"}
        mock_get_adapter.return_value = adapter

        result = reserve("MIXED", Decimal("1"), session_key="sess-abc")

        assert result["ok"] is True
        assert result["hold_ids"] == ["hold:tracked"]
        assert result["untracked_skus"] == ["UNTRACKED"]
        adapter.create_hold.assert_called_once()
        assert adapter.create_hold.call_args.kwargs["sku"] == "TRACKED"


# ══════════════════════════════════════════════════════════════════════
# Module-level sanity: no imports from channels/ or shop/
# ══════════════════════════════════════════════════════════════════════


class TestNoForbiddenImports:

    SERVICE_MODULES = [
        "shopman.shop.services.stock",
        "shopman.shop.services.payment",
        "shopman.shop.services.customer",
        "shopman.shop.services.notification",
        "shopman.shop.services.fulfillment",
        "shopman.shop.services.loyalty",
        "shopman.shop.services.fiscal",
        "shopman.shop.services.cancellation",
        "shopman.shop.services.kds",
    ]

    @pytest.mark.parametrize("module_path", SERVICE_MODULES)
    def test_no_channels_or_shop_imports(self, module_path):
        """Verify services don't import from channels/ or shop/."""
        import importlib
        import inspect

        mod = importlib.import_module(module_path)
        source = inspect.getsource(mod)

        assert "from channels." not in source, f"{module_path} imports from channels/"
        assert "from channels " not in source, f"{module_path} imports from channels"
        assert "import channels." not in source, f"{module_path} imports channels"
        assert "from shop." not in source, f"{module_path} imports from shop/"
        assert "from shop " not in source, f"{module_path} imports from shop"
        assert "import shop." not in source, f"{module_path} imports shop"
