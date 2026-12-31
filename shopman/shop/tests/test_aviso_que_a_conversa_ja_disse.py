"""O pedido feito, ou cancelado, na conversa não se avisa duas vezes no mesmo WhatsApp (31/12/2026).

A resposta da conversa já diz "Pedido X registrado". O aviso que repetia isso segundos depois espera a resposta
sair e, se ela chegou ao canal, não sai. Se não chegou, o aviso sai: a pessoa nunca fica sem nenhum dos dois.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman import registry
from shopman.orderman.dispatch import _process_directive
from shopman.orderman.models import Directive, Order

from shopman.shop.handlers.notification import NotificationSendHandler
from shopman.shop.models import Conversation, ConversationBinding, ConversationMessage, Shop
from shopman.shop.services import notification

pytestmark = pytest.mark.django_db


@pytest.fixture
def talk(monkeypatch):
    """A conversa, no meio do turno que registra o pedido."""
    Shop.objects.create(name="Casa de prova")
    monkeypatch.setattr("shopman.orderman.dispatch._on_commit_callback", lambda *args: None)
    monkeypatch.setattr(registry, "get_directive_handler", lambda topic: NotificationSendHandler())
    talk = Conversation.objects.create(phone="+5543981234567", channel_ref="whatsapp", claim_until=timezone.now() + timedelta(seconds=120))
    ConversationBinding.objects.create(conversation=talk, provider="manychat", account="conta", transport_channel="whatsapp",
                                       subject="1", connection_key="manychat-whatsapp", status=ConversationBinding.Status.ACTIVE)
    return talk


@pytest.fixture
def sent(monkeypatch):
    """Os avisos que saíram."""
    out: list[str] = []

    def deliver(order, template, payload):
        out.append(template)
        payload["notification_delivery"] = {"status": "accepted", "proof": "receipt", "message_id": "1"}
        return True, None

    monkeypatch.setattr(notification, "deliver_order_notification", deliver)
    return out


def _order(talk, **data) -> Order:
    born = {"data": {"concierge": {"conversation_id": talk.pk}}} if talk else {}
    return Order.objects.create(ref="WHATSAPP-1", channel_ref="whatsapp", status="new", total_q=1800, snapshot=born, data=data)


def _notice(order, template="order_received") -> Directive:
    notification.send(order, template)
    return Directive.objects.get(topic="notification.send")


def _runs(directive) -> dict:
    Directive.objects.filter(pk=directive.pk).update(available_at=timezone.now())
    directive.refresh_from_db()
    _process_directive(directive)
    directive.refresh_from_db()
    return directive.payload.get("notification_delivery") or {}


def _answers(talk, state="accepted", text="Pedido WHATSAPP-1 registrado. Total: R$ 18,00.") -> None:
    """O turno termina: a resposta foi ao canal, com este fim."""
    ConversationMessage.objects.create(conversation=talk, binding=talk.transport_bindings.get(), role="assistant", kind="reply",
                                       text=text, transport_state=state)
    Conversation.objects.filter(pk=talk.pk).update(claim_until=None)


@pytest.mark.parametrize("state", ["accepted", "delivered", "read"])
def test_what_the_conversation_said_is_not_said_again(talk, sent, state):
    notice = _notice(_order(talk))
    assert _runs(notice)["status"] == "waiting" and notice.status == "queued" and not sent        # a resposta ainda está saindo
    _answers(talk, state)
    assert _runs(notice).get("reason") == "told_in_conversation" and notice.status == "done" and not sent


def test_a_notice_born_after_the_answer_is_not_said_again(talk, sent):
    """O que o pedido dispara pode rodar depois que a resposta já saiu."""
    order = _order(talk)
    _answers(talk)
    assert _runs(_notice(order)).get("reason") == "told_in_conversation" and not sent


@pytest.mark.parametrize("state", ["unknown", "not_applied"])
def test_an_answer_that_may_not_have_arrived_lets_the_notice_go(talk, sent, state):
    notice = _notice(_order(talk))
    _runs(notice)
    _answers(talk, state)
    assert _runs(notice)["status"] == "accepted" and sent == ["order_received"]


def test_a_turn_that_fell_lets_the_notice_go(talk, sent):
    """A posse da conversa vence sozinha em 120 s; a régua de tentativas do aviso passa disso."""
    notice = _notice(_order(talk))
    assert _runs(notice)["status"] == "waiting"
    Conversation.objects.filter(pk=talk.pk).update(claim_until=timezone.now() - timedelta(seconds=1))
    assert _runs(notice)["status"] == "accepted" and sent == ["order_received"]
    assert sum(NotificationSendHandler.retry_delays_seconds[:-1]) > 120


def test_the_last_try_does_not_wait(talk, sent):
    """Quem não para de escrever mantém a conversa em turno, e o aviso que não teve resposta aceita não se perde."""
    notice = _notice(_order(talk))
    for _ in NotificationSendHandler.retry_delays_seconds:
        assert _runs(notice)["status"] == "waiting"
    assert _runs(notice)["status"] == "accepted" and sent == ["order_received"]


def test_what_the_conversation_cancelled_is_not_said_again(talk, sent):
    _answers(talk)        # a do registro, de antes: não vale pelo cancelamento
    Conversation.objects.filter(pk=talk.pk).update(claim_until=timezone.now() + timedelta(seconds=120))
    notice = _notice(_order(talk, cancelled_by="concierge"), "order_cancelled")
    assert _runs(notice)["status"] == "waiting"
    _answers(talk, text="Pronto, cancelei o pedido WHATSAPP-1, como você pediu.")
    assert _runs(notice).get("reason") == "told_in_conversation" and not sent


NO_CARD = "Pedido WHATSAPP-1 registrado. Total: R$ 18,00.\n\nO cartão não está disponível agora, e nada foi cobrado. Pague com Pix."


@pytest.mark.parametrize("state, reason, went", [
    ("accepted", "told_in_conversation", []), ("not_applied", None, ["payment_failed"]),
])
def test_the_charge_that_failed_with_the_order_is_told_by_its_receipt(talk, sent, state, reason, went):
    """A cobrança falha no registro, e o recibo, que sai logo depois, já diz isso e o que fazer."""
    notice = _notice(_order(talk), "payment_failed")
    assert _runs(notice).get("status") == "waiting" and not sent
    _answers(talk, state, NO_CARD)
    assert _runs(notice).get("reason") == reason and notice.status == "done" and sent == went


def test_the_charge_that_failed_after_the_receipt_goes_at_once(talk, sent):
    """O recibo de antes não sabia da falha, e a conversa de agora, que cita o pedido, pode ser sobre outra coisa."""
    order = _order(talk)
    _answers(talk)
    Conversation.objects.filter(pk=talk.pk).update(claim_until=timezone.now() + timedelta(seconds=120))
    notice = _notice(order, "payment_failed")
    _answers(talk, text="O pedido WHATSAPP-1 é para sábado.")
    assert _runs(notice).get("status") == "accepted" and sent == ["payment_failed"]


@pytest.mark.parametrize("template, data", [
    ("order_cancelled", {"cancelled_by": "operator"}),        # quem cancelou foi a loja: a conversa não sabe
    ("order_accepted", {}), ("order_ready_pickup", {}),
])
def test_what_the_conversation_does_not_say_goes_at_once(talk, sent, template, data):
    assert _runs(_notice(_order(talk, **data), template))["status"] == "accepted" and sent == [template]


def test_an_order_made_elsewhere_is_told_as_always(talk, sent):
    assert _runs(_notice(_order(None)))["status"] == "accepted" and sent == ["order_received"]
