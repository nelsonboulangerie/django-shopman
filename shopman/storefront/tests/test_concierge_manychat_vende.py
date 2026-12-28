# ruff: noqa: F401, F811
"""A venda inteira pela entrada real do ManyChat, que não manda identificador da mensagem (DEV-2026-1793, ADR-050).

Os testes de venda usavam mensagem com identificador verificado. Pela entrada de verdade, "quero 2 pão francês" ouvia
"Isso eu não consigo fazer por aqui". Aqui cada fala entra pelo webhook, com o corpo que o ManyChat manda.
"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Order, Session
from shopman.payman.models import PaymentIntent

from shopman.shop.models import ConversationBinding, ConversationMessage, Shop
from shopman.shop.tests.test_conversational_execute_postgres import world
from shopman.storefront.concierge import service, transport
from shopman.storefront.concierge.contracts import HandoffOutcome, SendOutcome
from shopman.storefront.tests.test_concierge_engine import _binding, conversation, customer, outbox, surface
from shopman.storefront.tests.test_concierge_muda_de_ideia import _AI, CLOSING, _cart, _pay, _units
from shopman.storefront.tests.test_concierge_troca_no_turno import order_on_air
from shopman.storefront.tests.test_concierge_webhook import CONFIG, CONNECTION_KEY, KEY

pytestmark = pytest.mark.django_db(transaction=True)

SUBSCRIBER = "4685528796186498"
YES = ("sim", {"act": "affirm"})
SALE = (("quero 2 pão francês", _cart(2, "add")), *CLOSING, ("pix", _pay("pix")))


@pytest.fixture
def manychat(order_on_air, settings, monkeypatch):
    from shopman.storefront.concierge import model_reader, profile

    shop = Shop.load()
    for field in profile.SWITCH_FIELD.values():
        setattr(shop, field, True)
    shop.save()
    config = deepcopy(CONFIG)
    config["channel_ref"] = "whatsapp"
    config["connections"][CONNECTION_KEY]["options"]["allowed_subjects"] = [SUBSCRIBER]
    settings.SHOPMAN_CONCIERGE = config
    ConversationBinding.objects.filter(conversation=order_on_air).update(
        provider="manychat", account="mc-account", transport_channel="whatsapp", subject=SUBSCRIBER,
        connection_key=CONNECTION_KEY)
    sent, adapter = [], transport.ManyChatWhatsAppAdapter
    monkeypatch.setattr(adapter, "send_text", lambda self, subject, text, *a, **k: (
        sent.append(text), SendOutcome("accepted", "accepted", f"mc:{len(sent)}"))[1])
    monkeypatch.setattr(adapter, "set_handoff", lambda self, *a, **k: HandoffOutcome("accepted", "accepted", "mc"))
    real = type(model_reader.NiceReader())

    class _Chat:
        def __init__(self):
            self.sent = sent

        def post(self, text):
            body = {"subscriber_id": SUBSCRIBER, "text": text, "first_name": "Ana", "last_name": "",
                    "provider_timestamp": timezone.localtime().strftime("%Y-%m-%d %H:%M:%S.%f")}
            response = Client().post(reverse("concierge:connection-events", args=[CONNECTION_KEY]),
                                     data=json.dumps(body), content_type="application/json", HTTP_X_API_KEY=KEY)
            assert response.status_code == 200, response.content

        def turn(self, act):
            monkeypatch.setattr(model_reader, "NiceReader", lambda: real(client=_AI(act), model="m", gate=lambda t: ""))
            service.run_turn(order_on_air.pk, _binding(order_on_air).pk)
            return sent[-1] if sent else ""

        def say(self, text, act):
            self.post(text)
            return self.turn(act)

    return _Chat()


def _sell(chat):
    for step in SALE:
        said = chat.say(*step)
        assert "não consigo" not in said, (step[0], said)
    return said


def test_the_whole_sale_through_the_real_manychat_body(manychat):
    assert "Posso registrar?" in _sell(manychat)
    manychat.say(*YES)
    order = Order.objects.get()
    assert [(item.sku, int(item.qty)) for item in order.items.all()] == [("PAO-FRANCES", 2)]
    envelopes = [message.envelope for message in ConversationMessage.objects.filter(kind="inbound")]
    assert {e["event_identity_assurance"] for e in envelopes} == {"unavailable"} and not any(e["event_id"] for e in envelopes)


def test_the_same_phrase_resent_in_the_window_counts_once(manychat):
    """ADR-050, §1: no lote sem resposta, a mesma frase seguida vale um comando."""
    manychat.say("quero 1 pão francês", _cart(1, "add"))
    manychat.post("mais 1")
    manychat.post("mais 1")
    manychat.turn(_cart(1, "add"))
    manychat.turn(_cart(1, "add"))
    assert _units() == 2


def test_the_phrase_said_again_is_read_again(manychat):
    """A frase repetida tinha o registro da primeira: o motor caía, e a conversa ia para a equipe."""
    for _ in range(2):
        manychat.say("quero mais 1 pão francês", _cart(1, "add"))
    assert _units() == 2


def test_the_phrase_resent_while_the_cart_changes_counts_once(manychat, monkeypatch):
    from shopman.shop.conversational.commerce_execute import ShopmanCommerceExecute

    manychat.say("quero 1 pão francês", _cart(1, "add"))
    execute, resent = ShopmanCommerceExecute.execute, []

    def change(self, *args):
        done = execute(self, *args)
        if not resent:
            resent.append(manychat.post("mais 1"))
        return done

    monkeypatch.setattr(ShopmanCommerceExecute, "execute", change)
    manychat.say("mais 1", _cart(1, "add"))
    manychat.turn(_cart(1, "add"))
    assert _units() == 2


def test_what_was_answered_is_not_read_again_when_the_next_message_arrives(manychat, monkeypatch):
    """A próxima mensagem chega logo depois do envio: a resposta que já saiu não se repete."""
    send, arrived, read = transport.ManyChatWhatsAppAdapter.send_text, [], []

    def send_then_arrive(self, *args, **kwargs):
        done = send(self, *args, **kwargs)
        if not arrived:
            arrived.append(manychat.post("obrigada"))
        return done

    def reading(request):
        read.append(request["messages"][0]["content"])
        return {"act": "ask_product", "product": "pão francês"}

    monkeypatch.setattr(transport.ManyChatWhatsAppAdapter, "send_text", send_then_arrive)
    manychat.say("tem pão francês?", reading)
    manychat.turn(reading)
    assert arrived and sum("tem pão francês?" in heard for heard in read) == 1


@pytest.mark.parametrize("when", ["junto", "depois"])
def test_the_yes_twice_is_one_order_and_one_charge(manychat, when):
    _sell(manychat)
    manychat.post("sim")
    if when == "junto":
        manychat.post("sim")
    manychat.turn(YES[1])
    manychat.say(*YES)
    assert Order.objects.count() == 1 and PaymentIntent.objects.count() <= 1


@pytest.mark.parametrize(("said", "act"), [
    ("cancela o pedido", {"act": "cancel_order"}), ("faz um desconto?", {"act": "ask_discount"}),
    ("põe mais 1 pão francês no pedido", {"act": "add_to_order", "product": "pão francês", "qty": 1}),
], ids=["cancelar", "desconto", "mudar"])
def test_what_the_decision_does_not_name_still_needs_the_full_authority(manychat, said, act):
    _sell(manychat)
    manychat.say(*YES)
    order = Order.objects.get()
    before = (order.status, order.total_q)
    manychat.say(said, act)
    manychat.say(*YES)
    order.refresh_from_db()
    assert (order.status, order.total_q) == before and Order.objects.count() == 1


def test_the_effect_levels_are_the_ones_the_decision_names():
    from shopman.storefront.concierge import effect_site

    assert hasattr(effect_site, "CART_LEVEL_ACTIONS")
    assert set(effect_site.ACTIONS) - effect_site.CART_LEVEL_ACTIONS - effect_site.PASSAGE_ACTIONS == {
        "grant_discount", "cancel_order", "amend_order", "repay_order", "repeat_order"}


def test_the_read_only_switch_still_stops_the_cart(manychat, settings):
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "read_only": True}
    manychat.say("quero 2 pão francês", _cart(2, "add"))
    assert not Session.objects.exists()
