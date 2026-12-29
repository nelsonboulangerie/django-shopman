"""Com a conversa aberta vai o texto livre, que leva tudo; o flow é para fora da janela (29/12/2026).

O chamado da fila saía pelo flow mesmo com a pessoa conversando, e o prazo se perdia.
"""
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from shopman.orderman.models import Order

from shopman.shop.adapters import notification_manychat as mc
from shopman.shop.models import Conversation, ConversationBinding, ConversationMessage
from shopman.shop.services import notification

pytestmark = pytest.mark.django_db

AGORA = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)  # 9h na loja
#: O corpo do ``fila_vaga_disponivel_v2`` na Meta, com os campos que ele lê.
MODELO_DA_FILA = (
    "Oi, {customer_name}! A fornada que você esperava ficou pronta. "
    "Confirme seu pedido {order_ref_short} para garantir a sua vaga."
)


def _conversa(escreveu_ha: timedelta | None, *, escrita_ha: timedelta | None = None, canal="whatsapp"):
    escreveu = AGORA - escreveu_ha if escreveu_ha is not None else None
    conversa = Conversation.objects.create(customer_name="Ana", last_inbound_at=escreveu)
    vinculo = ConversationBinding.objects.create(
        conversation=conversa, provider="manychat", account="loja", transport_channel=canal, subject="123",
        connection_key="loja", status="active", last_inbound_at=escreveu,
    )
    if escrita_ha is not None:
        ConversationMessage.objects.create(
            conversation=conversa, binding=vinculo, role="user", kind=ConversationMessage.Kind.INBOUND, text="oi",
            envelope={"occurred_at": (AGORA - escrita_ha).isoformat()},
        )
    return conversa


def _envia(settings, template="waitlist_available", *, flow=True, **contexto):
    """Devolve ``(por onde saiu, o que a pessoa lê ou os campos do flow, resultado)``."""
    settings.SHOPMAN_MANYCHAT = {"api_token": "teste", "flow_map": {template: "flow-1"} if flow else {}}
    contexto = {"customer_name": "Ana", "order_ref": "WEB-261229-A47", "tracking_url": "LINK", **contexto}
    chamadas = []
    with (
        patch("django.utils.timezone.now", return_value=AGORA),
        patch("shopman.shop.adapters._external.inert", return_value=False),
        patch("shopman.shop.services.manychat_marketing_safety.recipient_refusal", return_value=""),
        patch.object(mc, "_load_db_flow_ns", return_value=None),
        patch.object(mc, "_reserve_flow_subscriber", return_value=None),
        patch.object(mc, "_api_call", side_effect=lambda rota, dados, _c: chamadas.append((rota, dados)) or {"success": True}),
    ):
        resultado = mc.send("123", template, contexto)
    rota, dados = chamadas[-1]
    if rota.endswith("sendContent"):
        return "texto", dados["data"]["content"]["messages"][0]["text"], resultado
    return "flow", {d["field_name"]: d["field_value"] for r, d in chamadas if r.endswith("FieldByName")}, resultado


CONVERSAS = {"aberta": timedelta(minutes=5), "fechada": timedelta(hours=30), "sem saber": None}
PRAZOS = {
    "hoje": (AGORA + timedelta(minutes=15), "A47 até as 9h15 para garantir a sua vaga"),
    "amanhã": (AGORA + timedelta(hours=16), "A47 até amanhã às 1h para garantir a sua vaga"),
    "sem prazo": (None, "A47 para garantir a sua vaga"),
}


@pytest.mark.parametrize("prazo", PRAZOS)
@pytest.mark.parametrize("flow", [True, False], ids=["flow ligado", "flow desligado"])
@pytest.mark.parametrize("conversa", CONVERSAS)
def test_o_prazo_chega_em_todo_caminho(settings, conversa, flow, prazo):
    if conversa != "sem saber":
        _conversa(CONVERSAS[conversa])
    ate, frase = PRAZOS[prazo]

    saida, conteudo, resultado = _envia(settings, flow=flow, waitlist_deadline=ate.isoformat() if ate else "")

    assert resultado is True
    assert saida == ("flow" if flow and conversa != "aberta" else "texto")
    lido = MODELO_DA_FILA.format(**conteudo) if saida == "flow" else conteudo.replace("*", "")
    assert frase in lido, lido


