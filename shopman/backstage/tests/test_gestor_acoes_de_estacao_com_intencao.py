"""As ações de estação e o dispensar do lembrete no Gestor vão pela intenção (DEV-2026-1382).

O "Pronto" da estação sem tela, o "Voltar para a estação" e o "Dispensar" do
lembrete de chamar o entregador saíam do cartão por ``$fetch`` cru, sem chave de
idempotência: a resposta perdida na rede virava um segundo toque às cegas, e o
"Voltar" repetido recebia "Ticket não está concluído." depois de ter funcionado.
Agora seguem o protocolo das outras ações do Gestor (``_intention_response``): quem
a tela leu, sobre o que a tela leu, uma vez só (``Idempotency-Key``), com recibo.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission, User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def loja(db):
    Shop.objects.create(
        name="Loja", route="Rua da Loja", street_number="10", city="Londrina", state_code="PR",
        latitude=-23.34, longitude=-51.15,
    )
    Channel.objects.create(ref="web", name="Loja online", config={})


@pytest.fixture
def gestor(db):
    user = User.objects.create_user("gerente", password="pw", is_staff=True)
    user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    return User.objects.get(pk=user.pk)


@pytest.fixture
def lanches(db):
    from shopman.cashman.models import Terminal

    from shopman.backstage.models import PrintAgentCredential

    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    PrintAgentCredential.issue(terminal=terminal)
    return KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)


@pytest.fixture
def cafes(db):
    return KDSInstance.objects.create(ref="cafes", name="Cafés", type="prep")


def _order(ref: str, *, status, fulfillment="pickup", **data) -> Order:
    order = Order.objects.create(
        ref=ref, channel_ref="web", session_key=f"sk-{ref}", status=status, total_q=1500,
        data={"customer": {"name": "Ana"}, "fulfillment_type": fulfillment, "payment": {"method": "cash"}, **data},
        preparing_at=timezone.now() - timedelta(minutes=12),
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    return order


def _ticket(order: Order, station: KDSInstance, *, status: str = "pending") -> KDSTicket:
    return KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station, status=status,
        items=[{"sku": "PAO", "name": "Pão", "qty": 1, "line_id": "1"}],
    )


def _card(client, ref: str) -> dict:
    response = client.get(reverse("api-backstage-orders"))
    assert response.status_code == 200, response.json()
    queue = response.json()["queue"]
    cards = [card for value in queue.values() if isinstance(value, list) for card in value if isinstance(card, dict)]
    return next(card for card in cards if card.get("ref") == ref)


def _action(card: dict, ref: str) -> dict:
    found = [action for action in card["actions"] if action["ref"] == ref]
    assert found, f"o cartão {card['ref']} não oferece a ação {ref}"
    return found[0]


def _post(client, ref: str, operation: str, body: dict, *, key: str | None):
    headers = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return client.post(f"/api/v1/backstage/orders/{ref}/{operation}/", body, content_type="application/json", **headers)


# ── O "Pronto" da estação sem tela ─────────────────────────────────────────


def test_pronto_da_estacao_sem_chave_e_recusado_e_com_chave_vale_uma_vez(client, gestor, lanches, cafes):
    client.force_login(gestor)
    order = _order("EST-PRONTO", status=Order.Status.PREPARING)
    _ticket(order, cafes, status="done")
    paper = _ticket(order, lanches)
    action = _action(_card(client, order.ref), "station-ready")
    assert action["idempotency"] == "required"

    refused = _post(client, order.ref, "station-ready", {**action["payload_schema"], "station_ref": "lanches"}, key=None)
    assert refused.status_code == 400
    assert refused.json()["code"] == "intention_required"
    paper.refresh_from_db()
    assert paper.status == "pending"

    key = str(uuid4())
    body = {**action["payload_schema"], "station_ref": "lanches"}
    first = _post(client, order.ref, "station-ready", body, key=key)
    assert first.status_code == 200, first.json()
    assert first.json()["outcome"] == "applied" and first.json()["completed"] == 1
    paper.refresh_from_db()
    order.refresh_from_db()
    assert paper.status == "done" and order.status == Order.Status.READY

    again = _post(client, order.ref, "station-ready", body, key=key)
    assert again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["completed"] == 1

    receipt = client.get(f"/api/v1/backstage/orders/{order.ref}/station-ready/", {"idempotency_key": key})
    assert receipt.json()["outcome"] == "applied"


def test_pronto_de_estacao_com_tela_e_recusa_que_libera_a_intencao(client, gestor, lanches, cafes):
    client.force_login(gestor)
    order = _order("EST-TELA", status=Order.Status.PREPARING)
    _ticket(order, lanches)
    _ticket(order, cafes)
    action = _action(_card(client, order.ref), "station-ready")

    response = _post(client, order.ref, "station-ready", {**action["payload_schema"], "station_ref": "cafes"}, key=str(uuid4()))
    assert response.status_code == 400
    assert response.json()["outcome"] == "not_applied"
    assert response.json()["detail"]


# ── Voltar para a estação ──────────────────────────────────────────────────


def test_voltar_para_a_estacao_repetido_com_a_mesma_chave_nao_vira_erro(client, gestor, cafes):
    client.force_login(gestor)
    order = _order("EST-VOLTA", status=Order.Status.READY)
    done = _ticket(order, cafes, status="done")
    action = _action(_card(client, order.ref), "station-recall")

    key = str(uuid4())
    body = {**action["payload_schema"], "ticket_pk": done.pk}
    first = _post(client, order.ref, "station-recall", body, key=key)
    assert first.status_code == 200, first.json()
    assert first.json()["outcome"] == "applied"
    done.refresh_from_db()
    assert done.status == "in_progress"

    # A resposta se perdeu e o toque se repete com a mesma chave: o mesmo recibo, sem "não está concluído".
    again = _post(client, order.ref, "station-recall", body, key=key)
    assert again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["outcome"] == "applied"


def test_voltar_ticket_de_outro_pedido_e_recusado(client, gestor, cafes):
    client.force_login(gestor)
    order = _order("EST-MEU", status=Order.Status.READY)
    _ticket(order, cafes, status="done")
    other = _order("EST-OUTRO", status=Order.Status.READY)
    foreign = _ticket(other, cafes, status="done")
    action = _action(_card(client, order.ref), "station-recall")

    response = _post(client, order.ref, "station-recall", {**action["payload_schema"], "ticket_pk": foreign.pk}, key=str(uuid4()))
    assert response.status_code == 400
    assert response.json()["outcome"] == "not_applied"
    foreign.refresh_from_db()
    assert foreign.status == "done"


# ── O dispensar do lembrete de chamar o entregador ──────────────────────────


@override_settings(SHOPMAN_COURIER_ADAPTER="shopman.shop.adapters.courier_mock")
def test_dispensar_o_lembrete_vai_pela_intencao(client, gestor):
    client.force_login(gestor)
    order = _order(
        "EST-LEMBRETE", status=Order.Status.PREPARING, fulfillment="delivery",
        delivery_address_structured={
            "route": "Rua das Flores", "street_number": "123", "city": "Londrina", "state_code": "PR",
            "formatted_address": "Rua das Flores 123", "latitude": -23.31, "longitude": -51.16,
        },
    )
    action = _action(_card(client, order.ref), "courier-reminder-dismiss")

    refused = _post(client, order.ref, "courier-reminder-dismiss", dict(action["payload_schema"]), key=None)
    assert refused.status_code == 400
    order.refresh_from_db()
    assert "courier_reminder" not in (order.data or {})

    key = str(uuid4())
    first = _post(client, order.ref, "courier-reminder-dismiss", dict(action["payload_schema"]), key=key)
    assert first.status_code == 200, first.json()
    assert first.json()["outcome"] == "applied"
    again = _post(client, order.ref, "courier-reminder-dismiss", dict(action["payload_schema"]), key=key)
    assert again.json()["replayed"] is True
    assert order.events.filter(type="courier_reminder_dismissed").count() == 1


def test_quem_nao_pode_recebe_a_acao_desligada_com_o_porque(client, lanches):
    """Achado do revisor (rodada 1): quem só opera a Cozinha não dispensa o lembrete; a ação vem desligada."""
    kitchen = User.objects.create_user("cozinha", password="pw", is_staff=True)
    kitchen.user_permissions.add(Permission.objects.get(content_type__app_label="backstage", codename="operate_kds"))
    client.force_login(User.objects.get(pk=kitchen.pk))
    order = _order("EST-SEMPERM", status=Order.Status.PREPARING)
    _ticket(order, lanches)
    card = _card(client, order.ref)
    assert _action(card, "station-ready")["enabled"] is True
    from shopman.backstage.projections.order_queue import _kitchen_and_reminder_actions

    reminder = object()  # o lembrete vivo; o que importa aqui é quem pode
    dismiss = next(a for a in _kitchen_and_reminder_actions(order, kitchen, kitchen=None, reminder=reminder)
        if a.ref == "courier-reminder-dismiss")
    assert dismiss.enabled is False and "gerencia pedidos" in dismiss.reason
