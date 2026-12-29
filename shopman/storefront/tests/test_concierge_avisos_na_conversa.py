# ruff: noqa: F401, F811
"""OC-10: a Nice sabe que avisos o cliente já recebeu (Etapa III omnicanal, DEV-2026-085).

O laudo da Etapa II (T4) mediu: o aviso de pedido com o código Pix saía pelo pipeline de
notificação, fora da transcrição, e a Nice, perguntada "cadê o Pix?", não sabia que o
cliente já o tinha recebido. Aqui, pelo executor da consulta (``tools.order_status``) sobre um
pedido feito pelo executor do pedido (``tools.execute("place_order")``):

- código Pix regenerado não conta o aviso do código velho;
- sem o campo, a consulta sai como sempre.
"""

from __future__ import annotations

from datetime import datetime, time
from types import SimpleNamespace

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.adapters import notification_manychat
from shopman.shop.models import ConversationMessage
from shopman.shop.services import notification
from shopman.storefront.concierge import tools
from shopman.storefront.tests import test_concierge_engine as fixtures
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    conversation,
    customer,
    surface,
)

pytestmark = pytest.mark.django_db(transaction=True)

SENT_LINE = "Já te mandei o código Pix por aqui às 14h12."


@pytest.fixture
def shop(conversation, settings, monkeypatch):
    settings.SHOPMAN_CONCIERGE = CONCIERGE_SETTINGS
    monkeypatch.setattr(
        "shopman.storefront.concierge.transport.send_for",
        lambda binding, text: fixtures.SendOutcome("accepted", "accepted", f"test:{binding.subject}:{text[:8]}"),
    )
    return conversation


@pytest.fixture
def whatsapp(monkeypatch):
    """O aviso sai pelo ManyChat em texto livre, aceito com comprovante; guarda o que saiu."""
    sent: list[str] = []

    def send(*, recipient, template, context, **kwargs):
        sent.append(template)
        saiu = {"text": notification_manychat._build_message(template, context), "approved_template": False}
        return {"success": True, "message_id": f"wamid.{len(sent)}", "sent": saiu}

    monkeypatch.setattr(notification, "_resolve_backend_chain", lambda order: ["manychat"])
    monkeypatch.setattr(notification, "_filter_backend_chain", lambda order, chain, **kwargs: chain)
    monkeypatch.setattr("shopman.shop.adapters.notification_manychat.sends_as_flow", lambda template: False)
    monkeypatch.setattr("shopman.shop.notifications.get_backend", lambda name: SimpleNamespace(send=send))
    return sent


def _pix_order(conversation) -> Order:
    """O pedido com Pix pelo executor do pedido, como o motor o chama."""
    ctx = tools.ToolContext(conversation=conversation, channel_ref="whatsapp")
    fixtures._create_inbound(conversation, "quero dois pães, amanhã ao meio-dia, Pix", "oc10-pedido")
    fixtures._reclaim(ctx)
    review = fixtures._pickup_ready(ctx)
    fixtures._accept_review(ctx, review)
    placed = tools.execute("place_order", {"quote_token": review["quote_token"], "payment_method": "pix"}, ctx)
    assert placed["ok"], placed
    order = Order.objects.get()
    assert order.data["payment"]["copy_paste"]
    return order


def _reply_with_code_never_left(conversation, code: str) -> None:
    """A resposta da Nice com o código não chegou ao cliente: só o aviso pode provar o envio."""
    ConversationMessage.objects.filter(
        conversation=conversation, kind=ConversationMessage.Kind.REPLY, text__contains=code
    ).update(transport_state="not_applied")


def _notice_at_1412(conversation, order) -> ConversationMessage:
    """O último aviso de pagamento entregue nesta conversa, posto às 14h12."""
    note = ConversationMessage.objects.filter(
        conversation=conversation, kind=ConversationMessage.Kind.NOTE,
        envelope__order_ref=order.ref, envelope__template="payment_requested",
    ).latest("pk")
    at = timezone.make_aware(datetime.combine(timezone.localdate(), time(14, 12)))
    ConversationMessage.objects.filter(pk=note.pk).update(created_at=at)
    return note


def test_codigo_regenerado_nao_conta_o_aviso_do_codigo_velho(shop, whatsapp):
    order = _pix_order(shop)
    _reply_with_code_never_left(shop, order.data["payment"]["copy_paste"])
    notification.deliver_order_notification(order, "payment_requested", {"order_ref": order.ref})
    _notice_at_1412(shop, order)
    order.data["payment"]["copy_paste"] = "00020101PIXNOVO"
    order.save(update_fields=["data"])

    ctx = tools.ToolContext(conversation=shop, channel_ref=shop.channel_ref)
    fixtures._create_inbound(shop, "cadê o Pix?", "oc10-regenerado")
    fixtures._reclaim(ctx)
    result = tools.order_status(ctx, order.ref)

    assert result["orders"][0]["pix_sent_at"] == ""
    assert "Já te mandei" not in tools.render_result("order_status", result)


def test_render_sem_o_campo_nao_muda_a_consulta():
    text = tools.render_result("order_status", {"ok": True, "orders": [{
        "order_ref": "W29", "title": "Aguardando pagamento", "message": "", "total": "R$ 18,00",
        "created_at": "23/11 14:10", "tracking_url": "https://loja/pedido/W29", "actions": [],
    }]})
    assert "Já te mandei" not in text
    text = tools.render_result("order_status", {"ok": True, "orders": [{
        "order_ref": "W29", "title": "Aguardando pagamento", "message": "", "total": "R$ 18,00",
        "created_at": "23/11 14:10", "tracking_url": "https://loja/pedido/W29", "actions": [],
        "pix_sent_at": "às 14h12",
    }]})
    assert text.splitlines()[:2] == [
        "Pedido W29, de 23/11 14:10: Aguardando pagamento. Total: R$ 18,00.",
        SENT_LINE,
    ]
