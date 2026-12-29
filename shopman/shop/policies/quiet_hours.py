"""O horário de silêncio da loja: ``Shop.defaults["quiet_hours"]``.

Uma régua só para a campanha, o aviso da fornada que a sacola esperava e o "Me avise".
Decisão do dono (29/12/2026): entre 20h e 8h o aviso espera as 8h, e a reserva da
sacola vale até as 9h. Os horários são da loja; estes são os de quem não os configurou.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

logger = logging.getLogger(__name__)

#: ``{"start", "end", "reservation_until"}``, tudo ``"HH:MM"``.
BLOCK = "quiet_hours"
DEFAULT_START = time(20, 0)
DEFAULT_END = time(8, 0)


@dataclass(frozen=True, slots=True)
class QuietHours:
    start: time
    end: time
    reservation_until: time


@dataclass(frozen=True, slots=True)
class QuietWait:
    """Quando o aviso pode sair e até quando a reserva espera."""

    send_at: datetime
    reserve_until: datetime


def parse_quiet_hours(block: dict) -> QuietHours:
    """Lê o bloco da loja; ``ValueError`` se a hora é ilegível ou o silêncio não atravessa a noite.

    A reserva espera até uma hora depois do fim, se a loja não disser outra hora.
    """
    start = time.fromisoformat(block.get("start") or DEFAULT_START.isoformat())
    end = time.fromisoformat(block.get("end") or DEFAULT_END.isoformat())
    until = (
        time.fromisoformat(block["reservation_until"])
        if block.get("reservation_until")
        else (datetime.combine(date.min, end) + timedelta(hours=1)).time()
    )
    if not end < until < start:
        raise ValueError("quiet_hours_out_of_order")
    return QuietHours(start, end, until)


def quiet_hours() -> QuietHours:
    """O silêncio da loja. Bloco ilegível vale o padrão inteiro: erro de cadastro não libera a madrugada."""
    from shopman.shop.models import Shop

    shop = Shop.load()
    defaults = shop.defaults if shop is not None and isinstance(shop.defaults, dict) else {}
    block = defaults.get(BLOCK) or {}
    try:
        return parse_quiet_hours(block)
    except (AttributeError, TypeError, ValueError):
        logger.warning("quiet_hours: horário ilegível em Shop.defaults: %r; usando 20h às 8h", block)
        return parse_quiet_hours({})


def quiet_wait() -> QuietWait | None:
    """No silêncio, até quando o aviso ao cliente e a reserva dele esperam; fora dele, ``None``."""
    from django.utils import timezone

    from shopman.shop.services import marketing_time

    timezone_name = marketing_time.configured_timezone_name()
    window = marketing_time.delivery_window(timezone.now(), timezone_name=timezone_name)
    if window.allowed or window.next_allowed_at is None:
        return None
    reserve_until = marketing_time.resolve_wall_time(
        datetime.combine(window.next_allowed_at.date(), quiet_hours().reservation_until),
        timezone_name=timezone_name,
        fold="earlier",
    )
    return QuietWait(window.next_allowed_at, reserve_until)