@pytest.mark.parametrize(
    ("conversa", "saida"),
    [
        ({"escreveu_ha": timedelta(hours=23, minutes=49)}, "texto"),
        ({"escreveu_ha": timedelta(hours=23, minutes=50)}, "flow"),
        # A varredura buscou agora uma mensagem de ontem: vale a hora em que foi escrita.
        ({"escreveu_ha": timedelta(0), "escrita_ha": timedelta(hours=24)}, "flow"),
        ({"escreveu_ha": timedelta(0), "escrita_ha": timedelta(hours=1)}, "texto"),
        # Instagram não abre a janela do WhatsApp.
        ({"escreveu_ha": timedelta(0), "canal": "instagram"}, "flow"),
        ({"escreveu_ha": None}, "flow"),
    ],
)
def test_a_borda_da_janela(settings, conversa, saida):
    _conversa(**conversa)
    assert _envia(settings)[0] == saida


@pytest.mark.parametrize("template", ["order_accepted", "order_dispatched", "payment_requested", "stock_arrived"])
def test_vale_para_os_outros_avisos(settings, template):
    _conversa(timedelta(minutes=5))
    assert _envia(settings, template)[0] == "texto"


@pytest.mark.parametrize(
    ("template", "contexto"),
    [
        ("order_ready_pickup", {}),
        ("phone_confirmation_requested", {}),
        ("concierge_answer_ready", {}),
        ("announcement_published", {"body": "Novidade"}),
    ],
)
def test_o_flow_que_faz_mais_que_o_texto_continua(settings, template, contexto):
    _conversa(timedelta(minutes=5))
    assert _envia(settings, template, **contexto)[0] == "flow"


def test_o_cartao_que_falhou_continua_no_flow_que_diz_isso():
    _conversa(timedelta(minutes=5))
    contexto = {"payment": {"method": "card", "repayment": {"pix_allowed": True}}, "payment_deadline": "hoje às 18h30"}
    flows = {"payment_requested": "comum", "payment_requested_card_repayment": "falhou"}
    with patch("django.utils.timezone.now", return_value=AGORA):
        rota = getattr(mc, "route", lambda *_: (None, None, None, None))("payment_requested", contexto, "123", {"flow_map": flows})
    assert (rota[1], rota[3]) == ("falhou", False)


@pytest.mark.parametrize(("conversa", "aceito"), [(timedelta(minutes=5), True), (timedelta(hours=30), False)])
def test_o_link_de_pagamento_so_e_incerto_fora_da_conversa(settings, conversa, aceito):
    _conversa(conversa)
    saida, _texto, resultado = _envia(settings, "payment_link_sent", flow=False, checkout_url="PAGUE")
    assert saida == "texto"
    assert (resultado is True) is aceito


@pytest.mark.parametrize(("conversa", "pelo_modelo"), [(timedelta(minutes=5), False), (timedelta(hours=30), True)])
def test_a_nota_na_conversa_diz_o_que_foi_mandado(settings, conversa, pelo_modelo):
    aberta = _conversa(conversa)
    settings.SHOPMAN_MANYCHAT = {"api_token": "teste", "flow_map": {"payment_requested": "flow-1"}}
    pedido = Order.objects.create(ref="WEB-261229-A47", status="new", total_q=1000, data={})
    contexto = {"order_ref": pedido.ref, "customer_name": "Ana", "payment_url": "LINK", "pix_suffix": " Código PIX: 123"}
    with patch("django.utils.timezone.now", return_value=AGORA):
        notification._note_in_conversation(pedido, "payment_requested", "manychat", "123", contexto)

    nota = aberta.messages.get(kind=ConversationMessage.Kind.NOTE)
    assert nota.envelope["approved_template"] is pelo_modelo
    assert ("Código PIX" in nota.text) is not pelo_modelo
