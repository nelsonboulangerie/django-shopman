"""O horário especial do calendário da casa chega à grade do iFood.

O calendário tem o dia que abre em outro horário (véspera que fecha às 14h, domingo que
abre). A loja e o balcão liam; a grade mandada ao iFood era a de sempre: ele seguia
vendendo com a casa fechada, ou ficava fechado com ela aberta.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.test import override_settings

from shopman.backstage.projections import ifood_merchant_console
from shopman.shop.models import Shop
from shopman.shop.services import ifood_merchant
from shopman.shop.tests.test_ifood_merchant import ON, fake  # noqa: F401

pytestmark = pytest.mark.django_db

TZ = ZoneInfo("America/Sao_Paulo")
TERCA_10H = datetime(2026, 12, 22, 10, 0, tzinfo=TZ)
SEMPRE = {
    **{
        dia: {"open": "09:00", "close": "18:00"}
        for dia in ("monday", "tuesday", "wednesday", "friday", "saturday")
    },
    "thursday": {"open": "09:00", "close": "18:00", "breaks": [{"start": "12:00", "end": "13:00"}]},
}
VESPERA = {"date": "2026-12-24", "label": "Véspera de Natal", "closed": False, "open": "08:00", "close": "14:00"}
DOMINGO = {"date": "2026-12-27", "label": "Domingo de festas", "closed": False, "open": "09:00", "close": "13:00"}


@pytest.fixture(autouse=True)
def _ligado():
    with override_settings(SHOPMAN_IFOOD=ON):
        yield


def _loja(*calendario) -> Shop:
    return Shop.objects.create(
        name="Loja", timezone="America/Sao_Paulo", opening_hours=SEMPRE,
        defaults={"closed_dates": list(calendario)},
    )


def _grade(ifood) -> dict[str, list[tuple[str, int]]]:
    grade: dict[str, list[tuple[str, int]]] = {}
    for turno in ifood.shifts:
        grade.setdefault(turno["dayOfWeek"], []).append((turno["start"], turno["duration"]))
    return {dia: sorted(turnos) for dia, turnos in grade.items()}


QUINTA_DE_SEMPRE = [("09:00:00", 180), ("13:00:00", 300)]


def test_a_vespera_encurtada_e_o_domingo_que_abre_chegam_ao_ifood(fake):  # noqa: F811
    _loja(VESPERA, DOMINGO)

    ifood_merchant.sync_store(now=TERCA_10H)

    grade = _grade(fake)
    assert grade["THURSDAY"] == [("08:00:00", 360)]
    assert grade["SUNDAY"] == [("09:00:00", 240)]
    assert grade["FRIDAY"] == [("09:00:00", 540)]


def test_passado_o_dia_a_grade_de_sempre_volta(fake):  # noqa: F811
    _loja(VESPERA, DOMINGO)
    ifood_merchant.sync_store(now=TERCA_10H)
    assert _grade(fake)["THURSDAY"] == [("08:00:00", 360)]

    # Sexta: a véspera passou, o domingo ainda vem.
    ifood_merchant.sync_store(now=TERCA_10H + timedelta(days=3))
    assert _grade(fake)["THURSDAY"] == QUINTA_DE_SEMPRE
    assert _grade(fake)["SUNDAY"] == [("09:00:00", 240)]

    ifood_merchant.sync_store(now=TERCA_10H + timedelta(days=6))
    assert "SUNDAY" not in _grade(fake)


def test_o_horario_especial_de_outra_semana_nao_muda_esta(fake):  # noqa: F811
    _loja({**VESPERA, "date": "2026-12-31"})

    ifood_merchant.sync_store(now=TERCA_10H)
    assert _grade(fake)["THURSDAY"] == QUINTA_DE_SEMPRE

    ifood_merchant.sync_store(now=TERCA_10H + timedelta(days=3))
    assert _grade(fake)["THURSDAY"] == [("08:00:00", 360)]


def test_a_conferencia_nao_acusa_diferenca_no_que_acabou_de_ser_gravado(fake):  # noqa: F811
    _loja(VESPERA, DOMINGO)
    ifood_merchant.sync_store(now=TERCA_10H)

    conferencia = ifood_merchant_console.build_opening_hours(now=TERCA_10H)

    quinta = next(dia for dia in conferencia.days if dia.day == "thursday")
    assert "14h" in quinta.house
    assert conferencia.matches is True
    assert all(dia.matches for dia in conferencia.days)
