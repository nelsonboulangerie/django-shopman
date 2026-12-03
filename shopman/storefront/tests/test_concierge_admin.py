"""Admin do concierge: contexto, vínculos e o único verbo de posse."""

from __future__ import annotations

import json

import pytest
from django.contrib.admin.sites import site as admin_site
from django.contrib.auth.models import User
from django.test import Client, RequestFactory
from django.urls import reverse

from shopman.shop.models import Conversation, ConversationBinding, ConversationMessage, Shop
from shopman.storefront.admin.concierge import ConversationAdmin, ConversationBindingInline, message_summary


@pytest.fixture
def admin_client(db):
    # Sem Shop o OnboardingMiddleware redireciona todo o Admin para criar a loja.
    Shop.objects.create(name="Test Shop", brand_name="Test", short_name="TS", primary_color="#C5A55A", default_ddd="43")
    User.objects.create_superuser("admin", "admin@test.com", "pass")
    client = Client()
    client.login(username="admin", password="pass")
    return client


@pytest.fixture
def conversation(db):
    conv = Conversation.objects.create(
        phone="+5543999990000",
        customer_name="Ana Souza",
        customer_ref="cust-ana",
    )
    whatsapp = ConversationBinding.objects.create(
        conversation=conv,
        provider="manychat",
        account="bakery-primary",
        transport_channel="whatsapp",
        subject="sub-123",
        connection_key="manychat-whatsapp-primary",
        status=ConversationBinding.Status.ACTIVE,
        identity_assurance="transport_subject",
    )
    ConversationBinding.objects.create(
        conversation=conv,
        provider="tiktok",
        account="bakery-social",
        transport_channel="direct_message",
        subject="user-987",
        connection_key="tiktok-dm-primary",
        status=ConversationBinding.Status.ACTIVE,
        identity_assurance="verified",
    )
    ConversationMessage.objects.create(
        conversation=conv,
        binding=whatsapp,
        role=ConversationMessage.Role.USER,
        kind=ConversationMessage.Kind.INBOUND,
        text="Quero dois croissants <b>agora</b>",
        content=[{"type": "text", "text": "Quero dois croissants <b>agora</b>"}],
        external_id="m1",
    )
    ConversationMessage.objects.create(
        conversation=conv,
        binding=whatsapp,
        role=ConversationMessage.Role.ASSISTANT,
        kind=ConversationMessage.Kind.TOOL_CALL,
        content=[{"type": "tool_use", "id": "t1", "name": "set_item", "input": {"sku": "CROISSANT", "qty": 2}}],
    )
    ConversationMessage.objects.create(
        conversation=conv,
        role=ConversationMessage.Role.USER,
        kind=ConversationMessage.Kind.TOOL_RESULT,
        content=[{"type": "tool_result", "tool_use_id": "t1", "content": "x" * 400}],
    )
    ConversationMessage.objects.create(
        conversation=conv,
        binding=whatsapp,
        role=ConversationMessage.Role.ASSISTANT,
        kind=ConversationMessage.Kind.REPLY,
        text="Dois croissants na sacola. Retira hoje ou amanhã?",
        content=[{"type": "text", "text": "Dois croissants na sacola. Retira hoje ou amanhã?"}],
        transport_state="accepted",
    )
    return conv


def test_changelist_renders(admin_client, conversation):
    response = admin_client.get(reverse("admin:shop_conversation_changelist"))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Ana Souza" in html
    assert "+5543999990000" in html


def test_change_page_renders_transcript(admin_client, conversation):
    response = admin_client.get(reverse("admin:shop_conversation_change", args=[conversation.pk]))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Quero dois croissants" in html
    assert "Dois croissants na sacola" in html
    # Texto do cliente nunca vira HTML: escapado, não marcado seguro.
    assert "<b>agora</b>" not in html
    assert "&lt;b&gt;agora&lt;/b&gt;" in html
    # Chamada de ferramenta resumida em uma linha: nome + input.
    assert "set_item(" in html
    assert "&quot;sku&quot;" in html or '"sku"' in html
    # Os endereços são opacos e a tela não depende de enum fechado de canal.
    assert "manychat" in html
    assert "whatsapp" in html
    assert "tiktok" in html
    assert "direct_message" in html
    assert "user-987" in html


def test_message_summary_clips_tool_result(conversation):
    result = conversation.messages.get(kind=ConversationMessage.Kind.TOOL_RESULT)
    summary = message_summary(result)
    assert len(summary) <= 200
    call = conversation.messages.get(kind=ConversationMessage.Kind.TOOL_CALL)
    assert json.loads(message_summary(call).removeprefix("set_item(").removesuffix(")")) == {
        "sku": "CROISSANT",
        "qty": 2,
    }


