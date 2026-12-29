"""O Pronto de uma tela atrasada não engole a nota que ela não mostrou (DEV-2026-1854).

A rede da cozinha cai, o Gestor escreve "Cliente alérgico a nozes", e a cozinheira toca
Pronto no card antigo. O mesmo nos 5 segundos do Desfazer. O card novo só aceita Visto,
mas o servidor aceitava o Pronto: o ticket saía do quadro e a nota nunca era lida.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections.kds import build_kds_board
from shopman.shop.services import kds as kds_core
from shopman.shop.services import operator_orders

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


@pytest.fixture
def order(db):
    return Order.objects.create(
        ref="WEB-1", channel_ref="web", session_key="sk-web-1", status=Order.Status.PREPARING, total_q=1000, data={},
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


def _pronto(cook, ticket):
    return cook.post(f"/api/v1/backstage/kds/tickets/{ticket.pk}/done/", {}, content_type="application/json")


def test_pronto_sobre_nota_nao_lida_e_recusado_e_o_visto_libera(cook, ticket, order):
    operator_orders.save_kitchen_note(order, notes="Cliente alérgico a nozes", actor="gestor")

    response = _pronto(cook, ticket)

    ticket.refresh_from_db()
    assert ticket.status == "in_progress", "o ticket saiu do quadro com a nota sem ler"
    assert response.status_code == 400
    assert "toque em Visto" in response.json()["detail"]

    [card] = build_kds_board("lanches").tickets
    assert [change.text for change in card.changes] == ["Nota nova para a cozinha: Cliente alérgico a nozes"]
    seen = cook.post(
        f"/api/v1/backstage/kds/tickets/{ticket.pk}/changes/seen/",
        {
            "cancelled_pks": [], "seen_ref": card.order_ref,
            "seen_notes": {"kitchen_note": card.kitchen_note, "customer_note": card.customer_note},
        },
        content_type="application/json",
    )
    assert seen.status_code == 200, seen.content
    assert _pronto(cook, ticket).status_code == 200
    ticket.refresh_from_db()
    assert ticket.status == "done"


def test_nota_que_ja_estava_no_envio_nao_segura_o_pronto(cook, order):
    order.data = {"order_notes": "sem cebola", "kitchen_note": "Capricha"}
    order.save(update_fields=["data"])
    station = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep")
    ticket = KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station, status="in_progress", items=[{"sku": "X", "qty": 1}],
    )

    assert _pronto(cook, ticket).status_code == 200


def test_ticket_anterior_ao_registro_das_notas_nao_trava(cook, ticket, order):
    KDSTicket.objects.filter(pk=ticket.pk).update(known_notes=None)
    operator_orders.save_kitchen_note(order, notes="Sem nozes", actor="gestor")

    assert _pronto(cook, ticket).status_code == 200


def test_estacao_sem_tela_nao_tem_visto_e_a_saida_conclui(ticket, order):
    operator_orders.save_kitchen_note(order, notes="Sem nozes", actor="gestor")

    assert kds_core.complete_ticket(ticket, actor="saida:rui", via=KDSTicket.COMPLETED_VIA_EXIT) is True
