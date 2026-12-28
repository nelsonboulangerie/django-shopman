"""O "Devolvi em dinheiro" grava o valor que a tela mostrou, uma vez só, ou nada.

O gesto lia o valor a devolver antes das travas e não sabia o que a tela tinha
mostrado: a encomenda que mudava no meio gravava outro valor, e dois dispositivos
quase juntos tiravam da gaveta duas vezes a mesma diferença. A irmã da maquininha
(``test_estorno_na_maquininha_valor_mostrado``) já recusava.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Terminal
from shopman.payman import PaymentService

from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.backstage.tests.test_api_order_edit import (  # noqa: F401 (fixtures da casa)
    MANAGER_PIN,
    _order,
    manager,
    operator,
    shop,
)
from shopman.backstage.tests.test_estorno_na_maquininha_valor_mostrado import _editar
from shopman.shop.services import payment as payment_service

pytestmark = pytest.mark.django_db


def _devolvi(client, manager, order, data):  # noqa: F811
    return client.post(
        reverse("api-backstage-pos-cash-refund", args=[order.ref]),
        data={**data, "manager_approval": {"username": manager.username, "pin": MANAGER_PIN}},
        content_type="application/json",
    )


def _saidas(order) -> list[int]:
    return list(Entry.objects.filter(kind=Entry.Kind.REFUND, order_ref=order.ref).values_list("amount_q", flat=True))


def test_encomenda_mudou_depois_da_tela_recusa_e_diz_o_valor_de_agora(client, operator, manager):  # noqa: F811
    order = _order("DD-1", qty=3, paid=True)  # R$ 45 em dinheiro
    cash.open_shift(operator=operator, float_q=20000)
    client.force_login(operator)
    _editar(client, operator, manager, order, qty=2)  # vale R$ 30: a tela mostra R$ 15
    (na_tela,) = payment_service.pending_cash_refunds()
    assert na_tela.amount_q == 1500
    _editar(client, operator, manager, order, qty=1)  # vale R$ 15: agora são R$ 30

    bind_station(client, Terminal.default().ref)
    response = _devolvi(client, manager, order, {"client_request_id": "dd-1", "amount_q": 1500})

    assert _saidas(order) == [], "o sistema gravou um valor diferente das notas que saíram da gaveta"
    assert response.status_code == 409, response.json()
    corpo = response.json()
    assert corpo["error"]["code"] == "cash_refund_changed"
    assert "R$ 30,00" in corpo["detail"] and "R$ 15,00" in corpo["detail"]

    response = _devolvi(client, manager, order, {"client_request_id": "dd-2", "amount_q": 3000})
    assert response.status_code == 200, response.json()
    assert _saidas(order) == [-3000]


def test_sem_o_valor_da_tela_recusa_sem_gravar(client, operator, manager):  # noqa: F811
    order = _order("DD-2", qty=2, paid=True)
    cash.open_shift(operator=operator, float_q=20000)
    client.force_login(operator)
    _editar(client, operator, manager, order, qty=1)

    bind_station(client, Terminal.default().ref)
    response = _devolvi(client, manager, order, {"client_request_id": "dd-3"})

    assert _saidas(order) == []
    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == "cash_refund_amount_required"


def test_dois_dispositivos_quase_juntos_tiram_da_gaveta_uma_vez(client, operator, manager, monkeypatch):  # noqa: F811
    order = _order("DD-3", qty=2, paid=True)
    shift = cash.open_shift(operator=operator, float_q=20000)
    client.force_login(operator)
    _editar(client, operator, manager, order, qty=1)  # R$ 15 a devolver, R$ 15 da encomenda viva
    lock = payment_service._lock_payment_intents

    def espera_o_outro(refs):
        """O outro dispositivo termina enquanto este espera a trava."""
        monkeypatch.setattr(payment_service, "_lock_payment_intents", lock)
        assert payment_service.refund_cash(order, shift=shift, actor=operator) == 1500
        lock(refs)

    monkeypatch.setattr(payment_service, "_lock_payment_intents", espera_o_outro)
    segundo = payment_service.refund_cash(order, shift=shift, actor=operator)

    assert _saidas(order) == [-1500], "a mesma diferença saiu duas vezes da gaveta"
    assert segundo == 0
    (intent,) = PaymentService.get_by_order(order.ref)
    assert PaymentService.refunded_total(intent.ref) == 1500
