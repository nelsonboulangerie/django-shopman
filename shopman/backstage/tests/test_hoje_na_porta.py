"""O que a equipe faz HOJE quando o cliente não recebe, recusa ou paga de outra forma (prova do papel do ensaio)."""

from __future__ import annotations

import uuid

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Shift, Terminal
from shopman.doorman.models import PinCredential
from shopman.orderman.models import Directive, Order, OrderItem
from shopman.payman import PaymentService

from shopman.backstage.models import DeliveryDevice
from shopman.backstage.projections.pos import build_pos
from shopman.backstage.services.delivery_devices import PREFIX
from shopman.backstage.tests._order_intent import context_payload
from shopman.backstage.tests.support import trust_station
from shopman.shop.handlers.returns import ReturnHandler
from shopman.shop.models import Channel, Shop
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db
PIN = {"username": "gerente", "pin": "4321"}


def _perm(user, model, codename):
    ct = ContentType.objects.get_for_model(Shift) if model == "shift" else ContentType.objects.get(app_label="shop", model="shop")
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))


@pytest.fixture
def world(client, monkeypatch):
    from shopman.shop.services import order_undo

    monkeypatch.setattr(order_undo, "handoff_undo_seconds", lambda order: 0)
    Shop.objects.create(name="Loja")
    Channel.objects.create(ref="pdv", name="PDV", is_active=True, config={"fulfillment": {"equipment": ["card_machine"]}})
    user = User.objects.create_user("marina", password="pw", is_staff=True)
    _perm(user, "shop", "manage_orders")
    _perm(user, "shift", "operate_pos")
    manager = User.objects.create_user("gerente", password="pw", is_staff=True)
    _perm(manager, "shop", "manage_orders")
    _perm(manager, "shift", "adjust_shift")
    PinCredential.set_for(manager, "4321")
    PinCredential.set_for(user, "1234")
    terminal = Terminal.objects.create(ref="balcao", label="Balcão", is_active=True)
    client.force_login(user)
    trust_station(client, terminal.ref)
    unlocked = client.post(reverse("api-backstage-operator-unlock"),
        {"operator_id": user.pk, "pin": "1234", "perm": "cashman.operate_pos"}, content_type="application/json")
    assert unlocked.status_code == 200, unlocked.content
    user.shift = cash.open_shift(operator=user, float_q=20000, terminal=terminal)
    user.machine = DeliveryDevice.objects.create(label="Azul", identification="AZ")
    return user


def _out(world, ref, payment, *, total_q=7400, machine=False, trip=None):
    order = Order.objects.create(ref=ref, channel_ref="pdv", status="ready", total_q=total_q, data={
        "customer": {"name": "Ana", "phone": "5543999990000"}, "fulfillment_type": "delivery", "payment": payment})
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=total_q, line_total_q=total_q)
    operator_orders.advance_order(order, actor="marina", cash_shift=world.shift, trip_ref=trip,
        change_out_q=operator_orders.change_out_suggested_q(order) or None,
        equipment=[PREFIX + str(world.machine.ref)] if machine else None)
    assert order.status == "dispatched"
    return order


def _get(ref):
    return Order.objects.get(ref=ref)


def _detail(client, ref):
    return client.get(reverse("api-backstage-order-detail", args=[ref])).json()["order"]


def _back(client, ref):
    return client.post(reverse("api-backstage-order-courier-back", args=[ref]),
                       context_payload(client, ref, "courier-back"), content_type="application/json")


def _preview(client, ref):
    return client.get(reverse("api-backstage-order-return-preview", args=[ref])).json()


def _return(client, ref):
    action = _preview(client, ref)["action"]
    response = client.post(reverse("api-backstage-order-return", args=[ref]), {
        "items": [{"line_id": "1", "qty": "1"}], "reason": "Cliente não recebeu", "manager_approval": PIN,
        **action["payload_schema"], "idempotency_key": str(uuid.uuid4())}, content_type="application/json")
    if response.status_code == 200:
        ReturnHandler().handle(message=Directive.objects.get(topic="return.process", payload__order_ref=ref), ctx={})
    return response


