"""Editar a encomenda enquanto alguém toca "Estornei na maquininha": um vem depois do outro (corrida real).

A encomenda paga no crédito (R$ 36) ficou mais barata (R$ 24): a maquininha deve
R$ 12. No balcão, o dispositivo B toca "Estornei na maquininha"; no mesmo
instante, o dispositivo A edita a encomenda de volta para R$ 36 (o cliente quis
o item de novo). O gesto decidia pelo pedido que o PDV leu ANTES da transação, e
a edição trava só o pedido: nenhum dos dois esperava o outro. B gravava R$ 12
pelo valor antigo da encomenda; A, que leu o Payman antes do estorno, dizia ao
cliente que nada faltava. Nenhuma ordem em série dá isso: ou o estorno vem
primeiro e a edição cobra os R$ 12 que faltam, ou a edição vem primeiro e não há
o que estornar.

Duas conexões de verdade, sobrepostas: B lê o devido e para; A edita inteiro (ou
fica parado na trava que B segura); B segue.
"""

from __future__ import annotations

import threading
import time

import pytest
from django.conf import settings
from django.db import connection, connections
from shopman.orderman.models import Order
from shopman.payman.models import PaymentTransaction

from shopman.shop.services import order_edit
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_order_edit import (  # noqa: F401 (fixtures da casa)
    BAGUETE,
    MANAGER,
    _captured,
    _encomenda,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        "sqlite" in settings.DATABASES["default"]["ENGINE"],
        reason="Trava de linha real (SELECT FOR UPDATE) exige PostgreSQL",
    ),
]

ESPERA = 10  # segundos; nenhuma volta saudável chega perto


def _travado(pid: int) -> bool:
    with connection.cursor() as cursor:
        cursor.execute("SELECT cardinality(pg_blocking_pids(%s))", [pid])
        return cursor.fetchone()[0] > 0


def test_edicao_e_estornei_simultaneos_terminam_como_se_um_viesse_depois_do_outro(vitrine, monkeypatch):  # noqa: F811
    _plan(BAGUETE, 3, 10, vitrine)
    order = _encomenda("CORRIDA-ED", qty=3, payment_data={"method": "credit", "collection": "terminal"})
    _captured(order, 3600, "credit")
    order_edit.edit(order, lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 2}], actor="pos:marina", approved_by=MANAGER)
    order.refresh_from_db()
    assert payment_service.card_machine_refund_due(order)[0] == 1200

    b_leu = threading.Event()
    a_terminou = threading.Event()
    a_pid: list[int] = []
    edicao: list = []
    erros: list[BaseException] = []
    devido_real = payment_service.card_machine_refund_due
    principal = threading.current_thread()

    def devido_com_b_parado(*args, **kwargs):
        valor = devido_real(*args, **kwargs)
        if threading.current_thread() is principal and not b_leu.is_set():
            # B decidiu quanto estornar. Agora A edita inteiro, ou fica parado na
            # trava que B segura: B só segue quando um dos dois é fato.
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
            edicao.append(order_edit.edit(
                Order.objects.get(ref="CORRIDA-ED"),
                lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 3}],
                actor="pos:caio",
                approved_by=MANAGER,
            ))
        except BaseException as exc:  # a thread não reprova sozinha: o erro volta ao teste
            erros.append(exc)
        finally:
            a_terminou.set()
            connections.close_all()

    a = threading.Thread(target=dispositivo_a)
    a.start()
    try:
        # O PDV lê o pedido antes de chamar o gesto (``pos.record_card_machine_refund``).
        # A tela mostrou R$ 12; se a edição veio antes, o gesto recusa e não grava nada.
        try:
            gravado = payment_service.record_card_machine_refund(
                Order.objects.get(ref="CORRIDA-ED"), actor="pos:fran", amount_q=1200, approved_by=MANAGER,
            )
        except payment_service.CardMachineRefundChanged:
            gravado = 0
    finally:
        a.join(ESPERA)
    assert not a.is_alive(), "o dispositivo A não voltou"
    assert not erros, erros

    estornos = list(
        PaymentTransaction.objects.filter(intent__order_ref="CORRIDA-ED", type="refund").values_list("amount_q", flat=True)
    )
    (resultado,) = edicao
    desfecho = (gravado, estornos, resultado.plan.settlement.kind, resultado.plan.balance_after_q)
    estorno_primeiro = (1200, [1200], order_edit.SETTLE_COLLECT, 1200)
    edicao_primeiro = (0, [], order_edit.SETTLE_NONE, 0)
    assert desfecho in (estorno_primeiro, edicao_primeiro), (
        f"(gravado, estornos, acerto da edição, a receber) = {desfecho}: o Estornei gravou pelo valor antigo da "
        "encomenda e a edição leu o Payman antes do estorno; nenhuma ordem em série termina assim"
    )
