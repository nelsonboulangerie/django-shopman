"""O pedido grande não promete hora: "Sem horário marcado" (dono, 29/12/2026).

"geralmente falamos "sem horario", ou seja, avisamos assim que ficar pronto (dentro do
expediente, claro)". É uma linha a mais na grade de horários, sem hora de início, e não um
campo em branco: em branco o pedido se lê como "de agora". Quem a oferece é cada superfície,
quando cabe (``stock.beyond_suggestion``). ``Order.data["delivery_time_slot"]`` guarda o ref.
"""

from __future__ import annotations

from datetime import date

NO_SET_TIME = {"ref": "no-set-time", "label": "Sem horário marcado", "starts_at": ""}


def is_no_set_time(slot_ref) -> bool:
    return str(slot_ref or "").strip() == NO_SET_TIME["ref"]


def no_set_time_until(day: date) -> str:
    """ "até as 17h": o fechamento do dia, o limite do aviso. Vazio sem expediente conhecido."""
    from shopman.utils.formatting import format_clock

    from shopman.shop.services import business_calendar

    hours = business_calendar.selling_hours_for(day)
    return f"até {'a' if hours[1].hour == 1 else 'as'} {format_clock(hours[1])}" if hours else ""