def _pending(world):
    runtime = build_pos(operator=world).cash_runtime
    from shopman.shop.services import payment

    return ([(r.order_ref, r.amount_q) for r in runtime.pending_cash_refunds],
            [(r.order_ref, r.amount_q) for r in payment.pending_card_machine_refunds()])


def _refund_cash(client, ref):
    return client.post(reverse("api-backstage-pos-cash-refund", args=[ref]),
        {"terminal_ref": "balcao", "manager_approval": PIN, "client_request_id": str(uuid.uuid4())}, content_type="application/json")


def _refund_machine(client, ref, amount_q):
    return client.post(reverse("api-backstage-pos-card-machine-refund", args=[ref]),
        {"terminal_ref": "balcao", "manager_approval": PIN, "amount_q": amount_q, "client_request_id": str(uuid.uuid4())}, content_type="application/json")


def _net(ref):
    return sum(PaymentService.captured_total(i.ref) - PaymentService.refunded_total(i.ref) for i in PaymentService.get_by_order(ref))


def test_dinheiro_na_porta_nao_recebeu(client, world):
    _out(world, "A1", {"method": "cash", "collection": "on_delivery", "change_for_q": 10000})
    assert cash.balance(world.shift) == 20000 - 2600
    detail = _detail(client, "A1")
    print("ACOES", [(a["ref"], a["label"], a["enabled"], a["reason"]) for a in detail["actions"]])
    print("LINHAS", detail["courier_return_lines"])
    print("PREVIA ANTES", _preview(client, "A1")["block_reason"])

    assert _back(client, "A1").status_code == 200
    assert _get("A1").status == "completed"
    # A gaveta no sistema conta a venda; na mão só voltou o troco.
    assert cash.balance(world.shift) == 20000 + 7400
    preview = _preview(client, "A1")
    print("PREVIA", preview["allowed"], preview["money_destination"], preview["money_left_q"])
    response = _return(client, "A1")
    assert response.status_code == 200, response.json()
    assert _get("A1").status == "returned"
    assert _pending(world) == ([("A1", 7400)], [])
    refund = _refund_cash(client, "A1")
    assert refund.status_code == 200, refund.json()
    assert cash.balance(world.shift) == 20000 and _net("A1") == 0 and _pending(world) == ([], [])
    print("DIRETIVAS", sorted((d.topic, d.payload.get("template"), d.payload.get("phase")) for d in Directive.objects.all()) if True else "")


def test_cartao_na_porta_nao_recebeu(client, world):
    _out(world, "B1", {"method": "debit", "collection": "on_delivery"}, machine=True)
    print("LINHAS", _detail(client, "B1")["courier_return_lines"])
    assert _back(client, "B1").status_code == 200
    assert cash.balance(world.shift) == 20000
    world.machine.refresh_from_db()
    assert world.machine.current_order_id is None
    print("PREVIA", _preview(client, "B1")["money_destination"])
    assert _return(client, "B1").status_code == 200
    assert _pending(world) == ([], [("B1", 7400)])
    refund = _refund_machine(client, "B1", 7400)
    assert refund.status_code == 200, refund.json()
    assert cash.balance(world.shift) == 20000 and _net("B1") == 0 and _pending(world) == ([], [])


def test_ja_pago_no_balcao_nao_recebeu(client, world):
    paid = PaymentService.settle("C1", 7400, "cash", currency="BRL", idempotency_key="c1", gateway_data={})
    _out(world, "C1", {"method": "cash", "collection": "terminal", "intent_ref": paid.ref})
    detail = _detail(client, "C1")
    print("ACOES", [(a["ref"], a["label"], a["enabled"]) for a in detail["actions"]])
    print("PREVIA ANTES", _preview(client, "C1")["block_reason"])
    response = client.post(reverse("api-backstage-order-advance", args=["C1"]), context_payload(client, "C1", "advance"), content_type="application/json")
    assert response.status_code == 200, response.json()
    print("STATUS", _get("C1").status)
    assert _return(client, "C1").status_code == 200
    assert _pending(world) == ([("C1", 7400)], [])


