"""Checkout context — read-side facades for the checkout flow.

Clean read facades (policy/data, no presentation): channel payment methods,
preorder config and loyalty balance. The stock decision is not here: it is
Stockman's, read through ``catalog_context.session_line_promise``. Lives in the
orchestrator read-side (``shop/projections/``).

The checkout read-models (dates, remembered defaults) live in
``shop/projections/checkout.py`` (data) + ``storefront/presentation/checkout.py``
(display).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def payment_methods(channel_ref: str) -> list[str]:
    from shopman.shop.config import ChannelConfig
    from shopman.shop.models import Channel

    try:
        channel = Channel.objects.get(ref=channel_ref)
    except Channel.DoesNotExist:
        logger.warning("checkout_context.channel_missing channel=%s; only cash", channel_ref)
        return ["cash"]
    return ChannelConfig.for_channel(channel).payment.available_methods


def preorder_config() -> tuple[int, list]:
    """``(max_preorder_days, fechamentos)``: o dia de expediente especial não é fechamento."""
    try:
        from shopman.shop.models import Shop
        from shopman.shop.services import business_calendar

        shop = Shop.load()
        max_preorder_days = int((shop.defaults or {}).get("max_preorder_days", 30)) if shop else 30
        return max_preorder_days, business_calendar.closures(shop=shop) if shop else []
    except Exception:
        logger.warning("checkout_context.preorder_config_failed", exc_info=True)
        return 30, []


def loyalty_balance(customer_uuid) -> int:
    if not customer_uuid:
        return 0
    try:
        from shopman.guestman.contrib.loyalty import LoyaltyService

        balance = (
            LoyaltyService.get_balance_by_uuid(customer_uuid)
            if hasattr(LoyaltyService, "get_balance_by_uuid")
            else 0
        )
        if balance <= 0:
            from shopman.guestman.services import customer as customer_service

            customer_obj = customer_service.get_by_uuid(customer_uuid)
            if customer_obj:
                balance = LoyaltyService.get_balance(customer_obj.ref)
        return max(0, balance)
    except Exception:
        logger.exception("loyalty_balance_failed")
        return 0
