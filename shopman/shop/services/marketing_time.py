"""Canonical wall-clock handling for Marketing.

The operator chooses a wall time in the shop timezone, while queues and database
rows need one unambiguous instant.  This module is the only bridge between those
two representations.  It deliberately rejects DST gaps and requires an explicit
fold for repeated wall times; silently normalising either would publish at a time
the operator never chose.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Chave em ``Shop.defaults``: ``{"start", "end", "reservation_until"}``, tudo ``"HH:MM"``.
QUIET_HOURS_BLOCK = "quiet_hours"
#: O padrão de quem não configurou o silêncio.
QUIET_HOURS_START = time(20, 0)
QUIET_HOURS_END = time(8, 0)


@dataclass(frozen=True, slots=True)
class QuietHours:
    """O silêncio da loja e até quando a reserva espera quem só foi avisado de manhã."""

    start: time
    end: time
    reservation_until: time


@dataclass(frozen=True, slots=True)
class QuietWait:
    send_at: datetime
    reserve_until: datetime


@dataclass(frozen=True, slots=True)
class DeliveryWindow:
    allowed: bool
    local: datetime
    next_allowed_at: datetime | None


def configured_timezone_name() -> str:
    """Return the named timezone used by Marketing projections and commands."""

    candidate = str(getattr(settings, "TIME_ZONE", "") or "").strip()
    try:
        ZoneInfo(candidate)
    except (ValueError, ZoneInfoNotFoundError):  # silêncio-deliberado: TIME_ZONE vazio vale UTC; um inválido o Django já recusa ao subir
        return "UTC"
    return candidate


def zone(timezone_name: str) -> ZoneInfo:
    candidate = str(timezone_name or "").strip()
    try:
        return ZoneInfo(candidate)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("unknown_timezone") from exc


def require_configured_timezone(timezone_name: str) -> str:
    """Reject a caller-selected zone; the backend owns the shop timezone."""

    candidate = str(timezone_name or "").strip()
    try:
        zone(candidate)
    except ValueError as exc:
        raise ValueError("unknown_timezone") from exc
    if candidate != configured_timezone_name():
        raise ValueError("timezone_mismatch")
    return candidate


def wall_candidates(value: datetime, *, timezone_name: str) -> tuple[datetime, ...]:
    """Return the real instants represented by a naive wall time (zero, one or two)."""

    if timezone.is_aware(value):
        raise ValueError("wall_time_must_be_naive")
    target_zone = zone(timezone_name)
    candidates: dict[datetime, datetime] = {}
    for fold in (0, 1):
        candidate = value.replace(tzinfo=target_zone, fold=fold)
        roundtrip = candidate.astimezone(UTC).astimezone(target_zone)
        if roundtrip.replace(tzinfo=None) != value:
            continue
        candidates[candidate.astimezone(UTC)] = candidate
    return tuple(candidates[key] for key in sorted(candidates))


def resolve_wall_time(
    value: datetime,
    *,
    timezone_name: str,
    fold: str = "",
) -> datetime:
    """Resolve a wall time without guessing across a DST transition."""

    candidates = wall_candidates(value, timezone_name=timezone_name)
    if not candidates:
        raise ValueError("nonexistent_local_time")
    if len(candidates) == 1:
        return candidates[0]
    if fold == "earlier":
        return candidates[0]
    if fold == "later":
        return candidates[-1]
    raise ValueError("ambiguous_local_time")


def validate_named_instant(value: datetime, *, timezone_name: str) -> datetime:
    """Ensure an offset-bearing ISO value agrees with its named timezone."""

    if timezone.is_naive(value):
        raise ValueError("naive_scheduled_time")
    target_zone = zone(timezone_name)
    localized = value.astimezone(target_zone)
    if (
        localized.replace(tzinfo=None) != value.replace(tzinfo=None)
        or localized.utcoffset() != value.utcoffset()
    ):
        raise ValueError("timezone_offset_mismatch")
    return localized


def local(value: datetime, *, timezone_name: str) -> datetime:
    if timezone.is_naive(value):
        raise ValueError("naive_instant")
    return value.astimezone(zone(timezone_name))


def parse_quiet_hours(block: dict) -> QuietHours:
    """Lê o bloco da loja; ``ValueError`` se a hora é ilegível ou o silêncio não atravessa a noite.

    A reserva espera até uma hora depois do fim, se a loja não disser outra hora.
    """
    start = time.fromisoformat(block.get("start") or QUIET_HOURS_START.isoformat())
    end = time.fromisoformat(block.get("end") or QUIET_HOURS_END.isoformat())
    until = (
        time.fromisoformat(block["reservation_until"])
        if block.get("reservation_until")
        else (datetime.combine(date.min, end) + timedelta(hours=1)).time()
    )
    if not end < until < start:
        raise ValueError("quiet_hours_out_of_order")
    return QuietHours(start, end, until)


def quiet_hours() -> QuietHours:
    """O horário de silêncio da loja (``Shop.defaults["quiet_hours"]``; padrão 20h às 8h).

    Bloco ilegível vale o padrão inteiro: erro de cadastro nunca libera mensagem de madrugada.
    """
    from shopman.shop.models import Shop

    shop = Shop.load()
    defaults = shop.defaults if shop is not None and isinstance(shop.defaults, dict) else {}
    block = defaults.get(QUIET_HOURS_BLOCK) or {}
    try:
        return parse_quiet_hours(block)
    except (AttributeError, TypeError, ValueError):
        logger.warning("marketing_time: horário de silêncio ilegível em Shop.defaults: %r; usando 20h às 8h", block)
        return parse_quiet_hours({})


def quiet_wait(now: datetime | None = None) -> QuietWait | None:
    """No silêncio, quando o aviso pode sair e até quando a reserva espera; fora dele, ``None``."""
    timezone_name = configured_timezone_name()
    window = delivery_window(now or timezone.now(), timezone_name=timezone_name)
    if window.allowed or window.next_allowed_at is None:
        return None
    reserve_until = resolve_wall_time(
        datetime.combine(window.next_allowed_at.date(), quiet_hours().reservation_until),
        timezone_name=timezone_name,
        fold="earlier",
    )
    return QuietWait(window.next_allowed_at, reserve_until)


def delivery_window(value: datetime, *, timezone_name: str) -> DeliveryWindow:
    """Apply the shop's direct-message quiet hours (:func:`quiet_hours`)."""

    localized = local(value, timezone_name=timezone_name)
    if quiet_hours_suspended_for_local_simulation():
        return DeliveryWindow(True, localized, None)
    wall = localized.timetz().replace(tzinfo=None)
    quiet = quiet_hours()
    if quiet.end <= wall < quiet.start:
        return DeliveryWindow(True, localized, None)

    opening_day: date
    if wall >= quiet.start:
        opening_day = localized.date() + timedelta(days=1)
    else:
        opening_day = localized.date()
    opening = resolve_wall_time(
        datetime.combine(opening_day, quiet.end),
        timezone_name=timezone_name,
        fold="earlier",
    )
    return DeliveryWindow(False, localized, opening)


def quiet_hours_suspended_for_local_simulation() -> bool:
    """Allow an after-hours rehearsal only when the WhatsApp exit is hermetic."""

    if not bool(
        getattr(settings, "SHOPMAN_MARKETING_SIMULATION_IGNORE_QUIET_HOURS", False)
    ):
        return False
    from shopman.shop.services.marketing_delivery_runtime import (
        is_hermetic_simulation,
    )

    return is_hermetic_simulation("whatsapp")


def schedule_timezone(schedule: dict | None) -> str:
    """Named zone carried by new schedules; legacy rows use the configured zone."""

    if isinstance(schedule, dict) and schedule.get("timezone"):
        candidate = str(schedule["timezone"]).strip()
        zone(candidate)
        return candidate
    return configured_timezone_name()
