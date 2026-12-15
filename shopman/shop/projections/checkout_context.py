"""Checkout context — read-side facades for the checkout flow.

Clean read facades (policy/data, no presentation): channel payment methods,
preorder config, session held qty and loyalty balance. The stock decision is not here: it is
Stockman's, read through ``catalog_context.session_line_promise``. Lives in the
orchestrator read-side (``shop/projections/``).

The checkout read-models (dates, remembered defaults) live in
``shop/projections/checkout.py`` (data) + ``storefront/presentation/checkout.py``
(display).
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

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
    """Return (max_preorder_days, closed_dates) from shop defaults."""
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        max_preorder_days = int((shop.defaults or {}).get("max_preorder_days", 30)) if shop else 30
        closed_dates = ((shop.defaults or {}).get("closed_dates", [])) if shop else []
        return max_preorder_days, closed_dates
    except Exception:
        logger.warning("checkout_context.preorder_config_failed", exc_info=True)
        return 30, []


def session_held_qty(session_key: str, *, target_date: date | None = None) -> dict[str, Decimal]:
    """Quanto a própria sessão já reserva, por SKU (uma consulta).

    Com ``target_date``, só as reservas daquela data; sem data, todas as ativas.
    ``Decimal``: produto vendido por peso não pode perder a fração.
    """
    if not session_key:
        return {}
    from shopman.stockman import StockHolds

    held: dict[str, Decimal] = {}
    for hold in StockHolds.find_active_by_reference(session_key):
        if target_date is not None and hold.target_date != target_date:
            continue
        held[hold.sku] = held.get(hold.sku, Decimal("0")) + Decimal(str(hold.quantity))
    return held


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
