"""Cliente esperando a equipe no WhatsApp chega ao bolso do dono (#3583).

A conversa da Concierge foi para a equipe (handoff), o cliente escreveu, e em
``ChannelConfig.confirmation.concierge_handoff_escalate_minutes`` minutos de loja
aberta (10, dono, 24/11/2026) ninguém da equipe pegou o cartão ``concierge_handoff``
no sino. O cartão continua lá; o aviso sobe de nível e vai também ao bolso de quem
cobra a equipe: um alerta pessoal crítico (Web Push com ``Urgency: high``, pela mesma
via dos outros, ``user_notifications``) para cada superusuário ativo (o dono).

Um aviso por espera: a versão de origem é a primeira mensagem do cliente depois da
última atividade da equipe. O aviso some quando a causa acaba: a conversa saiu da
equipe (voltou à Concierge), ou alguém reconheceu ou resolveu o cartão depois daquela
mensagem. Quem decide o prazo é ``concierge.handoff_deadlines``; aqui mora só o aviso.

Categoria ``order`` (o cartão é do Gestor de pedidos): o corpo vai vazio no Web Push,
então o TÍTULO diz tudo.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

CONCIERGE_HANDOFF_WAITING = "concierge_handoff_waiting"
CONDITIONS = (CONCIERGE_HANDOFF_WAITING,)
OWNER_ROLE = "owner"
#: O cartão do handoff no sino (``Conversation.flags["alerts"]``, ``concierge.service.ALERTS_FLAG``).
CARD_TYPE = "concierge_handoff"


def source_ref(conversation_pk: int) -> str:
    return f"conversation:{int(conversation_pk)}"


def conversation_pk_from_source(value: str) -> int | None:
    head, separator, raw = str(value or "").partition(":")
    if head != "conversation" or not separator or not raw.isdigit():
        return None
    return int(raw) or None


def deep_link(value: str) -> str:
    """O Gestor de pedidos: o cartão do handoff fica no topo, com "Responder no Live Chat"."""
    return "/" if conversation_pk_from_source(value) else ""


def already_sent(conversation_pk: int, *, waiting_message_pk: int) -> bool:
    """Esta espera já foi avisada (aberta, vista ou já resolvida): um aviso por espera."""
    from shopman.shop.models import UserNotification

    return UserNotification.objects.filter(
        source_condition=CONCIERGE_HANDOFF_WAITING,
        source_ref=source_ref(conversation_pk),
        source_version=int(waiting_message_pk),
    ).exists()


def notify_waiting(conversation, *, waiting_message_pk: int, minutes: int, since) -> int:
    """Avisa o dono de que o cliente espera a equipe. Devolve quantos avisos nasceram."""
    from django.contrib.auth import get_user_model
    from shopman.utils.formatting import format_clock

    from shopman.shop.models import NotificationCategory, NotificationSeverity
    from shopman.shop.services.user_notifications import create_condition_alert

    who = _first_name(conversation)
    clock = format_clock(since)
    title = f"WhatsApp: {who} espera a equipe há {int(minutes)} min"
    message = (
        f"{who} escreveu às {clock} numa conversa com a equipe, e ninguém pegou o aviso no Gestor. "
        "Responda pelo Live Chat ou devolva à Concierge."
    )
    owners = get_user_model().objects.filter(is_active=True, is_superuser=True).order_by("pk")
    created = 0
    for owner in owners.iterator():
        result = create_condition_alert(
            user=owner,
            category=NotificationCategory.ORDER,
            title=title,
            message=message,
            source_condition=CONCIERGE_HANDOFF_WAITING,
            source_ref=source_ref(conversation.pk),
            source_version=int(waiting_message_pk),
            action_data={"conversation_id": int(conversation.pk)},
            severity=NotificationSeverity.CRITICAL,
            owner_role=OWNER_ROLE,
        )
        created += int(result.created)
    return created


def resolve(conversation_pk: int, *, outcome_code: str) -> int:
    """A causa acabou: os avisos abertos desta conversa somem. Barato quando não há nenhum."""
    from shopman.shop.models import NotificationLifecycle
    from shopman.shop.services.user_notifications import reconcile_condition

    return reconcile_condition(
        source_condition=CONCIERGE_HANDOFF_WAITING,
        source_ref=source_ref(conversation_pk),
        state=NotificationLifecycle.RESOLVED,
        outcome_code=outcome_code,
    )


def reconcile(source_condition: str, value: str) -> int:
    """Rede de recuperação (``reconcile_user_notifications``): fecha o aviso cuja causa acabou."""
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.models import Conversation, ConversationMessage, NotificationLifecycle
    from shopman.shop.services.user_notifications import reconcile_condition

    pk = conversation_pk_from_source(value)
    conversation = Conversation.objects.filter(pk=pk).first() if pk else None
    if conversation is None:
        return reconcile_condition(
            source_condition=source_condition,
            source_ref=value,
            state=NotificationLifecycle.EXPIRED,
            outcome_code="conversation_missing",
        )
    if conversation.state != Conversation.State.HANDOFF:
        return resolve(conversation.pk, outcome_code="conversation_left_team")
    card = ((conversation.flags or {}).get("alerts") or {}).get(CARD_TYPE)
    newest = (
        ConversationMessage.objects.filter(conversation=conversation, kind=ConversationMessage.Kind.INBOUND)
        .order_by("-pk")
        .values_list("created_at", flat=True)
        .first()
    )
    if card and newest and alert_adapter.handled_since(int(card), newest):
        return resolve(conversation.pk, outcome_code="team_took_the_card")
    return 0


def _first_name(conversation) -> str:
    name = " ".join(str(getattr(conversation, "customer_name", "") or "").split())
    return name.split(" ", 1)[0] if name else "Cliente"
