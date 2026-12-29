"""A casa que fecha à meia-noite fica aberta no último minuto do dia.

O Admin grava "23:59" (ou "24:00") para dizer "até a meia-noite", e a leitura de
fechamento vira ``time.max``: o minuto 23:59 entra no expediente e o dia "24:00"
não some. Os contratos de fora não mudam: ``closes_at`` segue "23:59" e as frases
seguem "23h59".
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from shopman.shop.models import Shop
from shopman.shop.services import business_calendar
from shopman.shop.services.business_calendar import current_business_state, next_operational_deadline

pytestmark = pytest.mark.django_db

TZ = ZoneInfo("America/Sao_Paulo")

#: Todos os dias de 00:00 a 23:59 — a casa aberta o dia inteiro.
FULL_DAY = {
    day: {"open": "00:00", "close": "23:59"}
    for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
}


def _shop(name: str, opening_hours: dict, **extra) -> Shop:
    return Shop.objects.create(name=name, timezone="America/Sao_Paulo", opening_hours=opening_hours, **extra)


def test_grade_0000_a_2359_aberta_ao_fim_do_dia_e_no_seguinte():
    shop = _shop("Madrugada", FULL_DAY)

    fim_do_dia = current_business_state(now=datetime(2026, 5, 4, 23, 59, 30, tzinfo=TZ), shop=shop)
    assert fim_do_dia.is_open is True
    assert fim_do_dia.closes_at == "23:59"

    dia_seguinte = current_business_state(now=datetime(2026, 5, 5, 0, 0, 10, tzinfo=TZ), shop=shop)
    assert dia_seguinte.is_open is True


def test_grade_2400_o_dia_existe_e_esta_aberto_ao_fim():
    shop = _shop("Meia-noite", {"monday": {"open": "00:00", "close": "24:00"}})
    monday = date(2026, 5, 4)

    assert business_calendar.selling_hours_for(monday, shop=shop) == (time(0, 0), time.max)
    state = current_business_state(now=datetime(2026, 5, 4, 23, 59, 30, tzinfo=TZ), shop=shop)
    assert state.is_open is True


@pytest.mark.parametrize("close", ["23:59", "24:00"])
def test_horario_especial_que_fecha_a_meia_noite_mantem_o_dia_aberto(close):
    shop = _shop(
        "Especial",
        FULL_DAY,
        defaults={"closed_dates": [{"date": "2026-05-04", "closed": False, "open": "00:00", "close": close}]},
    )

    state = current_business_state(now=datetime(2026, 5, 4, 23, 59, 30, tzinfo=TZ), shop=shop)
    assert state.is_open is True
    assert state.closes_at == "23:59"


def test_grade_ate_2000_fecha_em_ponto():
    shop = _shop("Vinte", {"monday": {"open": "00:00", "close": "20:00"}})

    state = current_business_state(now=datetime(2026, 5, 4, 20, 0, 0, tzinfo=TZ), shop=shop)
    assert state.is_open is False


def test_prazo_operacional_as_235930_nao_volta_no_tempo():
    shop = _shop("Prazo", FULL_DAY)
    now = datetime(2026, 5, 4, 23, 59, 30, tzinfo=TZ)
    timeout = timedelta(minutes=5)

    deadline, state = next_operational_deadline(timeout=timeout, now=now, shop=shop)

    assert state.is_open is True
    assert deadline is not None
    # Fecha à meia-noite (time.max): o prazo é pedido + timeout, sem voltar no
    # tempo (o microssegundo do fim do dia cabe em 1 s).
    assert now + timeout <= deadline < now + timeout + timedelta(seconds=1)


def test_regra_de_horario_as_235930_nao_marca_fora():
    from shopman.shop.rules.validation import BusinessHoursRule

    mock_now = MagicMock()
    mock_now.time.return_value = time(23, 59, 30)
    mock_now.strftime.return_value = "monday"
    rule = BusinessHoursRule()
    grade = {"monday": {"open": "00:00", "close": "23:59"}}

    with patch("shopman.shop.rules.validation.timezone") as mock_tz, patch.object(
        rule, "_get_opening_hours", return_value=grade
    ), patch.object(rule, "_get_closed_dates", return_value=[]):
        mock_tz.localtime.return_value = mock_now
        assert rule._check_outside_hours() is False


def test_desired_shifts_do_dia_inteiro_duram_1440_minutos():
    from shopman.shop.services import ifood_merchant

    shop = _shop("iFood", {"monday": {"open": "00:00", "close": "23:59"}})

    shifts = ifood_merchant.desired_shifts(shop)

    assert [s["duration"] for s in shifts] == [1440]
    assert all(s["start"] == "00:00:00" for s in shifts)


def test_janelas_de_entrega_com_fechamento_2359_nao_mudam():
    shop = _shop("Entrega", {"monday": {"open": "09:00", "close": "23:59"}})
    monday = date(2026, 5, 4)
    now = datetime(2026, 5, 3, 12, 0, tzinfo=TZ)  # domingo, outro dia: sem corte de antecedência

    slots = business_calendar.delivery_slots_for(monday, now=now, shop=shop)

    assert len(slots) == 29
    assert slots[-1]["ref"] == "23:00-23:30"
