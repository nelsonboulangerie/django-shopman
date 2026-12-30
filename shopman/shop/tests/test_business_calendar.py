from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from shopman.shop.models import Shop
from shopman.shop.services.business_calendar import (
    available_dates,
    closure_notice,
    closures,
    current_business_state,
    format_closure,
    format_next_opening,
    next_operational_deadline,
    upcoming_closure,
)

pytestmark = pytest.mark.django_db


OPEN_MONDAY_TO_SATURDAY = {
    "monday": {"open": "09:00", "close": "18:00"},
    "tuesday": {"open": "09:00", "close": "18:00"},
    "wednesday": {"open": "09:00", "close": "18:00"},
    "thursday": {"open": "09:00", "close": "18:00"},
    "friday": {"open": "09:00", "close": "18:00"},
    "saturday": {"open": "09:00", "close": "18:00"},
}


def test_sunday_without_schedule_defers_to_monday_opening():
    tz = ZoneInfo("America/Sao_Paulo")
    Shop.objects.create(
        name="Calendario",
        timezone="America/Sao_Paulo",
        opening_hours=OPEN_MONDAY_TO_SATURDAY,
    )

    now = datetime(2026, 5, 3, 12, 0, tzinfo=tz)
    state = current_business_state(now=now)

    assert state.is_closed is True
    assert state.message == "Fechado hoje"
    assert state.next_open_at == datetime(2026, 5, 4, 9, 0, tzinfo=tz)
    assert format_next_opening(state.next_open_at, now=state.resolved_at) == "amanhã às 9h"


def test_before_open_message_uses_plain_sentence():
    tz = ZoneInfo("America/Sao_Paulo")
    Shop.objects.create(
        name="Manha",
        timezone="America/Sao_Paulo",
        opening_hours=OPEN_MONDAY_TO_SATURDAY,
    )

    state = current_business_state(now=datetime(2026, 5, 4, 8, 0, tzinfo=tz))

    assert state.is_closed is True
    assert state.message == "Fechado. Abrimos às 9h"


def test_available_dates_drops_today_after_closing():
    """Depois do expediente, 'hoje' não é mais data fulfillável (eixo de HORA).

    Regressão: loja fechada às 18h ainda ofertava retirada/entrega para hoje.
    """
    tz = ZoneInfo("America/Sao_Paulo")
    shop = Shop.objects.create(
        name="Padaria",
        timezone="America/Sao_Paulo",
        opening_hours=OPEN_MONDAY_TO_SATURDAY,
    )
    monday = datetime(2026, 5, 4, 12, 0, tzinfo=tz)  # aberto (09–18)
    after_close = datetime(2026, 5, 4, 18, 30, tzinfo=tz)  # já fechou

    open_dates = available_dates(max_count=3, now=monday, shop=shop)
    closed_dates = available_dates(max_count=3, now=after_close, shop=shop)

    assert open_dates[0] == monday.date()  # aberto → hoje conta
    assert closed_dates[0] != after_close.date()  # fechou → hoje some
    assert closed_dates[0] == monday.date() + timedelta(days=1)  # vai p/ terça


def test_closure_range_skips_collective_vacation():
    tz = ZoneInfo("America/Sao_Paulo")
    Shop.objects.create(
        name="Ferias",
        timezone="America/Sao_Paulo",
        opening_hours=OPEN_MONDAY_TO_SATURDAY,
        defaults={
            "closed_dates": [
                {"from": "2026-05-04", "to": "2026-05-06", "label": "Férias coletivas"}
            ]
        },
    )

    now = datetime(2026, 5, 4, 10, 0, tzinfo=tz)
    state = current_business_state(now=now)

    assert state.is_closed is True
    assert state.closed_reason == "Férias coletivas"
    assert state.next_open_at == datetime(2026, 5, 7, 9, 0, tzinfo=tz)
    assert format_next_opening(state.next_open_at, now=state.resolved_at) == "quinta às 9h"


def test_date_specific_special_hours_override_weekly_window():
    tz = ZoneInfo("America/Sao_Paulo")
    shop = Shop.objects.create(
        name="Natal especial",
        timezone="America/Sao_Paulo",
        opening_hours=OPEN_MONDAY_TO_SATURDAY,
        defaults={
            "closed_dates": [
                {
                    "date": "2026-12-25",
                    "label": "Natal",
                    "closed": False,
                    "open": "10:00",
                    "close": "13:00",
                }
            ]
        },
    )

    before = current_business_state(now=datetime(2026, 12, 25, 9, 30, tzinfo=tz), shop=shop)
    during = current_business_state(now=datetime(2026, 12, 25, 11, 0, tzinfo=tz), shop=shop)
    after = current_business_state(now=datetime(2026, 12, 25, 14, 0, tzinfo=tz), shop=shop)

    assert before.is_closed is True
    assert before.opens_at == "10:00"
    assert during.is_open is True
    assert during.closes_at == "13:00"
    assert after.is_closed is True


