"""O chamado da fila diz até quando confirmar (dono, 29/12/2026).

A pessoa tinha 15 minutos e a mensagem não contava: quem abria depois lia que perdeu a vaga.
"""
from datetime import UTC, datetime, timedelta
from importlib import import_module
from unittest.mock import patch

import pytest
from django.apps import apps
from shopman.orderman.models import Order

from shopman.shop.adapters import notification_email, notification_manychat, notification_sms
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


#: O corpo aprovado na Meta (``fila_vaga_disponivel_v2``), com os campos que o flow lê.
MODELO = "Oi, {customer_name}! Confirme seu pedido {order_ref_short} para garantir a sua vaga."
TEXTOS = {
    "padrão": None,
    "próprio sem o prazo": "Confirme seu pedido {order_ref_short} para garantir sua vaga: {tracking_url}",
    "próprio com o prazo": "Sua vaga abriu! Confirme{waitlist_deadline_note}: {tracking_url}",
    # A hora do balcão não é o prazo da vaga, mesmo quando as duas coincidem.
    "próprio com outra hora": "Confirme o {order_ref_short}. Retirada no balcão até as 9h15.",
    "próprio com chave quebrada": "Confirme {order_ref_short {tracking_url}",
}
PRAZOS = {
    "hoje": (NOVE_DA_MANHA + timedelta(minutes=15), "até as 9h15"),
    "amanhã": (NOVE_DA_MANHA + timedelta(hours=16), "até amanhã às 1h"),
    "sem prazo": (None, ""),
}


def _enviado(settings, monkeypatch, porta, contexto) -> str:
    """O que a pessoa lê quando o chamado sai por esta porta."""
    chamadas = []
    if porta == "sms":
        return notification_sms._build_message("waitlist_available", contexto)
    if porta == "e-mail":
        monkeypatch.setattr(notification_email, "_send_mail_with_id", lambda **dados: chamadas.append(dados) or 1)
        notification_email.send("ana@example.org", "waitlist_available", contexto)
        return chamadas[0]["message"]
    flow = {"waitlist_available": "flow-1"} if porta == "modelo" else {}
    settings.SHOPMAN_MANYCHAT = {"api_token": "teste", "flow_map": flow}
    monkeypatch.setattr("shopman.shop.adapters._external.inert", lambda _chave: False)
    monkeypatch.setattr(notification_manychat, "_reserve_flow_subscriber", lambda *_: None)
    monkeypatch.setattr(
        notification_manychat, "_api_call", lambda rota, dados, _c: chamadas.append((rota, dados)) or {"success": True},
    )
    assert notification_manychat.send("123", "waitlist_available", contexto) is True
    if porta == "modelo":
        assert chamadas[-1][0] == "/sending/sendFlow"
        return MODELO.format(**{dados["field_name"]: dados["field_value"] for _rota, dados in chamadas[:-1]})
    return chamadas[-1][1]["data"]["content"]["messages"][0]["text"].replace("*", "")


@pytest.mark.parametrize("prazo", PRAZOS)
@pytest.mark.parametrize("texto", TEXTOS)
@pytest.mark.parametrize("porta", ["modelo", "texto livre", "sms", "e-mail"])
def test_todo_chamado_da_fila_diz_o_prazo_uma_vez(settings, monkeypatch, porta, texto, prazo):
    if TEXTOS[texto]:
        NotificationTemplate.objects.update_or_create(
            event="waitlist_available", defaults={"subject": "x", "body": TEXTOS[texto], "is_active": True},
        )
    ate, frase = PRAZOS[prazo]
    contexto = {
        "order_ref": "WEB-261229-A47", "customer_name": "Ana", "tracking_url": "LINK",
        "waitlist_deadline": ate.isoformat() if ate else "",
    }
    with patch("django.utils.timezone.now", return_value=NOVE_DA_MANHA):
        lido = _enviado(settings, monkeypatch, porta, contexto)

    do_balcao = texto == "próprio com outra hora" and porta != "modelo"
    lido = lido.replace("Retirada no balcão até as 9h15.", "") if do_balcao else lido
    if frase:
        assert lido.count(frase) == 1, lido
    else:
        assert "até" not in lido and "Você tem" not in lido, lido


def test_o_texto_proprio_ganha_o_prazo_no_fim():
    texto = "Confirme seu pedido {order_ref_short}: {tracking_url}"
    contexto = {"order_ref": "A47", "tracking_url": "LINK", "waitlist_deadline": "2026-12-29T12:15:00+00:00"}
    with patch("django.utils.timezone.now", return_value=NOVE_DA_MANHA):
        lido = render_message("waitlist_available", contexto, {"waitlist_available": texto})
    assert lido == "Confirme seu pedido A47: LINK\nVocê tem até as 9h15 para confirmar."
