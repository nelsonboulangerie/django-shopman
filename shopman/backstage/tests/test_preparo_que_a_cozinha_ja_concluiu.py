"""O preparo que chega depois do pronto não vira "pedido travado" quando a Cozinha já terminou (DEV-2026-1768).

O pedido da loja e do WhatsApp espera em "Aceito" até alguém iniciar o preparo. Quando o
pronto (ou a coleta) chega antes desse gesto, o sistema sobe os degraus de uma vez, e a
tarefa do preparo encontra o pedido adiante. O sino gritava "travou na etapa de início do
preparo", com e-mail ao suporte, para um pedido que a Cozinha tinha acabado de concluir.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission, User
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.orderman.models import Directive, Order, OrderItem

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert, PrintAgentCredential
from shopman.shop.directives import COURIER_SYNC, ORDER_LIFECYCLE_PHASE
from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db


@pytest.fixture
def station(db):
    Shop.objects.create(name="Loja")
    Channel.objects.create(ref="web", name="Loja online", config={"fulfillment": {"prep_start": "operator"}})
    terminal = Terminal.objects.create(ref="impressora", label="Impressora")
    PrintAgentCredential.issue(terminal=terminal)
    return KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)


def _accepted(station, ref, **data):
    """Aceito, com o ticket na estação e ninguém tendo tocado em "Iniciar preparo"."""
    order = Order.objects.create(
        ref=ref, channel_ref="web", session_key=f"sk-{ref}", status="accepted", total_q=1500,
        data={"customer": {"name": "Ana"}, "payment": {"method": "external", "status": "paid"}, **data},
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station, status="pending",
        items=[{"sku": "PAO", "name": "Pão", "qty": 1, "line_id": "1"}],
    )
    return order


def _assert_no_stuck_alert(order):
    tasks = Directive.objects.filter(topic=ORDER_LIFECYCLE_PHASE, payload__order_ref=order.ref, payload__phase="on_preparing")
    assert [task.status for task in tasks] == ["done"]
    assert not OperatorAlert.objects.filter(type="lifecycle_phase_stuck", order_ref=order.ref).exists()


def test_pronto_da_estacao_sem_tela_no_pedido_ainda_aceito_nao_diz_que_travou(
    client, station, django_capture_on_commit_callbacks,
):
    user = User.objects.create_user("gerente", password="pw", is_staff=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    client.force_login(user)
    order = _accepted(station, "WEB-1", fulfillment_type="pickup")
    queue = client.get(reverse("api-backstage-orders")).json()["queue"]
    card = next(card for zone in ("intake", "prep") for card in queue[zone] if card["ref"] == order.ref)
    action = next(action for action in card["actions"] if action["ref"] == "station-ready")

    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            reverse("api-backstage-order-station-ready", args=[order.ref]),
            {**action["payload_schema"], "station_ref": "lanches"},
            content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
    assert response.status_code == 200, response.json()
    order.refresh_from_db()
    assert order.status == "ready"
    _assert_no_stuck_alert(order)


def test_coleta_lida_pela_consulta_a_taon_no_pedido_ainda_aceito_nao_diz_que_travou(
    station, monkeypatch, django_capture_on_commit_callbacks,
):
    """Dentro da consulta, as tarefas que nascem esperam a volta seguinte: o pedido já saiu quando o preparo roda."""
    from shopman.shop.services import delivery_services

    class Collected:
        def read_ride(self, ride_ref):
            return {"status": "E"}

    monkeypatch.setattr(delivery_services, "courier_backend", lambda *args, **kwargs: Collected())
    now = timezone.now().isoformat()
    order = _accepted(station, "WEB-2", fulfillment_type="delivery", courier={
        "ride_ref": "RIDE-1", "status": "A", "provider": "machine", "status_at": {"A": now}})

    with django_capture_on_commit_callbacks(execute=True):
        Directive.objects.create(topic=COURIER_SYNC, payload={"order_ref": order.ref})
    order.refresh_from_db()
    assert order.status == "dispatched"

    call_command("process_directives", topics=[ORDER_LIFECYCLE_PHASE])
    _assert_no_stuck_alert(order)
