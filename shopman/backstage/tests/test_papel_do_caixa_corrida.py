"""Duas varreduras do papel do caixa ao mesmo tempo dão um alerta só (#5652).

Dois workers num deploy sobreposto, ou o comando rodado à mão junto do passo rápido: a
criação trava a linha do lançamento (``select_for_update``), revalida e só então cria. A
trava de linha só existe com duas conexões no PostgreSQL: o gate de runtime roda este arquivo.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Terminal

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import cash_paper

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
