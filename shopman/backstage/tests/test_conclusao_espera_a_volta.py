"""Entrega com algo a voltar só conclui quando o entregador voltou (DEV-2026-1720).

Medido em 26/12/2026: o PDV-261226-N24 saiu com a maquininha para cobrar R$ 29,00
no débito, a TaOn avisou o fim (``F``) e o pedido foi a concluído no mesmo segundo,
fora do quadro, sem ninguém registrar o pagamento nem a volta da maquininha.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry
from shopman.orderman.models import Directive, Order, OrderItem

from shopman.backstage.models import DeliveryDevice
from shopman.backstage.services.delivery_devices import PREFIX
from shopman.backstage.tests._order_intent import context_payload
from shopman.shop.directives import ORDER_LIFECYCLE_PHASE
from shopman.shop.models import Channel, Shop
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db

TOTAL_Q = 2900


@pytest.fixture
def operator(client, monkeypatch):
    from shopman.shop.services import order_undo

    monkeypatch.setattr(order_undo, "handoff_undo_seconds", lambda order: 0)
    Shop.objects.create(name="Loja")
    for ref in ("web", "ifood"):
        Channel.objects.create(ref=ref, name=ref, is_active=True, config={"fulfillment": {"equipment": ["card_machine"]}})
    user = User.objects.create_user("marina", password="pw", is_staff=True)
    user.user_permissions.add(Permission.objects.get(
        content_type=ContentType.objects.get(app_label="shop", model="shop"), codename="manage_orders"))
    client.force_login(user)
    user.test_shift = cash.open_shift(operator=user, float_q=20000)
    return user


@pytest.fixture
def machine(db):
    return DeliveryDevice.objects.create(label="Azul", identification="AZ")


def _tender(method, amount_q):
    return {"method": method, "amount_q": amount_q, "collection": "on_delivery", "status": "pending"}


PAYMENTS = {
    "dinheiro": {"method": "cash", "collection": "on_delivery"},
    "dinheiro com troco": {"method": "cash", "collection": "on_delivery", "change_for_q": 5000},
    "débito": {"method": "debit", "collection": "on_delivery"},
    "crédito": {"method": "credit", "collection": "on_delivery"},
    "misto": {"method": "mixed", "collection": "on_delivery", "tenders": [_tender("cash", 1000), _tender("debit", 1900)]},
    "pago, com maquininha": {"method": "external", "status": "paid"},
}


def _on_the_road(operator, machine, payment, *, ref="PDV-261226-N24", trip_ref=None, takes_machine=None):
    """O pedido pronto sai pelo despacho do Gestor, com o troco e a maquininha que a cobrança pede."""
    order = Order.objects.create(ref=ref, channel_ref="web", status="ready", total_q=TOTAL_Q, data={
        "customer": {"name": "Ana"}, "fulfillment_type": "delivery", "payment": dict(payment)})
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=TOTAL_Q, line_total_q=TOTAL_Q)
    if takes_machine is None:
        takes_machine = payment["method"] != "cash"
    operator_orders.advance_order(
        order, actor="gestor:marina", cash_shift=operator.test_shift, trip_ref=trip_ref,
        change_out_q=operator_orders.change_out_suggested_q(order) or None,
        equipment=[PREFIX + str(machine.ref)] if takes_machine else None,
    )
    assert order.status == "dispatched"
    return order


def _run_phases(*orders):
    """O worker: roda as fases do ciclo que a transição enfileirou."""
    from shopman.shop.handlers.lifecycle_phase import LifecyclePhaseHandler

    for _ in range(4):
        for task in Directive.objects.filter(
            topic=ORDER_LIFECYCLE_PHASE, status="queued", payload__order_ref__in=[order.ref for order in orders],
        ).order_by("pk"):
            LifecyclePhaseHandler().handle(message=task, ctx={})
            Directive.objects.filter(pk=task.pk).update(status="done")
    for order in orders:
        order.refresh_from_db()


def _webhook(order):
    from shopman.shop.services import courier

    order.data["courier"] = {"ride_ref": "RIDE-1", "status": "E", "dispatched_at": "2026-12-26T16:40:00-03:00"}
    order.save(update_fields=["data"])
    courier.apply_status(order, "F", source="webhook")


def _by_hand(order):
    operator_orders.advance_order(order, actor="gestor:marina", target_status="delivered")


def _by_deadline(order):
    from shopman.shop.handlers.delivery_auto_complete import DeliveryAutoCompleteHandler

    task = Directive.objects.get(topic="delivery.auto_complete", payload__order_ref=order.ref)
    DeliveryAutoCompleteHandler().handle(message=task, ctx={})


def _by_customer(order):
    from shopman.shop.services import customer_orders

    assert customer_orders.confirm_received(order) is True


def _by_fulfillment(order):
    from shopman.shop.handlers.fulfillment import FulfillmentUpdateHandler

    FulfillmentUpdateHandler()._sync_order_status(order, "delivered")


ARRIVALS = {
    "TaOn finalizou": _webhook,
    "gesto manual": _by_hand,
    "prazo da entrega": _by_deadline,
    "cliente recebeu": _by_customer,
    "atendimento entregue": _by_fulfillment,
}


def _board_card(client, ref):
    queue = client.get(reverse("api-backstage-orders")).json()["queue"]
    return next((card for card in queue["expedition_delivery_transit"] if card["ref"] == ref), None)


def _actions(client, ref):
    order = client.get(reverse("api-backstage-order-detail", args=[ref])).json()["order"]
    return {action["ref"]: action for action in order["actions"]}


def _courier_back(client, ref):
    response = client.post(reverse("api-backstage-order-courier-back", args=[ref]),
        context_payload(client, ref, "courier-back"), content_type="application/json")
    assert response.status_code == 200, response.json()
    return response.json()["closed"]


@pytest.mark.parametrize("arrival", ARRIVALS)
def test_por_onde_a_entrega_chegar_o_pedido_espera_o_entregador(client, operator, machine, arrival):
    order = _on_the_road(operator, machine, PAYMENTS["débito"])
    ARRIVALS[arrival](order)
    _run_phases(order)

    # A central e o prazo não dizem que o cliente recebeu: com a porta por conferir, segue na rua.
    assert order.status == ("dispatched" if arrival in ("TaOn finalizou", "prazo da entrega") else "delivered")
    card = _board_card(client, order.ref)
    assert card["attention"] == "courier_back"
    assert card["courier_return_lines"] == ["Maquininha Azul", "R$ 29,00 no débito: confira o comprovante"]


@pytest.mark.parametrize("payment", PAYMENTS)
def test_o_que_tem_de_voltar_segura_e_o_gesto_da_volta_conclui(client, operator, machine, payment):
    order = _on_the_road(operator, machine, PAYMENTS[payment])
    _webhook(order)
    _run_phases(order)
    assert order.status == ("delivered" if payment == "pago, com maquininha" else "dispatched")
    # "Concluir" à mão não aparece ao lado: o gesto é um só.
    actions = _actions(client, order.ref)
    assert actions["courier-back"]["enabled"] is True
    assert "advance" not in actions
    with pytest.raises(ValueError, match="Entregador voltou"):
        operator_orders.advance_order(order, actor="gestor:marina")

    assert _courier_back(client, order.ref) == [order.ref]
    _run_phases(order)
    assert order.status == "completed"
    assert not operator_orders.must_come_back(order)
    assert _board_card(client, order.ref) is None
    # O que roda por fase saiu uma vez só, mesmo com o tempo a mais em entregue.
    topics = list(Directive.objects.filter(payload__order_ref=order.ref).values_list("topic", "payload__template"))
    assert topics.count(("loyalty.earn", None)) == 1
    assert topics.count(("notification.send", "order_delivered")) == 1


@pytest.mark.parametrize("arrival", ARRIVALS)
def test_pedido_pago_sem_nada_a_voltar_segue_concluindo_sozinho(client, operator, machine, arrival):
    order = _on_the_road(operator, machine, {"method": "external", "status": "paid"}, takes_machine=False)
    ARRIVALS[arrival](order)
    _run_phases(order)
    assert order.status == "completed"


def test_saida_com_dois_pedidos_o_pago_conclui_e_o_da_porta_espera(client, operator, machine):
    """O caso de 26/12: F33 pago e N24 no débito, com a mesma saída."""
    paid = _on_the_road(operator, machine, {"method": "external", "status": "paid"}, ref="PDV-261226-F33", takes_machine=False)
    door = _on_the_road(operator, machine, PAYMENTS["débito"], trip_ref=paid.ref)
    for order in (paid, door):
        _by_hand(order)
    _run_phases(paid, door)
    assert (paid.status, door.status) == ("completed", "delivered")

    assert _courier_back(client, door.ref) == [door.ref]
    door.refresh_from_db()
    machine.refresh_from_db()
    assert door.status == "completed"
    assert machine.current_order_id is None


def test_os_gestos_avulsos_tambem_concluem_no_ultimo(operator, machine):
    order = _on_the_road(operator, machine, PAYMENTS["débito"])
    _by_hand(order)
    _run_phases(order)
    operator_orders.settle_delivery_cash(order, cash_shift=operator.test_shift, actor="marina")
    order.refresh_from_db()
    assert order.status == "delivered"  # a maquininha ainda está na rua
    operator_orders.mark_equipment_returned(order, actor="marina")
    order.refresh_from_db()
    assert order.status == "completed"


def test_ifood_concluido_com_troco_da_casa_na_rua_espera_e_o_troco_volta_para_a_gaveta(client, operator, machine):
    from shopman.shop.services import ifood_events

    order = _on_the_road(operator, machine, {
        "method": "external", "collection": "on_delivery", "change_for_q": 5000, "tenders": [_tender("cash", TOTAL_Q)],
    }, takes_machine=False)
    Order.objects.filter(pk=order.pk).update(channel_ref="ifood", external_ref="order-1")
    assert ifood_events._process_conclusion("con-1", "order-1") == "ingested"
    order.refresh_from_db()
    _run_phases(order)
    assert order.status == "delivered"
    assert order.data["ifood"]["remote_concluded"]
    assert ifood_events._process_conclusion("con-1", "order-1") == "deduped"

    assert _courier_back(client, order.ref) == [order.ref]
    order.refresh_from_db()
    assert order.status == "completed"
    assert Entry.objects.get(kind=Entry.Kind.COURIER_IN, order_ref=order.ref).amount_q == 5000 - TOTAL_Q


def test_a_nota_nao_espera_o_entregador(operator, machine, monkeypatch):
    from shopman.shop import lifecycle

    order = _on_the_road(operator, machine, PAYMENTS["pago, com maquininha"])
    asked = []
    monkeypatch.setattr(lifecycle.fiscal, "emit", lambda order: asked.append(order.status))
    _by_hand(order)
    _run_phases(order)
    assert order.status == "delivered"
    assert "delivered" in asked


def test_pedido_ja_pago_por_inteiro_nao_fica_preso_no_acerto(client, operator, machine):
    """Cobrança na porta sem nada a receber: a volta fecha em vez de recusar "já está pago"."""
    from shopman.payman import PaymentService

    order = _on_the_road(operator, machine, PAYMENTS["débito"])
    PaymentService.settle(order.ref, TOTAL_Q, "debit", currency="BRL", idempotency_key="t-pago")
    _by_hand(order)
    _run_phases(order)
    assert order.status == "delivered"
    assert _courier_back(client, order.ref) == [order.ref]
    order.refresh_from_db()
    assert order.status == "completed"


def test_o_fechamento_do_dia_lista_o_entregue_que_ainda_espera_a_volta(operator, machine):
    from django.utils import timezone

    from shopman.backstage.services.closing import pending_open_orders

    paid = _on_the_road(operator, machine, {"method": "external", "status": "paid"}, ref="PDV-261226-F33", takes_machine=False)
    door = _on_the_road(operator, machine, PAYMENTS["dinheiro"])
    for order in (paid, door):
        _by_hand(order)

    rows = {row["ref"]: row["path"] for row in pending_open_orders(timezone.localdate())}
    assert rows == {door.ref: "courier_back"}
