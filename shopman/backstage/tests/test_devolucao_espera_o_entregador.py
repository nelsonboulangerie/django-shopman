"""A devolução espera o entregador voltar com o dinheiro, o troco e a maquininha (DEV-2026-1780).

Devolver tudo com ele na rua levava o pedido a "devolvido" e apagava o "Entregador voltou":
o troco que saiu da gaveta ficava pendente para sempre, sem botão que o recebesse.
"""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.orderman.models import Order

from shopman.backstage.projections.order_return import return_revision
from shopman.backstage.tests._order_intent import context_payload
from shopman.backstage.tests.test_entregador_custodia import (  # noqa: F401
    _call,
    _collect,
    _detail,
    _mock_courier,
    _order,
    operator,
)
from shopman.shop.services import courier, operator_orders

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_mock_courier")]


def _return_all(client, user, ref):
    order = Order.objects.get(ref=ref)
    with patch("shopman.shop.services.pos.validate_manager_override", return_value=user):
        return client.post(reverse("api-backstage-order-return", args=[ref]), {
            "items": [{"line_id": "1", "qty": "1"}], "reason": "Recusou na porta",
            "expected_actor_id": user.pk, "base_revision": return_revision(order), "idempotency_key": str(uuid.uuid4()),
        }, content_type="application/json")


def _delivered(client, ref):
    _order(ref, method="cash", total_q=7400, change_for_q=10000)
    assert _call(client, ref, change_out="26,00").status_code == 200
    order = _collect(ref)
    courier.apply_status(order, "F", source="webhook")
    # O dinheiro da porta ainda não foi conferido: a corrida acabou, o pedido espera na rua.
    assert Order.objects.get(ref=ref).status == "dispatched"


def test_devolver_com_o_entregador_na_rua_diz_o_que_fazer_e_nada_se_perde(client, operator):  # noqa: F811
    _delivered(client, "DLV-0700")

    preview = client.get(reverse("api-backstage-order-return-preview", args=["DLV-0700"])).json()
    response = _return_all(client, operator, "DLV-0700")

    assert response.status_code == 409, response.json()
    assert '"Entregador voltou"' in response.json()["detail"]
    assert '"Entregador voltou"' in preview["block_reason"]
    assert "courier-back" in [a["ref"] for a in _detail(client, "DLV-0700")["actions"] if a["enabled"]]


def test_depois_da_volta_a_devolucao_segue_e_a_gaveta_fecha(client, operator):  # noqa: F811
    _delivered(client, "DLV-0710")
    back = client.post(reverse("api-backstage-order-courier-back", args=["DLV-0710"]),
        context_payload(client, "DLV-0710", "courier-back"), content_type="application/json")
    assert back.status_code == 200, back.json()

    response = _return_all(client, operator, "DLV-0710")

    assert response.status_code == 200, response.json()
    order = Order.objects.get(ref="DLV-0710")
    assert order.status == "returned"
    assert not operator_orders.courier_change(order).pending
    assert cash.balance(operator.test_shift) == 10000 + 7400
