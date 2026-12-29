"""
WP-DF-3 — Tests for hold adoption by quantity.

Scenarios from DRIFT-FIX-PLAN.md:

- add X twice → commit adopts two holds totaling qty=4
- add then update up → reserve total=5
- add then update down → reserve total=2 (FIFO release + compensating hold)
- add then remove → zero holds
- reconcile shortage → error, no mutation
- leftover release → Hold Y released on remove, not on commit leftover sweep

These tests use mocks for the adapter and `_load_session_holds_for_sku` so
they exercise the pure orchestration logic without a seeded Stockman.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, call, patch

import pytest

from shopman.shop.models import Channel

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

# ── helpers ──


def _ok_status(available=100):
    return {
        "ok": True,
        "available_qty": Decimal(str(available)),
        "is_paused": False,
        "is_planned": False,
        "breakdown": {},
        "error_code": None,
        "is_bundle": False,
        "failed_sku": None,
    }


def _shortage_status(available=0):
    return {
        "ok": False,
        "available_qty": Decimal(str(available)),
        "is_paused": False,
        "is_planned": False,
        "breakdown": {},
        "error_code": "insufficient_supply",
        "is_bundle": False,
        "failed_sku": None,
    }


def _make_order(ref="ORD-001", items=None, session_key="sess-1"):
    order = MagicMock()
    order.ref = ref
    order.channel_ref = "web"
    order.session_key = session_key
    order.data = {}
    order.snapshot = {"items": items or [], "data": {}}
    return order


# ══════════════════════════════════════════════════════════════════════
# services.stock.hold — adoption by quantity at commit time
# ══════════════════════════════════════════════════════════════════════


class TestHoldAdoptionByQuantity:
    """Commit-time adoption consumes session holds until required qty is met."""

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_add_twice_adopts_both_holds(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        """add(X, 2) + add(X, 2) → commit → two holds adopted, total qty=4."""
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {
            "X": [
                ("hold:A", Decimal("2")),
                ("hold:B", Decimal("2")),
            ],
        }

        order = _make_order(items=[{"sku": "X", "qty": "4"}])
        hold(order)

        adapter.create_hold.assert_not_called()
        adapter.release_holds.assert_not_called()
        entries = order.data["hold_ids"]
        assert {e["hold_id"] for e in entries} == {"hold:A", "hold:B"}
        assert sum(Decimal(str(e["qty"])) for e in entries) == Decimal("4")

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_partial_session_holds_fills_remainder_with_fresh_hold(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        """Session covers qty=2 of required=5 → adopt 2, create fresh 3."""
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        adapter.create_hold.return_value = {"success": True, "hold_id": "hold:FRESH"}
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {
            "X": [("hold:A", Decimal("2"))],
        }

        order = _make_order(items=[{"sku": "X", "qty": "5"}])
        hold(order)

        adapter.create_hold.assert_called_once()
        assert adapter.create_hold.call_args.kwargs["qty"] == Decimal("3")

        entries = order.data["hold_ids"]
        assert {e["hold_id"] for e in entries} == {"hold:A", "hold:FRESH"}

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_overshoot_hold_adopted_whole(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        """Overshoot hold is adopted whole, mas a qty registrada é a do PEDIDO.

        A sobre-reserva é benigna; o sobre-CONSUMO não — o fulfill baixa
        exatamente o que está em hold_ids, então registrar a qty do hold
        baixaria mais estoque que a venda.
        """
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {
            "X": [
                ("hold:A", Decimal("2")),
                ("hold:B", Decimal("3")),  # overshoots: 2+3=5 > required=4
            ],
        }

        order = _make_order(items=[{"sku": "X", "qty": "4"}])
        hold(order)

        # Both holds adopted whole; no fresh hold needed; no release.
        adapter.release_holds.assert_not_called()
        adapter.create_hold.assert_not_called()

        entries = order.data["hold_ids"]
        assert {e["hold_id"] for e in entries} == {"hold:A", "hold:B"}
        assert sum(Decimal(str(e["qty"])) for e in entries) == Decimal("4")

    @patch("shopman.shop.services.stock._retag_hold_for_order")
    @patch("shopman.shop.services.stock._load_session_holds")
    @patch("shopman.shop.services.stock.get_adapter")
    def test_leftover_holds_released(
        self, mock_get_adapter, mock_load, mock_retag,
    ):
        """Session hold for SKU not in order → released at commit (safety net)."""
        from shopman.shop.services.stock import hold

        adapter = MagicMock()
        adapter.expand_bundle.side_effect = Exception("NOT_A_BUNDLE")
        mock_get_adapter.return_value = adapter
        mock_load.return_value = {
            "X": [("hold:X1", Decimal("2"))],
            "Y": [("hold:Y1", Decimal("1"))],  # leftover — Y not in order
        }

        order = _make_order(items=[{"sku": "X", "qty": "2"}])
        hold(order)

        adapter.release_holds.assert_called_once_with(["hold:Y1"])


# ══════════════════════════════════════════════════════════════════════
# services.availability.reconcile — mid-cart hold adjustment
# ══════════════════════════════════════════════════════════════════════


class TestReconcileSimple:
    """reconcile() for non-bundle SKUs covers add → update up/down → remove."""

    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_noop_when_already_at_target(
        self, mock_check, mock_get_adapter, mock_load_sku,
    ):
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [("hold:A", Decimal("3"))]
        adapter = MagicMock()
        mock_get_adapter.return_value = adapter

        result = reconcile("X", Decimal("3"), session_key="s1", channel_ref="web")

        assert result["ok"] is True
        adapter.create_hold.assert_not_called()
        adapter.release_holds.assert_not_called()

    @patch("shopman.shop.services.availability._reserve_listing_gate_error", return_value=None)
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability.substitutes")
    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_grow_creates_delta_hold(
        self, mock_check, mock_get_adapter, mock_load_sku, mock_alts, mock_expand, mock_gate,
    ):
        """update_qty from 2 → 5 creates a fresh hold for the delta=3."""
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [("hold:A", Decimal("2"))]
        adapter = MagicMock()
        adapter.create_hold.return_value = {
            "success": True, "hold_id": "hold:GROW",
        }
        mock_get_adapter.return_value = adapter

        result = reconcile("X", Decimal("5"), session_key="s1", channel_ref="web")

        assert result["ok"] is True
        adapter.release_holds.assert_not_called()
        adapter.create_hold.assert_called_once()
        kwargs = adapter.create_hold.call_args.kwargs
        assert kwargs["sku"] == "X"
        assert kwargs["qty"] == Decimal("3")
        assert kwargs["reference"] == "s1"
        mock_check.assert_not_called()
        assert result["hold_ids"] == ["hold:GROW"]

    @patch("shopman.shop.services.availability._reserve_listing_gate_error", return_value=None)
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability.substitutes")
    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_grow_shortage_returns_error(
        self, mock_check, mock_get_adapter, mock_load_sku, mock_alts, mock_expand, mock_gate,
    ):
        """Hold refusal on grow → explain with check(), no session mutation."""
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [("hold:A", Decimal("5"))]
        mock_check.return_value = _shortage_status(available=3)
        mock_alts.find.return_value = [{"sku": "ALT-1"}]
        adapter = MagicMock()
        adapter.create_hold.return_value = {
            "success": False, "error_code": "insufficient_supply",
        }
        mock_get_adapter.return_value = adapter

        result = reconcile("X", Decimal("999"), session_key="s1", channel_ref="web")

        assert result["ok"] is False
        assert result["error_code"] == "insufficient_supply"
        assert result["substitutes"] == [{"sku": "ALT-1"}]
        adapter.create_hold.assert_called_once()
        mock_check.assert_called_once()
        adapter.release_holds.assert_not_called()

    @pytest.mark.django_db  # a redução vive num savepoint
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_shrink_releases_fifo_no_overshoot(
        self, mock_check, mock_get_adapter, mock_load_sku, mock_expand,
    ):
        """Shrink that lands exactly on a hold boundary → no compensating hold."""
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [
            ("hold:A", Decimal("2")),  # FIFO first
            ("hold:B", Decimal("3")),
        ]
        adapter = MagicMock()
        mock_get_adapter.return_value = adapter

        # current=5, new=3 → diff=2 → release A (2), released=2, overshoot=0
        result = reconcile("X", Decimal("3"), session_key="s1", channel_ref="web")

        assert result["ok"] is True
        adapter.release_holds.assert_called_once_with(["hold:A"])
        adapter.create_hold.assert_not_called()

    @pytest.mark.django_db  # a redução vive num savepoint
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_shrink_with_overshoot_returns_remainder_as_same_reservation(
        self, mock_check, mock_get_adapter, mock_load_sku, mock_expand,
    ):
        """Shrink that overshoots last hold → the leftover returns as that hold's remainder."""
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [
            ("hold:A", Decimal("2")),
            ("hold:B", Decimal("3")),  # total=5
            ("hold:C", Decimal("2")),
        ]
        adapter = MagicMock()
        adapter.return_hold_remainder.return_value = [("hold:COMP", Decimal("2"))]
        mock_get_adapter.return_value = adapter

        # current=7, new=4 → diff=3 → release A(2), B(3) (released=5,
        # overshoot=2) → B's remainder of 2 goes back through the adapter.
        result = reconcile("X", Decimal("4"), session_key="s1", channel_ref="web")

        assert result["ok"] is True
        adapter.release_holds.assert_called_once_with(["hold:A", "hold:B"])
        adapter.create_hold.assert_not_called()
        adapter.return_hold_remainder.assert_called_once_with(
            "hold:B", Decimal("2"), channel_ref="web", ttl_minutes=30,
        )
        assert result["hold_ids"] == ["hold:COMP"]

    @pytest.mark.django_db
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    def test_reconcile_shrink_never_fails_when_remainder_cannot_return(
        self, mock_get_adapter, mock_load_sku, mock_expand,
    ):
        """Remainder that no longer fits → the shrink still succeeds; the session keeps what exists."""
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [("hold:A", Decimal("3"))]
        adapter = MagicMock()
        adapter.return_hold_remainder.return_value = []
        mock_get_adapter.return_value = adapter

        result = reconcile("X", Decimal("2"), session_key="s1", channel_ref="web")

        assert result["ok"] is True
        assert result["error_code"] is None
        assert result["released_ids"] == ["hold:A"]
        assert result["hold_ids"] == []

    @pytest.mark.django_db  # a redução vive num savepoint
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_zero_releases_all(
        self, mock_check, mock_get_adapter, mock_load_sku, mock_expand,
    ):
        """remove_item → reconcile(sku, 0) → release every session hold."""
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [
            ("hold:A", Decimal("2")),
            ("hold:B", Decimal("3")),
        ]
        adapter = MagicMock()
        mock_get_adapter.return_value = adapter

        result = reconcile("X", Decimal("0"), session_key="s1", channel_ref="web")

        assert result["ok"] is True
        adapter.release_holds.assert_called_once_with(["hold:A", "hold:B"])
        adapter.create_hold.assert_not_called()

    @patch("shopman.shop.services.availability._reserve_listing_gate_error", return_value=None)
    @patch("shopman.shop.services.availability._expand_if_bundle", return_value=None)
    @patch("shopman.shop.services.availability._load_session_holds_for_sku")
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_simple_scopes_holds_to_cart_line_sku(
        self, mock_check, mock_get_adapter, mock_load_sku, mock_expand, mock_gate,
    ):
        """A simple SKU line must not reconcile bundle-component holds with the same SKU."""
        from shopman.shop.services.availability import reconcile

        mock_load_sku.return_value = [("hold:A", Decimal("2"))]
        adapter = MagicMock()
        adapter.create_hold.return_value = {
            "success": True, "hold_id": "hold:GROW",
        }
        mock_get_adapter.return_value = adapter

        result = reconcile("X", Decimal("3"), session_key="s1", channel_ref="web")

        assert result["ok"] is True
        mock_load_sku.assert_called_once_with(
            "s1",
            "X",
            metadata_filters={"cart_source_sku": "X"},
        )
        kwargs = adapter.create_hold.call_args.kwargs
        assert kwargs["cart_source_sku"] == "X"
        mock_check.assert_not_called()

    def test_reconcile_bundle_zero_releases_all_parent_tagged_component_holds(self):
        """Removing qty=0 for a bundle releases all holds tagged to that bundle line."""
        from shopman.shop.services.availability import reconcile

        components = [
            {"sku": "COMP-A", "qty": Decimal("2")},
            {"sku": "COMP-B", "qty": Decimal("1")},
        ]
        adapter = MagicMock()
        adapter.find_holds_by_reference.side_effect = [
            [
                ("hold:A1", "COMP-A", Decimal("4")),
                ("hold:A2", "COMP-A", Decimal("2")),
            ],
            [("hold:B1", "COMP-B", Decimal("2"))],
        ]

        with patch(
            "shopman.shop.services.availability._expand_if_bundle",
            return_value=components,
        ), patch(
            "shopman.shop.services.availability.get_adapter",
            return_value=adapter,
        ):
            result = reconcile("COMBO", Decimal("0"), session_key="s1", channel_ref="web")

        metadata_filters = {
            "cart_source_sku": "COMBO",
            "cart_bundle_sku": "COMBO",
        }
        assert result["ok"] is True
        assert result["released_ids"] == ["hold:A1", "hold:A2", "hold:B1"]
        adapter.find_holds_by_reference.assert_has_calls([
            call("s1", sku="COMP-A", metadata_filters=metadata_filters),
            call("s1", sku="COMP-B", metadata_filters=metadata_filters),
        ])
        adapter.release_holds.assert_has_calls([
            call(["hold:A1", "hold:A2"]),
            call(["hold:B1"]),
        ])

    @patch("shopman.shop.services.availability._load_session_holds_for_sku", return_value=[])
    @patch("shopman.shop.services.availability._reserve_listing_gate_error", return_value=None)
    @patch("shopman.shop.services.availability.get_adapter")
    @patch("shopman.shop.services.availability.check")
    def test_reconcile_mixed_bundle_holds_only_tracked_component(
        self, mock_check, mock_get_adapter, mock_gate, mock_load,
    ):
        from shopman.shop.services.availability import _reconcile_bundle_components

        def component_status(sku, qty, **kwargs):
            return {
                **_ok_status(available=8 if sku == "TRACKED" else 0),
                "available_qty": Decimal("8") if sku == "TRACKED" else None,
                "orderable_ceiling": Decimal("8") if sku == "TRACKED" else None,
                "is_tracked": sku == "TRACKED",
            }

        mock_check.side_effect = component_status
        adapter = MagicMock()
        adapter.create_hold.return_value = {
            "success": True,
            "hold_id": "hold:tracked",
        }
        mock_get_adapter.return_value = adapter

        result = _reconcile_bundle_components(
            "MIXED",
            Decimal("1"),
            [
                {"sku": "TRACKED", "qty": Decimal("2")},
                {"sku": "UNTRACKED", "qty": Decimal("1")},
            ],
            session_key="s1",
            channel_ref="web",
            target_date=object(),
            ttl_minutes=30,
        )

        assert result["ok"] is True
        assert result["hold_ids"] == ["hold:tracked"]
        assert result["untracked_skus"] == ["UNTRACKED"]
        adapter.create_hold.assert_called_once()
        assert adapter.create_hold.call_args.kwargs["sku"] == "TRACKED"


