"""O expediente congelado não muda quando a grade de horário muda depois.

A troca de horário (a de 14/12/2026 fecha as segundas) vale daqui para frente.
Sem o congelamento, o ciclo de manutenção recarimbaria os últimos dias com a
grade nova e o B.I. passaria a ver segundas passadas como dias fechados.
"""

from __future__ import annotations

from datetime import time, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import DayContext
from shopman.backstage.services.business_day import stamp_day, stamp_recent_days

pytestmark = pytest.mark.django_db

DIAS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@pytest.fixture
def shop(db):
    from shopman.shop.models import Shop

    shop = Shop.objects.create(name="Nelson")
    shop.opening_hours = {dia: {"open": "09:00", "close": "18:00"} for dia in DIAS}
    shop.save()
    return shop


def _nova_grade(shop, *, open_: str = "10:00", close: str = "14:00") -> None:
    shop.opening_hours = {dia: {"open": open_, "close": close} for dia in DIAS}
    shop.save()


def test_dia_carimbado_nao_muda_com_a_grade_nova(shop):
    ontem = timezone.localdate() - timedelta(days=1)
    stamp_day(ontem)

    _nova_grade(shop)
    valores = stamp_day(ontem)

    contexto = DayContext.objects.get(date=ontem)
    assert (contexto.opens_at, contexto.closes_at) == (time(9, 0), time(18, 0))
    assert contexto.open_minutes == 9 * 60
    assert valores["open_minutes"] == 9 * 60


def test_feriado_cadastrado_depois_nao_fecha_dia_que_abriu(shop):
    ontem = timezone.localdate() - timedelta(days=1)
    stamp_day(ontem)

    shop.defaults = {"closed_dates": [{"date": ontem.isoformat(), "label": "Feriado"}]}
    shop.save()
    stamp_day(ontem)

    assert DayContext.objects.get(date=ontem).open_minutes > 0


def test_force_recarimba_com_o_calendario_de_agora(shop):
    ontem = timezone.localdate() - timedelta(days=1)
    stamp_day(ontem)

    _nova_grade(shop)
    stamp_day(ontem, force=True)

    contexto = DayContext.objects.get(date=ontem)
    assert (contexto.opens_at, contexto.closes_at) == (time(10, 0), time(14, 0))
    assert contexto.open_minutes == 4 * 60


def test_contexto_sem_carimbo_de_expediente_ganha_o_carimbo(shop):
    """Outro dado do dia (clima, por exemplo) não conta como expediente carimbado."""
    ontem = timezone.localdate() - timedelta(days=1)
    DayContext.objects.create(date=ontem, sources={"weather": "manual"})

    stamp_day(ontem)

    contexto = DayContext.objects.get(date=ontem)
    assert contexto.open_minutes == 9 * 60
    assert contexto.sources == {"weather": "manual", "business_day": "calendario"}


def test_ciclo_de_manutencao_so_carimba_dias_novos(shop):
    hoje = timezone.localdate()
    assert stamp_recent_days(days=3) == 3

    _nova_grade(shop)
    assert stamp_recent_days(days=5) == 2

    janelas = {
        c.date: (c.opens_at, c.closes_at)
        for c in DayContext.objects.filter(date__lt=hoje)
    }
    for offset in (1, 2, 3):
        assert janelas[hoje - timedelta(days=offset)] == (time(9, 0), time(18, 0))
    for offset in (4, 5):
        assert janelas[hoje - timedelta(days=offset)] == (time(10, 0), time(14, 0))


def test_comando_force_recarimba_a_janela(shop):
    hoje = timezone.localdate()
    call_command("stamp_business_days", "--days", "2", stdout=StringIO())

    _nova_grade(shop)
    out = StringIO()
    call_command("stamp_business_days", "--days", "2", stdout=out)
    assert "0 dias" in out.getvalue()

    call_command("stamp_business_days", "--days", "2", "--force", stdout=StringIO())
    contexto = DayContext.objects.get(date=hoje - timedelta(days=1))
    assert (contexto.opens_at, contexto.closes_at) == (time(10, 0), time(14, 0))
