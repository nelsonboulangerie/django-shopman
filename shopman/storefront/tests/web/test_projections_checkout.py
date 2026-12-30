"""Unit tests for shopman.shop.projections.checkout.

Uses web fixtures from conftest.py. The CheckoutProjection builder
pulls together cart, customer context, payment methods, and shop config
into a frozen dataclass — tests verify stable shape and graceful
degradation when services are unavailable.
"""
from __future__ import annotations

import pytest
from django.test import RequestFactory

from shopman.shop.projections.types import PickupSlotProjection
from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
from shopman.storefront.presentation.checkout import CheckoutProjection, build_checkout
from shopman.storefront.presentation.types import PaymentMethodOptionProjection
from shopman.storefront.tests.identity_fakes import make_identity_view

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _request_with_cart_session(client):
    rf = RequestFactory()
    request = rf.get("/checkout/")
    request.session = client.session  # type: ignore[attr-defined]
    return request


def _request_anonymous(client):
    rf = RequestFactory()
    request = rf.get("/checkout/")
    request.session = client.session  # type: ignore[attr-defined]
    request.customer = None
    return request


def _identity(customer):
    return make_identity_view(
        subject_id=customer.uuid,
        name=customer.name,
        phone=customer.phone,
        email=customer.email or None,
    )


# ──────────────────────────────────────────────────────────────────────
# Shape
# ──────────────────────────────────────────────────────────────────────


class TestCheckoutProjectionShape:
    def test_returns_checkout_projection(self, cart_session):
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert isinstance(proj, CheckoutProjection)

    def test_carries_default_ddd(self, cart_session):
        # O checkout precisa do DDD padrão para normalizar telefone sem DDD mesmo
        # em acesso direto/SSR (sem passar pelo home). Sem isso o "55" (país) vira DDD.
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.default_ddd
        assert proj.default_ddd.isdigit()

    def test_is_immutable(self, cart_session):
        from dataclasses import FrozenInstanceError

        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        with pytest.raises(FrozenInstanceError):
            proj.customer_phone = "999"  # type: ignore[misc]

    def test_cart_embedded(self, cart_session, product):
        from shopman.storefront.presentation.cart import CartProjection

        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert isinstance(proj.cart, CartProjection)
        assert not proj.cart.is_empty
        assert len(proj.cart.items) == 1
        assert proj.cart.items[0].sku == product.sku

    def test_empty_cart_is_allowed(self, client):
        rf = RequestFactory()
        request = rf.get("/checkout/")
        request.session = client.session  # type: ignore[attr-defined]
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert isinstance(proj, CheckoutProjection)
        assert proj.cart.is_empty

    def test_unauthenticated_has_empty_addresses(self, cart_session):
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        # No customer attached to request — addresses should be empty
        assert proj.saved_addresses == ()
        assert proj.is_authenticated is False
        assert proj.requires_authentication is True
        assert proj.auth_action is not None
        assert proj.auth_action.href == "/login?next=/checkout"
        assert proj.actions[0].enabled is False
        assert proj.actions[0].reason == "Entre por telefone para continuar."
        assert proj.customer_phone == ""
        assert proj.customer_name == ""
        assert proj.preselected_address_id is None

    def test_authenticated_cart_can_checkout(self, cart_session, customer):
        request = _request_with_cart_session(cart_session)
        request.customer = _identity(customer)

        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.is_authenticated is True
        assert proj.requires_authentication is True
        assert proj.auth_action is None
        assert proj.actions[0].label == "Enviar pedido"
        assert proj.actions[0].enabled is True
        assert proj.actions[0].reason == ""

    def test_preselected_address_uses_default(self, cart_session):
        """Authenticated customer with a default address gets it pre-selected."""
        from shopman.guestman.models import Customer, CustomerAddress, PriceTier

        grp, _ = PriceTier.objects.get_or_create(
            ref="regular", defaults={"name": "Regular", "is_default": True}
        )
        cust = Customer.objects.create(
            ref="CUST-CHK", first_name="C", phone="11999999999", price_tiers=grp,
        )
        non_default = CustomerAddress.objects.create(
            customer=cust, label="work", formatted_address="Work",
        )
        default_addr = CustomerAddress.objects.create(
            customer=cust, label="home", formatted_address="Home", is_default=True,
        )
        request = _request_with_cart_session(cart_session)
        request.customer = _identity(cust)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.preselected_address_id == default_addr.id
        # Structured fields are surfaced for the picker.
        assert any(a.id == non_default.id for a in proj.saved_addresses)
        assert any(a.id == non_default.id and a.label_key == "work" for a in proj.saved_addresses)

    def test_loyalty_failure_preserves_addresses(
        self, cart_session, customer, customer_address, monkeypatch
    ):
        from shopman.guestman.contrib.loyalty import LoyaltyService

        from shopman.shop.projections import customer_context

        debug_calls = []

        def fail_balance(*args, **kwargs):
            raise RuntimeError("loyalty unavailable")

        def record_debug(message, *args, **kwargs):
            debug_calls.append((message, kwargs))

        monkeypatch.setattr(LoyaltyService, "get_balance", fail_balance)
        monkeypatch.setattr(customer_context.logger, "warning", record_debug)
        request = _request_with_cart_session(cart_session)
        request.customer = _identity(customer)

        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert len(proj.saved_addresses) == 1
        assert proj.loyalty_balance_q == 0
        assert proj.loyalty_value_display is None
        assert any(
            "customer_context_loyalty_balance_failed" in message
            and kwargs.get("exc_info") is True
            for message, kwargs in debug_calls
        )

    def test_address_failure_degrades_to_empty(self, cart_session, customer, monkeypatch):
        from shopman.guestman.services import address as address_service

        from shopman.shop.projections import customer_context

        debug_calls = []

        def fail_addresses(*args, **kwargs):
            raise RuntimeError("addresses unavailable")

        def record_debug(message, *args, **kwargs):
            debug_calls.append((message, kwargs))

        monkeypatch.setattr(address_service, "addresses", fail_addresses)
        monkeypatch.setattr(customer_context.logger, "warning", record_debug)
        request = _request_with_cart_session(cart_session)
        request.customer = _identity(customer)

        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.saved_addresses == ()
        assert proj.loyalty_balance_q == 0
        assert any(
            "customer_context_addresses_failed" in message
            and kwargs.get("exc_info") is True
            for message, kwargs in debug_calls
        )