def test_parte_paga_antes_e_parte_na_porta(client, world):
    paid = PaymentService.settle("D1", 1000, "credit", currency="BRL", idempotency_key="d1", gateway_data={})
    _out(world, "D1", {"method": "mixed", "collection": "on_delivery", "tenders": [
        {"method": "credit", "amount_q": 1000, "collection": "terminal", "status": "received", "intent_ref": paid.ref},
        {"method": "cash", "amount_q": 6400, "collection": "on_delivery", "status": "pending"}]})
    print("LINHAS", _detail(client, "D1")["courier_return_lines"])
    assert _back(client, "D1").status_code == 200
    assert cash.balance(world.shift) == 26400
    assert _return(client, "D1").status_code == 200
    assert _pending(world) == ([("D1", 6400)], [("D1", 1000)])
    assert _refund_cash(client, "D1").status_code == 200
    assert cash.balance(world.shift) == 20000 and _net("D1") == 1000


def test_saida_com_dois_so_um_nao_recebeu(client, world):
    _out(world, "E1", {"method": "cash", "collection": "on_delivery"})
    _out(world, "E2", {"method": "cash", "collection": "on_delivery"}, total_q=3000, trip="E1")
    print("LINHAS", _detail(client, "E1")["courier_return_lines"])
    assert _back(client, "E1").status_code == 200
    assert {_get(r).status for r in ("E1", "E2")} == {"completed"}
    assert cash.balance(world.shift) == 20000 + 10400
    assert _return(client, "E1").status_code == 200 and _refund_cash(client, "E1").status_code == 200
    assert cash.balance(world.shift) == 23000 and _get("E2").status == "completed" and _net("E2") == 3000


@pytest.mark.parametrize(("method", "machine", "kind", "after_back_q", "real_q"), [
    ("debit", True, "suprimento", 20000, 27400), ("cash", False, "sangria", 27400, 20000)],
    ids=["combinou débito, pagou em dinheiro", "combinou dinheiro, pagou no cartão"])
def test_pagou_de_outra_forma_a_gaveta_fecha(client, world, method, machine, kind, after_back_q, real_q):
    _out(world, "F1", {"method": method, "collection": "on_delivery"}, machine=machine)
    assert _back(client, "F1").status_code == 200
    assert cash.balance(world.shift) == after_back_q
    for approval in ({}, {"manager_approval": PIN}):
        response = client.post(reverse("api-backstage-pos-cash-movement"), {"terminal_ref": "balcao", "kind": kind, "amount": "74,00",
            "reason": "Pedido F1 pago em outra forma", "client_request_id": str(uuid.uuid4()), **approval}, content_type="application/json")
        print("MOVIMENTO", kind, bool(approval), response.status_code, response.json())
        if response.status_code == 200:
            break
    assert response.status_code == 200
    assert cash.balance(world.shift) == real_q
    # O livro de pagamentos continua dizendo a forma combinada.
    assert [i.method for i in PaymentService.get_by_order("F1")] == [method]


def test_cancelar_com_o_pedido_na_rua_nao_e_saida(client, world):
    _out(world, "G1", {"method": "cash", "collection": "on_delivery"})
    cancel = next(a for a in _detail(client, "G1")["actions"] if a["ref"] == "cancel")
    print("CANCELAR", cancel["enabled"], cancel["reason"])
    assert not cancel["enabled"]


def test_marcar_entregue_nao_abre_a_devolucao_com_cobranca_na_porta(client, world):
    _out(world, "H1", {"method": "cash", "collection": "on_delivery"})
    client.post(reverse("api-backstage-order-advance", args=["H1"]), context_payload(client, "H1", "advance"), content_type="application/json")
    assert _get("H1").status == "delivered"
    preview = _preview(client, "H1")
    print("PREVIA ENTREGUE", preview["allowed"], preview["block_reason"])
    assert not preview["allowed"] and "Entregador voltou" in preview["block_reason"]


