"""Os dois prazos da conversa que está com a equipe (handoff); roda no ``maintenance_worker``.

Decisão do dono (24/11/2026, reafirmada em 30/11: "Não regrida!!!"): "X 10 min · Y 2 h
(no horário da loja)" (#3583, itens 2 e 3 da #3578). Os dois moram em
``ChannelConfig.confirmation`` e se editam no Admin, no canal da Concierge:

- ``concierge_handoff_escalate_minutes`` (X, 10): o cliente escreveu e ninguém da equipe
  pegou o cartão ``concierge_handoff`` no sino. O cartão continua lá, e o aviso vai também
  ao bolso do dono (``shop.services.concierge_handoff_alerts``, Web Push crítico). Um por
  espera.
- ``concierge_handoff_return_minutes`` (Y, 120): nenhuma atividade da equipe. A conversa
  volta sozinha à Concierge pelo mesmo caminho do "Devolver ao concierge" do Admin
  (``service.return_to_concierge``: zera ``concierge_handoff`` no provedor e só grava com o
  aceite), com o porquê na nota do histórico.

**Atividade da equipe** é o cartão reconhecido (Visto) ou resolvido por alguém: é o único
sinal que a casa registra, porque o que a equipe escreve no Live Chat do provedor não
chega aqui (D6; ``turn_framework.team_took_over`` usa o mesmo). Os dois prazos contam só
tempo de loja aberta (``business_calendar.next_operational_deadline``), e com a casa fechada
nada corre. Custo zero: nenhuma chamada de modelo.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)

#: O porquê da volta sozinha, na nota do histórico (``envelope["reason"]``).
RETURN_REASON = "team_inactive"


def deadlines(channel_ref: str) -> tuple[int, int]:
    """(aviso ao dono, volta à Concierge), em minutos de loja aberta."""
    from shopman.shop.config import ChannelConfig

    confirmation = ChannelConfig.for_channel(channel_ref).confirmation
    return int(confirmation.concierge_handoff_escalate_minutes), int(confirmation.concierge_handoff_return_minutes)


#: ``Conversation.flags["handoff_team_at"]``: o último Visto/resolução do cartão antes de ele reabrir.
TEAM_AT_FLAG = "handoff_team_at"


def _card_pk(conversation) -> int | None:
    from .service import ALERTS_FLAG

    card = ((conversation.flags or {}).get(ALERTS_FLAG) or {}).get("concierge_handoff")
    return int(card) if card else None


def _parse(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or ""))
    except ValueError:
        return None
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)


def remember_team_activity(conversation) -> None:
    """Guarda o Visto do cartão ANTES de a mensagem nova do cliente reabri-lo.

    Reaberto, o cartão perde o Visto (o acontecimento é novo), mas a equipe esteve lá: sem
    guardar, o prazo da volta à Concierge contaria do handoff e ignoraria quem atendeu.
    """
    from django.db import transaction

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.models import Conversation

    card = _card_pk(conversation)
    handled = alert_adapter.handled_at(card) if card else None
    if handled is None:
        return
    with transaction.atomic():
        locked = Conversation.objects.select_for_update().get(pk=conversation.pk)
        flags = dict(locked.flags or {})
        known = _parse(flags.get(TEAM_AT_FLAG))
        if known is not None and known >= handled:
            return
        flags[TEAM_AT_FLAG] = handled.isoformat()
        Conversation.objects.filter(pk=conversation.pk).update(flags=flags)
        conversation.flags = flags


def team_since(conversation) -> datetime | None:
    """Desde quando a equipe está sem atividade: o handoff, ou o último Visto/resolução do cartão depois dele."""
    from shopman.shop.adapters import alert as alert_adapter

    since = conversation.handoff_at
    card = _card_pk(conversation)
    moments = [_parse((conversation.flags or {}).get(TEAM_AT_FLAG)), alert_adapter.handled_at(card) if card else None]
    for moment in moments:
        if moment is not None and (since is None or moment > since):
            since = moment
    return since


def waiting_message(conversation, since: datetime):
    """A primeira mensagem do cliente depois da última atividade da equipe (``None``: ninguém espera)."""
    from shopman.shop.models import ConversationMessage

    return (
        conversation.messages.filter(kind=ConversationMessage.Kind.INBOUND, created_at__gt=since)
        .order_by("created_at", "pk")
        .first()
    )


def _due(minutes: int, *, start: datetime) -> datetime:
    from shopman.shop.services import business_calendar

    due, _state = business_calendar.next_operational_deadline(timeout=timedelta(minutes=minutes), now=start)
    return due


def _house_open(now: datetime) -> bool:
    from shopman.shop.services import business_calendar

    return business_calendar.current_business_state(now=now).is_open


def return_note(minutes: int) -> str:
    hours, rest = divmod(int(minutes), 60)
    span = f"{hours} h" if hours and not rest else (f"{hours} h {rest} min" if hours else f"{rest} min")
    return f"Voltou para o concierge: {span} sem atividade da equipe."


def sweep(*, now: datetime | None = None, limit: int = 200) -> dict[str, int]:
    """Os dois prazos de cada conversa com a equipe. Só com a casa aberta agora."""
    from shopman.shop.models import Conversation
    from shopman.shop.services import concierge_handoff_alerts

    from . import service

    now = now or timezone.now()
    counts = {"with_team": 0, "returned": 0, "return_refused": 0, "escalated": 0, "house_closed": 0}
    rows = list(
        Conversation.objects.filter(state=Conversation.State.HANDOFF, handoff_at__isnull=False).order_by("pk")[
            : max(1, int(limit))
        ]
    )
    counts["with_team"] = len(rows)
    if not rows:
        return counts
    if not _house_open(now):
        counts["house_closed"] = len(rows)
        return counts
    for conversation in rows:
        try:
            escalate, give_back = deadlines(conversation.channel_ref)
            since = team_since(conversation)
            if since is None:
                continue
            if now >= _due(give_back, start=since):
                if service.return_to_concierge(conversation, reason=RETURN_REASON, note=return_note(give_back)):
                    logger.info("concierge.handoff.returned_by_deadline conversation=%s", conversation.pk)
                    counts["returned"] += 1
                    continue
                # Sem o aceite do provedor (ou devolução desligada), a conversa segue com a equipe e o
                # cartão ``concierge_handoff_sync`` diz por quê. O aviso ao dono continua valendo.
                counts["return_refused"] += 1
            waiting = waiting_message(conversation, since)
            if waiting is None or concierge_handoff_alerts.already_sent(conversation.pk, waiting_message_pk=waiting.pk):
                continue
            if now >= _due(escalate, start=waiting.created_at):
                # No bolso fica um aviso só por conversa: o da espera nova substitui o de antes.
                concierge_handoff_alerts.resolve(conversation.pk, outcome_code="superseded_by_new_wait")
                created = concierge_handoff_alerts.notify_waiting(
                    conversation, waiting_message_pk=waiting.pk, minutes=escalate, since=waiting.created_at
                )
                if created:
                    counts["escalated"] += 1
        except Exception:
            logger.warning("concierge.handoff.sweep_failed conversation=%s", conversation.pk, exc_info=True)
    return counts
