"""O que muda no PEDIDO e aparece no card avisa a estação na hora (DEV-2026-1729).

Com o tempo real de pé, o quadro da Cozinha só relê por evento (#5366), e só o ticket
publicava evento. A nota "alérgico a nozes" escrita no Gestor, o Pix que entrou, a
comanda paga e o horário novo moram no pedido: a estação seguia com o card velho e a
tela dizendo "Ao vivo", até outro pedido mexer na mesma estação.
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from shopman.orderman.models import Order
from shopman.payman.signals import payment_captured

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections.kds import build_kds_board
from shopman.backstage.projections.pos import build_open_tab
from shopman.shop.handlers import _sse_emitters
from shopman.shop.services import operator_orders, pos
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db


@pytest.fixture
def heard(monkeypatch):
    """As estações que ouviram um evento do canal da Cozinha, na ordem."""
    stations: list[str] = []

    def record(kind, event_type, payload, scope):
        if kind == "kds" and event_type.startswith("backstage-kds-"):
            stations.append(scope)

    monkeypatch.setattr(_sse_emitters, "_publish_backstage", record)
    # Sem esperar o COMMIT e o fim do request: o teste ouve na hora.
    monkeypatch.setattr(_sse_emitters, "_publish_after_commit", lambda key, publish: publish())
    return stations


@pytest.fixture
def order(db):
    lanches = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep")
    cafes = KDSInstance.objects.create(ref="cafes", name="Cafés", type="prep")
    KDSInstance.objects.create(ref="separacao", name="Separação", type="picking")
    order = Order.objects.create(
        ref="WEB-1", channel_ref="web", session_key="sk-web-1", status=Order.Status.ACCEPTED, total_q=1000,
        data={"fulfillment_type": "pickup"},
    )
    for station in (lanches, cafes):
        KDSTicket.objects.create(
            session_key=order.session_key, kds_instance=station, items=[{"sku": "X", "name": "Croque", "qty": 1}],
        )
    return order


def test_nota_da_cozinha_chega_as_estacoes_do_pedido_e_so_a_elas(heard, order):
    heard.clear()

    operator_orders.save_kitchen_note(order, notes="Cliente alérgico a nozes", actor="gestor")

    assert sorted(heard) == ["cafes", "lanches"]
    assert build_kds_board("lanches").tickets[0].kitchen_note == "Cliente alérgico a nozes"


@pytest.mark.parametrize(
    "event_type",
    ["kitchen_note_changed", "order_edited", "order_rescheduled", "volumes_declared", "ifood_delivery_change"],
)
def test_cada_fato_do_pedido_que_o_card_mostra_avisa(heard, order, event_type):
    heard.clear()

    order.emit_event(event_type=event_type, actor="gestor")

    assert sorted(heard) == ["cafes", "lanches"]


def test_pagamento_que_entra_solta_o_pronto_sem_esperar_outro_pedido(heard, order):
    heard.clear()

    payment_captured.send(sender=object, intent=None, order_ref=order.ref)

    assert sorted(heard) == ["cafes", "lanches"]


def test_pedido_confirmado_e_comanda_que_virou_pedido_avisam(heard, order):
    heard.clear()
    for event_type in ("created", "status_changed"):
        _sse_emitters._on_order_changed(Order, order, event_type, "teste")

    assert sorted(heard) == ["cafes", "cafes", "lanches", "lanches"]


def test_degrau_que_o_ticket_ja_anunciou_nao_vira_segunda_releitura(heard, order):
    # Um fato, um evento (#5263): "Iniciar preparo" e Pronto já avisam pelo ticket.
    order.status = Order.Status.PREPARING
    heard.clear()

    _sse_emitters._on_order_changed(Order, order, "status_changed", "cozinha")

    assert heard == []


def test_pedido_sem_ticket_nao_acorda_estacao_nenhuma(heard, order):
    other = Order.objects.create(
        ref="WEB-2", channel_ref="web", session_key="sk-web-2", status=Order.Status.ACCEPTED, total_q=1000,
    )
    heard.clear()

    operator_orders.save_kitchen_note(other, notes="sem pressa", actor="gestor")

    assert heard == []


@pytest.fixture
def fired_tab(client):
    """Uma comanda aberta com um item que já está na estação de Lanches."""
    counter = _Counter()
    counter.operator.is_staff = counter.operator.is_superuser = True
    counter.operator.save()
    client.force_login(counter.operator)
    session = pos.open_pos_tab(
        channel_ref="pdv", tab_ref="77", actor="test", operator_username=counter.operator.username,
    )
    station = KDSInstance.objects.create(ref="lanches", name="Lanches", type="prep")
    KDSTicket.objects.create(
        session_key=session.session_key, kds_instance=station, items=[{"sku": "PAO", "name": "Pão", "qty": 1}],
    )
    return {
        "tab_session_key": session.session_key,
        "expected_revision": build_open_tab(session)["revision"],
        "items": [{"line_id": "L-test", "sku": "PAO", "qty": 1, "unit_price_q": 1200}],
        "payment_method": "cash",
    }


def _save(client, body):
    response = client.post(reverse("api-backstage-pos-tab-save"), body, content_type="application/json")
    assert response.status_code == 200, response.content
    return {**body, "expected_revision": response.json()["revision"]}


def test_observacao_na_comanda_ja_enviada_avisa_uma_vez(client, heard, fired_tab):
    heard.clear()

    # A primeira gravação carimba o modo de venda, que o card não mostra: ninguém acorda.
    body = _save(client, fired_tab)
    assert heard == []

    body = _save(client, {**body, "order_notes": "alergia a leite"})
    assert heard == ["lanches"]

    # Salvar de novo sem mudar o que o card mostra não acorda a estação.
    _save(client, body)
    assert heard == ["lanches"]


def test_comanda_renomeada_avisa(client, heard, fired_tab):
    heard.clear()

    response = client.post(
        reverse("api-backstage-pos-tab-rename"),
        {
            "session_key": fired_tab["tab_session_key"],
            "new_tab_ref": "Mesa 5",
            "expected_revision": fired_tab["expected_revision"],
        },
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    assert heard == ["lanches"]