# ──────────────────────────────────────────────────────────────────────
# Payment methods
# ──────────────────────────────────────────────────────────────────────


class TestPaymentMethods:
    def test_default_payment_method_from_channel(self, cart_session, channel):
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert len(proj.payment_methods) >= 1
        assert all(isinstance(m, PaymentMethodOptionProjection) for m in proj.payment_methods)
        # First method is default
        assert proj.payment_methods[0].is_default is True
        assert proj.default_payment_method == proj.payment_methods[0].ref

    def test_unmaterialized_channel_fails_closed(self, cart_session):
        """Sem canal no banco não há meio de pagamento a inventar: falha fechado (#1868)."""
        from shopman.shop.config import InstanceConfigurationError

        request = _request_with_cart_session(cart_session)
        with pytest.raises(InstanceConfigurationError):
            build_checkout(request=request, channel_ref="nonexistent-channel")

    def test_pix_method_has_portuguese_label(self, cart_session, channel):
        channel.config = channel.config or {}
        channel.config["payment"] = {"method": ["pix", "cash"]}
        channel.save(update_fields=["config"])

        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        pix = next((m for m in proj.payment_methods if m.ref == "pix"), None)
        assert pix is not None
        assert pix.label == "Pix"

    def test_remembered_checkout_choices_are_reused_when_still_available(
        self, cart_session, channel, customer, customer_address, monkeypatch
    ):
        """O toggle "lembrar" precisa ser leitura, não só escrita."""
        from shopman.guestman.models import CustomerAddress

        channel.config = channel.config or {}
        channel.config["payment"] = {"method": ["cash", "pix"]}
        channel.save(update_fields=["config"])
        work = CustomerAddress.objects.create(
            customer=customer,
            label="work",
            formatted_address="Avenida Paraná 500 - Centro - Londrina",
            route="Avenida Paraná",
            street_number="500",
            neighborhood="Centro",
            city="Londrina",
            is_default=False,
        )
        monkeypatch.setattr(
            "shopman.shop.projections.checkout.customer_checkout_defaults",
            lambda customer_ref, channel_ref: {
                "fulfillment_type": "delivery",
                "delivery_address_id": str(work.id),
                "payment_method": "pix",
            },
        )
        request = _request_with_cart_session(cart_session)
        request.customer = _identity(customer)

        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert "delivery" in proj.fulfillment_options
        assert proj.default_fulfillment_type == "delivery"
        assert proj.preselected_address_id == work.id
        assert proj.default_payment_method == "pix"

    def test_stale_checkout_choices_fall_back_to_current_capabilities(
        self, cart_session, customer, customer_address, monkeypatch
    ):
        monkeypatch.setattr(
            "shopman.shop.projections.checkout.customer_checkout_defaults",
            lambda customer_ref, channel_ref: {
                "fulfillment_type": "drone",
                "delivery_address_id": "999999",
                "payment_method": "bitcoin",
                "delivery_time_slot": "slot-that-no-longer-exists",
            },
        )
        request = _request_with_cart_session(cart_session)
        request.customer = _identity(customer)

        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)

        assert proj.default_fulfillment_type == proj.fulfillment_options[0]
        assert proj.preselected_address_id == customer_address.id
        assert proj.default_payment_method == proj.payment_methods[0].ref
        assert proj.earliest_slot_ref != "slot-that-no-longer-exists"


