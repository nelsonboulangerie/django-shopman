"""Duas varreduras do papel do caixa ao mesmo tempo dão um alerta só (#5652).

Dois workers num deploy sobreposto, ou o comando rodado à mão junto do passo rápido: a
criação trava a linha do lançamento (``select_for_update``), revalida e só então cria. A
trava de linha só existe com duas conexões no PostgreSQL: o gate de runtime roda este arquivo.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from threading import Barrier, Event, Thread

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal

from shopman.backstage.models import DayClosing, OperatorAlert
from shopman.backstage.services import cash_paper
from shopman.backstage.services import closing as service

requires_postgres = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="a trava de linha entre duas conexões só existe no PostgreSQL"
)

pytestmark = [pytest.mark.django_db(transaction=True), requires_postgres]


def test_duas_varreduras_ao_mesmo_tempo_dao_um_alerta_so(monkeypatch):
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.models import Shop

    Shop.objects.create(name="Loja")
    user = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    gerente = get_user_model().objects.create_user(username="joyce", password="x", is_staff=True)
    shift = cash.open_shift(operator=user, terminal=Terminal.default(), float_q=10000)
    saida = cash.record(
        Entry.Kind.CASH_OUT, shift=shift, operator=user, approved_by=gerente, amount_q=-5000,
        reason="cofre", at=timezone.now() - timedelta(minutes=5),
    )
    original = alert_adapter.create

    def devagar(*args, **kwargs):  # alarga a janela entre a revalidação e a gravação, na camada de baixo
        time.sleep(0.5)
        return original(*args, **kwargs)

    monkeypatch.setattr(alert_adapter, "create", devagar)
    barrier = Barrier(2)

    def varre(_):
        try:
            barrier.wait(timeout=5)
            return cash_paper.sweep_unanswered()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(varre, range(2))) == [0, 1]
    assert OperatorAlert.objects.filter(technical_detail=f"cash_entry={saida.pk};").count() == 1


def test_o_turno_atrasado_entra_em_um_dos_dois_dias_que_fecham_juntos():
    user, lido, ids = get_user_model().objects.create_user("duas-gerentes"), Event(), {}
    DayClosing.objects.create(date=date(2026, 12, 27), closed_by=user, data={})
    abriu, contou = (timezone.make_aware(datetime(2026, 12, dia, 8)) for dia in (27, 29))
    turno = Shift.objects.create(terminal=Terminal.default(), opened_by=user, opened_at=abriu, closed_at=contou, status="closed")

    def fecha(dia: int) -> None:
        with transaction.atomic():
            resumo = service._cash_shift_summary(date(2026, 12, dia))
            DayClosing.objects.create(date=date(2026, 12, dia), closed_by=user, data={"cash_shift_summary": resumo})
            ids[dia] = [linha["id"] for linha in resumo["closed_shifts"]]
            if dia == 28:
                lido.set()
                outra.join(timeout=2)  # sem a trava, o 29 lê e grava aqui, antes de o 28 aparecer

    def o_29() -> None:
        lido.wait(timeout=10)
        fecha(29)
        connection.close()

    (outra := Thread(target=o_29)).start()
    fecha(28)
    outra.join(timeout=30)
    assert ids == {28: [turno.pk], 29: []}