def test_return_to_concierge_action_flips_handoff(admin_client, conversation, monkeypatch, settings):
    settings.SHOPMAN_CONCIERGE = {"human_return_enabled": True}
    calls: list[int] = []

    def return_to_concierge(candidate):
        calls.append(candidate.pk)
        Conversation.objects.filter(pk=candidate.pk).update(
            state=Conversation.State.ACTIVE,
            handoff_reason="",
        )
        return True

    monkeypatch.setattr(
        "shopman.storefront.concierge.service.return_to_concierge",
        return_to_concierge,
    )
    conversation.state = Conversation.State.HANDOFF
    conversation.handoff_reason = "pediu uma pessoa"
    conversation.save()
    active = Conversation.objects.create(phone="+5543999990001")

    response = admin_client.post(
        reverse("admin:shop_conversation_changelist"),
        {"action": "return_to_concierge_selected", "_selected_action": [conversation.pk, active.pk]},
        follow=True,
    )
    assert response.status_code == 200
    conversation.refresh_from_db()
    assert conversation.state == Conversation.State.ACTIVE
    assert conversation.handoff_reason == ""
    assert calls == [conversation.pk]
    html = response.content.decode()
    assert "1 conversa(s) devolvida(s)" in html
    assert "1 conversa(s) ignorada(s)" in html


def test_admin_is_read_only(db):
    model_admin = ConversationAdmin(Conversation, admin_site)
    request = RequestFactory().get("/")
    request.user = User.objects.create_superuser("root", "root@test.com", "pass")
    assert model_admin.has_add_permission(request) is False
    assert model_admin.has_delete_permission(request) is False
    assert model_admin.has_change_permission(request) is False
    assert model_admin.has_view_permission(request) is True


def test_conversation_message_has_no_own_admin():
    assert ConversationMessage not in admin_site._registry


def test_view_permission_does_not_grant_return(db, settings):
    settings.SHOPMAN_CONCIERGE = {"human_return_enabled": True}
    from django.contrib.auth.models import Permission

    user = User.objects.create_user("viewer", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="view_conversation"))
    request = RequestFactory().get("/")
    request.user = user
    model_admin = ConversationAdmin(Conversation, admin_site)
    binding_inline = ConversationBindingInline(Conversation, admin_site)
    assert model_admin.has_view_permission(request)
    assert binding_inline.has_view_permission(request)
    assert not model_admin.has_return_to_bot_permission(request)


def test_sidebar_names_the_logical_conversation(db):
    from shopman.backstage.admin.navigation import get_sidebar_navigation

    request = RequestFactory().get("/")
    request.user = User.objects.create_superuser("sidebar", "sidebar@test.com", "pass")
    labels = [item["title"] for group in get_sidebar_navigation(request) for item in group["items"]]
    assert "Conversas do concierge" in labels
    assert "Conversas do WhatsApp" not in labels


def test_the_transcript_says_who_read_each_message(admin_client, conversation):
    """02/12/2026: medir sem console quem leu cada fala do cliente (a IA ou a regra local da queda)."""
    by_ai = conversation.messages.get(kind=ConversationMessage.Kind.INBOUND)
    by_ai.envelope = {"reader": {"path": "ia", "gate": "", "acts": [
        {"act": "ask_item", "fields": {"mention": "folhado de maçã", "quantity": None}}],
        "moves": ["inform_availability"], "fallbacks": [], "templates": []}}
    by_ai.save(update_fields=["envelope"])
    ConversationMessage.objects.create(
        conversation=conversation,
        binding=by_ai.binding,
        role=ConversationMessage.Role.USER,
        kind=ConversationMessage.Kind.INBOUND,
        text="chausson",
        content=[{"type": "text", "text": "chausson"}],
        external_id="m2",
        envelope={"correlation_ref": "inbound_sweep", "reader": {
            "path": "regra_local:sem_conexao", "acts": [{"act": "unknown", "fields": {}}],
            "moves": ["ask_clarification"], "fallbacks": ["conference:unverified_single_reading"]}},
    )

    html = admin_client.get(reverse("admin:shop_conversation_change", args=[conversation.pk])).content.decode()

    assert "Leitura: IA" in html
    assert "ask_item(mention=folhado de maçã)" in html
    assert "respondeu com: inform_availability" in html
    assert "Leitura: regra local · sem conexão com a IA" in html
    assert "quedas: conference:unverified_single_reading" in html
    assert "Reentregue pela varredura" in html
