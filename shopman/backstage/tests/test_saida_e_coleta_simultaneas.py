"""O toque em despachar e o aviso da coleta da TaOn no mesmo instante (DEV-2026-1771).

Duas conexões de verdade: uma saída, um troco, nenhum erro. Arquivo próprio porque só o
PostgreSQL tem a trava de linha; as outras ordens estão em ``test_saida_com_custodia_da_chamada``.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connection, connections
from django.test import Client
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.backstage.tests._order_intent import advance_payload
from shopman.backstage.tests.test_entregador_custodia import (  # noqa: F401
    _call,
    _mock_courier,
    _open_ride,
    _order,
    operator,
)
from shopman.backstage.tests.test_saida_com_custodia_da_chamada import _courier_back, _lines
from shopman.shop.services import courier, order_undo

pytestmark = pytest.mark.usefixtures("_mock_courier")
requires_postgres = pytest.mark.skipif(
    connection.vendor != "postgresql", reason="a trava de linha entre duas conexões só existe no PostgreSQL")


@requires_postgres
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("window", [0, 8], ids=["grava na hora", "com janela de desfazer"])
def test_toque_e_aviso_da_coleta_ao_mesmo_tempo(client, operator, monkeypatch, window):  # noqa: F811
    monkeypatch.setattr(order_undo, "handoff_undo_seconds", lambda order: window)
    _order("DLV-0670", method="cash", total_q=7400, change_for_q=10000)
    assert _call(client, "DLV-0670", change_out="26,00").status_code == 200
    _open_ride("DLV-0670")
    payload = advance_payload(client, "DLV-0670", change_out="26,00")
    together = Barrier(2)

    def tap():
        browser = Client()
        browser.force_login(operator)
        together.wait(timeout=10)
        return browser.post(reverse("api-backstage-order-advance", args=["DLV-0670"]), payload,
            content_type="application/json").status_code

    def notice():
        observed = Order.objects.get(ref="DLV-0670")
        together.wait(timeout=10)
        return courier.apply_status(observed, "E", source="webhook")

    def run(step):
        try:
            return step()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        tapped, noticed = (future.result(timeout=30) for future in [pool.submit(run, tap), pool.submit(run, notice)])

    # Quem perde a corrida do toque lê que o pedido mudou (409); nunca um erro.
    assert tapped in (200, 409) and noticed == "applied"
    order = Order.objects.get(ref="DLV-0670")
    assert order.status == "dispatched"
    assert not order_undo.pending_handoff(order)
    assert _lines("DLV-0670") == [-2600]
    _courier_back(client, "DLV-0670")
    assert cash.balance(operator.test_shift) == 10000 + 7400
