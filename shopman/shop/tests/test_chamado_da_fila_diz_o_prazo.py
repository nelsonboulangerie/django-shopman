"""O chamado da fila diz até quando confirmar (dono, 29/12/2026).

A pessoa tinha 15 minutos e a mensagem não contava: quem abria depois lia que perdeu a vaga.
"""
from datetime import UTC, datetime, timedelta
from importlib import import_module
from unittest.mock import patch

import pytest
from django.apps import apps
from shopman.orderman.models import Order

from shopman.shop.adapters._notification_templates import render_message
from shopman.shop.models import NotificationTemplate
from shopman.shop.notification_copy import CUSTOMER_COPY
from shopman.shop.services import notification

pytestmark = pytest.mark.django_db

NOVE_DA_MANHA = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
CORPO = {event: copy["body"] for event, copy in CUSTOMER_COPY.items()}


def _mensagem(deadline, *, agora=NOVE_DA_MANHA) -> str:
    order = Order.objects.create(ref="WEB-261229-A47", status="new", total_q=1000, data={"customer": {"name": "Ana"}})
    payload = {"order_ref": order.ref, **({"deadline": deadline.isoformat()} if deadline else {})}
    with patch("django.utils.timezone.now", return_value=agora):
        context = notification._build_context(order, payload, "waitlist_available")
        text = render_message("waitlist_available", {**context, "tracking_url": "LINK"}, CORPO)
    return text


def test_a_mensagem_diz_a_hora_como_o_dono_aprovou():
    assert _mensagem(NOVE_DA_MANHA + timedelta(minutes=15)) == (
        "Oi, Ana! A fornada que você esperava ficou pronta. "
        "Confirme seu pedido *A47* até as 9h15 para garantir a sua vaga: LINK"
    )


@pytest.mark.parametrize("prazo", [None, NOVE_DA_MANHA - timedelta(minutes=1)])
def test_sem_prazo_a_frase_segue_inteira(prazo):
    assert _mensagem(prazo).endswith("Confirme seu pedido *A47* para garantir a sua vaga: LINK")


def test_prazo_depois_da_meia_noite_diz_o_dia():
    quase_meia_noite = datetime(2026, 12, 30, 2, 50, tzinfo=UTC)
    texto = _mensagem(quase_meia_noite + timedelta(minutes=15), agora=quase_meia_noite)
    assert "*A47* até amanhã às 0h05 para garantir" in texto


@pytest.mark.parametrize("personalizado", [False, True])
def test_o_texto_do_banco_ganha_o_prazo_e_o_personalizado_fica(personalizado):
    antes = "Texto da casa" if personalizado else CORPO["waitlist_available"].replace("{waitlist_deadline_note}", "")
    NotificationTemplate.objects.update_or_create(
        event="waitlist_available", defaults={"subject": "x", "body": antes, "is_active": True},
    )
    try:
        migracao = import_module("shopman.shop.migrations.0162_chamado_da_fila_diz_o_prazo")
    except ModuleNotFoundError:
        raise AssertionError("falta a migração que leva o prazo ao texto do banco") from None

    migracao.forwards(apps, None)

    corpo = NotificationTemplate.objects.get(event="waitlist_available").body
    assert corpo == ("Texto da casa" if personalizado else CORPO["waitlist_available"])
