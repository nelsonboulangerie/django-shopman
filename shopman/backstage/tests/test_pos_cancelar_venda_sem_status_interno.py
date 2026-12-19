"""Cancelar a venda recente: a recusa pelo status fala a língua do balcão, nunca o status interno.

``cancel_recent_order`` recusava a venda que o status já não deixa desfazer com
"Pedido X não pode ser cancelado (status: cancelled)", e a view põe a frase no
``detail``, que o PDV mostra ao operador. O caso real é o de dois dispositivos: um
cancela, o outro chega com a tela de antes. Ou a cozinha já marcou o pedido pronto.

A venda que ninguém cancela diz a frase da política do operador (a mesma do gestor,
agora sem o "em" que fazia "Pedido em pronto"); a que o gestor ainda cancela leva o
operador até lá.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Shift, Terminal
from shopman.doorman.models import PinCredential
from shopman.offerman.models import Product
from shopman.orderman.models import Order

from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop
from shopman.shop.services import pos as shop_pos

pytestmark = pytest.mark.django_db

MANAGER_PIN = "4321"

# O que só o código escreve: o status cru, em inglês, e o rótulo "status:".
TEXTO_INTERNO = ("status:", "cancelled", "completed", "ready")


def _grant(user, codename: str) -> None:
    ct = ContentType.objects.get_for_model(Shift)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))


@pytest.fixture
def balcao(client):
    Shop.objects.create(name="Loja", brand_name="Loja")
    Channel.objects.create(
        ref="pdv", name="PDV", is_active=True,
        config={"confirmation": {"mode": "immediate"}, "payment": {"method": "cash", "timing": "external"},
                "stock": {"check_on_commit": False}},
    )
    Product.objects.create(sku="PAO", name="Pão", base_price_q=1200, is_published=True, is_sellable=True)
    operator = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    _grant(operator, "operate_pos")
    manager = get_user_model().objects.create_user(username="pablo", password="x", is_staff=True)
    _grant(manager, "adjust_shift")
    PinCredential.set_for(manager, MANAGER_PIN)
    shift = cash.open_shift(operator=operator, float_q=10000)
    client.force_login(operator)
    bind_station(client, Terminal.default().ref)
    return {"client": client, "shift": shift}


def _vender(balcao, ref: str) -> Order:
    payload = {
        "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
        "customer_name": "Cliente",
        "payment_method": "cash",
        "tendered_q": 1200,
        "client_request_id": ref,
        "cash_shift_id": balcao["shift"].pk,
    }
    review = shop_pos.review_sale(channel_ref="pdv", payload=payload, operator_username="marina")
    payload["expected_total_q"] = review.total_q
    result = shop_pos.close_sale(channel_ref="pdv", payload=payload, actor="pos:marina", operator_username="marina")
    return Order.objects.get(ref=result.order_ref)


def _cancelar(balcao, order: Order, request_id: str):
    return balcao["client"].post(
        reverse("api-backstage-pos-cancel-recent-sale"),
        data={
            "client_request_id": request_id,
            "order_ref": order.ref,
            "manager_approval": {"username": "pablo", "pin": MANAGER_PIN},
        },
        content_type="application/json",
    )


def _sem_texto_interno(detail: str) -> None:
    for trecho in TEXTO_INTERNO:
        assert trecho not in detail, f"texto interno na tela do operador: {detail!r}"


def test_venda_ja_cancelada_em_outro_dispositivo_diz_que_ja_esta_cancelada(balcao, django_capture_on_commit_callbacks):
    order = _vender(balcao, "r1")
    with django_capture_on_commit_callbacks(execute=True):
        assert _cancelar(balcao, order, "cancelar-1").status_code == 200

    # O outro dispositivo, com a tela de antes, toca Cancelar na mesma venda.
    response = _cancelar(balcao, order, "cancelar-2")

    assert response.status_code == 422
    detail = response.json()["detail"]
    _sem_texto_interno(detail)
    assert detail == "Este pedido já está cancelado."


def test_venda_que_a_cozinha_ja_aprontou_diz_que_nao_cancela(balcao):
    """No ciclo padrão, o pedido pronto não cancela (nem no gestor): a frase da política do operador."""
    order = _vender(balcao, "r2")
    Order.objects.filter(pk=order.pk).update(status=Order.Status.READY)

    response = _cancelar(balcao, order, "cancelar-3")

    assert response.status_code == 422
    detail = response.json()["detail"]
    _sem_texto_interno(detail)
    assert detail == "Pedido pronto não pode ser cancelado."


def test_venda_pronta_que_o_gestor_ainda_cancela_leva_ao_gestor(balcao):
    """O canal que deixa cancelar o pedido pronto: o desfazer do balcão não vale, o gestor sim."""
    order = _vender(balcao, "r3")
    transitions = {**Order.DEFAULT_TRANSITIONS, Order.Status.READY: [Order.Status.COMPLETED, Order.Status.CANCELLED]}
    snapshot = {**(order.snapshot or {}), "lifecycle": {"transitions": transitions}}
    Order.objects.filter(pk=order.pk).update(status=Order.Status.READY, snapshot=snapshot)

    response = _cancelar(balcao, order, "cancelar-4")

    assert response.status_code == 422
    detail = response.json()["detail"]
    _sem_texto_interno(detail)
    # O fato no `message` e a saída no `recovery`, sem repetir: a tela mostra os dois.
    assert detail == f"Pedido {order.ref} já está pronto."
    assert response.json()["error"]["recovery"] == "Cancele pelo gestor de pedidos."  # O1: a saída, estruturada
