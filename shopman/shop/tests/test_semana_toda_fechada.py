"""Semana toda fechada no Admin é loja fechada, nunca "sem horário" (DEV-2026-1275).

O gerente que marca os sete dias como fechados (férias, reforma) gravava
``opening_hours = {}``. O calendário lê ``{}`` como "horário não configurado" e
degrada para aberto: a loja aparecia aberta e aceitava pedido. Agora a grade
declarada guarda os sete dias (o fechado vale ``null``), e o calendário só
degrada para aberto quando nenhum dia foi declarado.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from shopman.shop.models import Shop
from shopman.shop.rules.validation import BusinessHoursRule
from shopman.shop.services import business_calendar

pytestmark = pytest.mark.django_db

TZ = ZoneInfo("America/Sao_Paulo")
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# Uma quarta-feira às 10h, horário em que a casa abria.
NOW = datetime(2026, 12, 16, 10, 0, tzinfo=TZ)


@pytest.fixture
def shop():
    return Shop.objects.create(
        name="Nelson",
        timezone="America/Sao_Paulo",
        opening_hours={day: {"open": "07:00", "close": "19:00"} for day in DAYS},
    )


def _close_every_day_in_admin(shop: Shop) -> Shop:
    """O gerente marca os sete dias como "Fechado" na página Operação do Admin."""
    from shopman.shop.admin.shop import ShopOperationAdmin

    data = {
        "currency": "BRL",
        "timezone": "America/Sao_Paulo",
        "staff_hours_start": "05:00",
        "staff_hours_end": "19:00",
        "history_change_reason": "Férias coletivas.",
    }
    for day in DAYS:
        data[f"opening_hours_{day}_status"] = "closed"
        data[f"opening_hours_{day}_open"] = ""
        data[f"opening_hours_{day}_close"] = ""
        data[f"opening_hours_{day}_breaks"] = ""
    form = ShopOperationAdmin.form(data=data, instance=shop)
    assert form.is_valid(), form.errors
    form.save()
    return Shop.objects.get(pk=shop.pk)


def test_semana_toda_fechada_no_admin_deixa_a_loja_fechada(shop):
    shop = _close_every_day_in_admin(shop)

    assert shop.opening_hours, "a grade declarada não pode virar {} (horário não configurado)"
    assert business_calendar.has_regular_hours(shop=shop) is True

    state = business_calendar.current_business_state(now=NOW, shop=shop)
    assert state.is_open is False
    assert state.next_open_at is None  # não há próxima abertura: nada se promete
    assert state.message == "Fechado hoje"


def test_semana_toda_fechada_nao_oferece_nem_aceita_dia(shop):
    shop = _close_every_day_in_admin(shop)

    for offset in range(7):
        assert business_calendar.is_open_on(NOW.date() + timedelta(days=offset), shop=shop) is False
    assert business_calendar.available_dates(now=NOW, shop=shop) == []
    assert business_calendar.closed_weekdays(shop=shop) == [0, 1, 2, 3, 4, 5, 6]


def test_semana_toda_fechada_marca_o_pedido_fora_do_horario(shop, monkeypatch):
    _close_every_day_in_admin(shop)
    monkeypatch.setattr("django.utils.timezone.localtime", lambda *a, **k: NOW)

    assert BusinessHoursRule()._check_outside_hours() is True


def test_semana_toda_fechada_mostra_a_proxima_abertura_que_existir(shop):
    """Horário especial decidido no calendário é a próxima abertura que existe."""
    shop = _close_every_day_in_admin(shop)
    special = date(2026, 12, 19)
    shop.defaults = {
        **(shop.defaults or {}),
        "closed_dates": [{"date": special.isoformat(), "closed": False, "open": "08:00", "close": "12:00"}],
    }
    shop.save(update_fields=["defaults"])

    state = business_calendar.current_business_state(now=NOW, shop=shop)

    assert state.is_open is False
    assert state.next_open_at == datetime.combine(special, time(8), tzinfo=TZ)
    assert business_calendar.available_dates(now=NOW, shop=shop) == [special]


def test_horario_nao_configurado_continua_sem_restricao():
    """``{}`` segue sendo "a casa não declarou grade": degrada para aberto."""
    shop = Shop.objects.create(name="Sem grade", timezone="America/Sao_Paulo", opening_hours={})

    assert business_calendar.has_regular_hours(shop=shop) is False
    assert business_calendar.current_business_state(now=NOW, shop=shop).is_open is True


def test_proxima_abertura_alem_de_duas_semanas_nao_some(shop):
    """Achado do revisor: a procura parava em 15 dias e o checkout oferecia 30.

    Com a semana toda fechada e um horário especial daqui a 20 dias, a loja diz
    quando reabre e o checkout oferece o mesmo dia: uma promessa só.
    """
    shop = _close_every_day_in_admin(shop)
    special = date(2027, 1, 5)
    shop.defaults = {
        **(shop.defaults or {}),
        "closed_dates": [{"date": special.isoformat(), "closed": False, "open": "08:00", "close": "12:00"}],
    }
    shop.save(update_fields=["defaults"])

    state = business_calendar.current_business_state(now=NOW, shop=shop)

    assert state.next_open_at == datetime.combine(special, time(8), tzinfo=TZ)
    assert business_calendar.available_dates(now=NOW, shop=shop) == [special]


def test_ferias_longas_com_grade_aberta_dizem_a_volta(shop):
    """Férias coletivas de 25 dias: a próxima abertura é o dia seguinte ao fim."""
    shop.defaults = {"closed_dates": [{"from": "2026-12-16", "to": "2027-01-09", "label": "Férias coletivas"}]}
    shop.save(update_fields=["defaults"])

    state = business_calendar.current_business_state(now=NOW, shop=shop)

    assert state.is_open is False
    assert state.next_open_at == datetime(2027, 1, 10, 7, 0, tzinfo=TZ)
