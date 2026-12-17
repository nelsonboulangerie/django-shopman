"""O "Reimprimir" da estação sem tela no Gestor vai pela intenção (DEV-2026-1387).

O "Pronto", o "Voltar" e o "Dispensar" do cartão passaram à intenção no #5446; o
"Reimprimir" ficou no ``$fetch`` cru da Saída da Cozinha, sem chave. A resposta
perdida na rede virava um segundo toque às cegas, e, com a primeira cópia já
impressa, um segundo papel na bancada. Agora segue o mesmo protocolo
(``_intention_response``): sem chave, recusa sem imprimir; com a mesma chave, o
mesmo recibo, sem outra cópia.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import timezone
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.models import KDSInstance, KDSTicket, PrintAgentCredential, PrintJob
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
    terminal = Terminal.objects.create(ref="lanches-printer", label="Impressora Lanches")
    PrintAgentCredential.issue(terminal=terminal)
    return KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep", print_terminal=terminal)


@pytest.fixture
def pedido(lanches, django_capture_on_commit_callbacks):
    order = Order.objects.create(
        ref="EST-REIMPRIME", channel_ref="web", session_key="sk-reimprime", status=Order.Status.PREPARING,
        total_q=1500, data={"customer": {"name": "Ana"}, "fulfillment_type": "pickup", "payment": {"method": "cash"}},
        preparing_at=timezone.now() - timedelta(minutes=12),
    )
    OrderItem.objects.create(order=order, line_id="1", sku="PAO", name="Pão", qty=1, unit_price_q=1500, line_total_q=1500)
    with django_capture_on_commit_callbacks(execute=True):
        KDSTicket.objects.create(
            session_key=order.session_key, kds_instance=lanches, status="pending",
            items=[{"sku": "PAO", "name": "Pão", "qty": 1, "line_id": "1"}],
        )
    # O agente pegou o papel e caiu antes de responder: ninguém sabe se saiu.
    PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET).update(status=PrintJob.Status.UNCERTAIN)
    return order


def _reprint_action(client, ref: str) -> dict:
    response = client.get(reverse("api-backstage-orders"))
    assert response.status_code == 200, response.json()
    queue = response.json()["queue"]
    cards = [card for value in queue.values() if isinstance(value, list) for card in value if isinstance(card, dict)]
    card = next(card for card in cards if card.get("ref") == ref)
    found = [action for action in card["actions"] if action["ref"] == "station-reprint"]
    assert found, f"o cartão {ref} não oferece a ação station-reprint"
    return found[0]


def _post(client, ref: str, body: dict, *, key: str | None):
    headers = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
    return client.post(f"/api/v1/backstage/orders/{ref}/station-reprint/", body, content_type="application/json", **headers)


def _copies() -> int:
    return PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET).count()


def test_reimprimir_sem_chave_e_recusado_sem_imprimir(client, gestor, pedido):
    client.force_login(gestor)
    action = _reprint_action(client, pedido.ref)
    assert action["idempotency"] == "required" and action["enabled"] is True

    refused = _post(client, pedido.ref, {**action["payload_schema"], "station_ref": "lanches"}, key=None)

    assert refused.status_code == 400
    assert refused.json()["code"] == "intention_required"
    assert _copies() == 1


def test_toque_repetido_com_a_mesma_chave_nao_imprime_duas_vezes(client, gestor, pedido):
    client.force_login(gestor)
    action = _reprint_action(client, pedido.ref)
    key = str(uuid4())
    body = {**action["payload_schema"], "station_ref": "lanches"}

    first = _post(client, pedido.ref, body, key=key)
    assert first.status_code == 200, first.json()
    assert first.json()["outcome"] == "applied"
    assert first.json()["message"] == "Via Cozinha enviada de novo para a impressora de Lanches."
    assert _copies() == 2

    # A cópia nova saiu na bancada e a resposta se perdeu: a tela repete o toque com a mesma chave.
    PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET, copy_number=2).update(status=PrintJob.Status.CONFIRMED)
    again = _post(client, pedido.ref, body, key=key)

    assert again.status_code == 200
    assert again.json()["replayed"] is True and again.json()["outcome"] == "applied"
    assert _copies() == 2

    receipt = client.get(f"/api/v1/backstage/orders/{pedido.ref}/station-reprint/", {"idempotency_key": key})
    assert receipt.json()["outcome"] == "applied"


def test_recusa_do_servico_vira_recibo_que_libera_a_intencao(client, gestor, pedido):
    client.force_login(gestor)
    action = _reprint_action(client, pedido.ref)
    KDSTicket.objects.filter(session_key=pedido.session_key).update(status="done")

    response = _post(client, pedido.ref, {**action["payload_schema"], "station_ref": "lanches"}, key=str(uuid4()))

    assert response.status_code == 400
    assert response.json()["outcome"] == "not_applied"
    assert response.json()["detail"] == "Este pedido já saiu de Lanches: não há papel para reimprimir."
    assert _copies() == 1
