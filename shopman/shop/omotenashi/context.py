"""OmotenashiContext — single source of truth for temporal + personal context.

Reads the current time, the shop's opening hours, and any available customer
signal (name, birthday, history) and reduces them to a frozen dataclass that
templates, views, and copy resolution consume.

This replaces Alpine-side `new Date().getHours()` duplication scattered across
`home.html`, `temporal_greeting.html`, and ad-hoc views.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from django.http import HttpRequest
from django.utils import timezone
from shopman.utils.formatting import format_clock

logger = logging.getLogger(__name__)

# ── Moments of the day ─────────────────────────────────────────────────
#
# These are derived from hour-of-day crossed with the shop's opening state.
# A moment is a coarse-grained temporal lens — copy keys vary by moment when
# tone would shift (e.g. "cart empty at 7h" vs "cart empty at 18h closing").

MOMENT_MADRUGADA = "madrugada"   # shop closed, pre-opening
MOMENT_MANHA = "manha"           # morning, shop open
MOMENT_ALMOCO = "almoco"         # lunch
MOMENT_TARDE = "tarde"           # afternoon
MOMENT_FECHANDO = "fechando"     # ≤ 1h to closing
MOMENT_FECHADO = "fechado"       # shop closed, post-closing

ALL_MOMENTS = (
    MOMENT_MADRUGADA,
    MOMENT_MANHA,
    MOMENT_ALMOCO,
    MOMENT_TARDE,
    MOMENT_FECHANDO,
    MOMENT_FECHADO,
)

# ── Audience ───────────────────────────────────────────────────────────

AUDIENCE_ANON = "anon"           # not authenticated
AUDIENCE_NEW = "new"             # authenticated, 0 orders
AUDIENCE_RETURNING = "returning" # 1..N-1 orders
AUDIENCE_VIP = "vip"             # régua da casa: RFM campeão/fiel ou tier ouro/platina


# ── Dataclass ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class OmotenashiContext:
    # QUANDO
    now: datetime
    moment: str
    greeting: str
    shop_hint: str
    opens_at: str | None
    closes_at: str | None

    # QUEM
    audience: str
    customer_name: str | None
    is_birthday: bool
    days_since_last_order: int | None
    favorite_category: str | None

    # ── Factories ─────────────────────────────────────────────────

    @classmethod
    def from_request(cls, request: HttpRequest | None) -> OmotenashiContext:
        """Build context from an HTTP request. Safe even when request is None."""
        now = timezone.localtime()
        from shopman.shop.services.business_calendar import current_business_state

        state = current_business_state(now=now)
        moment = _compute_moment(now, state)
        greeting = _compute_greeting(now.hour)
        opens_at = state.opens_at
        closes_at = state.closes_at
        shop_hint = _compute_shop_hint(moment, opens_at, closes_at, state.message)

        audience, customer_name, is_birthday, days_since, fav_cat = _customer_signals(request, now.date())

        return cls(
            now=now,
            moment=moment,
            greeting=greeting,
            shop_hint=shop_hint,
            opens_at=opens_at,
            closes_at=closes_at,
            audience=audience,
            customer_name=customer_name,
            is_birthday=is_birthday,
            days_since_last_order=days_since,
            favorite_category=fav_cat,
        )

    # ── Helpers for templates ─────────────────────────────────────

    @property
    def is_open(self) -> bool:
        return self.moment in (MOMENT_MANHA, MOMENT_ALMOCO, MOMENT_TARDE, MOMENT_FECHANDO)

    @property
    def greeting_with_name(self) -> str:
        if self.customer_name:
            return f"{self.greeting}, {self.customer_name}"
        return self.greeting


# ── Internals ──────────────────────────────────────────────────────────


def _compute_moment(now: datetime, state: Any) -> str:
    """Reduce current time to one of six moments."""
    if not getattr(state, "is_open", False):
        source = getattr(state, "closure_source", "")
        next_open_at = getattr(state, "next_open_at", None)
        if source == "before_open":
            return MOMENT_MADRUGADA
        if next_open_at and getattr(next_open_at, "date", lambda: None)() == now.date() and now.hour < 12:
            return MOMENT_MADRUGADA
        return MOMENT_FECHADO

    closes_at = getattr(state, "closes_at", None)
    if closes_at:
        close_t = time.fromisoformat(closes_at)
        close_dt = datetime.combine(now.date(), close_t, tzinfo=now.tzinfo)
        if close_dt - now <= timedelta(hours=1):
            return MOMENT_FECHANDO
    h = now.hour
    if h < 11:
        return MOMENT_MANHA
    if h < 14:
        return MOMENT_ALMOCO
    return MOMENT_TARDE


def _compute_greeting(hour: int) -> str:
    if hour < 5:
        return "Boa noite"
    if hour < 12:
        return "Bom dia"
    if hour < 18:
        return "Boa tarde"
    return "Boa noite"


def _compute_shop_hint(moment: str, opens_at: str | None, closes_at: str | None, message: str = "") -> str:
    """Short, contextual line about the shop's current state."""
    if moment == MOMENT_FECHANDO and closes_at:
        return f"Últimos pedidos · fechamos às {_fmt(closes_at)}"
    if message:
        return message
    if moment == MOMENT_FECHADO and opens_at:
        return f"Fechado · abre {_fmt(opens_at)}"
    if moment == MOMENT_MADRUGADA and opens_at:
        return f"Abrimos às {_fmt(opens_at)}"
    if closes_at:
        return f"Aberto até {_fmt(closes_at)}"
    return ""


