"""O aceite no worker com outra conexão disputando o mesmo pedido ou o mesmo caixa (#6328).

Trava de linha com conexões próprias: só o PostgreSQL prova.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections
from django.test import Client
from shopman.cashman.models import Entry, Terminal
from shopman.orderman.models import Directive, Order
from shopman.stockman.models import Move, Quant

from shopman.backstage.models import KDSTicket, OperatorAlert, POSTab
from shopman.backstage.tests.pos_test_runtime import bind_station, run_worker
from shopman.backstage.tests.test_pos_aceite_no_worker import comanda, loja, outra_mao  # noqa: F401
from shopman.backstage.tests.test_pos_fechar_venda_consultas import CLOSE_URL, balcao  # noqa: F401
from shopman.shop.services import stock

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Requires independent PostgreSQL connections"),
]


def _with_own_connection(work, *args):
    close_old_connections()
    try:
        return work(*args)
    finally:
        connections.close_all()


def _saldo(sku: str):
    return sum(quant.quantity for quant in Quant.objects.filter(sku=sku))


def _nada_travado() -> bool:
    stuck = Directive.objects.filter(topic="order.lifecycle_phase", status="failed").exists()
    return not stuck and not OperatorAlert.objects.filter(type="lifecycle_phase_stuck").exists()


def test_duas_vendas_juntas_com_o_worker_no_meio_fecham_uma_vez_cada(balcao):  # noqa: F811
    POSTab.objects.create(ref="00000078", label="78")
    bodies = [comanda(tab, request_id=f"junto-{tab}") for tab in ("77", "78")]
    together, closed = Barrier(2), Event()

    def close(body):
        client = Client()
        client.force_login(get_user_model().objects.get(username="marina"))
        bind_station(client, Terminal.default().ref)
        together.wait(timeout=20)
        response = client.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")
        return response.status_code, response.json()

    def work():
        while not closed.is_set():
            run_worker(passes=1)

    with ThreadPoolExecutor(max_workers=3) as pool:
        worker = pool.submit(_with_own_connection, work)
        try:
            sales = [pool.submit(_with_own_connection, close, body) for body in bodies]
            answers = [sale.result(timeout=60) for sale in sales]
        finally:
            closed.set()
        worker.result(timeout=60)

    assert [status for status, _ in answers] == [200, 200], answers
    refs = {answer["order_ref"] for _, answer in answers}
    run_worker()

    assert list(Order.objects.filter(ref__in=refs).values_list("status", flat=True)) == ["preparing"] * 2
    assert sorted(Entry.objects.filter(kind=Entry.Kind.SALE).values_list("order_ref", flat=True)) == sorted(refs)
    assert Quant.objects.get(sku="CRO").quantity == 18
    assert Quant.objects.get(sku="CAFE-GRAO").quantity == 986
    assert Move.objects.filter(metadata__source="sale").count() == 2
    assert _nada_travado()


@pytest.mark.parametrize("skus", [("CRO",), ("SP",), ("SP", "CRO")])
@pytest.mark.parametrize("mao", ["cancelar", "devolver", "avancar", "reenviar"])
@pytest.mark.parametrize("primeiro", ["worker", "mao"])
def test_a_mao_e_o_worker_no_meio_do_mesmo_aceite(loja, skus, mao, primeiro):  # noqa: F811
    """Um dos dois está no meio do aceite, com o pedido travado, quando o outro chega."""
    body = comanda("77", request_id="durante", skus=skus)
    order = Order.objects.get(ref=loja.post(CLOSE_URL, data=json.dumps(body), content_type="application/json").json()["order_ref"])
    inside, fulfill = Event(), stock.fulfill

    def slow_fulfill(target):
        inside.set()
        with connection.cursor() as cursor:
            cursor.execute("select pg_sleep(0.5)")
        fulfill(target)

    def hand():
        for gesture in outra_mao(loja, mao, order, body):
            gesture()

    pair = [run_worker, hand] if primeiro == "worker" else [hand, run_worker]
    with patch.object(stock, "fulfill", slow_fulfill), ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_with_own_connection, pair[0])
        inside.wait(timeout=20)
        second = pool.submit(_with_own_connection, pair[1])
        first.result(timeout=60)
        second.result(timeout=60)
    run_worker()

    order.refresh_from_db()
    undone, coffee = mao in ("cancelar", "devolver"), "SP" in skus
    closed = "preparing" if coffee and mao == "reenviar" else "completed"
    assert order.status == {"cancelar": "cancelled", "devolver": "returned"}.get(mao, closed)
    assert _saldo("CRO") == (20 if undone or "CRO" not in skus else 19)
    assert _saldo("CAFE-GRAO") == (993 if coffee and mao != "cancelar" else 1000)
    assert KDSTicket.objects.count() == int(coffee)
    assert not (undone and KDSTicket.objects.filter(status__in=("pending", "in_progress")).exists())
    assert _nada_travado()
