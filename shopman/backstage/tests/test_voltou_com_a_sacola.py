"""O cliente não recebeu: a sacola volta e a venda não entra no caixa (DEV-2026-1875).

"Entregador voltou" só sabia dizer que deu certo: gravava como recebido o dinheiro que
ninguém pagou, e o pedido ficava entregue.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.urls import reverse
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Directive, Order
from shopman.payman import PaymentService

from shopman.backstage.tests._order_intent import context_payload
from shopman.backstage.tests.test_entregador_custodia import (  # noqa: F401
    _call,
    _collect,
    _mock_courier,
    _order,
    _ride_with_custody,
    machines,
    operator,
)
from shopman.shop.handlers.courier_dispatch import CourierDispatchHandler
from shopman.shop.handlers.returns import ReturnHandler
from shopman.shop.models import Channel
from shopman.shop.services import courier, operator_orders

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_mock_courier")]

REASON = "Ninguém atendeu"


def _back(client, user, ref, **inputs):
    with patch("shopman.shop.services.pos.validate_manager_override", return_value=user):
        return client.post(reverse("api-backstage-order-courier-back", args=[ref]),
            context_payload(client, ref, "courier-back", **inputs), content_type="application/json")


def _on_the_road(client, ref, **order):
    _order(ref, method="cash", total_q=7400, change_for_q=10000, **order)
    assert _call(client, ref, change_out="26,00").status_code == 200
    return _collect(ref)


def _statuses(ref):
    return [e.payload.get("new_status") for e in Order.objects.get(ref=ref).events.filter(type="status_changed")]


@pytest.mark.parametrize("central_said_delivered", [False, True], ids=["na rua", "a central já disse entregue"])
def test_a_sacola_volta_sem_venda_no_caixa_e_com_o_troco(client, operator, central_said_delivered):  # noqa: F811
    order = _on_the_road(client, "DLV-0800")
    if central_said_delivered:
        courier.apply_status(order, "F", source="webhook")

    response = _back(client, operator, "DLV-0800", not_received={"DLV-0800": REASON})

    assert response.status_code == 200, response.json()
    assert response.json()["closed"] == ["DLV-0800"]
    order = Order.objects.get(ref="DLV-0800")
    assert order.status == "returned"
    (record,) = order.data["returns"]
    assert (record["type"], record["reason"], record["approved_by"]) == ("total", REASON, "marina")
    # Nenhuma venda: nem no livro de pagamentos, nem na gaveta. O troco inteiro voltou.
    assert not order.data["payment"].get("cod_settled_at")
    assert list(PaymentService.get_by_order(order.ref)) == []
    assert not Entry.objects.filter(kind="cod_settled").exists()
    assert not operator_orders.courier_change(order).pending
    assert cash.balance(operator.test_shift) == 10000
    # Quem não recebeu não passa por "entregue", nem quando a central encerra a corrida.
    assert "delivered" not in _statuses(order.ref)


def test_na_saida_com_dois_so_o_que_voltou_se_desfaz(client, operator, machines):  # noqa: F811
    _ride_with_custody(client, machines)
    CourierDispatchHandler().handle(message=Directive.objects.get(topic="courier.dispatch"), ctx={})
    for ref in ("RIDE-A", "RIDE-B"):
        courier.apply_status(Order.objects.get(ref=ref), "E", source="webhook")

    response = _back(client, operator, "RIDE-A", not_received={"RIDE-A": REASON})

    assert response.status_code == 200, response.json()
    refused, received = Order.objects.get(ref="RIDE-A"), Order.objects.get(ref="RIDE-B")
    assert (refused.status, received.status) == ("returned", "completed")
    assert list(PaymentService.get_by_order("RIDE-A")) == []
    assert [i.amount_q for i in PaymentService.get_by_order("RIDE-B")] == [7400]
    assert cash.balance(operator.test_shift) == 10000 + 7400
    assert not operator_orders.equipment_custody(refused).pending
    machines[0].refresh_from_db()
    assert machines[0].current_order_id is None


@pytest.mark.parametrize(
    ("inputs", "status", "field"),
    [
        ({"not_received": {"DLV-0820": " "}}, 400, "not_received"),
        ({"not_received": "DLV-0820"}, 400, "not_received"),
        ({"not_received": {"OUTRO": REASON}}, 409, None),
        ({"paid_with": {"DLV-0820": ""}}, 400, "paid_with"),
        ({"paid_with": {"DLV-0820": "pix"}}, 400, None),
        ({"paid_with": {"OUTRO": "debit"}}, 409, None),
        ({"paid_with": {"DLV-0820": "debit"}, "not_received": {"DLV-0820": REASON}}, 400, None),
    ],
    ids=["sem motivo", "não diz o pedido", "pedido de outra saída", "sem forma", "forma que o caixa não recebe",
         "outra forma de outra saída", "recebeu e não recebeu"],
)
def test_recusa_diz_o_que_falta_e_nada_muda(client, operator, inputs, status, field):  # noqa: F811
    _on_the_road(client, "DLV-0820")

    response = _back(client, operator, "DLV-0820", **inputs)

    assert response.status_code == status, response.json()
    assert response.json().get("field") == field
    order = Order.objects.get(ref="DLV-0820")
    assert order.status == "dispatched" and operator_orders.courier_change(order).pending
    assert cash.balance(operator.test_shift) == 10000 - 2600


def test_sem_a_assinatura_do_gerente_nada_muda(client, operator):  # noqa: F811
    _on_the_road(client, "DLV-0830")

    response = client.post(reverse("api-backstage-order-courier-back", args=["DLV-0830"]),
        context_payload(client, "DLV-0830", "courier-back", not_received={"DLV-0830": REASON}),
        content_type="application/json")

    assert response.status_code >= 400
    assert response.json()["error"]["code"] == "manager_approval_required"
    assert Order.objects.get(ref="DLV-0830").status == "dispatched"


def test_o_que_entrou_antes_volta_e_o_da_porta_nao_se_registra(client, operator, machines):  # noqa: F811
    """Parte paga antes, parte na porta: só a parte paga existe no livro, e é ela que falta devolver."""
    from shopman.shop.services import payment

    _ride_with_custody(client, machines)
    CourierDispatchHandler().handle(message=Directive.objects.get(topic="courier.dispatch"), ctx={})
    for ref in ("RIDE-A", "RIDE-B"):
        courier.apply_status(Order.objects.get(ref=ref), "E", source="webhook")
    paid = PaymentService.settle("RIDE-A", 1000, "credit", currency="BRL", idempotency_key="ja-pago", gateway_data={})
    order = Order.objects.get(ref="RIDE-A")
    order.data["payment"]["tenders"] = [
        {"method": "credit", "amount_q": 1000, "collection": "terminal", "status": "received", "intent_ref": paid.ref},
        {"method": "credit", "amount_q": 2800, "collection": "on_delivery", "status": "pending"},
    ]
    order.save(update_fields=["data"])

    response = _back(client, operator, "RIDE-B", not_received={"RIDE-A": REASON})

    assert response.status_code == 200, response.json()
    refused = Order.objects.get(ref="RIDE-A")
    assert refused.status == "returned"
    assert [i.amount_q for i in PaymentService.get_by_order("RIDE-A")] == [1000]
    ReturnHandler().handle(message=Directive.objects.get(topic="return.process", payload__order_ref="RIDE-A"), ctx={})
    assert payment.card_machine_refund_due(Order.objects.get(ref="RIDE-A"))[0] == 1000


@pytest.mark.parametrize(
    ("channel", "status", "linked", "says"),
    [
        ("web", "dispatched", True, "Marque como entregue e depois registre a devolução"),
        # O caso do revisor: a cobrança está no livro, e o pedido não a cita.
        ("web", "dispatched", False, "já tem o pagamento registrado"),
        ("web", "delivered", True, "Registre a devolução"),
        ("ifood", "dispatched", True, "portal do iFood"),
    ],
)
def test_pedido_ja_pago_le_o_caminho_dele(client, operator, channel, status, linked, says):  # noqa: F811
    """Nada falta voltar deste pedido, e mesmo assim a recusa diz o que fazer, não "já foi fechada"."""
    Channel.objects.get_or_create(ref=channel, defaults={"name": channel, "is_active": True})
    order = _order("DLV-0840", collection="online")
    paid = PaymentService.settle(order.ref, 3800, "credit", currency="BRL", idempotency_key="pago", gateway_data={})
    if linked:
        order.data["payment"]["intent_ref"] = paid.ref
    order.save(update_fields=["data"])
    Order.objects.filter(pk=order.pk).update(status=status, channel_ref=channel)
    order.refresh_from_db()

    with patch("shopman.shop.services.pos.validate_manager_override", return_value=operator):
        response = client.post(reverse("api-backstage-order-courier-back", args=[order.ref]), {
            "expected_actor_id": operator.pk, "base_revision": operator_orders.trip_revision(order),
            "idempotency_key": "ja-pago", "not_received": {order.ref: REASON},
        }, content_type="application/json")

    assert response.status_code == 400, response.json()
    assert says in response.json()["detail"]
    assert Order.objects.get(ref=order.ref).status == status
    assert [i.amount_q for i in PaymentService.get_by_order(order.ref)] == [3800]


def test_num_gesto_so_um_paga_em_outra_forma_e_o_outro_nao_recebe(client, operator, machines):  # noqa: F811
    _ride_with_custody(client, machines)
    CourierDispatchHandler().handle(message=Directive.objects.get(topic="courier.dispatch"), ctx={})
    for ref in ("RIDE-A", "RIDE-B"):
        courier.apply_status(Order.objects.get(ref=ref), "E", source="webhook")
    shown = client.get(reverse("api-backstage-order-detail", args=["RIDE-A"])).json()["order"]
    stops = {stop["ref"]: stop for stop in shown.get("courier_return_stops", [])}
    assert {ref: (stop["method"], stop["amount_q"], stop["not_received_block"]) for ref, stop in stops.items()} == {
        "RIDE-A": ("credit", 3800, ""), "RIDE-B": ("cash", 7400, "")}
    assert shown.get("courier_return_machine", "").startswith("Maquininha")

    response = _back(client, operator, "RIDE-A", not_received={"RIDE-A": REASON}, paid_with={"RIDE-B": "debit"})

    assert response.status_code == 200, response.json()
    assert [Order.objects.get(ref=ref).status for ref in ("RIDE-A", "RIDE-B")] == ["returned", "completed"]
    (intent,) = PaymentService.get_by_order("RIDE-B")
    assert (intent.method, intent.amount_q) == ("debit", 7400)
    # O débito não entra na gaveta, e o troco inteiro voltou.
    assert cash.balance(operator.test_shift) == 10000


def test_outra_forma_sozinha_nao_pede_assinatura(client, operator):  # noqa: F811
    _on_the_road(client, "DLV-0850")
    response = client.post(reverse("api-backstage-order-courier-back", args=["DLV-0850"]),
        context_payload(client, "DLV-0850", "courier-back", paid_with={"DLV-0850": "credit"}),
        content_type="application/json")
    assert response.status_code == 200, response.json()
    (intent,) = PaymentService.get_by_order("DLV-0850")
    assert intent.method == "credit"
