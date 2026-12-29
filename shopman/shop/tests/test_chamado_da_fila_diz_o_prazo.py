"""O chamado da fila diz até quando confirmar, e a nota na conversa repete o que saiu (29/12/2026)."""
from datetime import UTC, datetime, timedelta
from importlib import import_module
from re import findall, search
from unittest.mock import patch

import pytest
from django.apps import apps
from shopman.orderman.models import Order

from shopman.shop.adapters import notification_email, notification_manychat, notification_sms
from shopman.shop.adapters._notification_templates import render_message
from shopman.shop.models import Conversation, NotificationTemplate
from shopman.shop.notification_copy import CUSTOMER_COPY
from shopman.shop.services import notification
from shopman.shop.tests.test_manychat_template_contract import _DOC, _SECTION

pytestmark = pytest.mark.django_db

NOVE_DA_MANHA = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
CORPO = {event: copy["body"] for event, copy in CUSTOMER_COPY.items()}


def _mensagem(deadline, *, agora=NOVE_DA_MANHA) -> str:
    order = Order.objects.create(ref="WEB-261229-A47", status="new", total_q=1000, data={"customer": {"name": "Ana"}})
    payload = {"order_ref": order.ref, **({"deadline": deadline.isoformat()} if deadline else {})}
    with patch("django.utils.timezone.now", return_value=agora):
        context = notification._build_context(order, payload, "waitlist_available")
        return render_message("waitlist_available", {**context, "tracking_url": "LINK"}, CORPO)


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


PEDIDO = {"order_ref": "WEB-261229-A47", "customer_name": "Ana", "tracking_url": "LINK", "payment_url": "LINK", "total_q": 1000}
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


def _whatsapp(settings, monkeypatch, evento, contexto, flows) -> tuple[str | None, str]:
    """O modelo por que o aviso saiu (``None`` no texto livre) e o que a pessoa lê."""
    chamadas = []
    settings.SHOPMAN_MANYCHAT = {"api_token": "teste", "flow_map": {nome: nome for nome in flows}}
    monkeypatch.setattr("shopman.shop.adapters._external.inert", lambda _chave: False)
    monkeypatch.setattr(notification_manychat, "_reserve_flow_subscriber", lambda *_: None)
    monkeypatch.setattr(notification_manychat, "_api_call", lambda *c: chamadas.append(c[1]) or {"success": True})
    assert notification_manychat.send("123", evento, contexto) is True
    *campos, envio = chamadas
    if modelo := envio.get("flow_ns"):
        return modelo, _corpo_na_meta(modelo).format(**{c["field_name"]: c["field_value"] for c in campos})
    return None, envio["data"]["content"]["messages"][0]["text"]


def _corpo_na_meta(evento) -> str:
    """O corpo aprovado, do documento que se submete à Meta, com o campo de cada ``{{n}}``."""
    secao = next(texto for _nome, dele, texto in _SECTION.findall(_DOC.read_text(encoding="utf-8")) if dele == evento)
    corpo = search(r"- Corpo: `(.+?)`", secao)[1]
    for numero, campo in findall(r"`{{(\d)}}`=`[^`]+` \(`(\w+)`", search(r"- Vars: .+", secao)[0]):
        corpo = corpo.replace("{{" + numero + "}}", "{" + campo + "}")
    return corpo


def _enviado(settings, monkeypatch, porta, contexto) -> str:
    """O que a pessoa lê quando o chamado sai por esta porta."""
    if porta == "sms":
        return notification_sms._build_message("waitlist_available", contexto)
    if porta == "e-mail":
        saiu = {}
        monkeypatch.setattr(notification_email, "_send_mail_with_id", lambda **dados: saiu.update(dados) or 1)
        notification_email.send("ana@example.org", "waitlist_available", contexto)
        return saiu["message"]
    flows = ["waitlist_available"] if porta == "modelo" else []
    return _whatsapp(settings, monkeypatch, "waitlist_available", contexto, flows)[1].replace("*", "")


@pytest.mark.parametrize("prazo", PRAZOS)
@pytest.mark.parametrize("texto", TEXTOS)
@pytest.mark.parametrize("porta", ["modelo", "texto livre", "sms", "e-mail"])
def test_todo_chamado_da_fila_diz_o_prazo_uma_vez(settings, monkeypatch, porta, texto, prazo):
    if TEXTOS[texto]:
        NotificationTemplate.objects.update_or_create(
            event="waitlist_available", defaults={"subject": "x", "body": TEXTOS[texto], "is_active": True},
        )
    ate, frase = PRAZOS[prazo]
    contexto = {**PEDIDO, "waitlist_deadline": ate.isoformat() if ate else ""}
    with patch("django.utils.timezone.now", return_value=NOVE_DA_MANHA):
        lido = _enviado(settings, monkeypatch, porta, contexto)

    lido = lido.replace("Retirada no balcão até as 9h15.", "")
    assert lido.count("até") == (1 if ate else 0) and frase in lido, lido
    ganha_no_fim = ate and porta != "modelo" and texto not in ("padrão", "próprio com o prazo")
    assert lido.endswith(f"\nVocê tem {frase} para confirmar.") == bool(ganha_no_fim), lido


CARTAO_RECUSADO = {"method": "card", "expires_at": "2099-01-01T12:00:00+00:00", "repayment": {"pix_allowed": True}}
VARIANTES = {
    "order_dispatched": ("order_dispatched_courier", {"courier_tracking_url": "https://rota.test/abc"}),
    "order_accepted": ("order_accepted_preorder", {"status_note": "retirada amanhã às 9h"}),
    "payment_requested": ("payment_requested_card_repayment", {"payment": CARTAO_RECUSADO}),
}


@pytest.mark.parametrize("ligados", ["variante", "básico", "os dois", "nenhum"])
@pytest.mark.parametrize("evento", VARIANTES)
def test_a_nota_diz_o_mesmo_que_saiu(settings, monkeypatch, evento, ligados):
    variante, extra = VARIANTES[evento]
    flows = {"variante": [variante], "básico": [evento], "os dois": [evento, variante], "nenhum": []}[ligados]
    settings.SHOPMAN_MACHINE = {"tracking_link_base": "https://rota.test/"}
    conversa = Conversation.objects.create(phone="+5543981234567")
    order = Order.objects.create(ref="WEB-261229-A47", status="new", total_q=1000, data={})
    contexto = {**PEDIDO, **extra}

    modelo, lido = _whatsapp(settings, monkeypatch, evento, contexto, flows)
    notification._note_in_conversation(order, evento, "manychat", "+5543981234567", contexto)

    assert modelo == (flows[-1] if flows else None)
    nota = conversa.messages.get(kind="note")
    assert (nota.envelope["approved_template"], nota.text) == (bool(flows), lido)
