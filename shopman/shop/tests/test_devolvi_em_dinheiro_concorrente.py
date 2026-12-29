"""Dois dispositivos no dinheiro da mesma venda: um devolve, o outro lê a recusa, ninguém trava.

Duas conexões de verdade: o primeiro para com o pedido na mão até o segundo esperar
por uma trava. Com a gaveta e o pedido em ordens diferentes, o PostgreSQL derruba um dos dois.
"""

from __future__ import annotations

import threading
import time
from functools import partial

import pytest
from django.db import connection, connections
from shopman.cashman.models import Entry
from shopman.orderman.models import Order

from shopman.shop.services import payment as payment_service
from shopman.shop.services import pos as pos_service
from shopman.shop.tests.test_devolucao_em_dinheiro import _devolver_um, _vender_dois
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao
from shopman.shop.tests.test_estorno_na_maquininha_concorrente import ESPERA, _travado

requires_postgres = pytest.mark.skipif(connection.vendor != "postgresql", reason="Requires PostgreSQL")
pytestmark = [pytest.mark.django_db(transaction=True), requires_postgres]


@pytest.mark.parametrize("primeiro", ["desfazer a venda", "Devolvi em dinheiro"])
def test_o_segundo_dispositivo_espera_e_le_que_ja_foi_devolvido(primeiro, monkeypatch):
    balcao = _Balcao()

    def devolvi():
        pedido = Order.objects.get(pk=order.pk)
        payment_service.refund_cash(pedido, shift=balcao.shift, actor=balcao.operator, shown_q=1200)

    if primeiro == "desfazer a venda":
        order = balcao.vender(client_request_id="corrida", payment_method="cash", tendered_q=1200)
        gesto = partial(pos_service.cancel_recent_order, order_ref=order.ref, actor="pos:marina")
        modulo, nome = pos_service, "cancel"
    else:  # venda viva que ficou mais barata: devolve só a diferença, uma vez
        order = _devolver_um(_vender_dois(balcao, "corrida"))
        modulo, nome, gesto = payment_service, "_lock_payment_intents", devolvi

    pedido_na_mao = threading.Event()
    pid: list[int] = []
    lido: dict[str, str] = {}
    real = getattr(modulo, nome)

    def para_com_o_pedido_na_mao(*args, **kwargs):
        real(*args, **kwargs)
        pedido_na_mao.set()
        prazo = time.monotonic() + ESPERA
        while threading.current_thread() is not outro and "segundo" not in lido and not (pid and _travado(pid[0])):
            assert time.monotonic() < prazo, "o segundo dispositivo não terminou nem esperou"
            time.sleep(0.02)

    def toca(quem, acao):
        try:
            lido[quem] = acao() or "ok"
        except Exception as exc:
            lido[quem] = str(getattr(exc, "message", "") or type(exc).__name__)

    def segundo_dispositivo():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pid.append(cursor.fetchone()[0])
        pedido_na_mao.wait(ESPERA)
        toca("segundo", devolvi)
        connections.close_all()

    monkeypatch.setattr(modulo, nome, para_com_o_pedido_na_mao)
    outro = threading.Thread(target=segundo_dispositivo)
    outro.start()
    toca("primeiro", gesto)
    outro.join(ESPERA)

    assert lido.get("primeiro") == "ok", lido
    assert "Outro dispositivo já devolveu os R$ 12,00" in lido.get("segundo", ""), lido
    assert [e.amount_q for e in Entry.objects.filter(kind=Entry.Kind.REFUND, order_ref=order.ref)] == [-1200]
