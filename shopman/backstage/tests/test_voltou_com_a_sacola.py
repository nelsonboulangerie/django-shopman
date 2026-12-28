"""O cliente não recebeu: a sacola volta e a venda não entra no caixa (DEV-2026-1875)."""

from __future__ import annotations

import re
from contextlib import nullcontext
from unittest.mock import patch

import pytest
from django.urls import reverse
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Directive, Order, OrderItem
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
from shopman.shop.models import Channel
from shopman.shop.services import courier, operator_orders

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_mock_courier")]

REASON = "Ninguém atendeu"


def _back(client, user, ref, signed=True, **inputs):
    with patch("shopman.shop.services.pos.validate_manager_override", return_value=user) if signed else nullcontext():
        return client.post(reverse("api-backstage-order-courier-back", args=[ref]),
            context_payload(client, ref, "courier-back", **inputs), content_type="application/json")


def _on_the_road(client, ref, **order):
    _order(ref, method="cash", total_q=7400, change_for_q=10000, **order)
    assert _call(client, ref, change_out="26,00").status_code == 200
    return _collect(ref)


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
    assert not order.data["payment"].get("cod_settled_at")
    assert list(PaymentService.get_by_order(order.ref)) == []
    assert not Entry.objects.filter(kind="cod_settled").exists()
    assert not operator_orders.courier_change(order).pending
    assert cash.balance(operator.test_shift) == 10000
    # Quem não recebeu não passa por "entregue", nem quando a central encerra a corrida.
    assert not order.events.filter(type="status_changed", payload__new_status="delivered").exists()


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
        ({"not_received": {"DLV-0820": REASON}, "signed": False}, 422, None),
    ],
    ids=["sem motivo", "não diz o pedido", "pedido de outra saída", "sem forma", "forma que o caixa não recebe",
         "outra forma de outra saída", "recebeu e não recebeu",
         "sem a assinatura do Gerente"],
)
def test_recusa_diz_o_que_falta_e_nada_muda(client, operator, inputs, status, field):  # noqa: F811
    _on_the_road(client, "DLV-0820")

    response = _back(client, operator, "DLV-0820", **inputs)

    assert response.status_code == status, response.json()
    assert response.json().get("field") == field
    order = Order.objects.get(ref="DLV-0820")
    assert order.status == "dispatched" and operator_orders.courier_change(order).pending
    assert cash.balance(operator.test_shift) == 10000 - 2600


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


FORMS = {
    "dinheiro": {"method": "cash", "collection": "on_delivery"},
    "dinheiro com troco": {"method": "cash", "collection": "on_delivery", "change_for_q": 5000},
    "cartão na porta": {"method": "debit", "collection": "on_delivery"},
    "Pix na entrega": {"method": "pix", "collection": "on_delivery"},
    "pago no aplicativo": {"method": "card", "collection": "online"},
    "pago que o pedido não cita": {"method": "card", "collection": "online"},
    "misto": {"method": "mixed", "collection": "on_delivery"},
    "conta da casa": {"method": "account"},
    "vale do iFood": {"method": "external", "gateway": "ifood", "status": "paid"},
}


def _check(client, user, form, received_q, said):
    """Nenhuma frase diz "pago" com saldo, e nenhuma saída fecha o pedido com dinheiro faltando."""
    payment, total_q, ref, ifood = dict(FORMS[form]), 2900, "DLV-0900", form == "vale do iFood"
    door, left_q = payment.get("collection") == "on_delivery", total_q - received_q
    owed_q = 0 if ifood or form == "conta da casa" else left_q
    parts = [("cash", 900), ("debit", left_q - 900)] if form == "misto" else [(payment["method"], left_q)]
    tenders = [{"method": method, "amount_q": q, "collection": payment.get("collection", "terminal"), "status": "pending"}
               for method, q in parts if left_q]
    if received_q and not ifood:
        paid = PaymentService.settle(ref, received_q, "credit", currency="BRL", idempotency_key="antes", gateway_data={})
        tenders.append({"method": "credit", "amount_q": received_q, "status": "received", "intent_ref": paid.ref})
    if form == "misto" or (received_q and not ifood and form != "pago que o pedido não cita"):
        payment["tenders"] = tenders
    Channel.objects.get_or_create(ref="ifood", defaults={"name": "ifood", "is_active": True})
    order = Order.objects.create(ref=ref, channel_ref="ifood" if ifood else "web", status="dispatched", total_q=total_q, data={
        "fulfillment_type": "delivery", "payment": payment,
        "dispatch": {} if said == "não recebeu" else {"equipment": ["card_machine"], "collector": "courier_partner"},
        "ifood": {"payments": {"prepaid_q": total_q, "pending_q": 0, "methods": []}} if ifood else {}})
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=total_q, line_total_q=total_q)

    def held_q():
        return sum(i.amount_q for i in PaymentService.get_by_order(ref) if i.status == "captured")

    before_q, refusal = held_q(), ""
    try:
        if said == "voltou diferente" and owed_q:
            operator_orders.settle_delivery_cash(order, cash_shift=user.test_shift, actor="marina",
                                                 tenders=[{"method": "credit", "amount_q": owed_q}])
    except operator_orders.OperatorRefusal as exc:
        refusal = str(exc)
    order.refresh_from_db()
    if not refusal:
        with patch("shopman.shop.services.pos.validate_manager_override", return_value=user):
            response = client.post(reverse("api-backstage-order-courier-back", args=[ref]), {
                "expected_actor_id": user.pk, "base_revision": operator_orders.trip_revision(order), "idempotency_key": "volta",
                **({"not_received": {ref: REASON}} if said == "não recebeu" else {}),
            }, content_type="application/json")
        refusal = "" if response.status_code == 200 else response.json()["detail"]
    order.refresh_from_db()

    end = "returned" if said == "não recebeu" else "completed"
    closes = bool(owed_q) if end == "returned" else not owed_q or (door and (said, form) != ("recebeu", "Pix na entrega"))
    assert order.status == (end if closes else "dispatched"), refusal
    assert held_q() == before_q + (owed_q if closes and end == "completed" else 0)
    assert bool(refusal) is not closes
    assert not owed_q or not re.search(r"\bpago\b|registrado|nada a receber", refusal), refusal
    if refusal and not owed_q:
        assert ("portal do iFood" if ifood else "Marque como entregue e depois registre a devolução") in refusal


@pytest.mark.parametrize("said", ["recebeu", "não recebeu", "voltou diferente"])
@pytest.mark.parametrize("received_q", [0, 1000, 2900], ids=["nada", "parte", "tudo"])
@pytest.mark.parametrize("form", FORMS)
def test_o_saldo_a_receber_decide_tudo(client, operator, form, received_q, said):  # noqa: F811
    _check(client, operator, form, received_q, said)


@pytest.mark.parametrize(("form", "received_q"), [("cartão na porta", 1000), ("Pix na entrega", 0)],
                         ids=["parte paga antes, o resto na porta", "Pix na entrega sem nada recebido"])
def test_os_cenarios_do_revisor(client, operator, form, received_q):  # noqa: F811
    _check(client, operator, form, received_q, "não recebeu")
