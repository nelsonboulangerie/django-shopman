"""O dono acha a conferência do último dia fechado; aos outros, o servidor nem manda a data (dono, 29/12/2026)."""

from datetime import date, datetime

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.closing import _upcoming_date_display

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_o_que_se_baixa_e_do_dia_fechado import relogio  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/closing/"


@pytest.fixture
def le(relogio, client, closing_user):  # noqa: F811
    relogio(29, 9)
    dono = User.objects.create_superuser("dono", password="x")

    def closing(pessoa: str, **query) -> dict:
        client.force_login(dono if pessoa == "dono" else closing_user)
        return client.get(URL, query).json()["closing"]

    return closing


@pytest.mark.parametrize(("fechados", "ultimo"), [
    ((26, 27, 28), "2026-12-28"),
    ((24, 26), "2026-12-26"),  # 27 e 28: folga
    ((26, 28, 29), "2026-12-28"),  # hoje já fechou
    ((29,), ""), ((), ""),
])
def test_so_o_dono_recebe_o_ultimo_dia_fechado(le, closing_user, fechados, ultimo):  # noqa: F811
    for dia in fechados:
        DayClosing.objects.create(date=date(2026, 12, dia), closed_by=closing_user, data={})
    for query in ({}, {"closing_date": "2026-12-28"}):
        assert le("dono", **query).get("last_closed_day") == ultimo
        assert "last_closed_day" not in le("gerente", **query)


@pytest.mark.parametrize(("fechado_em", "frase"), [
    ((2026, 12, 29), "às 8h05 de 29/12"), ((2026, 12, 28), "às 8h05"), ((2027, 1, 1), "às 8h05 de 01/01/2027"),
])
def test_o_dia_fechado_depois_diz_a_data_do_fechamento(le, closing_user, fechado_em, frase):  # noqa: F811
    registro = DayClosing.objects.create(date=date(2026, 12, 28), closed_by=closing_user, data={})
    DayClosing.objects.filter(pk=registro.pk).update(closed_at=timezone.make_aware(datetime(*fechado_em, 8, 5)))
    assert le("dono", closing_date="2026-12-28")["existing_closing_display"].endswith(frase)


def test_a_encomenda_se_diz_pelo_dia_de_quem_le():
    hoje = date(2026, 12, 29)
    assert [_upcoming_date_display(date(2026, 12, dia), hoje) for dia in (29, 30)] == ["hoje", "amanhã"]