def test_open_decision_without_special_hours_uses_weekly_window():
    tz = ZoneInfo("America/Sao_Paulo")
    shop = Shop.objects.create(
        name="Feriado aberto",
        timezone="America/Sao_Paulo",
        opening_hours=OPEN_MONDAY_TO_SATURDAY,
        defaults={
            "closed_dates": [
                {"date": "2026-09-07", "label": "Independência", "closed": False}
            ]
        },
    )

    state = current_business_state(now=datetime(2026, 9, 7, 10, 0, tzinfo=tz), shop=shop)

    assert state.is_open is True
    assert state.opens_at == "09:00"
    assert state.closes_at == "18:00"


def test_operational_deadline_starts_at_next_opening_when_closed():
    tz = ZoneInfo("America/Sao_Paulo")
    Shop.objects.create(
        name="Timer",
        timezone="America/Sao_Paulo",
        opening_hours=OPEN_MONDAY_TO_SATURDAY,
    )

    deadline, state = next_operational_deadline(
        timeout=timedelta(minutes=5),
        now=datetime(2026, 5, 3, 12, 0, tzinfo=tz),
    )

    assert state.is_closed is True
    assert deadline == datetime(2026, 5, 4, 9, 5, tzinfo=tz)


# ── O prazo gasta só tempo de loja aberta, também quando atravessa o fechamento ──


def _timer_shop():
    Shop.objects.create(name="Timer", timezone="America/Sao_Paulo", opening_hours=OPEN_MONDAY_TO_SATURDAY)
    return ZoneInfo("America/Sao_Paulo")


def test_operational_deadline_that_fits_before_closing_runs_on_the_clock():
    tz = _timer_shop()

    deadline, state = next_operational_deadline(
        timeout=timedelta(minutes=60), now=datetime(2026, 5, 4, 12, 0, tzinfo=tz),
    )

    assert state.is_open is True
    assert deadline == datetime(2026, 5, 4, 13, 0, tzinfo=tz)


def test_operational_deadline_carries_the_rest_to_the_next_opening():
    """60 min pedidos às 17:30 com a casa fechando às 18:00: 30 hoje, 30 amanhã."""
    tz = _timer_shop()

    deadline, state = next_operational_deadline(
        timeout=timedelta(minutes=60), now=datetime(2026, 5, 4, 17, 30, tzinfo=tz),
    )

    assert state.is_open is True
    assert deadline == datetime(2026, 5, 5, 9, 30, tzinfo=tz)


def test_operational_deadline_ending_exactly_at_closing_stays_today():
    tz = _timer_shop()

    deadline, _ = next_operational_deadline(
        timeout=timedelta(minutes=30), now=datetime(2026, 5, 4, 17, 30, tzinfo=tz),
    )

    assert deadline == datetime(2026, 5, 4, 18, 0, tzinfo=tz)


def test_operational_deadline_skips_the_closed_day_when_carrying_over():
    """Sábado 17:58 + 5 min: 2 no sábado, 3 na segunda (domingo fechado)."""
    tz = _timer_shop()

    deadline, _ = next_operational_deadline(
        timeout=timedelta(minutes=5), now=datetime(2026, 5, 2, 17, 58, tzinfo=tz),
    )

    assert deadline == datetime(2026, 5, 4, 9, 3, tzinfo=tz)


def test_the_upcoming_registered_closure_is_said_with_its_label_and_never_invented():
    """#3709: o fechamento excepcional cadastrado (feriado, férias) que vem pela frente, dito ao cliente."""
    from datetime import date

    tz = ZoneInfo("America/Sao_Paulo")
    shop = Shop.objects.create(name="Avisos", timezone="America/Sao_Paulo", opening_hours=OPEN_MONDAY_TO_SATURDAY)
    now = datetime(2026, 12, 2, 10, 0, tzinfo=tz)  # quarta
    assert upcoming_closure(now=now) is None and closure_notice(now=now) == ""  # o domingo não é exceção

    shop.defaults = {"closed_dates": [{"from": "2026-12-03", "to": "2026-12-04", "label": "Férias coletivas"},
                                      {"date": "2026-12-05"}]}
    shop.save()
    closure = upcoming_closure(now=now)
    assert closure == {"from": "2026-12-03", "to": "2026-12-05", "label": "Férias coletivas"}  # dias seguidos
    assert closure_notice(now=now) == "Não abrimos de 03/12 a 05/12 (Férias coletivas)."
    assert format_closure(closure, today=date(2026, 12, 4)) == "até 05/12 (Férias coletivas)"
    assert format_closure({"from": "2026-12-03", "to": "2026-12-03", "label": ""}, today=date(2026, 12, 2)) == "amanhã, 03/12"
    assert format_closure({"from": "2026-12-08", "to": "2026-12-08", "label": "Feriado"},
                          today=date(2026, 12, 2)) == "ter. 08/12 (Feriado)"
    assert upcoming_closure(now=datetime(2026, 11, 20, 10, 0, tzinfo=tz)) is None  # além da semana


def test_closures_leave_out_the_day_with_special_hours_and_the_unreadable_entry():
    holiday = {"date": "2026-12-25", "label": "Natal"}
    eve = {"date": "2026-12-31", "label": "Véspera", "closed": False, "open": "09:00", "close": "13:00"}
    shop = Shop(name="Casa", defaults={"closed_dates": [holiday, eve, None]})

    assert closures(shop=shop) == [holiday]