def test_o_que_o_cliente_le_e_quando_o_pdv_mostra(client, world, monkeypatch):
    from shopman.shop.handlers.lifecycle_phase import LifecyclePhaseHandler
    from shopman.shop.services import payment

    def phases():
        for _ in range(4):
            for task in Directive.objects.filter(topic="order.lifecycle_phase", status="queued").order_by("pk"):
                LifecyclePhaseHandler().handle(message=task, ctx={})
                Directive.objects.filter(pk=task.pk).update(status="done")
        return [d.payload.get("template") for d in Directive.objects.filter(topic="notification.send").order_by("pk")]

    _out(world, "I1", {"method": "cash", "collection": "on_delivery"})
    print("AVISOS SAIDA", phases())
    assert _back(client, "I1").status_code == 200
    print("AVISOS VOLTA", phases())
    action = _preview(client, "I1")["action"]
    client.post(reverse("api-backstage-order-return", args=["I1"]), {
        "items": [{"line_id": "1", "qty": "1"}], "reason": "Cliente não recebeu", "manager_approval": PIN,
        **action["payload_schema"], "idempotency_key": str(uuid.uuid4())}, content_type="application/json")
    print("PENDENTE JA", [(r.order_ref, r.amount_q) for r in payment.pending_cash_refunds()])
    print("AVISOS DEVOLUCAO", phases())
    wrong = client.post(reverse("api-backstage-pos-cash-refund", args=["I1"]), {"terminal_ref": "balcao",
        "client_request_id": str(uuid.uuid4())}, content_type="application/json")
    print("SEM PIN", wrong.status_code)
    assert wrong.status_code == 422


@pytest.mark.parametrize("method", ["cash", "debit"])
def test_a_taxa_de_entrega_tambem_volta(client, world, method):
    from shopman.shop.services.order_edit import DELIVERY_FEE_SKU

    order = _out(world, "J1", {"method": method, "collection": "on_delivery"}, machine=method == "debit")
    OrderItem.objects.create(order=order, line_id="2", sku=DELIVERY_FEE_SKU, name="Taxa de entrega", qty=1,
                             unit_price_q=1000, line_total_q=1000, meta={"type": "delivery_fee"})
    Order.objects.filter(pk=order.pk).update(total_q=8400)
    assert _back(client, "J1").status_code == 200
    print("TAXA CAIXA", cash.balance(world.shift), _net("J1"))
    assert _return(client, "J1").status_code == 200
    print("TAXA PENDENTE", _pending(world), _get("J1").status)
    done = _refund_cash(client, "J1") if method == "cash" else _refund_machine(client, "J1", sum(q for _r, q in _pending(world)[1]))
    print("TAXA FIM", done.status_code, cash.balance(world.shift), _net("J1"))


def test_parte_paga_antes_na_mesma_forma_vira_um_valor_so(client, world):
    paid = PaymentService.settle("K1", 1000, "cash", currency="BRL", idempotency_key="k1", gateway_data={})
    _out(world, "K1", {"method": "cash", "collection": "on_delivery", "tenders": [
        {"method": "cash", "amount_q": 1000, "collection": "terminal", "status": "received", "intent_ref": paid.ref},
        {"method": "cash", "amount_q": 6400, "collection": "on_delivery", "status": "pending"}]})
    assert _back(client, "K1").status_code == 200
    assert cash.balance(world.shift) == 26400
    assert _return(client, "K1").status_code == 200
    assert _pending(world) == ([("K1", 7400)], [])
    assert _refund_cash(client, "K1").status_code == 200
    # Só os R$ 10,00 pagos antes saem de verdade.
    assert cash.balance(world.shift) == 19000 and _net("K1") == 0


def test_ja_pago_no_cartao_no_balcao_volta_pela_maquininha(client, world):
    paid = PaymentService.settle("L1", 7400, "credit", currency="BRL", idempotency_key="l1", gateway_data={})
    _out(world, "L1", {"method": "credit", "collection": "terminal", "intent_ref": paid.ref})
    client.post(reverse("api-backstage-order-advance", args=["L1"]), context_payload(client, "L1", "advance"), content_type="application/json")
    assert _return(client, "L1").status_code == 200
    assert _pending(world) == ([], [("L1", 7400)])
    assert _refund_machine(client, "L1", 7400).status_code == 200
    assert cash.balance(world.shift) == 20000 and _net("L1") == 0
