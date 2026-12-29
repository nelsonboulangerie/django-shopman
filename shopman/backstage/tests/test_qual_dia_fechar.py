"""Dia a fechar é o dia em que um turno de caixa abriu, sem Fim do dia gravado (#6091, dono 29/12/2026)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from django.db import transaction
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal

from shopman.backstage.models import DayClosing, OperatorAlert
from shopman.backstage.projections.pos import build_pos
from shopman.backstage.services import closing as service

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_o_que_se_baixa_e_do_dia_fechado import relogio  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/closing/"
FOLGA = "folga"
TURNOS = ("com fundo", "fundo zero", "sem venda", "venda de madrugada", FOLGA)
DIAS = range(17, 29)  # os 12 dias antes de hoje, 29/12


@pytest.fixture
def abrir(relogio, client, closing_user):  # noqa: F811
    client.force_login(closing_user)

    def dia(numero: int, turno: str = "com fundo", *, fecha_caixa: bool = True):
        if turno == FOLGA:
            return None
        relogio(numero, 8)
        fundo = 0 if turno == "fundo zero" else 1000
        shift = cash.open_shift(operator=closing_user, terminal=Terminal.default(), float_q=fundo)
        if turno == "venda de madrugada":
            relogio(numero + 1, 1)
        if turno != "sem venda" and fundo:
            fundo += 1200
            cash.record("sale", shift=shift, operator=closing_user, amount_q=1200, order_ref=f"PDV-{numero}", payload={"method": "cash"})
        if fecha_caixa:
            cash.close_shift(shift, counted_q=fundo, actor=closing_user)
        return shift

    return dia


def _registra(user, *dias: int) -> None:
    DayClosing.objects.bulk_create(DayClosing(date=date(2026, 12, dia), closed_by=user, data={}) for dia in dias)


def _oferta(client) -> list[int]:
    return [int(opcao["date"][-2:]) for opcao in client.get(URL).json()["closing"].get("days_to_close", [])]


def _fecha(client, numero: int) -> int:
    corpo = {"closing_date": f"2026-12-{numero}", "quantities": {}, "nothing_to_count": True}
    return client.post(URL, corpo, content_type="application/json").status_code


def _aceita(numero: int) -> bool:
    try:
        return bool(service.closing_day(date(2026, 12, numero)))
    except service.ClosingDayRefused:
        return False


@pytest.mark.parametrize("gaveta", [None, 28, 29], ids=["nenhuma aberta", "de ontem aberta", "de hoje aberta"])
@pytest.mark.parametrize("fechados", [(), tuple(DIAS), tuple(DIAS)[::2], (22, 23), (28,)], ids=str)
def test_varredura_a_tela_mostra_e_o_servidor_aceita_os_mesmos_dias(client, abrir, relogio, closing_user, gaveta, fechados):  # noqa: F811
    for volta in range(len(TURNOS)):
        with transaction.atomic():
            turnos = {dia: TURNOS[(dia + volta) % len(TURNOS)] for dia in DIAS}
            for dia, turno in turnos.items():
                abrir(dia, turno, fecha_caixa=dia != gaveta)
            if gaveta == 29:
                abrir(29, fecha_caixa=False)
            _registra(closing_user, *fechados)
            relogio(29, 9)

            esquecidos = [dia for dia, turno in turnos.items() if turno != FOLGA and dia not in fechados]
            assert _oferta(client) == ([*esquecidos, 29] if esquecidos else []), turnos
            # Ontem também vale sem turno: é a tela que atravessou a meia-noite.
            ontem = {28} - set(fechados)
            assert {dia for dia in (*DIAS, 29) if _aceita(dia)} == {*esquecidos, *ontem, 29}, turnos
            transaction.set_rollback(True)


@pytest.mark.parametrize(("turnos", "fechados", "oferta"), [
    pytest.param(dict.fromkeys(DIAS, "com fundo"), (), [*DIAS, 29], id="o mais antigo sem corte de sete dias"),
    pytest.param(dict.fromkeys((24, 26, 28), "com fundo"), (26,), [24, 28, 29], id="o fechamento no meio não esconde o anterior"),
    pytest.param({28: "fundo zero"}, (), [28, 29], id="turno sem fundo e sem venda"),
    pytest.param({27: "venda de madrugada"}, (), [27, 29], id="a venda depois da meia-noite é do dia do turno"),
])
def test_os_dias_oferecidos_fecham_do_mais_antigo_ao_mais_novo(client, abrir, relogio, closing_user, turnos, fechados, oferta):  # noqa: F811
    for dia, turno in turnos.items():
        abrir(dia, turno)
    _registra(closing_user, *fechados)
    relogio(29, 9)
    assert _oferta(client) == oferta
    assert [_fecha(client, dia) for dia in oferta] == [200] * len(oferta)
    assert _oferta(client) == []


def test_o_caixa_de_outro_dia_nao_entra_no_fechamento_do_escolhido(client, abrir, relogio):  # noqa: F811
    abrir(24)
    turno = abrir(28, fecha_caixa=False)
    relogio(29, 9)
    assert _fecha(client, 24) == 200
    assert DayClosing.objects.get().data["cash_shift_summary"]["open_shifts"] == []
    assert not OperatorAlert.objects.filter(type="cash_shift_open_at_closing").exists()
    turno.refresh_from_db()
    assert turno.status == "open"


@pytest.mark.channels("pdv")
def test_o_dia_da_gaveta_que_a_tela_compara_e_o_da_loja(abrir, relogio, closing_user):  # noqa: F811
    turno = abrir(28, fecha_caixa=False)
    type(turno).objects.filter(pk=turno.pk).update(opened_at=timezone.make_aware(datetime(2026, 12, 28, 22, 30)))
    # 22h30 em Londrina já é dia 29 em UTC.
    assert build_pos(terminal=Terminal.default(), operator=closing_user).cash_runtime.opened_at[:10] == "2026-12-28"


def test_na_virada_do_ano_o_31_e_o_1_fecham_cada_um_no_seu_dia(client, abrir, monkeypatch):
    abrir(31)
    monkeypatch.setattr(timezone, "now", lambda: timezone.make_aware(datetime(2027, 1, 1, 9)))
    dias = ["2026-12-31", "2027-01-01"]
    assert [opcao["date"] for opcao in client.get(URL).json()["closing"].get("days_to_close", [])] == dias
    corpo = {"quantities": {}, "nothing_to_count": True}
    assert [client.post(URL, corpo | {"closing_date": dia}, content_type="application/json").status_code for dia in dias] == [200, 200]
    assert list(DayClosing.objects.order_by("date").values_list("date", flat=True)) == [date(2026, 12, 31), date(2027, 1, 1)]
