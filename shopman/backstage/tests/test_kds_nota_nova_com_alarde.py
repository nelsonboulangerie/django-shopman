"""A nota do pedido que muda depois do envio chega à cozinha com alarde (DEV-2026-1743).

Decisão do dono (10/10/2026): a cozinha recebe cada mudança "com alarde, a cada mudança.
Jamais silenciosamente!". A observação do ITEM já chegava assim; a do PEDIDO ("Cliente
alérgico a nozes", escrita no Gestor com o prato já em preparo) só trocava o texto no
card, sem som e sem pedir Visto.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections.kds import build_kds_board
from shopman.shop.services import operator_orders

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def order(db):
    return Order.objects.create(
        ref="WEB-1", channel_ref="web", session_key="sk-web-1", status=Order.Status.PREPARING, total_q=1000,
        data={"order_notes": "sem pressa"},
    )


@pytest.fixture
def ticket(order):
    station = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep")
    return KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station, status="in_progress",
        items=[{"sku": "CROQUE", "name": "Croque", "qty": 1}],
    )


@pytest.fixture
def cook(client):
    user = User.objects.create_user("ana", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="operate_kds", content_type__app_label="backstage"))
    client.force_login(user)
    return client


def _changes():
    (card,) = build_kds_board("lanches").tickets
    return [(change.kind, change.text) for change in card.changes]


def _seen(cook, ticket, **notes):
    body = {"cancelled_pks": [], "seen_ref": build_kds_board("lanches").tickets[0].order_ref}
    if notes:
        body["seen_notes"] = notes
    response = cook.post(
        f"/api/v1/backstage/kds/tickets/{ticket.pk}/changes/seen/", body, content_type="application/json",
    )
    assert response.status_code == 200, response.content


def test_a_nota_que_ja_estava_no_envio_nao_e_mudanca(ticket):
    assert _changes() == []


def test_nota_nova_pede_visto_e_o_visto_a_encerra(ticket, order, cook):
    operator_orders.save_kitchen_note(order, notes="Cliente alérgico a nozes", actor="gestor")
    assert _changes() == [("note", "Nota nova para a cozinha: Cliente alérgico a nozes")]

    _seen(cook, ticket, kitchen_note="Cliente alérgico a nozes", customer_note="sem pressa")
    assert _changes() == []


def test_observacao_do_pedido_mudada_ou_retirada_tambem_avisa(ticket, order):
    order.data = {**order.data, "order_notes": "sem cebola"}
    order.save(update_fields=["data"])
    assert _changes() == [("note", "Observação nova no pedido: sem cebola")]

    order.data = {**order.data, "order_notes": ""}
    order.save(update_fields=["data"])
    assert _changes() == [("note", "Observação do pedido retirada")]


def test_a_nota_que_mudou_entre_a_leitura_e_o_toque_continua_pedindo_visto(ticket, order, cook):
    operator_orders.save_kitchen_note(order, notes="alérgico a leite", actor="gestor")

    # A tela mostrava a nota anterior quando a pessoa tocou.
    _seen(cook, ticket, kitchen_note="alérgico a nozes", customer_note="sem pressa")

    assert _changes() == [("note", "Nota nova para a cozinha: alérgico a leite")]


def test_tela_aberta_antes_da_versao_nova_da_visto_pelo_que_vale_agora(ticket, order, cook):
    operator_orders.save_kitchen_note(order, notes="alérgico a nozes", actor="gestor")

    _seen(cook, ticket)

    assert _changes() == []


def test_ticket_sem_referencia_nao_anuncia_nada(ticket, order):
    # Os tickets que já existiam quando o campo nasceu.
    ticket.known_notes = None
    ticket.save()
    operator_orders.save_kitchen_note(order, notes="alérgico a nozes", actor="gestor")

    assert _changes() == []


@pytest.fixture
def heard(monkeypatch):
    """Os avisos que a estação ouviu."""
    from shopman.shop.handlers import _sse_emitters

    stations: list[str] = []
    monkeypatch.setattr(
        _sse_emitters,
        "_publish_backstage",
        lambda kind, event_type, payload, scope: stations.append(scope) if kind == "kds" else None,
    )
    monkeypatch.setattr(_sse_emitters, "_publish_after_commit", lambda key, publish: publish())
    return stations


def test_a_nota_e_o_visto_dela_chegam_as_outras_telas_da_estacao(ticket, order, cook, heard):
    heard.clear()
    operator_orders.save_kitchen_note(order, notes="alérgico a nozes", actor="gestor")
    assert heard == ["lanches"]

    heard.clear()
    _seen(cook, ticket)
    assert heard == ["lanches"]


def test_a_ciencia_do_cancelamento_apaga_o_card_das_outras_telas(ticket, cook, heard):
    ticket.status = "cancelled"
    ticket.cancelled_at = timezone.now()
    ticket.save()
    heard.clear()

    response = cook.post(f"/api/v1/backstage/kds/tickets/{ticket.pk}/acknowledge/", content_type="application/json")
    assert response.status_code == 200, response.content
    assert heard == ["lanches"]