def _fmt(hhmm: str) -> str:
    """'07:00' → '7h'; '07:30' → '7h30'."""
    return format_clock(hhmm if ":" in hhmm else f"{hhmm}:00")


def _customer_signals(
    request: HttpRequest | None, today: date
) -> tuple[str, str | None, bool, int | None, str | None]:
    """Return (audience, first_name, is_birthday, days_since_last_order, fav_category)."""
    if request is None:
        return AUDIENCE_ANON, None, False, None, None

    info = getattr(request, "customer", None)
    if info is None:
        return AUDIENCE_ANON, None, False, None, None

    name = (info.name or "").split()[0] if info.name else None

    # Pull birthday and history from Guestman Customer.
    is_birthday = False
    days_since = None
    fav_cat = None
    is_vip = False
    try:
        from shopman.guestman.models import Customer
        customer = Customer.objects.filter(uuid=info.subject_id).first()
        if customer:
            is_birthday = _is_birthday(customer.birthday, today)
            days_since, fav_cat = _history_signals(customer)
            is_vip = _is_vip(customer)
    except Exception:
        logger.warning("omotenashi_customer_signals_failed", exc_info=True)

    audience = _audience_for(days_since, is_vip=is_vip)
    return audience, name, is_birthday, days_since, fav_cat


def _is_birthday(birthday: date | None, today: date) -> bool:
    if not birthday:
        return False
    # ±0 days: treat only the actual date. If we ever want a tolerance window,
    # it becomes a config, not a magic number here.
    return birthday.month == today.month and birthday.day == today.day


def _history_signals(customer: Any) -> tuple[int | None, str | None]:
    """Return (days_since_last_order, favorite_category_ref_or_none).

    Soft-coupled to Orderman: if the Order model isn't available or the customer
    has no orders, we return (None, None) silently. This keeps context usable in
    fresh installs without seed data.
    """
    try:
        from shopman.orderman.models import Order
    except Exception:
        logger.debug("context._history_signals degraded; using fallback", exc_info=True)
        return None, None

    cutoff = timezone.now() - timedelta(days=90)
    orders = list(
        Order.objects.filter(
            handle_type="customer",
            handle_ref=str(customer.uuid),
            created_at__gte=cutoff,
        )
        .order_by("-created_at")
        .values("created_at", "snapshot")
    )
    if not orders:
        return None, None

    days_since = (timezone.now() - orders[0]["created_at"]).days
    fav_cat = _favorite_category_from_orders(orders)
    return days_since, fav_cat


def _favorite_category_from_orders(orders: list[dict]) -> str | None:
    """Return the Collection ref most frequently ordered across recent orders."""
    try:
        from shopman.offerman.models import CollectionItem
    except Exception:
        logger.debug("context._favorite_category_from_orders degraded; using fallback", exc_info=True)
        return None

    sku_counts: dict[str, int] = {}
    for order in orders:
        items = (order.get("snapshot") or {}).get("items") or []
        for item in items:
            sku = item.get("sku")
            if sku:
                qty = int(item.get("qty", 1) or 1)
                sku_counts[sku] = sku_counts.get(sku, 0) + qty

    if not sku_counts:
        return None

    col_counts: dict[str, int] = {}
    for ci in (
        CollectionItem.objects.filter(
            product__sku__in=list(sku_counts),
            is_primary=True,
        ).values("collection__ref", "product__sku")
    ):
        col_ref = ci["collection__ref"]
        sku = ci["product__sku"]
        col_counts[col_ref] = col_counts.get(col_ref, 0) + sku_counts.get(sku, 0)

    if not col_counts:
        return None

    return max(col_counts, key=lambda r: col_counts[r])


def _is_vip(customer: Any) -> bool:
    """A régua de VIP da casa: RFM campeão/fiel ou tier ouro/platina.

    A mesma de ``shopman/shop/services/audience.py`` (``VIP_RFM_SEGMENTS`` e
    ``VIP_LOYALTY_TIERS``) que o Marketing já lê. A saudação não inventa limiar:
    quem é VIP na campanha é VIP na copy.
    """
    from shopman.shop.services.audience import VIP_LOYALTY_TIERS, VIP_RFM_SEGMENTS

    insight = getattr(customer, "insight", None)
    account = getattr(customer, "loyalty_account", None)
    return bool(
        (insight is not None and insight.rfm_segment in VIP_RFM_SEGMENTS)
        or (account is not None and account.tier in VIP_LOYALTY_TIERS)
    )


def _audience_for(days_since: int | None, *, is_vip: bool = False) -> str:
    if is_vip:
        return AUDIENCE_VIP
    if days_since is None:
        return AUDIENCE_NEW
    # Order count proxy: if we ever need exact counts, replace days_since with
    # an .aggregate(Count). For now, presence of any order ⇒ returning.
    return AUDIENCE_RETURNING
