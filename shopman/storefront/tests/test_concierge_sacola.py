# ruff: noqa: F401, F811
"""A sacola na conversa (WP-12): quem é o cliente que chega pelo ManyChat.

Ingresso "pelo menos uma vez" (o do ManyChat), com a autoridade de sacola do WP-11. A identidade
vem do provedor pelo assinante, nunca do perfil do corpo, antes do motor. O turno é o do motor (O7),
com as três chaves de classe da loja ligadas.
"""

from __future__ import annotations

import hashlib

import pytest
from shopman.orderman.models import Session

from shopman.shop.models import Conversation, Shop
from shopman.shop.models import ConversationMessage as Message
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (
    CONCIERGE_SETTINGS,
    _binding,
    _create_inbound,
    _listed,
    conversation,
    customer,
    outbox,
    surface,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def menu(surface, settings):
    settings.SHOPMAN_CONCIERGE = CONCIERGE_SETTINGS
    shop = Shop.load()
    shop.conversational_live_inform = shop.conversational_live_handoff = shop.conversational_live_order = True
    shop.save()
    _listed("CROISSANT", "Croissant", description="Folhado amanteigado", stock="50")
    _listed("CROISSANT-AMD", "Croissant de Amêndoas", description="Com creme de amêndoas", stock="50")
    _listed("PAIN-CHOCO", "Pain au Chocolat", description="Folhado com chocolate", stock="50")
    _listed("BRIOCHE", "Brioche", description="Pão doce amanteigado", stock="0")
    from shopman.offerman.models import ListingItem

    ListingItem.objects.filter(product__sku="BRIOCHE").update(is_sellable=False)  # fora de venda


def _turn(conversation, text):  # noqa: F811
    """Um turno inteiro pelo motor, pelo ingresso sem identificador de mensagem (o do ManyChat)."""
    message = _create_inbound(conversation, text, f"sacola-{Message.objects.count()}")
    # O ingresso real carimba o hash do corpo (sha256, sem espaço); o do dublê leva o texto.
    envelope = {**message.envelope, "input_assurance": "at_least_once", "event_identity_assurance": "unavailable",
                "payload_hash": hashlib.sha256(text.encode()).hexdigest()}
    envelope.pop("event_id", None)
    Message.objects.filter(pk=message.pk).update(envelope=envelope)
    Conversation.objects.filter(pk=conversation.pk).update(claim_until=None)
    service.run_turn(conversation.pk, _binding(conversation).pk)
    return Message.objects.filter(conversation=conversation, kind="reply").order_by("-pk").values_list("text", flat=True).first() or ""


def _cart(conversation) -> dict[str, int]:  # noqa: F811
    conversation.refresh_from_db()
    session = Session.objects.filter(session_key=conversation.session_key).first()
    return {item["sku"]: int(item["qty"]) for item in (session.items if session else [])}


def test_a_manychat_customer_is_identified_by_the_subscriber(conversation, outbox, menu, customer, monkeypatch):
    """Ingresso sem identificador (ManyChat): a identidade vem do provedor pelo assinante,
    nunca do perfil do corpo, antes do motor (o vínculo verificado do ADR-050)."""
    from shopman.shop.models import ConversationBinding
    from shopman.storefront.concierge import transport
    from shopman.storefront.concierge.contracts import IdentityResolution

    ConversationBinding.objects.filter(conversation=conversation).update(identity_assurance="transport_subject")
    Conversation.objects.filter(pk=conversation.pk).update(customer_ref="", phone="", customer_name="")
    seen = []

    def identity_for(binding, profile=None):
        seen.append(dict(profile or {}))
        return IdentityResolution(customer_uuid=customer.uuid, assurance="verified_customer",
                                  phone=customer.phone, name=customer.name)

    monkeypatch.setattr(transport, "identity_for", identity_for)

    _turn(conversation, "quero 2 croissant")

    assert seen == [{}], "o perfil do corpo não entra na identificação"
    assert ConversationBinding.objects.get(conversation=conversation).identity_assurance == "verified_customer"
    conversation.refresh_from_db()
    assert conversation.customer_ref == customer.ref
