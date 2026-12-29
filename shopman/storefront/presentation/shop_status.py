from __future__ import annotations

from shopman.utils.formatting import format_clock

from shopman.shop.projections.opening_hours import entry_shifts, format_shifts

DAY_NAMES_PT = {
    "monday": "Segunda",
    "tuesday": "Terça",
    "wednesday": "Quarta",
    "thursday": "Quinta",
    "friday": "Sexta",
    "saturday": "Sábado",
    "sunday": "Domingo",
}

DAY_ORDER = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _shop_status() -> dict:
    """Return shop open/closed status based on Shop.opening_hours.

    Returns dict: {is_open, label, next_opening, opens_at, closes_at, message}
    """
    from shopman.shop.projections.shop_status import business_state

    state = business_state()
    return {
        "is_open": state.is_open,
        "label": _status_label(state),
        # Só a próxima abertura ("amanhã às 9h"), sem o prefixo do selo: a PDP e
        # quem mais precisar escrevem a própria frase com o mesmo dado da home.
        "next_opening": None if state.is_open else (_next_opening_display(state) or None),
        "opens_at": state.opens_at,
        "closes_at": state.closes_at,
        "message": _status_message(state),
    }


_STATUS_FALLBACKS = {
    "SHOP_STATUS_OPEN": "Aberto agora",
    "SHOP_STATUS_OPEN_UNTIL": "Aberto até",
    "SHOP_STATUS_OPEN_CLOSING_SOON": "Últimos pedidos até",
    "SHOP_STATUS_CLOSED": "Fechado agora",
    "SHOP_STATUS_CLOSED_OPENS_AT": "Fechado agora. Abrimos",
}

_LEGACY_STATUS_COPY = {
    "Aberto. Fecha em": "Últimos pedidos até",
    "Fechado": "Fechado agora",
    "Fechado. Abre às": "Fechado agora. Abrimos",
}


def _status_label(state) -> str:
    """Status badge label — copy owned by the omotenashi registry (``SHOP_STATUS_*``).

    Escapa o genérico fixo pelo conjunto granular do registro: aberto agora,
    aberto até {hora}, últimos pedidos até {hora}, fechado com próxima abertura
    quando o calendário souber, ou fechado agora sem prometer horário.
    """
    if state.is_open:
        closes = _human_time(state.closes_at)
        if not closes:
            return _copy("SHOP_STATUS_OPEN")
        prefix = "SHOP_STATUS_OPEN_CLOSING_SOON" if _closing_soon(state) else "SHOP_STATUS_OPEN_UNTIL"
        return _join_copy(_copy(prefix), closes)

    next_opening = _next_opening_display(state)
    if next_opening:
        return _join_copy(_copy("SHOP_STATUS_CLOSED_OPENS_AT"), next_opening)
    return _copy("SHOP_STATUS_CLOSED")


def _status_message(state) -> str:
    """Normalize calendar messages so full status copy stays client-facing."""
    message = (getattr(state, "message", "") or "").strip()
    if not getattr(state, "is_closed", not getattr(state, "is_open", False)):
        return message

    next_opening = _next_opening_display(state)
    if not next_opening:
        return _LEGACY_STATUS_COPY.get(message, message)

    lower = message.lower()
    if lower.startswith("fechado. abrimos às") or lower == "fechado":
        return f"{_copy('SHOP_STATUS_CLOSED_OPENS_AT')} {next_opening}."
    if "abrimos" not in lower:
        return f"{message}. Abrimos {next_opening}." if message else f"Abrimos {next_opening}."
    return message


def _next_opening_display(state) -> str:
    """Return "hoje às 9h", "amanhã às 9h", "quinta às 9h" or "às 9h"."""
    next_open_at = getattr(state, "next_open_at", None)
    if next_open_at:
        from shopman.shop.projections.shop_status import next_opening_phrase

        phrase = next_opening_phrase(next_open_at, now=getattr(state, "resolved_at", None))
        if phrase:
            return phrase

    if (
        getattr(state, "opens_at", None)
        and getattr(state, "closure_source", "") != "after_close"
        and not getattr(state, "closed_reason", "")
    ):
        opens = _human_time(state.opens_at)
        if opens:
            return f"às {opens}"
    return ""


def _copy(key: str) -> str:
    from shopman.shop.omotenashi import resolve_copy

    raw = (resolve_copy(key, moment="*").message or _STATUS_FALLBACKS.get(key, "")).strip()
    return _LEGACY_STATUS_COPY.get(raw, raw)


def _join_copy(prefix: str, suffix: str) -> str:
    return f"{prefix.rstrip()} {suffix.lstrip()}".strip()


def _closing_soon(state, *, threshold_min: int = 60) -> bool:
    """Whether the shop closes within ``threshold_min`` minutes of resolution."""
    resolved_at = getattr(state, "resolved_at", None)
    if not (state.closes_at and resolved_at):
        return False
    from shopman.shop.projections.opening_hours import closing_time

    close_t = closing_time(state.closes_at)
    if close_t is None:  # silêncio-deliberado: sem hora de fechar legível, não se anuncia "fecha logo"
        return False
    close_dt = resolved_at.replace(
        hour=close_t.hour, minute=close_t.minute, second=close_t.second, microsecond=close_t.microsecond
    )
    delta_min = (close_dt - resolved_at).total_seconds() / 60
    return 0 < delta_min <= threshold_min


def _human_time(hhmm: str | None) -> str:
    """Format a "HH:MM" clock string as "19h" / "19h30", matching opening hours."""
    return format_clock(hhmm, empty=hhmm or "")


def _format_opening_hours() -> list[dict]:
    """Format Shop.opening_hours into display-ready lines for templates.

    Groups consecutive days with the same hours into ranges.
    Returns list of {label, hours} dicts, e.g.:
      [{"label": "Terça a Sábado", "hours": "7h às 19h"},
       {"label": "Domingo", "hours": "7h às 13h"},
       {"label": "Segunda", "hours": "Fechado"}]
    """
    from shopman.shop.models import Shop

    shop = Shop.load()
    if not shop or not shop.opening_hours:
        return []

    # Build (day, hours_str) pairs in order
    day_hours: list[tuple[str, str]] = []
    for day in DAY_ORDER:
        shifts = entry_shifts(shop.opening_hours.get(day))
        if shifts:
            day_hours.append((day, format_shifts(shifts)))
        else:
            day_hours.append((day, "Fechado"))

    # Group consecutive days with same hours
    groups: list[tuple[list[str], str]] = []
    for day, hours in day_hours:
        if groups and groups[-1][1] == hours:
            groups[-1][0].append(day)
        else:
            groups.append(([day], hours))

    result = []
    for days, hours in groups:
        if len(days) == 1:
            label = DAY_NAMES_PT[days[0]]
        elif len(days) == 2:
            label = f"{DAY_NAMES_PT[days[0]]} e {DAY_NAMES_PT[days[1]]}"
        else:
            label = f"{DAY_NAMES_PT[days[0]]} a {DAY_NAMES_PT[days[-1]]}"
        result.append({"label": label, "hours": hours})

    return result
