"""O "Devolvi em dinheiro" grava o valor que a tela mostrou, uma vez só, ou nada.

A encomenda que mudava no meio gravava outro valor. A corrida de verdade mora em
``shop/tests/test_devolvi_em_dinheiro_concorrente.py``.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Terminal

from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.backstage.tests.test_api_order_edit import MANAGER_PIN, _order, manager, operator, shop  # noqa: F401
from shopman.backstage.tests.test_estorno_na_maquininha_valor_mostrado import _editar
from shopman.shop.services import payment as payment_service

pytestmark = pytest.mark.django_db


def _devolvi(client, manager, order, data):  # noqa: F811
    return client.post(
        reverse("api-backstage-pos-cash-refund", args=[order.ref]),
        data={**data, "manager_approval": {"username": manager.username, "pin": MANAGER_PIN}},
        content_type="application/json",
    )


def _no_caixa(client, operator, ref, qty):  # noqa: F811
    cash.open_shift(operator=operator, float_q=20000)
    client.force_login(operator)
    bind_station(client, Terminal.default().ref)
    return _order(ref, qty=qty, paid=True)  # R$ 15 cada, em dinheiro


def _saidas(order) -> list[int]:
    return list(Entry.objects.filter(kind=Entry.Kind.REFUND, order_ref=order.ref).values_list("amount_q", flat=True))


def test_encomenda_mudou_depois_da_tela_recusa_e_diz_o_valor_de_agora(client, operator, manager):  # noqa: F811
    order = _no_caixa(client, operator, "DD-1", 3)
    _editar(client, operator, manager, order, qty=2)  # vale R$ 30: a tela mostra R$ 15
    (na_tela,) = payment_service.pending_cash_refunds()
    assert na_tela.amount_q == 1500
    _editar(client, operator, manager, order, qty=1)  # vale R$ 15: agora são R$ 30

    response = _devolvi(client, manager, order, {"client_request_id": "dd-1", "amount_q": 1500})

    assert _saidas(order) == [], "o sistema gravou um valor diferente das notas que saíram da gaveta"
    assert response.status_code == 409, response.json()
    corpo = response.json()
    assert corpo["error"]["code"] == "cash_refund_changed"
    assert "R$ 30,00" in corpo["detail"] and "R$ 15,00" in corpo["detail"]

    response = _devolvi(client, manager, order, {"client_request_id": "dd-2", "amount_q": 3000})
    assert response.status_code == 200, response.json()
    assert _saidas(order) == [-3000]


def test_dois_dispositivos_na_mesma_venda_o_segundo_le_que_o_outro_ja_devolveu(client, operator, manager):  # noqa: F811
    order = _no_caixa(client, operator, "RED-1", 2)
    _editar(client, operator, manager, order, qty=1)  # os dois dispositivos mostram R$ 15 a devolver

    sem_valor = _devolvi(client, manager, order, {"client_request_id": "red-0"})
    assert (sem_valor.status_code, sem_valor.json().get("error", {}).get("code")) == (422, "cash_refund_amount_required")
    assert _devolvi(client, manager, order, {"client_request_id": "red-1", "amount_q": 1500}).status_code == 200
    response = _devolvi(client, manager, order, {"client_request_id": "red-2", "amount_q": 1500})

    corpo = response.json()
    assert response.status_code == 409, corpo
    assert (corpo["error"]["code"], corpo["error"]["context"]) == ("cash_refund_changed", {"due_q": 0})
    assert "Outro dispositivo já devolveu os R$ 15,00 desta venda" in corpo["detail"]
    assert _saidas(order) == [-1500]
