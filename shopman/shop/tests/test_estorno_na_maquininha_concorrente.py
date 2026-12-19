"""Dois "Estornei na maquininha" ao mesmo tempo registram o estorno UMA vez (corrida real).

O gesto lia o que falta estornar (``card_machine_refund_due``) fora de qualquer
trava e só depois abria a transação e contava os estornos para montar a chave.
Num pedido vivo que ficou mais barato (encomenda reduzida, devolução de parte),
o Payman ainda guarda saldo acima do devido; dois dispositivos (ou o toque
duplo, com chaves de pedido diferentes) liam o mesmo devido, o primeiro
gravava, e o segundo chegava com a leitura velha e a contagem nova: chave
nova, saldo de sobra, segundo estorno no Payman. O livro dizia que o cliente
recebeu de volta o dobro do que recebeu.

Duas conexões de verdade, sobrepostas: o dispositivo B lê o devido e para; o
A faz o gesto inteiro enquanto B está parado; B segue. Com a trava (a mesma do
"Devolvi em dinheiro", ``_lock_payment_intents``), A espera B na linha do
intent e, quando entra, já não acha o que estornar.
"""

from __future__ import annotations

import threading
import time

import pytest
from django.conf import settings
from django.db import connection, connections
from shopman.orderman.models import Order
from shopman.payman.models import PaymentTransaction

from shopman.shop.handlers.returns import ReturnService
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        "sqlite" in settings.DATABASES["default"]["ENGINE"],
        reason="Trava de linha real (SELECT FOR UPDATE) exige PostgreSQL",
    ),
]

ESPERA = 10  # segundos; nenhuma volta saudável chega perto


def _pedido_que_ficou_mais_barato(balcao) -> Order:
    """Dois itens no crédito (R$ 24), um devolvido: a maquininha deve R$ 12 e o Payman guarda R$ 24."""
    order = balcao.vender(
        client_request_id="corrida-maquininha",
        items=[{"sku": "POS-ITEM", "name": "Item de balcão", "qty": 2, "unit_price_q": 1200}],
    )
    Order.objects.filter(pk=order.pk).update(status=Order.Status.COMPLETED)
    order.refresh_from_db()
    line_id = order.items.first().line_id
    result = ReturnService.initiate_return(order, [{"line_id": line_id, "qty": 1}], reason="defeito", actor="gestor")
    assert result.success, result.error
    order.refresh_from_db()
    ReturnService.process_refund(order, 1200, "return.process", refund_reference=f"return:{order.ref}:0")
    order.refresh_from_db()
    assert payment_service.card_machine_refund_due(order)[0] == 1200
    return order


def _travado(pid: int) -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT cardinality(pg_blocking_pids(%s))", [pid])
        return cursor.fetchone()[0] > 0


def _estornei(order_ref, actor, manager) -> int:
    """O toque com os R$ 12 que a tela mostrou; quem chega depois é recusado e grava zero."""
    try:
        return payment_service.record_card_machine_refund(
            Order.objects.get(ref=order_ref), actor=actor, amount_q=1200, approved_by=manager,
        )
    except payment_service.CardMachineRefundChanged:
        return 0


def test_dois_estornei_simultaneos_registram_o_estorno_uma_vez(monkeypatch):
    balcao = _Balcao()
    order = _pedido_que_ficou_mais_barato(balcao)
    order_ref = order.ref

    b_leu = threading.Event()
    a_terminou = threading.Event()
    a_pid: list[int] = []
    resultados: dict[str, int] = {}
    erros: list[BaseException] = []
    devido_real = payment_service.card_machine_refund_due
    principal = threading.current_thread()

    def devido_com_b_parado(*args, **kwargs):
        valor = devido_real(*args, **kwargs)
        if threading.current_thread() is principal and not b_leu.is_set():
            # B leu o que falta estornar. Agora A faz o gesto inteiro, ou fica
            # parado na trava que B segura: B só segue quando um dos dois é fato.
            b_leu.set()
            prazo = time.monotonic() + ESPERA
            while not a_terminou.is_set() and not (a_pid and _travado(a_pid[0])):
                assert time.monotonic() < prazo, "o dispositivo A não terminou nem travou"
                time.sleep(0.02)
        return valor

    monkeypatch.setattr(payment_service, "card_machine_refund_due", devido_com_b_parado)

    def dispositivo_a():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                a_pid.append(cursor.fetchone()[0])
            assert b_leu.wait(ESPERA)
            resultados["a"] = _estornei(order_ref, "dispositivo-a", balcao.manager)
        except BaseException as exc:  # a thread não reprova sozinha: o erro volta ao teste
            erros.append(exc)
        finally:
            a_terminou.set()
            connections.close_all()

    a = threading.Thread(target=dispositivo_a)
    a.start()
    try:
        resultados["b"] = _estornei(order_ref, "dispositivo-b", balcao.manager)
    finally:
        a.join(ESPERA)
    assert not a.is_alive(), "o dispositivo A não voltou"
    assert not erros, erros

    estornos = list(
        PaymentTransaction.objects.filter(intent__order_ref=order_ref, type="refund").values_list("amount_q", flat=True)
    )
    assert estornos == [1200], f"o Payman registrou {estornos} para um estorno de R$ 12 na maquininha"
    assert sorted(resultados.values()) == [0, 1200]
    assert Order.objects.get(ref=order_ref).events.filter(type="card_machine_refund_recorded").count() == 1
    assert payment_service.card_machine_refund_due(Order.objects.get(ref=order_ref))[0] == 0
