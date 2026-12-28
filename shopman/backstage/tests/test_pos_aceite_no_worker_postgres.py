"""Duas vendas ao mesmo tempo no mesmo caixa, com o worker fazendo o aceite junto (#6328).

Trava de linha com conexões próprias: só o PostgreSQL prova. O worker roda sem parar, com as
directives já na hora, e disputa o pedido enquanto o fechamento ainda grava o caixa.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections
from django.test import Client
from shopman.cashman.models import Entry, Terminal
from shopman.orderman.models import Directive, Order
from shopman.stockman.models import Move, Quant

from shopman.backstage.models import OperatorAlert, POSTab
from shopman.backstage.tests.pos_test_runtime import bind_station, run_worker
from shopman.backstage.tests.test_pos_aceite_no_worker import comanda
from shopman.backstage.tests.test_pos_fechar_venda_consultas import CLOSE_URL, balcao  # noqa: F401

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Requires independent PostgreSQL connections"),
]


def test_duas_vendas_juntas_com_o_worker_no_meio_fecham_uma_vez_cada(balcao):  # noqa: F811
    POSTab.objects.create(ref="00000078", label="78")
    bodies = [comanda(tab, request_id=f"junto-{tab}") for tab in ("77", "78")]
    together, closed = Barrier(2), Event()

    def close(body):
        close_old_connections()
        try:
            client = Client()
            client.force_login(get_user_model().objects.get(username="marina"))
            bind_station(client, Terminal.default().ref)
            together.wait(timeout=20)
            response = client.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")
            return response.status_code, response.json()
        finally:
            connections.close_all()

    def work():
        close_old_connections()
        try:
            while not closed.is_set():
                run_worker(passes=1)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=3) as pool:
        worker = pool.submit(work)
        try:
            answers = [future.result(timeout=60) for future in [pool.submit(close, body) for body in bodies]]
        finally:
            closed.set()
        worker.result(timeout=60)

    assert [status for status, _ in answers] == [200, 200], answers
    refs = {answer["order_ref"] for _, answer in answers}
    assert len(refs) == 2

    run_worker()

    assert set(Order.objects.filter(ref__in=refs).values_list("status", flat=True)) == {"preparing"}
    assert sorted(Entry.objects.filter(kind=Entry.Kind.SALE).values_list("order_ref", flat=True)) == sorted(refs)
    assert Quant.objects.get(sku="CRO").quantity == 18
    assert Quant.objects.get(sku="CAFE-GRAO").quantity == 986
    assert Move.objects.filter(metadata__source="sale").count() == 2
    assert not Directive.objects.filter(topic="order.lifecycle_phase", status="failed").exists()
    assert not OperatorAlert.objects.filter(type="lifecycle_phase_stuck").exists()
