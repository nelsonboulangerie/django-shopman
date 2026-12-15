"""iFood preparation times: preserve the contract and never guess a timezone."""

import logging
from datetime import UTC, date, datetime

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.utils.formatting import format_local

logger = logging.getLogger(__name__)


def _parse(value) -> datetime | None:
    try:
        parsed = value if isinstance(value, datetime) else parse_datetime(value) if isinstance(value, str) else None
    except (TypeError, ValueError, OverflowError):
        # A hora do agendamento iFood não se lê: o pedido perde o horário combinado.
        logger.warning("ifood_schedule.datetime_unreadable raw=%r", value)
        return None
    if parsed is None or timezone.is_naive(parsed):
        return None
    return parsed.astimezone(UTC)


def map_schedule(raw: dict) -> dict:
    """Normalize valid dates to UTC; retain malformed input for diagnosis.

    The root preparation time and ``schedule`` window are authoritative.
    ``scheduled`` is a documented alternative used only for missing fields.
    A malformed authoritative value must never fall back to another time.
    """
    schedule = raw.get("schedule") if isinstance(raw.get("schedule"), dict) else {}
    fallback = raw.get("scheduled") if isinstance(raw.get("scheduled"), dict) else {}
    values = {
        "preparation_start_at": raw.get("preparationStartDateTime", fallback.get("preparationStartDateTime")),
        "delivery_start_at": schedule.get("deliveryDateTimeStart", fallback.get("deliveryDateTimeStart")),
        "delivery_end_at": schedule.get("deliveryDateTimeEnd", fallback.get("deliveryDateTimeEnd")),
    }
    result = {key: parsed.isoformat() if (parsed := _parse(value)) else value for key, value in values.items()}
    if "schedule" in raw and not isinstance(raw["schedule"], dict):
        result["invalid_window"] = True
    return result


def is_scheduled(order) -> bool:
    block = (getattr(order, "data", None) or {}).get("ifood") or {}
    return getattr(order, "channel_ref", "") == "ifood" and str(block.get("order_timing") or "").upper() == "SCHEDULED"


def _validate_schedule(block) -> datetime | None:
    if not isinstance(block, dict) or block.get("invalid_window"):
        return None
    start = _parse(block.get("preparation_start_at"))
    if start is None:
        return None
    window_start, window_end = block.get("delivery_start_at"), block.get("delivery_end_at")
    if window_start is not None or window_end is not None:
        first, last = _parse(window_start), _parse(window_end)
        if first is None or last is None or first > last or start > first:
            return None
    return start


def delivery_date_from_payload(schedule: dict) -> date | None:
    """Stock commitment date from the authoritative delivery window, never duration."""
    if _validate_schedule(schedule) is None:
        return None
    start = _parse(schedule.get("delivery_start_at"))
    return timezone.localtime(start).date() if start else None


def _validated_start(order) -> datetime | None:
    return _validate_schedule(((order.data or {}).get("ifood") or {}).get("schedule") or {})


def defer_stock_hold(order) -> bool:
    """No window means no inferred stock day; reserve only when preparation is due."""
    if not is_scheduled(order) or is_due(order):
        return False
    schedule = ((order.data or {}).get("ifood") or {}).get("schedule") or {}
    return delivery_date_from_payload(schedule) is None


def preparation_start(order) -> datetime | None:
    """Validated UTC preparation timestamp; None for absent/invalid schedules."""
    return _validated_start(order) if is_scheduled(order) else None


def delivery_start(order) -> datetime | None:
    """Início da janela de entrega que o iFood prometeu ao cliente (UTC).

    ``None`` fora do agendado ou com agendamento ilegível: a mesma validação de
    :func:`preparation_start`, para as duas horas nunca discordarem.
    """
    if not is_scheduled(order):
        return None
    schedule = ((order.data or {}).get("ifood") or {}).get("schedule") or {}
    if _validate_schedule(schedule) is None:
        return None
    return _parse(schedule.get("delivery_start_at"))


def delivery_end(order) -> datetime | None:
    """Fim da janela de entrega que o iFood prometeu ao cliente (UTC).

    A mesma validação de :func:`delivery_start`: agendamento ilegível não tem fim.
    """
    if not is_scheduled(order):
        return None
    schedule = ((order.data or {}).get("ifood") or {}).get("schedule") or {}
    if _validate_schedule(schedule) is None:
        return None
    return _parse(schedule.get("delivery_end_at"))


def block_reason(order, *, now: datetime | None = None) -> str:
    """Human reason preventing physical work; confirmation remains allowed."""
    if not is_scheduled(order):
        return ""
    start = _validated_start(order)
    if start is None:
        return "Horário de preparo do pedido agendado iFood ausente ou inválido. Confira o agendamento antes de preparar."
    current = _parse(now) if now is not None else timezone.now()
    if current is None:
        return "Não foi possível validar o horário atual para preparar o pedido iFood."
    if current < start:
        display = format_local(start, "%d/%m/%Y às {clock}")
        return f"Pedido agendado no iFood: aguarde o início do preparo em {display}."
    return ""


def dispatch_before_window(order, *, now: datetime | None = None) -> bool:
    """A saída do agendado ainda não abriu: a janela do cliente começa depois de agora.

    O iFood reprova o despacho de pedido agendado antes do início da janela que o
    cliente escolheu (homologação de 07/11/2026, cenário "Pedido Despachado
    Agendado": "O pedido foi despachado antes da janela de entrega agendada").
    Janela ausente ou ilegível não decide nada aqui: quem barra o agendado sem
    horário válido é :func:`block_reason`, já no preparo.
    """
    start = delivery_start(order)
    if start is None:
        return False
    current = _parse(now) if now is not None else timezone.now()
    return current is not None and current < start


def is_due(order, *, now: datetime | None = None) -> bool:
    return not block_reason(order, now=now)
