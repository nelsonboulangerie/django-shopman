"""O "Estornei na maquininha" grava o valor que a tela mostrou, ou nada.

O operador estorna NA maquininha o valor da tela e só depois toca o botão. Uma
edição da encomenda entre a tela e o toque muda o que falta estornar. O gesto
gravava o devido do momento do toque: um estorno de R$ 30 na maquininha virava
R$ 15 no livro (ou "não tem estorno pendente" depois de o cliente já ter recebido).
Agora o PDV manda o valor que mostrou (``amount_q``) e o servidor, sob as travas
do gesto, recusa sem gravar quando o devido de agora é outro (409, no dialeto
``{detail, field, errors}``), dizendo o valor atual.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from shopman.cashman.models import Terminal
from shopman.payman import PaymentService
from shopman.utils.monetary import format_money

from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.backstage.tests.test_api_order_edit import (  # noqa: F401 (fixtures da casa)
    MANAGER_PIN,
    _body,
    _order,
    manager,
    operator,
    shop,
)
from shopman.shop.services import payment as payment_service

pytestmark = pytest.mark.django_db


def _editar(client, operator, manager, order, qty):  # noqa: F811
    response = client.post(
        reverse("api-backstage-order-edit", args=[order.ref]),
        data=_body(
            operator, order, items=[{"line_id": "L1", "sku": "SKU", "qty": qty}],
            manager_approval={"username": manager.username, "pin": MANAGER_PIN},
        ),
        content_type="application/json",
    )
    assert response.status_code == 200, response.json()
    order.refresh_from_db()


def _estornei(client, manager, order, data):  # noqa: F811
    return client.post(
        reverse("api-backstage-pos-card-machine-refund", args=[order.ref]),
        data={**data, "manager_approval": {"username": manager.username, "pin": MANAGER_PIN}},
        content_type="application/json",
    )


def test_encomenda_editada_depois_da_tela_recusa_sem_gravar_e_diz_o_valor_atual(client, operator, manager):  # noqa: F811
    order = _order("VM-1", qty=3, method="credit", paid=True)  # R$ 45 no crédito
    (intent,) = PaymentService.get_by_order(order.ref)
    client.force_login(operator)
    _editar(client, operator, manager, order, qty=1)  # vale R$ 15: a maquininha deve R$ 30
    (na_tela,) = payment_service.pending_card_machine_refunds()
    assert na_tela.amount_q == 3000
    # Enquanto o operador estorna R$ 30 na maquininha, outro dispositivo devolve um item.
    _editar(client, operator, manager, order, qty=2)  # vale R$ 30: agora faltam R$ 15

    bind_station(client, Terminal.default().ref)
    response = _estornei(client, manager, order, {"client_request_id": "vm-1", "amount_q": na_tela.amount_q})

    gravado = PaymentService.refunded_total(intent.ref)
    assert gravado == 0, (
        f"o servidor gravou R$ {format_money(gravado)} de estorno e a tela mostrou R$ 30,00, "
        "que é o que saiu na maquininha"
    )
    assert response.status_code == 409, response.json()
    corpo = response.json()
    assert corpo["error"]["code"] == "card_machine_refund_changed"
    assert "R$ 15,00" in corpo["detail"] and "R$ 30,00" in corpo["detail"], corpo["detail"]
    assert corpo["field"] == "amount_q" and corpo["errors"] == {"amount_q": [corpo["detail"]]}

    # O operador confere e toca de novo com o valor que a tela passou a mostrar.
    (na_tela,) = payment_service.pending_card_machine_refunds()
    response = _estornei(client, manager, order, {"client_request_id": "vm-2", "amount_q": na_tela.amount_q})
    assert response.status_code == 200, response.json()
    assert response.json() == {"ok": True, "refunded_q": 1500}
    assert PaymentService.refunded_total(intent.ref) == 1500


def test_sem_o_valor_que_a_tela_mostrou_recusa_sem_gravar(client, operator, manager):  # noqa: F811
    order = _order("VM-2", qty=2, method="credit", paid=True)
    (intent,) = PaymentService.get_by_order(order.ref)
    client.force_login(operator)
    _editar(client, operator, manager, order, qty=1)  # a maquininha deve R$ 15

    bind_station(client, Terminal.default().ref)
    response = _estornei(client, manager, order, {"client_request_id": "vm-3"})

    gravado = PaymentService.refunded_total(intent.ref)
    assert gravado == 0, f"o servidor gravou R$ {format_money(gravado)} sem saber o que a tela mostrou"
    assert response.status_code == 422, response.json()
    assert response.json()["field"] == "amount_q"
    assert response.json()["error"]["code"] == "card_machine_refund_amount_required"
