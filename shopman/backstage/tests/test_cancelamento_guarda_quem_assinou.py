"""O pedido pago cancelado guarda QUEM autorizou, e o histórico diz o nome (DEV-2026-1865).

O Gestor exigia a assinatura do gerente e gravava só quem apertou o botão; o desfazer
do PDV gravava o gerente apenas na linha da gaveta, que a venda no Pix ou no cartão
não tem. A assinatura fica no pedido, ao lado de ``cancelled_by``.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from shopman.doorman.models import PinCredential
from shopman.orderman.models import Order, OrderItem
from shopman.payman import PaymentService

from shopman.shop.models import Shop
from shopman.shop.services import ifood_cancellation
from shopman.shop.services import pos as pos_service
from shopman.shop.services.operator_orders import operational_revision

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]

RULER = {"accepted": ["preparing", "cancelled"], "completed": ["returned", "cancelled"], "cancelled": []}


@pytest.fixture
def people():
    Shop.objects.create(name="Loja")
    cashier = User.objects.create_user("caixa", password="x", is_staff=True)
    cashier.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    manager = User.objects.create_user("joyce", password="x", is_staff=True, first_name="Joyce")
    manager.user_permissions.add(Permission.objects.get(content_type__app_label="cashman", codename="adjust_shift"))
    PinCredential.set_for(manager, "4826")
    return cashier, manager


def _order(ref, *, channel_ref="pdv", status="accepted", **fields):
    order = Order.objects.create(
        ref=ref,
        channel_ref=channel_ref,
        status=status,
        total_q=1500,
        data={"payment": {"method": "pix"}},
        snapshot={"lifecycle": {"transitions": RULER}},
        **fields,
    )
    OrderItem.objects.create(order=order, line_id="1", sku="SKU", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    return order


def _pay(order):
    intent = PaymentService.create_intent(order.ref, 1500, "pix", ref=f"INTENT-{order.ref}")
    PaymentService.authorize(intent.ref)
    PaymentService.capture(intent.ref)
    order.data["payment"] = {"method": "pix", "intent_ref": intent.ref}
    order.save(update_fields=["data"])


def _cancel(client, order, **payload):
    return client.post(
        reverse("api-backstage-order-cancel", args=[order.ref]),
        data={
            "reason_key": "customer_request",
            "expected_actor_id": int(client.session["_auth_user_id"]),
            "base_revision": operational_revision(order),
            "idempotency_key": f"cancel-{order.ref}",
            **payload,
        },
        content_type="application/json",
    )


def _cancelled_line(order) -> str:
    from shopman.backstage.projections.order_queue import _cancellation_detail

    return _cancellation_detail(order)


def test_gestor_grava_o_gerente_que_assinou_e_o_historico_diz_o_nome(client, people):
    cashier, _manager = people
    order = _order("PAID-1")
    _pay(order)
    client.force_login(cashier)

    resp = _cancel(client, order, manager_approval={"username": "joyce", "pin": "4826"})

    assert resp.status_code == 200, resp.content
    order.refresh_from_db()
    assert order.status == "cancelled"
    assert order.data.get("cancellation_approved_by") == "joyce"
    assert "caixa" in order.data["cancelled_by"]
    assert "autorizado por Joyce" in _cancelled_line(order)


def test_sem_assinatura_ninguem_aparece_como_quem_autorizou(client, people):
    cashier, _manager = people
    order = _order("OPEN-1")
    client.force_login(cashier)

    resp = _cancel(client, order, manager_approval={"username": "joyce", "pin": ""})

    assert resp.status_code == 200, resp.content
    order.refresh_from_db()
    assert "cancellation_approved_by" not in order.data
    assert "autorizado" not in _cancelled_line(order)


def test_pdv_grava_o_gerente_no_pedido_mesmo_sem_dinheiro_na_gaveta(people):
    order = _order("POS-1", status="completed")

    pos_service.cancel_recent_order(
        order_ref=order.ref, actor="pos:caixa", channel_ref="pdv", approved_by_username="joyce"
    )

    order.refresh_from_db()
    assert order.status == "cancelled"
    assert order.data.get("cancellation_approved_by") == "joyce"


def test_no_ifood_a_assinatura_espera_junto_com_o_pedido_de_cancelamento(people, monkeypatch):
    from shopman.shop.services import cancellation, ifood_callbacks

    monkeypatch.setattr(ifood_callbacks, "resolve_cancellation_code", lambda key: "501")
    monkeypatch.setattr(ifood_cancellation, "requires_remote_decision", lambda order: True)
    order = _order("IFOOD-1", channel_ref="ifood", external_ref="IF-1")

    cancellation.cancel(
        order, reason="Pedido duplicado", actor="gestor:caixa",
        extra_data={"cancellation_reason_key": "duplicate_order", "cancellation_approved_by": "joyce"},
    )
    order.refresh_from_db()
    assert order.data[ifood_cancellation.KEY]["context"]["cancellation_approved_by"] == "joyce"