# ──────────────────────────────────────────────────────────────────────
# Pickup slots
# ──────────────────────────────────────────────────────────────────────


class TestPickupSlots:
    def test_slots_are_pickup_slot_projections(self, cart_session):
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert all(isinstance(s, PickupSlotProjection) for s in proj.pickup_slots)

    def test_slots_have_ref_label_starts_at(self, cart_session):
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        if proj.pickup_slots:
            slot = proj.pickup_slots[0]
            assert slot.ref
            assert slot.label
            assert slot.starts_at
            assert isinstance(slot.enabled, bool)
            assert isinstance(slot.reason, str)
            assert isinstance(slot.is_earliest, bool)

    def test_slots_use_delivery_date_from_projection_context(self, cart_session, monkeypatch):
        seen_dates = []
        seen_channels = []

        def fake_slots(cart_skus, *, delivery_date="", channel_ref=None, on_lot=None, cart_lines=None):
            seen_dates.append(delivery_date)
            # O canal chega à grade: é ele que diz o prazo de aceite (#3266).
            seen_channels.append(channel_ref)
            return {
                "pickup_slots": [
                    {
                        "ref": "slot-09",
                        "label": "A partir das 9h",
                        "starts_at": "09:00",
                        "enabled": False,
                        "reason": "SKU disponível a partir das 11h30.",
                        "is_earliest": False,
                    },
                    {
                        "ref": "slot-12",
                        "label": "A partir das 12h",
                        "starts_at": "12:00",
                        "enabled": True,
                        "reason": "",
                        "is_earliest": True,
                    },
                ],
                "earliest_slot_ref": "slot-12",
                "bottleneck_sku": "SKU",
                "ready_times": {"SKU": "11:30"},
            }

        monkeypatch.setattr(
            "shopman.storefront.services.pickup_slots.annotate_slots_for_checkout",
            fake_slots,
        )
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(
            request=request,
            channel_ref=STOREFRONT_CHANNEL_REF,
            delivery_date="2026-05-17",
        )

        assert seen_dates == ["2026-05-17"]
        assert seen_channels == [STOREFRONT_CHANNEL_REF]
        assert proj.earliest_slot_ref == "slot-12"
        assert proj.pickup_slots[0].enabled is False
        assert proj.pickup_slots[0].reason == "SKU disponível a partir das 11h30."


# ──────────────────────────────────────────────────────────────────────
# Shop config
# ──────────────────────────────────────────────────────────────────────


class TestShopConfig:
    def test_default_max_preorder_days(self, cart_session):
        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.max_preorder_days == 30  # default

    def test_closed_dates_json_is_valid(self, cart_session):
        import json

        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        parsed = json.loads(proj.closed_dates_json)
        assert isinstance(parsed, list)

    def test_custom_max_preorder_days(self, cart_session, shop_instance):
        shop_instance.defaults = {"max_preorder_days": 14}
        shop_instance.save(update_fields=["defaults"])

        request = _request_with_cart_session(cart_session)
        proj = build_checkout(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assert proj.max_preorder_days == 14
