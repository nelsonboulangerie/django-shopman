"""Storefront context — read-side facades for storefront-facing read paths.

Small, pure queries that collect contextual state (v1 views and presentation
builders consume them through this stable import path):

- ``popular_skus`` — most-favourited SKUs across customer insights.
- ``session_pricing_hints`` — fulfillment type + subtotal from the active
  cart session, matching what DiscountModifier sees at checkout.
- ``device_trust_period`` — the device-trust period as the customer says it,
  read from the auth service (Presentation never reads ``shop.services``).

A clean read facade (policy/data, no presentation), so it lives in the
orchestrator read-side (``shop/projections/``).

The minimum-order progress and upsell read-models drained to
``shop/projections/cart.py`` (data) + ``storefront/presentation`` (display).
"""

from __future__ import annotations

import logging

from shopman.guestman.contrib.insights import InsightService

logger = logging.getLogger(__name__)

DEFAULT_STOREFRONT_CHANNEL_REF = "web"


def popular_skus(limit: int = 5) -> set[str]:
    """Aggregate favourite SKUs across customer insights.

    Returns a set of SKUs ordered by frequency×qty. Falls back to an empty
    set if guestman insights are unavailable or return nothing.
    """
    try:
        insights = InsightService.favorite_product_samples(limit=200)
        sku_counts: dict[str, int] = {}
        for favorites in insights:
            if not favorites:
                continue
            for fav in favorites:
                sku = fav.get("sku", "") if isinstance(fav, dict) else str(fav)
                if not sku:
                    continue
                qty = fav.get("qty", 1) if isinstance(fav, dict) else 1
                sku_counts[sku] = sku_counts.get(sku, 0) + qty
        if not sku_counts:
            return set()
        sorted_skus = sorted(sku_counts, key=sku_counts.get, reverse=True)
        return set(sorted_skus[:limit])
    except Exception as e:
        logger.warning("popular_skus_failed: %s", e, exc_info=True)
        return set()


def session_pricing_hints(request, session=None) -> tuple[str, int]:
    """Return ``(fulfillment_type, subtotal_q)`` from the active cart session.

    ``session``: a sacola aberta, de qualquer canal, quando quem pergunta já a tem;
    sem ela, é a do visitante do site.

    Feeds ``CatalogService.get_price``'s context so the menu shows the same
    discounts the checkout will apply. Returns ``("", 0)`` when there is no
    active session or when anything in the lookup fails.
    """
    if session is None and request is None:
        return "", 0
    try:
        if session is not None:
            return _pricing_hints_of(session)
        from shopman.orderman.models import Session

        from shopman.shop.models import Channel

        key = request.session.get("cart_session_key")
        if not key:
            return "", 0
        ch = Channel.objects.filter(ref=DEFAULT_STOREFRONT_CHANNEL_REF).first()
        if not ch:
            return "", 0
        sess = Session.objects.filter(
            session_key=key,
            channel_ref=ch.ref,
            state="open",
        ).first()
        if not sess:
            return "", 0
        return _pricing_hints_of(sess)
    except Exception as e:
        logger.warning("session_pricing_hints_failed: %s", e, exc_info=True)
        return "", 0


def _pricing_hints_of(session) -> tuple[str, int]:
    # Base do ``min_order_q`` igual à do carrinho (DiscountModifier): só linhas
    # de MERCADORIA — exclui a taxa de entrega. Senão uma promo com mínimo
    # apareceria no menu com base diferente da que o carrinho aplica (D1).
    total = sum(
        int(line.get("line_total_q", 0) or 0)
        for line in (session.items or [])
        if line.get("sku") != "__DELIVERY_FEE__"
        and (line.get("meta") or {}).get("type") != "delivery_fee"
    )
    return (session.data or {}).get("fulfillment_type") or "", total


def device_trust_period() -> str:
    """O prazo da confiança do dispositivo salvo, dito como o cliente fala ("6 meses").

    Fachada de leitura para a Presentation da Loja, que não importa
    ``shop.services`` (R-A, ADR-014). A fonte é o service de auth.
    """
    from shopman.shop.services.auth import device_trust_period_display

    return device_trust_period_display()