# ══════════════════════════════════════════════════════════════════════
# Cart mutation integration — update_qty / remove_item invoke reconcile
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.django_db
class TestCartReconcileIntegration:
    """Minimal integration: cart mutation wiring calls reconcile with the
    line's SKU and the absolute new qty (not a delta).
    """

    def _setup_cart(self):
        from shopman.orderman.models import Session

        channel, _ = Channel.objects.get_or_create(
            ref="web",
            defaults={
                "name": "Web",
            },
        )
        session = Session.objects.create(
            session_key="sess-test-1",
            channel_ref=channel.ref,
            pricing_policy="internal",
            edit_policy="open",
            data={},
        )
        # Manually place a line in session.items (what ModifyService would do).
        session.update_items([
            {
                "line_id": "line-1",
                "sku": "X",
                "qty": 2,
                "unit_price_q": 1000,
                "line_total_q": 2000,
            },
        ])
        return channel, session

    def _request_with_session(self, session_key):
        request = MagicMock()
        request.session = {"cart_session_key": session_key}
        return request

    @patch("shopman.shop.services.cart.session_service")
    @patch("shopman.shop.services.cart.availability")
    def test_update_qty_calls_reconcile_with_absolute_new_qty(
        self, mock_availability, mock_session_service,
    ):
        from shopman.storefront.cart import CartService

        self._setup_cart()
        request = self._request_with_session("sess-test-1")

        # Sacola sem data: a reserva segue a regra de sempre.
        mock_availability.session_hold_dates.return_value = set()
        mock_availability.reconcile.return_value = {
            "ok": True,
            "hold_ids": [],
            "released_ids": [],
            "available_qty": Decimal("0"),
            "is_paused": False,
            "error_code": None,
            "substitutes": [],
        }

        CartService.update_qty(request, "line-1", 5)

        mock_availability.reconcile.assert_called_once()
        call_kwargs = mock_availability.reconcile.call_args.kwargs
        assert call_kwargs["sku"] == "X"
        assert call_kwargs["new_qty"] == Decimal("5")
        assert call_kwargs["session_key"] == "sess-test-1"
        mock_availability.bump_session_hold_expiry.assert_called_once_with("sess-test-1", channel_ref="web")

    @patch("shopman.shop.services.cart.session_service")
    @patch("shopman.shop.services.cart.availability")
    def test_update_qty_shortage_raises_and_does_not_modify(
        self, mock_availability, mock_session_service,
    ):
        from shopman.shop.services.cart import CartUnavailableError
        from shopman.storefront.cart import CartService

        self._setup_cart()
        request = self._request_with_session("sess-test-1")

        # Sacola sem data: a reserva segue a regra de sempre.
        mock_availability.session_hold_dates.return_value = set()
        mock_availability.reconcile.return_value = {
            "ok": False,
            "hold_ids": [],
            "released_ids": [],
            "available_qty": Decimal("3"),
            "is_paused": False,
            "error_code": "insufficient_supply",
            "substitutes": [],
        }
        # A linha segura 2: o 409 publica o TETO da linha (2 + 3 livres), não o livre.
        mock_availability.session_line_held_qty.return_value = Decimal("2")

        with pytest.raises(CartUnavailableError) as excinfo:
            CartService.update_qty(request, "line-1", 999)

        assert excinfo.value.sku == "X"
        assert excinfo.value.available_qty == 5
        mock_session_service.modify_session.assert_not_called()
        mock_availability.bump_session_hold_expiry.assert_not_called()

    @patch("shopman.shop.services.cart.session_service")
    @patch("shopman.shop.services.cart.availability")
    def test_remove_item_calls_reconcile_with_zero(
        self, mock_availability, mock_session_service,
    ):
        from shopman.storefront.cart import CartService

        self._setup_cart()
        request = self._request_with_session("sess-test-1")

        # Sacola sem data: a reserva segue a regra de sempre.
        mock_availability.session_hold_dates.return_value = set()
        mock_availability.reconcile.return_value = {
            "ok": True,
            "hold_ids": [],
            "released_ids": ["hold:A"],
            "available_qty": Decimal("0"),
            "is_paused": False,
            "error_code": None,
            "substitutes": [],
        }

        CartService.remove_item(request, "line-1")

        mock_availability.reconcile.assert_called_once()
        call_kwargs = mock_availability.reconcile.call_args.kwargs
        assert call_kwargs["sku"] == "X"
        assert call_kwargs["new_qty"] == Decimal("0")
        mock_availability.bump_session_hold_expiry.assert_called_once_with("sess-test-1", channel_ref="web")
        mock_session_service.modify_session.assert_called_once()

    @patch("shopman.shop.services.cart.session_service")
    @patch("shopman.shop.services.cart.availability")
    def test_add_item_bumps_session_hold_expiry_after_reserve(
        self, mock_availability, mock_session_service,
    ):
        from shopman.shop.services import cart as cart_mutations

        _channel, session = self._setup_cart()
        # Sacola sem data: a reserva segue a regra de sempre.
        mock_availability.session_hold_dates.return_value = set()
        mock_availability.off_sale_error.return_value = None  # está à venda
        mock_availability.reserve.return_value = {
            "ok": True,
            "hold_ids": ["hold:new"],
            "available_qty": Decimal("10"),
            "is_paused": False,
            "error_code": None,
            "substitutes": [],
        }
        # Sacola sem reserva datada antes: a régua de uma data por pedido não morde.
        mock_availability.session_hold_dates_around.return_value = (set(), set())
        mock_session_service.modify_session.return_value = session

        cart_mutations.add_item(
            session_key="sess-test-1",
            channel_ref="web",
            origin_channel="web",
            sku="Y",
            qty=1,
            unit_price_q=1000,
        )

        mock_availability.bump_session_hold_expiry.assert_called_once_with("sess-test-1", channel_ref="web")
