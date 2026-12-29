"""O link de pagamento não declara sucesso quando o ManyChat só aceitou o envio.

O ``sendContent`` do ManyChat responde ``status: success`` mesmo quando a Meta não
entrega a mensagem: texto livre só passa dentro da janela de 24 h, e o ManyChat
aceita a chamada de qualquer jeito. No aviso crítico ``payment_link_sent`` isso
virava "link enviado" sem link nenhum no celular do cliente.

Sem flow aprovado, o aceite do texto livre não é entrega: o adapter devolve
incerteza, a cadeia segue para e-mail/SMS e o operador vê que o link não foi
confirmado, com o reenvio e o "Copiar link" na tela. Com flow aprovado, o
caminho continua como está.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters import notification_manychat as mc
from shopman.shop.models import Shop
from shopman.shop.services import notification

FLOW = "content20260902120000_link_pagamento"


@pytest.fixture(autouse=True)
def _template_sem_banco(monkeypatch):
    """O texto do Admin não é o alvo deste teste; evita abrir o banco para lê-lo."""
    monkeypatch.setattr(
        "shopman.shop.adapters._notification_templates.db_template",
        lambda event: (None, None),
    )


def _config(flow_map: dict | None = None) -> dict:
    return {"api_token": "tok", "flow_map": flow_map or {}}


def _ctx() -> dict:
    return {
        "order_ref": "PDV-261210-A47",
        "customer_name": "Joyce",
        "order_total_display": "R$ 38,00",
        "checkout_url": "https://checkout.stripe.com/c/pay/cs_test_honesto",
    }


@pytest.fixture
def calls(monkeypatch):
    seen: list[tuple[str, dict]] = []

    def _fake(endpoint, payload, config):
        seen.append((endpoint, payload))
        return {"success": True}

    monkeypatch.setattr(mc, "_api_call", _fake)
    monkeypatch.setattr(mc, "_get_config", lambda: _config())
    monkeypatch.setattr(mc, "_resolve_subscriber", lambda *args, **kwargs: "sub-1")
    monkeypatch.setattr(mc, "_load_db_flow_ns", lambda event: None)
    return seen


def test_link_por_texto_livre_sem_flow_nao_declara_sucesso(calls):
    """O defeito: a API diz "success", mas o texto livre não é entrega do link."""
    result = mc.send("+5543981234567", "payment_link_sent", _ctx())

    assert isinstance(result, dict), result
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert [endpoint for endpoint, _payload in calls] == ["/sending/sendContent"]


def test_link_com_erro_explicito_da_api_continua_falha(monkeypatch):
    monkeypatch.setattr(mc, "_api_call", lambda *args, **kwargs: {"success": False, "error": "provider_rejected"})
    monkeypatch.setattr(mc, "_get_config", lambda: _config())
    monkeypatch.setattr(mc, "_resolve_subscriber", lambda *args, **kwargs: "sub-1")
    monkeypatch.setattr(mc, "_load_db_flow_ns", lambda event: None)

    assert mc.send("+5543981234567", "payment_link_sent", _ctx()) is False


def test_link_com_flow_aprovado_continua_aceito(calls, monkeypatch):
    """Com o template aprovado, o caminho de flow não muda."""
    monkeypatch.setattr(mc, "_get_config", lambda: _config({"payment_link_sent": FLOW}))

    assert mc.send("+5543981234567", "payment_link_sent", _ctx())["success"] is True
    assert calls[-1][0].endswith("sendFlow")


def test_outro_aviso_por_texto_livre_continua_aceito(calls):
    """A régua é o link crítico; os demais avisos seguem no primeiro aceite."""
    result = mc.send("+5543981234567", "order_ready", {"order_ref": "PDV-261210-A48"})

    assert result["success"] is True
    assert calls[-1][0] == "/sending/sendContent"


@pytest.mark.django_db
def test_a_cadeia_continua_para_o_email_e_grava_o_aceite_do_link_como_incerto(monkeypatch):
    """O operador não lê "aceito": o salto do WhatsApp fica incerto e o e-mail comprova."""
    Shop.objects.create(name="Synthetic link honesty")
    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *args: None)
    order = Order.objects.create(
        ref="LINK-HONESTO-1",
        status="confirmed",
        total_q=3800,
        data={
            "fulfillment_type": "pickup",
            "payment": {"method": "link", "checkout_url": "https://checkout.stripe.com/c/pay/cs_test_honesto"},
        },
    )
    monkeypatch.setattr(notification, "_resolve_backend_chain", lambda order: ["manychat", "email"])
    monkeypatch.setattr(notification, "_filter_backend_chain", lambda order, chain, **kwargs: chain)
    monkeypatch.setattr(notification, "_resolve_recipient", lambda order, backend: f"synthetic-{backend}")
    monkeypatch.setattr(notification, "_build_context", lambda *args: {})

    monkeypatch.setattr(mc, "is_available", lambda *args, **kwargs: True)
    monkeypatch.setattr(mc, "_get_config", lambda: _config())
    monkeypatch.setattr(mc, "_resolve_subscriber", lambda *args, **kwargs: "sub-1")
    monkeypatch.setattr(mc, "_load_db_flow_ns", lambda event: None)
    monkeypatch.setattr(mc, "_api_call", lambda *args, **kwargs: {"success": True})

    email = SimpleNamespace(
        is_available=lambda: True,
        send=lambda **kwargs: {"success": True, "message_id": "<link@boulangerie.test>"},
    )
    monkeypatch.setattr(
        "shopman.shop.notifications.get_backend",
        lambda name: mc if name == "manychat" else email,
    )

    payload = {"order_ref": order.ref}
    success, error = notification.deliver_order_notification(order, "payment_link_sent", payload)

    assert (success, error) == (True, None)
    delivery = payload["notification_delivery"]
    assert delivery["status"] == "accepted"
    assert delivery["proof"] == notification.PROOF_RECEIPT
    assert delivery["backend"] == "email"
    assert [(item["backend"], item["outcome"]) for item in delivery["attempts"]] == [
        ("manychat", "unknown"),
        ("email", "receipt"),
    ]


def test_resposta_ambigua_da_api_continua_incerta(monkeypatch):
    """A resposta com `outcome_unknown` da própria API continua levantando incerteza."""
    monkeypatch.setattr(
        mc,
        "_api_call",
        lambda *args, **kwargs: {"success": False, "error": "timeout", "outcome_unknown": True},
    )
    monkeypatch.setattr(mc, "_get_config", lambda: _config())
    monkeypatch.setattr(mc, "_resolve_subscriber", lambda *args, **kwargs: "sub-1")
    monkeypatch.setattr(mc, "_load_db_flow_ns", lambda event: None)

    with pytest.raises(RuntimeError, match="acceptance_unconfirmed"):
        mc.send("+5543981234567", "payment_link_sent", _ctx())


@pytest.mark.django_db
def test_o_link_incerto_sem_flow_tem_a_saida_de_reenvio(monkeypatch):
    """Depois do aceite incerto do texto livre, o reenvio do Gestor não fica travado."""
    Shop.objects.create(name="Synthetic resend exit")
    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *args: None)
    order = Order.objects.create(
        ref="LINK-UNKNOWN-EXIT",
        status="confirmed",
        total_q=3800,
        data={
            "fulfillment_type": "pickup",
            "customer": {"phone": "+5543981234567"},
            "payment": {"method": "link", "checkout_url": "https://checkout.stripe.com/c/pay/cs_test_exit"},
        },
    )
    monkeypatch.setattr(notification, "_resolve_backend_chain", lambda order: ["manychat"])
    monkeypatch.setattr(notification, "_filter_backend_chain", lambda order, chain, **kwargs: chain)
    monkeypatch.setattr(notification, "_resolve_recipient", lambda order, backend: "+5543981234567")
    monkeypatch.setattr(notification, "_build_context", lambda *args: {})
    monkeypatch.setattr("shopman.shop.notifications.get_backend", lambda name: mc)
    monkeypatch.setattr(mc, "is_available", lambda: True)
    monkeypatch.setattr(mc, "_get_config", lambda: _config())
    monkeypatch.setattr(mc, "_resolve_subscriber", lambda *args, **kwargs: "sub-1")
    monkeypatch.setattr(mc, "_load_db_flow_ns", lambda event: None)
    monkeypatch.setattr(mc, "_api_call", lambda *args, **kwargs: {"success": True})

    payload = {"order_ref": order.ref}
    success, error = notification.deliver_order_notification(order, notification.PAYMENT_LINK_TEMPLATE, payload)

    assert (success, error) == (False, "acceptance_unconfirmed")
    assert payload["notification_delivery"]["status"] == "unknown"
    Directive.objects.create(
        topic=notification.TOPIC,
        status="failed",
        payload={
            "order_ref": order.ref,
            "template": notification.PAYMENT_LINK_TEMPLATE,
            "notification_delivery": payload["notification_delivery"],
        },
    )
    assert notification.payment_link_resend_refusal(order) is None


@pytest.mark.django_db
def test_outro_salto_incerto_continua_barrando_o_reenvio(monkeypatch):
    """Um timeout/5xx anterior na mesma Directive não vira licença para reenviar."""
    Shop.objects.create(name="Synthetic other unknown")
    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *args: None)
    order = Order.objects.create(
        ref="LINK-OTHER-UNKNOWN",
        status="confirmed",
        total_q=3800,
        data={
            "fulfillment_type": "pickup",
            "customer": {"phone": "+5543981234567"},
            "payment": {"method": "link", "checkout_url": "https://checkout.stripe.com/c/pay/cs_test_other"},
        },
    )
    Directive.objects.create(
        topic=notification.TOPIC,
        status="failed",
        payload={
            "order_ref": order.ref,
            "template": notification.PAYMENT_LINK_TEMPLATE,
            "notification_delivery": {
                "status": "unknown",
                "reason": "free_text_unconfirmed",
                "attempts": [
                    {"backend": "manychat", "outcome": "unknown", "error": "acceptance_unconfirmed"},
                    {"backend": "manychat", "outcome": "unknown", "error": "free_text_unconfirmed"},
                ],
            },
        },
    )

    refusal = notification.payment_link_resend_refusal(order)

    assert refusal is not None
    assert refusal.code == "notification_acceptance_unknown"
