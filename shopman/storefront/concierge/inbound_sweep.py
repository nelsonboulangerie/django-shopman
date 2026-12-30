"""Reentrega do que o ManyChat recebeu e não chegou aqui (#2943).

O External Request do ManyChat não reenvia quando a nossa ponta falha: medido em
21/11/2026, o "oi" do dono chegou ao ManyChat às 02h54Z, o container do ``web-operator``
reiniciou na mesma hora (sem deploy), e a mensagem se perdeu em silêncio. Esta varredura
pergunta ao ManyChat (``getInfo`` do assinante) pela última entrada de quem conversa com a
Concierge e reingere o que for mais novo que o nosso ``last_inbound_at``.

Limites (coordenação, 21/11/2026):

- só vínculo ManyChat ativo, de conversa com a Concierge (a que está com a equipe vai ao
  Live Chat por desenho, e reingerir dispararia o aviso de "escreveu de novo") e liberada;
- só entrada dentro da janela de 24 horas do WhatsApp (fora dela não há o que responder);
- no máximo ``MAX_PER_ROUND`` contatos por rodada, os conferidos há mais tempo primeiro,
  para não martelar a API do ManyChat;
- só o que **continua** faltando na rodada seguinte: o ManyChat guarda a fala antes de chamar o
  webhook, e a rodada que cai no meio reingeria uma fala a caminho, com a desculpa da demora sem
  demora nenhuma (teste do dono, 02/12/2026);
- nunca o que o cliente disse à equipe: depois da devolução (``returned_at``), a última fala do
  ManyChat é do Live Chat, que a equipe leu e respondeu (N19);
- **idempotente**: a chave (contato, hora, texto) fica na conversa, e nada é reingerido se
  já houver uma entrada com o mesmo texto desde aquela hora. Não responde duas vezes.

**Webhook mudo (#3958):** a segunda fala seguida do mesmo contato que só entrou por aqui vira aviso
(``webhook_failed``): o webhook não o alcança, e a varredura só traz a última fala de cada vez. O aviso
fecha quando uma fala dele chega direto.

A entrada reingerida passa pelo mesmo ``service.receive_inbound`` do webhook, com a hora
que o ManyChat diz que o cliente escreveu, e o turno é agendado como sempre.

**WhatsApp (medido em 24/11/2026):** no ``getInfo`` de um contato do WhatsApp, o
``last_interaction`` é o do Messenger, velho (``2024-06-11``), e ``whatsapp_interaction`` vem
vazio. A varredura pulava toda entrada como velha: estava cega para o WhatsApp, e a mensagem
do dono perdida no deploy das 20h10Z não voltou. Sem hora confiável do provedor, a entrada
perdida é a última fala do ManyChat que **difere da última que temos**, com a nossa última
ainda dentro da janela; a hora dela fica a nossa última (o piso: nunca alarga a janela). A
chave (contato, nossa última, texto) segura a reentrega a uma vez.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

MAX_PER_ROUND = 25
#: O provedor que entrega pelo External Request, sem reenvio.
PROVIDER = "manychat"
FLAG_KEY = "inbound_sweep"
WINDOW = timedelta(hours=24)
#: Folga entre o relógio do ManyChat e o nosso: entrada até aqui é a mesma que já temos.
SKEW = timedelta(seconds=60)
#: Falas seguidas do mesmo contato que só entraram pela varredura até o aviso.
MUTE_AFTER = 2
#: O nome próprio da série: a entrega de outro contato (``concierge``) não fecha o aviso deste.
MUTE_PROVIDER = "concierge_contato"
MUTE_TEXT = (
    "As últimas mensagens de um cliente no WhatsApp não chegaram direto à Concierge: ela só as viu na "
    "conferência de minutos depois, e pode ter perdido alguma. Confira no ManyChat se o fluxo da Concierge "
    "vale para esse contato. Este aviso fecha sozinho quando a próxima mensagem dele chegar direto. Conversa {pk}."
)


def _subscriber_info(subject: str) -> dict | None:
    from shopman.guestman.contrib.manychat.resolver import ManychatSubscriberResolver

    return ManychatSubscriberResolver.fetch_subscriber_info(subject)


def _parse(value) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _key(subject: str, at: datetime, text: str) -> str:
    return hashlib.sha256(f"{subject}|{at.isoformat()}|{text}".encode()).hexdigest()[:24]


def _whatsapp(info: dict) -> bool:
    """Contato do WhatsApp no ``getInfo``: o ``last_interaction`` dele não é a hora da fala no WhatsApp."""
    return "whatsapp_interaction" in info or bool(info.get("whatsapp_phone"))


def _latest_text(binding) -> str:
    from shopman.shop.models import ConversationMessage

    return str(ConversationMessage.objects.filter(binding=binding, kind=ConversationMessage.Kind.INBOUND)
               .order_by("-pk").values_list("text", flat=True).first() or "").strip()


def _as_kept(conversation, text: str) -> tuple[str, ...]:
    """A fala nas formas em que a entrada pode tê-la gravado; a primeira não tem número nenhum da pessoa."""
    from shopman.storefront.conversation import shell

    from . import service

    return tuple(shell.veil(text, asked=asked)[0] for asked in (True, False)) if service.is_kernel(conversation) else (text,)


def candidates(limit: int = MAX_PER_ROUND) -> list:
    """Os vínculos a conferir nesta rodada: os conferidos há mais tempo primeiro."""
    from shopman.shop.models import Conversation, ConversationBinding

    from . import service

    rows = (
        ConversationBinding.objects.filter(
            provider=PROVIDER,
            status=ConversationBinding.Status.ACTIVE,
            conversation__state=Conversation.State.ACTIVE,
        )
        .select_related("conversation")
        .order_by("pk")
    )
    allowed = [binding for binding in rows if service.is_allowed(binding)]
    allowed.sort(key=lambda b: str(((b.conversation.flags or {}).get(FLAG_KEY) or {}).get("checked_at") or ""))
    return allowed[:limit]


def _mark(conversation, **values) -> None:
    """Muda só a marca da varredura. Lê e grava com a conversa trancada: nas mesmas marcas moram o recibo da sacola e
    a alergia avisada, e gravar o que se leu antes apagava os dois."""
    from shopman.shop.models import Conversation

    with transaction.atomic():
        locked = Conversation.objects.select_for_update().filter(pk=conversation.pk).first()
        if locked is None:
            return
        flags = dict(locked.flags or {})
        flags[FLAG_KEY] = {**(flags.get(FLAG_KEY) or {}), **values}
        Conversation.objects.filter(pk=conversation.pk).update(flags=flags)


def _by_sweep(binding, count: int) -> bool:
    """As últimas ``count`` falas do contato entraram todas pela varredura, nenhuma pelo webhook."""
    from shopman.shop.models import ConversationMessage

    envelopes = list(ConversationMessage.objects.filter(binding=binding, kind=ConversationMessage.Kind.INBOUND)
                     .order_by("-pk").values_list("envelope", flat=True)[:count])
    return len(envelopes) == count and all((e or {}).get("correlation_ref") == FLAG_KEY for e in envelopes)


def _warn_if_mute(binding) -> None:
    """Abre o aviso do webhook mudo para este contato; uma fala perdida só, num reinício, não avisa. Os colchetes
    fecham a referência: o aviso da conversa 1 não se confunde com o da 12."""
    from shopman.shop.services.observability import record_webhook_failure

    if not _by_sweep(binding, MUTE_AFTER):
        return
    pk = binding.conversation_id
    record_webhook_failure(
        provider=MUTE_PROVIDER, reason="so_pela_varredura", external_ref=f"[{pk}]", text=MUTE_TEXT.format(pk=pk))
    _mark(binding.conversation, mute=True)


def _close_the_ones_back() -> None:
    """Fecha o aviso do contato cuja última fala chegou pelo webhook, esteja a conversa com a Concierge ou não."""
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.models import ConversationBinding

    muted = ConversationBinding.objects.filter(provider=PROVIDER, conversation__flags__inbound_sweep__mute=True)
    for binding in muted.select_related("conversation"):
        if _by_sweep(binding, 1):
            continue
        alert_adapter.resolve_matching(
            "webhook_failed", message_contains=f"Dedupe: {MUTE_PROVIDER}:so_pela_varredura:[{binding.conversation_id}]",
            actor="sistema: a mensagem do contato voltou a chegar direto")
        _mark(binding.conversation, mute=False)


def _written_at_of_ours(binding) -> datetime | None:
    """A hora em que a nossa última entrada foi escrita. A que a varredura trouxe chegou minutos depois de escrita:
    pela hora da chegada, a fala seguinte do cliente parecia velha e se perdia."""
    from shopman.shop.models import ConversationMessage

    envelope = (ConversationMessage.objects.filter(binding=binding, kind=ConversationMessage.Kind.INBOUND)
                .order_by("-pk").values_list("envelope", flat=True).first()) or {}
    if envelope.get("correlation_ref") != FLAG_KEY:
        return binding.last_inbound_at
    return _parse(envelope.get("occurred_at")) or binding.last_inbound_at


#: O que o ManyChat guarda de um arquivo é só o endereço dele.
FILES = {"audio": (".ogg", ".oga", ".opus", ".mp3", ".m4a", ".aac", ".amr"), "image": (".jpg", ".jpeg", ".png", ".webp", ".gif"),
         "video": (".mp4", ".3gp", ".mov"), "file": (".pdf",)}


def _type_of(text: str) -> str:
    path = urlsplit(text).path.lower() if text.startswith("https://") and len(text.split()) == 1 else ""
    return next((kind for kind, endings in FILES.items() if path.endswith(endings)), "text")


def _event(binding, text: str, written_at: datetime, *, assurance: str = "provider_api"):
    """O mesmo evento que o webhook monta, com a hora que o ManyChat diz que o cliente escreveu."""
    from . import transport
    from .contracts import InboundEvent, TransportScope

    adapter = transport.adapter_for(binding)
    connection = transport.connection_for(binding)
    if adapter is None or connection is None:
        return None
    window = connection.options.get("response_window") if isinstance(connection.options.get("response_window"), dict) else {}
    authentication = str(window.get("authentication") or "api_key")
    envelope = {
        "provider": connection.provider,
        "account_id": connection.account,
        "transport_channel": connection.channel,
        "authentication": authentication,
    }
    field = str(window.get("field") or "")
    if field:
        envelope[field] = written_at.isoformat()
    scope = TransportScope(
        provider=connection.provider, account=connection.account, channel=connection.channel,
        subject=binding.subject, connection_key=connection.key,
    )
    payload = {"subject": binding.subject, "event_id": "", "message_type": _type_of(text), "text": text}
    return InboundEvent(
        scope=scope,
        text=text,
        message_type=payload["message_type"],
        received_at=timezone.now(),
        event_identity_assurance="unavailable",
        occurred_at=written_at,
        occurred_at_assurance=assurance,
        correlation_ref="inbound_sweep",
        authentication_assurance=authentication,
        payload_hash=hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest(),
        window_evidence=adapter.window_evidence(envelope, timezone.now()),
    )


def sweep(*, now: datetime | None = None, limit: int = MAX_PER_ROUND) -> dict[str, int]:
    """Uma rodada. Nunca levanta: erro de um contato não para os outros."""
    from shopman.shop.models import ConversationMessage

    from . import service

    now = now or timezone.now()
    counts = {"checked": 0, "reingested": 0, "skipped": 0, "errors": 0}
    try:
        _close_the_ones_back()
    except Exception:
        logger.warning("concierge.inbound_sweep.close_failed", exc_info=True)
        counts["errors"] += 1
    for binding in candidates(limit):
        conversation = binding.conversation
        counts["checked"] += 1
        try:
            info = _subscriber_info(binding.subject) or {}
            raw = str(info.get("last_input_text") or "").strip()
            # A Concierge nova guarda a fala sem cartão nem documento: é essa que se compara e se anota.
            text, *others = _as_kept(conversation, raw)
            _mark(conversation, checked_at=now.isoformat())
            ours = binding.last_inbound_at
            assurance = "provider_api"
            if _whatsapp(info):
                written_at = _parse(info.get("whatsapp_interaction"))
                if written_at is None:
                    # Sem a hora do WhatsApp: a fala que difere da nossa última, com a nossa última na janela.
                    if not text or ours is None or now - ours > WINDOW or text == _latest_text(binding):
                        counts["skipped"] += 1
                        continue
                    written_at, assurance = ours, "lower_bound"
            else:
                written_at = _parse(info.get("last_interaction"))
            if assurance == "provider_api":
                # Hora do provedor se compara com hora do provedor: a da última fala que a própria varredura trouxe.
                ours = _written_at_of_ours(binding)
            if not text or written_at is None or now - written_at > WINDOW or (
                    assurance == "provider_api" and ours and written_at <= ours + SKEW):
                counts["skipped"] += 1
                continue
            key = _key(binding.subject, written_at, text)
            already = ((conversation.flags or {}).get(FLAG_KEY) or {}).get("last_key") == key or ConversationMessage.objects.filter(
                binding=binding, kind=ConversationMessage.Kind.INBOUND, text__in=(text, *others), created_at__gte=written_at - SKEW,
            ).exists()
            if already:
                counts["skipped"] += 1
                continue
            state = (conversation.flags or {}).get(FLAG_KEY) or {}
            returned = _parse(state.get("returned_at"))
            if returned is not None and written_at <= returned:
                # A conversa voltou da equipe depois da nossa última entrada: a fala que o ManyChat guarda foi
                # dita à equipe no Live Chat, que leu e respondeu (N19). A primeira rodada depois da devolução
                # a anota como do episódio da equipe; nunca a reingere como perdida.
                team_text = state.get("team_text") if state.get("team_round") == state.get("returned_at") else None
                if team_text is None:
                    team_text = text
                    _mark(conversation, team_round=state.get("returned_at"), team_text=text)
                if text == team_text:
                    counts["skipped"] += 1
                    continue
            if state.get("pending_key") != key:
                # A fala pode estar a caminho pelo webhook (o ManyChat a guarda antes de nos chamar): só a que
                # continua faltando na rodada seguinte se perdeu. Senão a casa pede desculpa da demora sem demora.
                _mark(conversation, pending_key=key)
                counts["skipped"] += 1
                continue
            event =_event(binding, raw, written_at, assurance=assurance)
            if event is None:
                counts["skipped"] += 1
                continue
            result = service.receive_inbound(event)
            _mark(conversation, last_key=key, reingested_at=now.isoformat())
            logger.warning(
                "concierge.inbound_sweep.reingested conversation=%s reason=%s", conversation.pk, result.reason
            )
            counts["reingested"] += 1
            _warn_if_mute(binding)
        except Exception:
            logger.warning("concierge.inbound_sweep.failed conversation=%s", conversation.pk, exc_info=True)
            counts["errors"] += 1
    return counts
