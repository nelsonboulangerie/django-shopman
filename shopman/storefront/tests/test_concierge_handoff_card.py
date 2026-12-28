"""Todo handoff abre aviso (dono, 20/11/2026; caso real de 19/11, 22h16Z).

"com quem eu falo?" foi para a equipe e NENHUM aviso nasceu: o cartão de antes da mesma
conversa ainda estava aberto (visto), e o debounce por texto calou o novo. Agora:

- um cartão aberto por conversa e tipo; todo handoff novo o traz de volta (mensagem nova,
  sem o Visto) ou abre outro;
- cor de erro, no topo do Gestor, com o botão "Abrir conversa";
- voltou à Concierge, o cartão sai.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from django.urls import reverse

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Conversation
from shopman.storefront.concierge import service
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    CONCIERGE_SETTINGS,
    _binding,
    _receive,
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_concierge_verification import gestor  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


def _cards():
    return OperatorAlert.objects.filter(type="concierge_handoff").order_by("pk")


def _to_team(conversation, text, event_id):  # noqa: F811
    Conversation.objects.filter(pk=conversation.pk).update(state=Conversation.State.ACTIVE, claim_until=None)
    _receive(conversation, text, event_id)
    return service.run_turn(conversation.pk, _binding(conversation).pk)


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_every_handoff_brings_the_card_back_even_after_it_was_seen(conversation, outbox):  # noqa: F811
    first = _to_team(conversation, "quero falar com um atendente", "h1")
    assert first.handoff
    [card] = _cards()
    assert card.severity == "error" and card.resolved_at is None
    card.acknowledged = True
    card.save(update_fields=["acknowledged"])

    # A conversa voltou e foi para a equipe de novo, como às 22h16Z: o aviso volta.
    second = _to_team(conversation, "quero falar com uma pessoa da equipe", "h2")

    assert second.handoff
    open_cards = list(_cards().filter(resolved_at__isnull=True))
    assert len(open_cards) == 1
    card = open_cards[0]
    assert card.acknowledged is False  # o Visto de antes não vale para o acontecimento novo
    assert "/admin/" not in card.message and "Dedupe" not in card.message


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_a_resolved_card_does_not_silence_the_next_handoff(conversation, outbox):  # noqa: F811
    _to_team(conversation, "quero falar com um atendente", "h3")
    _cards().update(resolved_at=OperatorAlert.objects.first().created_at)

    _to_team(conversation, "quero falar com uma pessoa, por favor", "h4")

    assert _cards().filter(resolved_at__isnull=True).count() == 1


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_the_card_has_the_button_that_opens_the_conversation_and_asks_for_the_top(conversation, outbox, settings):  # noqa: F811
    from shopman.backstage.projections.alerts import build_operator_alerts_projection
    from shopman.backstage.services import alerts as alert_service

    settings.SHOPMAN_ADMIN_HOST = "admin.exemplo.com.br"
    _to_team(conversation, "quero falar com um atendente", "h5")

    rows = build_operator_alerts_projection(
        alerts=list(_cards()), counts=alert_service.active_counts(scope="orders"), surface="orders"
    ).alerts
    [row] = rows
    assert row.on_screen is True and row.severity == "error"
    [action] = [a for a in row.actions if a.kind == "open_alert_context"]
    path = reverse("admin:shop_conversation_change", args=[conversation.pk])
    assert (action.label, action.href) == ("Abrir conversa", f"https://admin.exemplo.com.br{path}")


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_back_to_the_concierge_the_card_goes_away(conversation, outbox):  # noqa: F811
    _to_team(conversation, "quero falar com um atendente", "h6")
    assert _cards().filter(resolved_at__isnull=True).count() == 1

    assert service.return_to_concierge(conversation) is True

    assert _cards().filter(resolved_at__isnull=True).count() == 0


def _actions(conversation):  # noqa: F811
    from shopman.backstage.projections.alerts import build_operator_alerts_projection
    from shopman.backstage.services import alerts as alert_service

    [row] = build_operator_alerts_projection(
        alerts=list(_cards()), counts=alert_service.active_counts(scope="orders"), surface="orders"
    ).alerts
    return [(a.label, a.href) for a in row.actions if a.kind == "open_alert_context"]


def _live_chat_account(value):
    from shopman.shop.models import Shop

    shop = Shop.load()
    shop.integrations = {**(shop.integrations or {}), "manychat": {"live_chat_account": value}}
    shop.save(update_fields=["integrations"])


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_with_the_manychat_account_the_live_chat_is_the_main_button(conversation, outbox, settings):  # noqa: F811
    settings.SHOPMAN_ADMIN_HOST = "admin.exemplo.com.br"
    from shopman.shop.models import ConversationBinding

    _live_chat_account("fb486126")
    _to_team(conversation, "quero falar com um atendente", "h7")
    ConversationBinding.objects.filter(conversation=conversation).update(provider="manychat")

    subject = _binding(conversation).subject
    path = reverse("admin:shop_conversation_change", args=[conversation.pk])
    assert _actions(conversation) == [
        ("Responder no Live Chat", f"https://app.manychat.com/fb486126/chat/{subject}"),
        ("Abrir conversa", f"https://admin.exemplo.com.br{path}"),
    ]


@pytest.mark.parametrize("account", ["", "fb 486126", "../admin", None])
@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_without_a_valid_account_only_the_conversation_button(conversation, outbox, settings, account):  # noqa: F811
    settings.SHOPMAN_ADMIN_HOST = "admin.exemplo.com.br"
    _live_chat_account(account)
    from shopman.shop.models import ConversationBinding

    _to_team(conversation, "quero falar com um atendente", f"h8-{account}")
    ConversationBinding.objects.filter(conversation=conversation).update(provider="manychat")

    assert [label for label, _href in _actions(conversation)] == ["Abrir conversa"]


def test_the_integrations_admin_saves_the_manychat_account(surface, admin_client):  # noqa: F811
    from shopman.shop.models import Shop

    shop = Shop.load()
    url = reverse("admin:shop_shopintegrations_change", args=[shop.pk])
    page = admin_client.get(url)
    assert page.status_code == 200
    assert "Conta do ManyChat (Live Chat)" in page.content.decode()


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_the_card_says_who_and_what_she_wrote_and_nothing_else(conversation, outbox, monkeypatch):  # noqa: F811
    """Coordenação, 20/11/2026: título "Ana pediu para falar com alguém da equipe"; corpo só
    com o que ela escreveu, entre aspas, e há quanto tempo. Nada de "urgência: agora",
    "Cliente: Ana" ou "Responda pelo Live Chat"."""
    from shopman.backstage.projections.alerts import build_operator_alerts_projection
    from shopman.backstage.services import alerts as alert_service
    from shopman.shop.models import Shop
    from shopman.storefront.concierge import turn_run

    asks = '{"actions": [{"do": "call_person", "reason": "pediu uma pessoa"}], "enough": true}'
    monkeypatch.setattr(turn_run.Mind, "__call__", lambda mind, request: asks)
    shop = Shop.load()
    shop.conversational_live_inform = shop.conversational_live_handoff = shop.conversational_live_order = True
    shop.save()
    _to_team(conversation, "Quero falar com um humano", "h9")

    [row] = build_operator_alerts_projection(
        alerts=list(_cards()), counts=alert_service.active_counts(scope="orders"), surface="orders"
    ).alerts
    assert row.subject == "Ana pediu para falar com alguém da equipe"
    assert row.message.replace("\u00a0", " ") in {
        "“Quero falar com um humano” · agora há pouco", "“Quero falar com um humano” · há 1 min",
    }
    for noise in ("urgência", "Cliente:", "Responda pelo", "Live Chat"):
        assert noise not in row.message


def test_after_the_verification_deadline_the_title_says_since_when(conversation):  # noqa: F811
    from datetime import datetime

    from shopman.utils.formatting import format_clock

    from shopman.backstage.projections.alerts import handoff_cards

    opened = "2026-11-20T17:22:00+00:00"
    card = OperatorAlert.objects.create(type="concierge_handoff", severity="error", message="“tem estacionamento?”")
    Conversation.objects.filter(pk=conversation.pk).update(flags={
        "alerts": {"concierge_handoff": card.pk},
        "triage": {"intent": "human", "escalated_by": "verification_timeout"},
        "verification": {"opened_at": opened},
    })

    clock = format_clock(datetime.fromisoformat(opened))
    assert handoff_cards([card.pk])[card.pk]["subject"] == f"Ana espera a resposta da equipe desde {clock}"


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_a_message_during_the_handoff_brings_the_seen_card_back(conversation, outbox):  # noqa: F811
    """#3578, medido no ar em 24/11: a conversa ficou com a equipe, o cliente escreveu, e o cartão já tinha sido
    visto. A mensagem nova o traz de volta sem o Visto, com a fala do cliente."""
    _to_team(conversation, "quero falar com um atendente", "h7")
    _cards().update(acknowledged=True)

    _receive(conversation, "Boa tarde, ainda estão aí?", "h8")  # com a conversa na equipe

    [card] = _cards().filter(resolved_at__isnull=True)
    assert card.acknowledged is False and "ainda estão aí" in card.message


@override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True})
def test_the_card_gives_the_conversation_back_to_the_concierge_from_the_bell(conversation, outbox, client, gestor):  # noqa: F811
    """#3578: o cartão do handoff tem "Devolver à Concierge"; o gesto é a mesma devolução do Admin, e o cartão sai."""
    from shopman.backstage.projections.alerts import build_operator_alerts_projection
    from shopman.backstage.services import alerts as alert_service

    _to_team(conversation, "quero falar com um atendente", "h9")
    [row] = build_operator_alerts_projection(
        alerts=list(_cards()), counts=alert_service.active_counts(scope="orders"), surface="orders"
    ).alerts
    [give_back] = [a for a in row.actions if a.kind == "give_back_to_concierge"]
    assert (give_back.label, give_back.method, give_back.source_alert_effect) == (
        "Devolver à Concierge", "POST", "resolves")
    # Com confirmação (dono, 24/11): o Gestor pergunta antes; a resposta do servidor diz isso.
    assert give_back.confirmation.required is True
    assert give_back.confirmation.title == "A equipe terminou com este cliente?"
    client.force_login(gestor)

    response = client.post(give_back.href)

    assert response.status_code == 200 and response.json()["ok"] is True
    conversation.refresh_from_db()
    assert conversation.state == Conversation.State.ACTIVE
    assert _cards().filter(resolved_at__isnull=True).count() == 0
    # Já devolvida: o cartão fechou, e o gesto não vale de novo.
    assert client.post(give_back.href).status_code == 404


def test_without_the_orders_audience_the_card_cannot_give_back(conversation, outbox, client):  # noqa: F811
    from django.contrib.auth.models import User

    with override_settings(SHOPMAN_CONCIERGE={**CONCIERGE_SETTINGS, "human_return_enabled": True}):
        _to_team(conversation, "quero falar com um atendente", "h10")
    [card] = _cards()
    client.force_login(User.objects.create_user("sem-pedidos-handoff", password="pw", is_staff=True))

    assert client.post(f"/api/v1/backstage/alerts/{card.pk}/concierge-handoff/give-back/").status_code == 403
    conversation.refresh_from_db()
    assert conversation.state == Conversation.State.HANDOFF
