"""O turno de caixa é do dia em que abriu, mesmo contado depois; e todo turno fechado é de um dia só (29/12/2026)."""

from __future__ import annotations

import random
from datetime import date, datetime

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import closing as service

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_o_que_se_baixa_e_do_dia_fechado import relogio  # noqa: F401

pytestmark = pytest.mark.django_db

# Quantos dias depois, e a que hora, a gaveta foi contada: no dia, de madrugada, na manhã seguinte, três dias depois.
CONTAGEM = ((0, 19), (1, 1), (1, 8), (3, 8))
FIM_DO_DIA = ("não gravado", "gravado antes da contagem", "gravado depois da contagem")


@pytest.fixture
def turno(relogio, closing_user):  # noqa: F811
    def abre(dia: int):
        relogio(dia, 8)
        return cash.open_shift(operator=closing_user, terminal=Terminal.default(), float_q=1000)

    def conta(shift, dia: int, hora: int):
        relogio(dia, hora)
        cash.close_shift(shift, counted_q=1000, actor=closing_user)
        return shift.pk

    return abre, conta


def _grava(user, dia: int, em: tuple[int, int, int]) -> None:
    registro = DayClosing.objects.create(date=date(2026, 12, dia), closed_by=user, data={})
    DayClosing.objects.filter(pk=registro.pk).update(closed_at=timezone.make_aware(datetime(2026, 12, *em)))


@pytest.mark.parametrize("semente", range(12))
def test_varredura_cada_turno_em_um_dia_nunca_em_zero_nem_em_dois(turno, closing_user, semente):  # noqa: F811
    sorteio, (abre, conta), esperado = random.Random(semente), turno, {}
    casos = [(contagem, fim) for contagem in CONTAGEM for fim in FIM_DO_DIA]
    sorteio.shuffle(casos)
    for dia, ((depois, hora), fim) in enumerate(casos, start=10):
        pk = conta(abre(dia), dia + depois, hora)
        if fim != "não gravado":
            _grava(closing_user, dia, (dia, 18, 0) if "antes" in fim else (dia + depois, hora, 30))
        esperado[pk] = dia + depois if "antes" in fim else dia

    lido = [(linha["id"], dia) for dia in range(1, 32) for linha in service._cash_shift_summary(date(2026, 12, dia))["closed_shifts"]]
    assert sorted(lido) == sorted(esperado.items())


def _resumo(dia: int) -> list[int]:
    return [linha["id"] for linha in DayClosing.objects.get(date=date(2026, 12, dia)).data["cash_shift_summary"]["closed_shifts"]]


def _conferencia(dono, dia: int) -> list[int]:
    return [linha.shift_id for linha in build_day_closing(operator=dono, day=date(2026, 12, dia)).cash_review]


@pytest.mark.parametrize("gravou_28_com_a_gaveta_aberta", [False, True])
def test_o_28_esquecido_e_contado_no_29(client, turno, closing_user, relogio, gravou_28_com_a_gaveta_aberta):  # noqa: F811
    (abre, conta), dono = turno, User.objects.create_superuser("dono", password="x")
    client.force_login(closing_user)

    def fecha(dia: int):
        corpo = {"closing_date": f"2026-12-{dia}", "quantities": {}, "nothing_to_count": True}
        assert client.post("/api/v1/backstage/closing/", corpo, content_type="application/json").status_code == 200

    gaveta_28 = abre(28)
    if gravou_28_com_a_gaveta_aberta:
        relogio(28, 19)
        fecha(28)
    pk_28 = conta(gaveta_28, 29, 7)
    if not gravou_28_com_a_gaveta_aberta:
        fecha(28)
    pk_29 = conta(abre(29), 29, 19)
    fecha(29)

    do_28, do_29 = ([], [pk_28, pk_29]) if gravou_28_com_a_gaveta_aberta else ([pk_28], [pk_29])
    assert (_resumo(28), _resumo(29)) == (do_28, do_29)
    assert (_conferencia(dono, 28), _conferencia(dono, 29)) == (do_28, do_29)
