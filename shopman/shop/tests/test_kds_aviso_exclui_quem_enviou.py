"""O aviso de pedido novo da Cozinha não vai a quem mandou o item (#5743).

Quem envia pelo PDV já sabe que enviou. O envio grava o login no item do ticket
uma vez; ``notify_new_ticket`` lê e pula essa pessoa. A estação (tela, som, SSE)
segue vendo o ticket.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _operador(username: str, *codenames: str) -> User:
    user = User.objects.create_user(username, password="pw", is_staff=True)
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return user


@pytest.fixture
def cozinha():
    from shopman.offerman.models import Product
    from shopman.orderman.models import Session

    from shopman.backstage.models import KDSInstance, POSTab
    from shopman.backstage.projections.pos import build_open_tab
    from shopman.shop.models import Channel, Shop
    from shopman.shop.services import kds_alerts
    from shopman.shop.services import pos as pos_service

    Shop.objects.get_or_create(name="Nelson Boulangerie")
    Channel.objects.create(ref="pdv", name="Balcão", is_active=True)
    POSTab.objects.create(ref="00002001", label="2001")
    estacao = KDSInstance.objects.create(ref="cozinha-au", name="Cozinha", type="picking")
    Product.objects.create(sku="FIRE-AU", name="Fire AU", base_price_q=1000, is_published=True, is_sellable=True)
    ana = _operador("ana", "operate_kds", "operate_pos")
    bia = _operador("bia", "operate_kds")
    tab = build_open_tab(pos_service.open_pos_tab(
        channel_ref="pdv", tab_ref="2001", actor="pos:ana", operator_username="ana",
    ))
    pos_service.save_pos_tab(
        channel_ref="pdv",
        payload={
            "items": [{"line_id": "L-AU", "sku": "FIRE-AU", "name": "Fire AU", "qty": 1, "unit_price_q": 1000}],
            "customer_name": "Ana", "payment_method": "cash", "manual_discount": None,
            "tab_ref": "2001", "tab_session_key": tab["tab_session_key"],
        },
        actor="pos:ana", operator_username="ana",
    )
    kds_alerts.follow(estacao, ana)
    estacao.refresh_from_db()
    kds_alerts.follow(estacao, bia)
    return tab["tab_session_key"], ana, bia


def _avisados():
    from shopman.shop.models import UserNotification
    from shopman.shop.services import kds_alerts

    return set(
        UserNotification.objects.filter(source_condition=kds_alerts.KDS_TICKET_NEW).values_list("user_id", flat=True),
    )


def _enviar_pelo_pdv(client, session_key, user, callbacks):
    from django.urls import reverse
    from shopman.orderman.models import Session

    from shopman.shop.services.pos_intent import pos_session_revision

    client.force_login(user)
    revision = pos_session_revision(Session.objects.get(session_key=session_key))
    with callbacks(execute=True):
        response = client.post(
            reverse("api-backstage-pos-tab-fire"), {"session_key": session_key, "expected_revision": revision},
            content_type="application/json",
        )
    assert response.status_code == 200, response.content


def test_o_envio_do_pdv_grava_quem_enviou_no_ticket(client, cozinha, django_capture_on_commit_callbacks):
    from shopman.backstage.models import KDSTicket

    session_key, ana, _bia = cozinha

    _enviar_pelo_pdv(client, session_key, ana, django_capture_on_commit_callbacks)

    ticket = KDSTicket.objects.get(session_key=session_key)
    assert [it.get("sent_by") for it in ticket.items] == ["ana"], "o ticket não guardou quem enviou"


def test_quem_enviou_pelo_pdv_nao_recebe_o_aviso_e_o_outro_seguidor_recebe(
    client, cozinha, django_capture_on_commit_callbacks
):
    session_key, ana, bia = cozinha

    _enviar_pelo_pdv(client, session_key, ana, django_capture_on_commit_callbacks)

    avisados = _avisados()
    assert ana.pk not in avisados, "quem enviou o item recebeu o próprio aviso de pedido novo"
    assert bia.pk in avisados, "o outro seguidor da estação deixou de ser avisado"


def test_envio_sem_operador_avisa_todos_os_seguidores(cozinha, django_capture_on_commit_callbacks):
    from shopman.shop.services.kds import fire_lines

    session_key, ana, bia = cozinha

    with django_capture_on_commit_callbacks(execute=True):
        tickets = fire_lines(
            session_key=session_key,
            lines=[{"line_id": "L-AU", "sku": "FIRE-AU", "name": "Fire AU", "qty": 1, "notes": "", "meta": {}}],
        )

    assert all("sent_by" not in it for it in tickets[0].items)
    assert _avisados() == {ana.pk, bia.pk}
