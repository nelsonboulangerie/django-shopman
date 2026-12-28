"""A mesma contagem enviada duas vezes juntas, com o estoque zerado, vale uma vez (DEV-2026-1872)."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from threading import Event, Lock

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections
from shopman.buyman.models import Material
from shopman.stockman import stock
from shopman.stockman.models import Position, PositionKind, Quant

from shopman.backstage.services.purchase_count import submit_count

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        connection.vendor != "postgresql", reason="Requires independent PostgreSQL connections and row locks"
    ),
]


def test_dois_envios_juntos_da_mesma_contagem_somam_uma_vez(monkeypatch):
    Position.objects.create(ref="deposito", name="Depósito", kind=PositionKind.PHYSICAL, is_default=True)
    Material.objects.create(sku="FARINHA", name="Farinha", unit="kg")
    user = get_user_model().objects.create_user(username="marina", password="x")
    entering, second_done, first = Event(), Event(), Lock()
    receive = stock.receive

    def slow_receive(*args, **kwargs):
        # O primeiro envio, já com o saldo lido, espera o segundo: ou ele termina junto
        # (o defeito), ou está parado na trava e o prazo passa.
        if first.acquire(blocking=False):
            entering.set()
            second_done.wait(timeout=2)
        return receive(*args, **kwargs)

    monkeypatch.setattr(stock, "receive", slow_receive)

    def submit():
        close_old_connections()
        try:
            submit_count(
                {"counts": [{"materialSku": "FARINHA", "countedQty": "50", "reason": "Contagem de abertura"}]}, user=user
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(submit)
        assert entering.wait(timeout=10)
        two = pool.submit(submit)
        two.add_done_callback(lambda _future: second_done.set())
        one.result(timeout=20)
        two.result(timeout=20)

    assert sum(quant.quantity for quant in Quant.objects.filter(sku="FARINHA")) == D("50")
