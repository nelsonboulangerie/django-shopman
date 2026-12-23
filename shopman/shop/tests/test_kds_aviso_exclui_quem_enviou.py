"""O aviso de pedido novo da Cozinha não vai a quem mandou o item (#5743).

Quem envia pelo PDV já sabe que enviou. O envio grava o login no item do ticket
uma vez; ``notify_new_ticket`` lê e pula essa pessoa. A estação (tela, som, SSE)
segue vendo o ticket.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _operador(username: str) -> User:
    from shopman.backstage.models import KDSTicket

    user = User.objects.create_user(username, password="pw", is_staff=True)
    perm = Permission.objects.get(
        content_type=ContentType.objects.get_for_model(KDSTicket), codename="operate_kds",
    )
    user.user_permissions.add(perm)
    return user


@pytest.fixture
def cozinha():
    from shopman.craftsman.models import ProductionMode, Recipe
    from shopman.offerman.models import Product
    from shopman.orderman.models import Session

    from shopman.backstage.models import KDSInstance
    from shopman.shop.models import Shop
    from shopman.shop.services import kds_alerts

    Shop.objects.get_or_create(name="Nelson Boulangerie")
    Product.objects.create(sku="CAPPUCCINO-AU", name="Cappuccino", base_price_q=1200)
    Recipe.objects.create(
        ref="cappuccino-au", name="Cappuccino", output_sku="CAPPUCCINO-AU", batch_size=Decimal("1"),
        production_mode=ProductionMode.MADE_TO_ORDER,
    )
    estacao = KDSInstance.objects.create(ref="cafe-au", name="Café", type="prep")
    Session.objects.create(
        session_key="sk-au-1", channel_ref="pdv", state="open", handle_type="pos_tab",
        handle_ref="00001010", data={"tab_ref": "00001010", "tab_display": "Mesa 9"},
    )
    ana, bia = _operador("ana"), _operador("bia")
    kds_alerts.follow(estacao, ana)
    estacao.refresh_from_db()
    kds_alerts.follow(estacao, bia)
    return estacao, ana, bia


def _enviar(sent_by: str, django_capture_on_commit_callbacks):
    from shopman.shop.services.kds import fire_lines

    with django_capture_on_commit_callbacks(execute=True):
        return fire_lines(
            session_key="sk-au-1",
            lines=[{"line_id": "c1", "sku": "CAPPUCCINO-AU", "name": "Cappuccino", "qty": 1, "notes": "", "meta": {}}],
            sent_by=sent_by,
        )


def test_quem_enviou_nao_recebe_o_aviso_e_o_outro_seguidor_recebe(cozinha, django_capture_on_commit_callbacks):
    from shopman.shop.models import UserNotification
    from shopman.shop.services import kds_alerts

    _estacao, ana, bia = cozinha

    tickets = _enviar("ana", django_capture_on_commit_callbacks)

    assert [it.get("sent_by") for it in tickets[0].items] == ["ana"]
    avisados = set(
        UserNotification.objects.filter(source_condition=kds_alerts.KDS_TICKET_NEW).values_list("user_id", flat=True),
    )
    assert ana.pk not in avisados, "quem enviou o item recebeu o próprio aviso de pedido novo"
    assert bia.pk in avisados, "o outro seguidor da estação deixou de ser avisado"


def test_envio_sem_operador_avisa_todos_os_seguidores(cozinha, django_capture_on_commit_callbacks):
    from shopman.shop.models import UserNotification
    from shopman.shop.services import kds_alerts

    _estacao, ana, bia = cozinha

    tickets = _enviar("", django_capture_on_commit_callbacks)

    assert all("sent_by" not in it for it in tickets[0].items)
    avisados = set(
        UserNotification.objects.filter(source_condition=kds_alerts.KDS_TICKET_NEW).values_list("user_id", flat=True),
    )
    assert avisados == {ana.pk, bia.pk}
