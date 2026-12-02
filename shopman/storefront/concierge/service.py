"""Núcleo conversacional independente de provedor e canal.

O ingresso entrega um ``InboundEvent`` normalizado. O núcleo persiste a mensagem
no vínculo exato, enfileira uma diretiva por ``(conversation, binding)`` e devolve
o ACK sem chamar modelo ou fornecedor. O worker preserva a memória lógica da
conversa, mas envia a resposta pelo mesmo vínculo causal que recebeu a entrada.

Tudo que é política de conversa e não é regra de pedido mora aqui: teto diário
de turnos, o que fazer com áudio, o que dizer quando o modelo cai, quando
chamar a equipe. As respostas dessas situações saem do registro de copy
(``OmotenashiCopy``), como toda copy de cliente da casa.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from functools import wraps
from time import perf_counter

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Exists, F, Max, OuterRef, Q
from django.utils import timezone

from shopman.shop.models import (
    Conversation,
    ConversationBinding,
    ConversationMessage,
    OutboundAttempt,
)

from . import metrics, observation_privacy
from .contracts import IdentityResolution, InboundEvent, TransportScope

logger = logging.getLogger(__name__)

TURN_TOPIC = "concierge.turn.v3"


def _observed(stage):
    """Telemetria canônica por etapa, sem corpo, PII ou segredo."""
    def decorate(function):
        @wraps(function)
        def execute(*args, **kwargs):
            from shopman.shop.services.observability import operational_event
            started = perf_counter()
            outcome = "error"
            result = None
            try:
                result = function(*args, **kwargs)
                outcome = (getattr(result, "reason", "") or getattr(result, "transport_state", "")
                           or getattr(result, "fallback", "") or "completed")
                return result
            finally:
                conversation_id = getattr(result, "conversation_id", None)
                if conversation_id is None and args:
                    conversation_id = getattr(args[0], "pk", args[0] if isinstance(args[0], int) else None)
                message_id = getattr(result, "message_id", None)
                if stage == "output" and len(args) > 1:
                    message_id = args[1].pk
                operational_event("concierge.stage", stage=stage, contract_version=3,
                                  conversation_id=conversation_id, message_id=message_id,
                                  turn_fence=getattr(args[0], "turn_fence", None) if args else None,
                                  outcome=outcome, duration_ms=round((perf_counter()-started)*1000, 3))
        return execute
    return decorate

def config() -> dict:
    return getattr(settings, "SHOPMAN_CONCIERGE", {}) or {}


def operation_mode() -> str:
    """Modo exclusivo do núcleo; o request nunca escolhe se haverá resposta."""
    return str(config().get("operation_mode") or "assist").strip().casefold()


def disabled_reason() -> str:
    """Por que o concierge não atende, ou vazio quando atende.

    Contrato, modo e a chave de ligar (``SHOPMAN_CONCIERGE_ENABLED``), cada um com nome:
    um ``disabled`` sem motivo custou uma noite. A conexão de IA NÃO é motivo (WP-03 do
    plano da Concierge): sem ela, ou com o freio cortando, o turno segue pelo caminho sem
    modelo (porteiro, divisão local, executores) e o check avisa ``sem leitura por modelo``.
    """
    if config().get("contract_version") != 3:
        return "contract_gate"
    mode = operation_mode()
    if mode == "observe":
        return "observation_only"
    if mode != "assist":
        return "operation_mode_gate"
    if not config().get("enabled"):
        return "switch_off"
    return ""


def is_enabled() -> bool:
    return not disabled_reason()


def transfer_bridge_channel() -> str:
    """O canal da Nice quando a ponte de sacola com ela está ligada; vazio quando não.

    A ponte é a Concierge atendendo e a chave ``CONCIERGE_TRANSFER_ENABLED`` ligada
    (OC-18 a liga). É a única pergunta que a loja faz antes de oferecer "Continuar
    pelo WhatsApp" ou "Trazer a sacola do WhatsApp" (X1): desligada, a ação não aparece.
    """
    if not is_enabled() or config().get("transfer_enabled") is not True:
        return ""
    return str(config().get("channel_ref") or "")


# ── Copy ──────────────────────────────────────────────────────────────


def copy_message(key: str) -> str:
    """Copy de cliente do registro, no momento do dia atual. Nunca levanta."""
    from shopman.shop.omotenashi.context import OmotenashiContext
    from shopman.shop.omotenashi.copy import resolve_copy

    try:
        moment = OmotenashiContext.from_request(None).moment
    except Exception:
        logger.debug("concierge.copy_message: moment degraded", exc_info=True)
        moment = "*"
    entry = resolve_copy(key, moment=moment)
    return (entry.message or entry.title or "").strip()


# ── Piloto fechado ────────────────────────────────────────────────────


def _subject_allowed(connection, subject: str) -> bool:
    values = connection.options.get("allowed_subjects")
    if not isinstance(values, (list, tuple, set, frozenset)):
        return False
    allowed = {str(value).strip() for value in values or () if str(value).strip()}
    return subject in allowed


def is_allowed(binding: ConversationBinding) -> bool:
    """Admissão escopada pela connection; lista vazia contém a connection."""
    from . import transport

    connection = transport.connection_for(binding)
    return bool(
        connection
        and binding.status == ConversationBinding.Status.ACTIVE
        and _subject_allowed(connection, binding.subject)
    )


# ── Intake ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class IntakeResult:
    conversation_id: int | None
    message_id: int | None
    queued: bool
    reason: str  # queued | observed | duplicate | handoff | disabled | not_allowed | empty


#: Entradas que o turno conversa. A localização entra como texto marcado
#: (``contracts.LOCATION_TEXT``) e a coordenada fica no envelope, para a
#: ferramenta de entrega (``tools._shared_location``).
CONVERSATIONAL_MESSAGE_TYPES = frozenset({"text", "location"})


def _external_id(external_id: str) -> str:
    # O digest cabe no índice, sem truncar a identidade do fornecedor.
    # O envelope conserva o valor integral para auditoria e conflito.
    return "e:" + hashlib.sha256(str(external_id).encode()).hexdigest() if external_id else ""


def _observation_envelope(event: InboundEvent, *, verified_event: bool, policy: Mapping) -> dict:
    """Metadados mínimos para curadoria, sem duplicar identificadores do binding."""
    return {
        "version": 3,
        "message_type": event.message_type,
        "authentication": event.authentication_assurance,
        "input_assurance": "provider_event" if verified_event else "at_least_once",
        "processing_mode": "observe",
        "author_type": "customer",
        "observation_policy": dict(policy),
    }


def _observation_policy(connection, subject: str) -> tuple[Mapping, str]:
    """Valida a autorização escopada para captura passiva.

    ``allow_all_subjects`` é um gesto separado de ``enabled`` para impedir que
    uma lista vazia transforme sem querer um ensaio individual em coleta geral.

    Em ``assist`` a coorte fechada (``allowed_subjects`` da connection) é
    atendida e quem está fora dela continua só observado, como em ``observe``
    (dono, 02/10/2026: ligar a Concierge só para o número dele, sem mudar nada
    para os clientes). O atendido não é observado em dobro: a mensagem dele
    entra pelo turno, e a observação seria a mesma fala duas vezes.
    """
    mode = operation_mode()
    if mode == "assist":
        if _subject_allowed(connection, subject):
            return {}, "attended_subject"
    elif mode != "observe":
        return {}, "operation_mode_gate"
    policy = connection.options.get("observation")
    if not isinstance(policy, Mapping) or policy.get("enabled") is not True:
        return {}, "switch_off"
    if config().get("contract_version") != 3:
        return {}, "contract_gate"
    if policy.get("privacy_approved") is not True:
        return {}, "privacy_gate"
    notice_version = str(policy.get("notice_version") or "").strip()
    if not notice_version or len(notice_version) > 80:
        return {}, "notice_gate"
    try:
        retention_days = int(policy.get("retention_days"))
    except (TypeError, ValueError):
        return {}, "retention_gate"
    if not 1 <= retention_days <= 30:
        return {}, "retention_gate"
    values = policy.get("allowed_subjects")
    allowed = (
        {str(value).strip() for value in values if str(value).strip()}
        if isinstance(values, (list, tuple, set, frozenset))
        else set()
    )
    if policy.get("allow_all_subjects") is not True and subject not in allowed:
        return {}, "not_selected"
    return {
        "notice_version": notice_version,
        "retention_days": retention_days,
    }, ""


@_observed("observation")
def observe_inbound(event: InboundEvent) -> IntakeResult:
    """Guarda uma pergunta para curadoria sem responder nem criar trabalho.

    O evento continua na transcrição canônica, porém ``automation_eligible`` é
    falso de forma persistente. Assim uma alteração futura da allowlist não
    converte observações antigas em turnos do Concierge.
    """
    if not isinstance(event, InboundEvent):
        return IntakeResult(None, None, False, "invalid_input")
    subject = event.scope.subject.strip()
    text = event.text.strip()
    if not subject or not text:
        return IntakeResult(None, None, False, "empty")
    if len(event.event_id) > 4096 or len(text) > 16000 or len(subject) > 512:
        return IntakeResult(None, None, False, "invalid_input")
    from . import transport

    connection = transport.connection_for_key(event.scope.connection_key)
    if connection is None or (
        event.scope.provider,
        event.scope.account,
        event.scope.channel,
    ) != (connection.provider, connection.account, connection.channel):
        return IntakeResult(None, None, False, "scope_conflict")
    policy, reason = _observation_policy(connection, subject)
    if reason:
        return IntakeResult(None, None, False, "observation_disabled")

    from .observation_privacy import redact_observation_text

    verified_event = event.event_identity_assurance == "verified" and bool(event.event_id)
    redacted = redact_observation_text(text)
    envelope = _observation_envelope(event, verified_event=verified_event, policy=policy)
    envelope["redactions"] = list(redacted.categories)
    ext = _external_id(event.event_id) if verified_event else ""
    retention_until = event.received_at + timedelta(days=policy["retention_days"])
    with transaction.atomic():
        binding = _get_or_create_binding(event)
        if binding.connection_key != event.scope.connection_key:
            return IntakeResult(binding.conversation_id, None, False, "scope_conflict")
        conversation = Conversation.objects.select_for_update().get(pk=binding.conversation_id)
        values = {
            "role": ConversationMessage.Role.USER,
            "kind": ConversationMessage.Kind.INBOUND,
            "text": redacted.text,
            # A captura nunca entra no replay do modelo; duplicar o texto em
            # content ampliaria exposição sem consumidor.
            "content": [],
            "envelope": envelope,
            "binding": binding,
            "automation_eligible": False,
            "retention_until": retention_until,
        }
        if verified_event:
            message, created = ConversationMessage.objects.get_or_create(
                binding=binding,
                external_id=ext,
                defaults={"conversation": conversation, **values},
            )
        else:
            # Sem identidade oficial de mensagem, preservar receipts at-least-once.
            message = ConversationMessage.objects.create(
                conversation=conversation,
                external_id="",
                **values,
            )
            created = True
        if not created and (
            message.text != redacted.text
            or message.automation_eligible
        ):
            return IntakeResult(conversation.pk, message.pk, False, "intent_conflict")
    return IntakeResult(conversation.pk, message.pk, False, "observed" if created else "duplicate")


def purge_observations(*, now=None, connection_key: str = "", subject: str = "") -> dict[str, int]:
    """Apaga conteúdo observado vencido ou o subject indicado, sem export cru.

    O descarte pontual existe para atender o titular. A limpeza normal considera
    apenas ``retention_until`` vencido. Bindings e conversas que ficaram vazios
    também saem para que identificadores do transporte não sobrevivam ao texto.
    """
    clock = now or timezone.now()
    messages = ConversationMessage.objects.filter(
        automation_eligible=False,
        envelope__processing_mode="observe",
    )
    if connection_key:
        messages = messages.filter(binding__connection_key=connection_key)
    if subject:
        messages = messages.filter(binding__subject=subject)
    else:
        messages = messages.filter(retention_until__isnull=False, retention_until__lte=clock)

    with transaction.atomic():
        binding_ids = set(messages.values_list("binding_id", flat=True))
        conversation_ids = set(messages.values_list("conversation_id", flat=True))
        _deleted, by_model = messages.delete()
        deleted_messages = by_model.get("shop.ConversationMessage", 0)
        empty_bindings = ConversationBinding.objects.filter(pk__in=binding_ids).filter(
            messages__isnull=True
        )
        deleted_bindings = empty_bindings.count()
        empty_bindings.delete()
        empty_conversations = Conversation.objects.filter(pk__in=conversation_ids).filter(
            messages__isnull=True,
            transport_bindings__isnull=True,
        )
        deleted_conversations = empty_conversations.count()
        empty_conversations.delete()
    return {
        "messages": deleted_messages,
        "bindings": deleted_bindings,
        "conversations": deleted_conversations,
    }


def align_observation_retention() -> int:
    """O prazo de cada observação acompanha a política VIGENTE da connection, nos dois sentidos.

    ``retention_until`` é carimbado na captura; sem isto, mudar
    ``CONCIERGE_OBSERVATION_RETENTION_DAYS`` só valeria para o que chegasse
    depois. Decisão do dono em 23/09/2026: guardar mais durante o aprendizado e
    encurtar depois — então o prazo se recalcula a partir da captura
    (``created_at + dias``) para tudo o que ainda existe. Estender não ressuscita
    nada (o que já foi apagado continua apagado); encurtar apaga no próximo
    ``purge_observations``. Política inválida (fora de 1–30) não mexe em nada.
    Devolve quantas mensagens mudaram de prazo.
    """
    from . import transport

    changed = 0
    for connection in transport.configured_connections():
        policy = connection.options.get("observation")
        if not isinstance(policy, Mapping):
            continue
        try:
            days = int(policy.get("retention_days"))
        except (TypeError, ValueError):
            continue
        if not 1 <= days <= 30:
            continue
        window = F("created_at") + timedelta(days=days)
        changed += (
            ConversationMessage.objects.filter(
                automation_eligible=False,
                envelope__processing_mode="observe",
                binding__connection_key=connection.key,
                retention_until__isnull=False,
            )
            .exclude(retention_until=window)
            .update(retention_until=window)
        )
    return changed


@_observed("intake")
def receive_inbound(event: InboundEvent) -> IntakeResult:
    """Persiste um evento normalizado; identidade só é concedida pelo adapter."""
    if not isinstance(event, InboundEvent):
        return IntakeResult(None, None, False, "invalid_input")
    subject = event.scope.subject.strip()
    text = event.text.strip()
    if not subject or not text:
        return IntakeResult(None, None, False, "empty")
    reason = disabled_reason()
    if reason:
        logger.warning("concierge.disabled reason=%s", reason)
        return IntakeResult(None, None, False, "disabled")
    if len(event.event_id) > 4096 or len(text) > 16000 or len(subject) > 512:
        return IntakeResult(None, None, False, "invalid_input")
    from . import transport

    connection = transport.connection_for_key(event.scope.connection_key)
    if connection is None or (
        event.scope.provider,
        event.scope.account,
        event.scope.channel,
    ) != (connection.provider, connection.account, connection.channel):
        return IntakeResult(None, None, False, "scope_conflict")
    if not _subject_allowed(connection, subject):
        logger.info("concierge.not_allowed")
        return IntakeResult(None, None, False, "not_allowed")
    verified_event = event.event_identity_assurance == "verified" and bool(event.event_id)
    envelope = event.as_envelope()
    envelope["input_assurance"] = "provider_event" if verified_event else "at_least_once"
    ext = _external_id(event.event_id) if verified_event else ""
    with transaction.atomic():
        binding = _get_or_create_binding(event)
        if binding.connection_key != event.scope.connection_key:
            return IntakeResult(binding.conversation_id, None, False, "scope_conflict")
        if not is_allowed(binding):
            logger.info("concierge.not_allowed")
            return IntakeResult(binding.conversation_id, None, False, "not_allowed")
        conversation = binding.conversation
        conversation = Conversation.objects.select_for_update().get(pk=conversation.pk)
        values = {
            "role": ConversationMessage.Role.USER,
            "kind": ConversationMessage.Kind.INBOUND,
            "text": text,
            "content": [{"type": "text", "text": text}],
            "envelope": envelope,
            "binding": binding,
        }
        if not verified_event:
            # Sem ID verificável, cada POST autenticado é receipt local at-least-once.
            message = ConversationMessage.objects.create(conversation=conversation, external_id="", **values)
            created = True
        else:
            message, created = ConversationMessage.objects.get_or_create(
                binding=binding,
                external_id=ext,
                defaults={"conversation": conversation, **values},
            )
        # Uma observação permanece inelegível após qualquer troca de fase.
        if not created and not message.automation_eligible:
            return IntakeResult(conversation.pk, message.pk, False, "intent_conflict")
        if not created and (message.text != text or message.envelope.get("event_id") != event.event_id or message.envelope.get("payload_hash") != envelope.get("payload_hash")):
            return IntakeResult(conversation.pk, message.pk, False, "intent_conflict")
        if created:
            # Uma entrada nova invalida qualquer trabalho baseado no contexto
            # anterior. O mesmo fence governa ferramentas, persistência e envio.
            Conversation.objects.filter(pk=conversation.pk).update(
                last_inbound_at=event.received_at,
                turn_fence=F("turn_fence") + 1,
                claim_until=None,
            )
            ConversationBinding.objects.filter(pk=binding.pk).update(last_inbound_at=event.received_at)
        with_team = conversation.state != Conversation.State.ACTIVE
        if not with_team:
            # Replay repara trabalho perdido; efeito e agendamento têm o mesmo commit.
            _enqueue_turn(conversation, binding)
    if with_team:
        if created and conversation.state == Conversation.State.HANDOFF:
            from . import verification

            if verification.returns_on_new_message(conversation) and return_to_concierge(
                conversation, answer_waiting=True
            ):
                # Foi à equipe só pelo prazo do "vou verificar" e o cliente escreveu de novo
                # (dono, 20/11/2026, #2836): volta à Concierge, que responde (a devolução
                # agenda o turno das mensagens sem resposta, esta inclusive).
                verification.mark_returned(conversation.pk)
                return IntakeResult(conversation.pk, message.pk, True, "returned")
            if _login_while_with_team(conversation, binding, message):
                return IntakeResult(conversation.pk, message.pk, False, "login")
            _wrote_while_with_team(conversation, binding)
        return IntakeResult(conversation.pk, message.pk, False, "handoff")
    return IntakeResult(conversation.pk, message.pk, True, "queued" if created else "duplicate")




def _wrote_while_with_team(conversation: Conversation, binding: ConversationBinding) -> None:
    """Mensagem nova com a conversa na equipe: nunca cai em silêncio.

    Se a mensagem chegou aqui, o fornecedor a mandou para o bot: a marca de atendimento
    humano dele (``concierge_handoff``) não está ligada, ou foi desligada fora daqui. A
    posse continua da equipe (só ela, ou a devolução no Admin, a devolve à Concierge):
    a marca volta a ser ligada, para a próxima mensagem ir ao Live Chat, e o cartão no
    sino diz que o cliente escreveu. Fora da transação da entrada: é chamada de rede.
    """
    outcome = _execute_handoff(binding, True)
    if outcome.state != "accepted":
        logger.warning(
            "concierge.handoff.reassert_unconfirmed conversation=%s binding=%s", conversation.pk, binding.pk
        )
    from . import handoff_deadlines
    from .triage import customer_quote

    # O cartão vai reabrir sem o Visto: a atividade da equipe até aqui conta para o prazo (#3583).
    try:
        handoff_deadlines.remember_team_activity(conversation)
    except Exception:
        logger.warning("concierge.handoff.team_activity_not_kept conversation=%s", conversation.pk, exc_info=True)

    # A fala nova, entre aspas: o título e o "há N min" saem da projeção, pela conversa.
    latest = (
        conversation.messages.filter(kind=ConversationMessage.Kind.INBOUND).order_by("-pk").values_list("text", flat=True).first()
    )
    _alert(conversation, "concierge_handoff", customer_quote(latest or "") or "Escreveu de novo.")


def _enqueue_turn(conversation: Conversation, binding: ConversationBinding) -> None:
    from shopman.shop.directives import create_deduped

    delay = int(config().get("dispatch_delay_seconds") or 1)
    # ``available_at`` no futuro: o dispatcher por signal pula a diretiva e ela
    # fica para o worker. Sem isso o turno rodaria INLINE no request do webhook,
    # e o ManyChat cortaria a chamada em 10 s.
    create_deduped(
        TURN_TOPIC,
        payload={"conversation_id": conversation.pk, "binding_id": binding.pk, "contract_version": 3},
        dedupe_key=f"{TURN_TOPIC}:{conversation.pk}:{binding.pk}",
        available_at=timezone.now() + timedelta(seconds=max(delay, 1)),
    )


def _get_or_create_binding(event: InboundEvent) -> ConversationBinding:
    """Resolve identidade exata; nunca une jornadas por nome/telefone do payload."""
    scope = event.scope
    binding = ConversationBinding.objects.select_related("conversation").filter(
        provider=scope.provider,
        account=scope.account,
        transport_channel=scope.channel,
        subject=scope.subject,
    ).first()
    if binding:
        return binding
    try:
        with transaction.atomic():
            conversation = Conversation.objects.create(
                channel_ref=str(config().get("channel_ref") or "web")
            )
            return ConversationBinding.objects.create(
                conversation=conversation,
                connection_key=scope.connection_key,
                provider=scope.provider,
                account=scope.account,
                transport_channel=scope.channel,
                subject=scope.subject,
                status=ConversationBinding.Status.ACTIVE,
                identity_assurance="transport_subject",
                activated_at=event.received_at,
            )
    except IntegrityError:
        # Outro ACK venceu a corrida. A unicidade do binding escolhe o vencedor;
        # o savepoint remove também a conversa órfã desta tentativa.
        return ConversationBinding.objects.select_related("conversation").get(
            provider=scope.provider,
            account=scope.account,
            transport_channel=scope.channel,
            subject=scope.subject,
        )


class BindingAttachmentRejected(Exception):
    """Um vínculo explícito não satisfez a prova de identidade ou de escopo."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _lock_resolved_customer(resolution: IdentityResolution):
    """Trava e revalida a identidade canônica antes de gravar PII da conversa.

    A resolução do adapter é apenas uma pista obtida antes da transação. Uma
    exclusão ou troca de telefone pode vencer entre essa leitura e a escrita.
    ``Customer`` é portanto sempre a primeira trava; só depois dela tocamos
    ``Conversation`` e ``ConversationBinding``. O telefone alegado também
    precisa continuar pertencendo ao titular na fonte canônica.
    """
    if not isinstance(resolution, IdentityResolution) or not resolution.verified:
        return None

    from shopman.guestman.models import ContactPoint
    from shopman.utils.phone import normalize_phone

    from shopman.shop.services import account as account_service

    try:
        customer = account_service.lock_active_customer(customer_uuid=resolution.customer_uuid)
    except account_service.AccountUnavailable:
        return None

    claimed_phone = normalize_phone(resolution.phone or "")
    if resolution.phone and not claimed_phone:
        return None
    if claimed_phone:
        owns_phone = claimed_phone == (customer.phone or "") or ContactPoint.objects.filter(
            customer=customer,
            type__in=[ContactPoint.Type.PHONE, ContactPoint.Type.WHATSAPP],
            value_normalized=claimed_phone,
        ).exists()
        if not owns_phone:
            return None

    return customer, (
        claimed_phone or customer.phone or "",
        customer.ref,
        (customer.name or "").strip(),
    )


def _scope_connection(scope: TransportScope):
    """Exige que a connection configurada seja exatamente a do novo vínculo."""
    if not isinstance(scope, TransportScope):
        return None
    values = (scope.provider, scope.account, scope.channel, scope.subject, scope.connection_key)
    if any(not isinstance(value, str) or not value.strip() for value in values):
        return None
    if any(
        len(value) > limit
        for value, limit in zip(values, (40, 128, 40, 512, 80), strict=True)
    ):
        return None
    from . import transport

    connection = transport.connection_for_key(scope.connection_key)
    if connection is None or (scope.provider, scope.account, scope.channel) != (
        connection.provider,
        connection.account,
        connection.channel,
    ):
        return None
    if not _subject_allowed(connection, scope.subject):
        return None
    return connection


def detach_reassigned_number(customer_ref: str, phone: str) -> int:
    """O número saiu do cadastro (``contact_reassigned``, D3): a conversa dele se desliga.

    No WhatsApp o endereço do transporte é o assinante, e o assinante é o número: quem
    herda o número escreve pelo MESMO vínculo e cairia na conversa, na sacola e na
    identidade de quem tinha o número. O vínculo é rebaixado (sem verificação), sai
    de serviço e solta o endereço, para que a próxima mensagem daquele número abra
    uma conversa nova, sem herdar nada; a conversa antiga fica intacta, com o dono
    de antes. Turno em andamento perde a autoridade (cerca). Devolve quantos
    vínculos soltou.
    """
    if not customer_ref or not phone:
        return 0
    now = timezone.now()
    detached = 0
    conversation_ids = list(
        Conversation.objects.filter(customer_ref=customer_ref, phone=phone).values_list("pk", flat=True)
    )
    for conversation_id in conversation_ids:
        conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
        bindings = ConversationBinding.objects.select_for_update().filter(
            conversation=conversation,
        ).exclude(status=ConversationBinding.Status.DISABLED)
        for binding in bindings:
            binding.identity_assurance = ConversationBinding.IdentityAssurance.UNVERIFIED
            binding.status = ConversationBinding.Status.DISABLED
            binding.deactivated_at = now
            # O endereço é único por provedor: só solto ele nasce o vínculo do novo titular.
            binding.subject = f"{binding.subject}#desligado-{binding.pk}"[:512]
            binding.save(update_fields=["identity_assurance", "status", "deactivated_at", "subject", "updated_at"])
            detached += 1
        Conversation.objects.filter(pk=conversation.pk).update(
            turn_fence=F("turn_fence") + 1,
            claim_until=None,
        )
    if detached:
        logger.warning("concierge.binding_detached_number_left customer=%s bindings=%s", customer_ref, detached)
    return detached


def _number_proof_lapsed(conversation: Conversation, binding: ConversationBinding) -> bool:
    """O vínculo verificado vale enquanto o número tiver prova recente (D3b).

    Acesso de número sem uso verificado há mais de 12 meses volta a pedir prova: o
    vínculo cai para sem verificação, e o turno segue sem autoridade comercial até a
    pessoa confirmar o acesso pelo site (o caminho de prova que a Concierge já usa).
    """
    if binding.identity_assurance != ConversationBinding.IdentityAssurance.VERIFIED_CUSTOMER:
        return False
    if not conversation.customer_ref or not conversation.phone:
        return False
    from shopman.shop.services import auth as auth_service

    if not auth_service.number_proof_expired(customer_ref=conversation.customer_ref, phone=conversation.phone):
        return False
    binding.identity_assurance = ConversationBinding.IdentityAssurance.UNVERIFIED
    binding.save(update_fields=["identity_assurance", "updated_at"])
    return True


def attach_binding(
    conversation_id: int,
    scope: TransportScope,
    resolution: IdentityResolution,
) -> ConversationBinding:
    """Anexa um endereço novo somente por resolução verificada e explícita.

    O payload de ingresso nunca chama este serviço. Um binding já pertencente
    a outra conversa também não é movido: isso seria merge de jornadas e exige
    uma decisão própria, com tratamento da transcrição e da sacola.
    """
    connection = _scope_connection(scope)
    if connection is None:
        raise BindingAttachmentRejected("scope_conflict")
    if connection.options.get("identity_link_enabled") is not True:
        raise BindingAttachmentRejected("identity_link_disabled")
    if not isinstance(resolution, IdentityResolution) or not resolution.verified:
        raise BindingAttachmentRejected("identity_unverified")

    with transaction.atomic():
        resolved = _lock_resolved_customer(resolution)
        if resolved is None:
            raise BindingAttachmentRejected("identity_unverified")
        _customer, proposed = resolved

        try:
            conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
        except (Conversation.DoesNotExist, TypeError, ValueError) as exc:
            raise BindingAttachmentRejected("conversation_not_found") from exc

        established = (conversation.phone, conversation.customer_ref, conversation.customer_name)
        if any(old and new and old != new for old, new in zip(established[:2], proposed[:2], strict=True)):
            raise BindingAttachmentRejected("identity_conflict")

        lookup = {
            "provider": scope.provider,
            "account": scope.account,
            "transport_channel": scope.channel,
            "subject": scope.subject,
        }
        binding = ConversationBinding.objects.select_for_update().filter(**lookup).first()
        if binding is not None and binding.conversation_id != conversation.pk:
            raise BindingAttachmentRejected("binding_already_attached")

        competing = ConversationBinding.objects.filter(
            conversation=conversation,
            transport_channel=scope.channel,
            status=ConversationBinding.Status.ACTIVE,
        )
        if binding is not None:
            competing = competing.exclude(pk=binding.pk)
        if competing.exists():
            raise BindingAttachmentRejected("active_channel_conflict")

        now = timezone.now()
        if binding is None:
            try:
                with transaction.atomic():
                    binding = ConversationBinding.objects.create(
                        conversation=conversation,
                        connection_key=scope.connection_key,
                        **lookup,
                        status=ConversationBinding.Status.ACTIVE,
                        identity_assurance=ConversationBinding.IdentityAssurance.VERIFIED_CUSTOMER,
                        activated_at=now,
                    )
            except IntegrityError:
                binding = ConversationBinding.objects.select_for_update().filter(**lookup).first()
                if binding is None or binding.conversation_id != conversation.pk:
                    raise BindingAttachmentRejected("binding_already_attached") from None
        else:
            binding.connection_key = scope.connection_key
            binding.status = ConversationBinding.Status.ACTIVE
            binding.identity_assurance = ConversationBinding.IdentityAssurance.VERIFIED_CUSTOMER
            binding.activated_at = binding.activated_at or now
            binding.deactivated_at = None
            binding.save(
                update_fields=[
                    "connection_key",
                    "status",
                    "identity_assurance",
                    "activated_at",
                    "deactivated_at",
                    "updated_at",
                ]
            )

        identity_changed = established[:2] != (
            established[0] or proposed[0],
            established[1] or proposed[1],
        )
        conversation.phone = established[0] or proposed[0]
        conversation.customer_ref = established[1] or proposed[1]
        conversation.customer_name = established[2] or proposed[2]
        fields = ["phone", "customer_ref", "customer_name", "updated_at"]
        if identity_changed:
            conversation.turn_fence += 1
            conversation.claim_until = None
            fields.extend(["turn_fence", "claim_until"])
        conversation.save(update_fields=fields)
        return binding


def identify(
    conversation: Conversation,
    binding: ConversationBinding,
    profile: dict | None = None,
) -> Conversation:
    """Enriquece identidade pelo adapter; conflito contém a conversa."""
    from shopman.storefront.concierge import transport

    try:
        info = transport.identity_for(binding, profile)
    except Exception:
        logger.warning("concierge.identify failed conversation=%s", conversation.pk)
        info = None
    if not isinstance(info, IdentityResolution) or not info.verified:
        return conversation

    with transaction.atomic():
        resolved = _lock_resolved_customer(info)
        if resolved is None:
            return conversation
        _customer, proposed = resolved

        current = Conversation.objects.select_for_update().get(pk=conversation.pk)
        current_binding = ConversationBinding.objects.select_for_update().filter(
            pk=binding.pk,
            conversation=current,
        ).first()
        if current_binding is None:
            return conversation
        established = (current.phone, current.customer_ref, current.customer_name)
        if any(old and new and old != new for old, new in zip(established[:2], proposed[:2], strict=True)):
            current.state = Conversation.State.HANDOFF
            current.handoff_reason = "conflito de identidade"
            current.handoff_at = timezone.now()
            current.turn_fence += 1
            current.claim_until = None
            current.save(
                update_fields=[
                    "state",
                    "handoff_reason",
                    "handoff_at",
                    "turn_fence",
                    "claim_until",
                    "updated_at",
                ]
            )
            _alert(current, "concierge_identity_conflict", "Identidade divergente; atendimento humano mantido.")
            return current
        current.phone = established[0] or proposed[0]
        current.customer_ref = established[1] or proposed[1]
        current.customer_name = established[2] or proposed[2]
        current.save(update_fields=["phone", "customer_name", "customer_ref", "updated_at"])
        current_binding.identity_assurance = ConversationBinding.IdentityAssurance.VERIFIED_CUSTOMER
        current_binding.save(update_fields=["identity_assurance", "updated_at"])
        conversation.phone = current.phone
        conversation.customer_ref = current.customer_ref
        conversation.customer_name = current.customer_name
        binding.identity_assurance = ConversationBinding.IdentityAssurance.VERIFIED_CUSTOMER
        return conversation


# ── Turno ─────────────────────────────────────────────────────────────


@dataclass
class TurnResult:
    conversation_id: int
    replies: list[str] = field(default_factory=list)
    handoff: bool = False
    processed_message_ids: list[int] = field(default_factory=list)
    pending_more: bool = False
    fallback: str = ""
    #: A triagem do turno (``triage.Triage``), quando o turno chegou a ela.
    triage: object | None = None


def unanswered_inbound(
    conversation: Conversation, binding: ConversationBinding
) -> list[ConversationMessage]:
    """Retorna somente entradas v3 pendentes do vínculo causal."""
    return list(
        conversation.messages.filter(
            binding=binding,
            kind=ConversationMessage.Kind.INBOUND,
            automation_eligible=True,
            consumed_by__isnull=True,
            envelope__version=3,
        ).order_by("id")
    )


class TurnRevoked(Exception):
    """O claim não tem mais autoridade; preservar entradas e efeitos."""


#: O nível de autoridade da sacola (ADR-050), para ``assert_turn_authority(for_mutation=...)``.
CART_AUTHORITY = "cart"


def assert_turn_authority(conversation, *, for_mutation=True):
    from . import transport

    binding_id = getattr(conversation, "_binding_id", None)
    fence = getattr(conversation, "_turn_fence", None)
    if not binding_id or fence is None:
        raise TurnRevoked("claim_required")
    current = Conversation.objects.get(pk=conversation.pk)
    binding = ConversationBinding.objects.filter(pk=binding_id, conversation=current).first()
    if binding is None or transport.adapter_for(binding) is None:
        raise TurnRevoked("transport_scope_mismatch")
    if (current.customer_ref, current.phone, current.channel_ref) != (
        conversation.customer_ref,
        conversation.phone,
        conversation.channel_ref,
    ):
        raise TurnRevoked("identity_changed")
    if not is_enabled() or not is_allowed(binding) or current.state != Conversation.State.ACTIVE:
        raise TurnRevoked("contained")
    if current.turn_fence != fence:
        raise TurnRevoked("new_input")
    if not current.claim_until or current.claim_until <= timezone.now():
        raise TurnRevoked("claim_expired")
    if for_mutation == CART_AUTHORITY:
        # Sacola (ADR-050): a autoridade comercial completa serve, e a de sacola também.
        if not (getattr(conversation, "_commercial_authority", False) or getattr(conversation, "_cart_authority", False)):
            raise TurnRevoked("commercial_authority_missing")
    elif for_mutation and not getattr(conversation, "_commercial_authority", False):
        raise TurnRevoked("commercial_authority_missing")
    return current


def _claim(conversation_id: int, binding_id: int):
    from . import transport

    with transaction.atomic():
        conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
        binding = ConversationBinding.objects.select_for_update().get(
            pk=binding_id, conversation=conversation
        )
        if transport.adapter_for(binding) is None:
            return conversation, binding, []
        if not is_enabled() or not is_allowed(binding) or conversation.state != Conversation.State.ACTIVE:
            return conversation, binding, []
        if conversation.claim_until and conversation.claim_until > timezone.now():
            conversation._claim_busy = True
            return conversation, binding, []
        inbound = unanswered_inbound(conversation, binding)[:20]
        if not inbound:
            return conversation, binding, []
        conversation.turn_fence += 1
        conversation.claim_until = timezone.now() + timedelta(seconds=120)
        conversation.save(update_fields=["turn_fence", "claim_until"])
        _number_proof_lapsed(conversation, binding)
        adapter = transport.adapter_for(binding)
        connection = transport.connection_for(binding)
        conversation._turn_fence = conversation.turn_fence
        conversation._binding = binding
        conversation._binding_id = binding.pk
        conversation._inbound_max_id = inbound[-1].pk
        conversation._inbound_ids = [message.pk for message in inbound]
        conversation._limited_event_assurance = bool(
            config().get("read_only")
            or (connection and connection.options.get("read_only"))
            or not adapter.capabilities.stable_event_identity_verified
            or any(message.envelope.get("input_assurance") != "provider_event" for message in inbound)
        )
        conversation._commercial_authority = bool(
            not conversation._limited_event_assurance
            and binding.identity_assurance == "verified_customer"
        )
        # Autoridade de SACOLA (ADR-050): mudança reversível e em valor absoluto, que um
        # reenvio repete sem dobrar. Basta cliente verificado e conexão que não seja só
        # leitura, mesmo sem identificador de mensagem. Fechar pedido pede mais (o código).
        conversation._cart_authority = bool(
            not (config().get("read_only") or (connection and connection.options.get("read_only")))
            and binding.identity_assurance == "verified_customer"
        )
        return conversation, binding, inbound


def _read_only(binding) -> bool:
    """A conexão (ou a Concierge inteira) está em só leitura: nada muda a sacola."""
    from . import transport

    connection = transport.connection_for(binding)
    return bool(config().get("read_only") or (connection and connection.options.get("read_only")))


def _bump_turn_counter(conversation: Conversation) -> int:
    today = timezone.localdate()
    if conversation.turns_day != today:
        conversation.turns_day = today
        conversation.turns_today = 0
    conversation.turns_today += 1
    conversation.save(update_fields=["turns_day", "turns_today", "updated_at"])
    return conversation.turns_today


def _best_window_evidence(
    binding: ConversationBinding,
    inbound: list[ConversationMessage],
    *,
    purpose: str = "reply",
):
    """Escolhe a prova válida mais duradoura sem fundir evidências."""
    from . import transport

    now = timezone.now()
    candidates = []
    for message in inbound:
        evidence = (message.envelope or {}).get("window_evidence")
        decision = transport.response_authorization(
            binding, evidence, now, purpose=purpose
        )
        if decision.allowed and decision.valid_until is not None:
            candidates.append((decision.valid_until, message.pk, evidence))
    return max(candidates, default=(None, None, None))[2]


#: Por que o motor encaminhou, como a equipe lê no cartão e na conversa.
FRAMEWORK_HANDOFF_REASON = "A Concierge encaminhou a conversa à equipe"
FRAMEWORK_HANDOFF_REASONS = {
    "customer_request": "Cliente pediu para falar com alguém da equipe",
    "risk": "A Concierge encaminhou por risco na conversa",
    "rule": "A Concierge encaminhou por regra da casa",
}


def _login_while_with_team(conversation, binding, message) -> bool:
    """Com a conversa na equipe, o pedido de entrada no site ainda é atendido pela casa.

    A entrada não é conversa: a equipe não precisa fazer nada e a pessoa não pode ficar
    sem entrar. Só a entrada que saiu (``""``) fecha aqui; a que não saiu segue para a
    equipe como qualquer mensagem, que é quem fala com a pessoa enquanto a conversa é dela.
    """
    from . import login_door

    if not login_door.is_login(message.text or ""):
        return False
    try:
        sent = login_door.answer(conversation, binding, message.text or "") == ""
    except Exception:
        logger.exception("concierge.login_door.with_team_failed conversation=%s", conversation.pk)
        return False
    if sent:
        ConversationMessage.objects.filter(pk=message.pk, consumed_by__isnull=True).update(
            consumed_by=conversation.turn_fence
        )
    return sent


def _cart_arrival(conversation, binding, turn_text: str):
    """A resposta da casa quando a mensagem traz a sacola da loja (OC-16); ``None`` se não traz."""
    from . import cart_arrival

    return cart_arrival.receive(conversation, binding, turn_text)


def _site_passage(conversation, binding, turn_text: str, decision):
    """A resposta da casa quando a cliente pede o site ou a sacola de volta (OC-18); ``None`` se não pede."""
    from . import site_passage

    return site_passage.handle(conversation, binding, turn_text, decision=decision)


def _site_passage_lead(conversation, binding) -> str:
    """Onde a sacola está, na mensagem seguinte ao aceite no site (OC-18); vazio quando não há o que dizer."""
    from . import site_passage

    return site_passage.lead(conversation, binding)


@_observed("turn")
def _framework_turn(conversation, inbound):
    """O turno pelo motor do framework (N9b), ou ``None``: com a chave da classe.

    As entradas que chegaram juntas (a rajada) vão juntas: o RECEBER do motor as lê como UMA fala (O3).
    ``interrupted``: a conversa mudou de dono no meio (a equipe assumiu, o turno foi revogado);
    o motor confere antes de enviar e, aí, não envia.
    """
    from . import turn_framework

    fence = conversation.turn_fence

    def interrupted() -> bool:
        return not Conversation.objects.filter(
            pk=conversation.pk, turn_fence=fence, state=Conversation.State.ACTIVE
        ).exists()

    return turn_framework.run(conversation, inbound, interrupted=interrupted)


#: A entrada que a varredura reingeriu (``inbound_sweep``): a resposta dela começa pela desculpa.
LATE_SOURCE = "inbound_sweep"
LATE_REPLY_COPY_KEY = "CONCIERGE_LATE_REPLY"


def run_turn(conversation_id: int, binding_id: int, *, triage_client=None, intents_client=None) -> TurnResult:
    """Processa uma entrada pelo vínculo causal e preserva a conversa lógica."""
    conversation, binding, inbound = _claim(conversation_id, binding_id)
    result = TurnResult(
        conversation_id=conversation.pk,
        pending_more=bool(getattr(conversation, "_claim_busy", False)),
    )
    if not inbound:
        return result
    ids = [message.pk for message in inbound]
    window_evidence = _best_window_evidence(binding, inbound)
    from .turn_outcome import TurnOutcome

    # A régua (OBS0310-K): custo e tempo do turno, gravados no primeiro bloco
    # da resposta. O relógio de ponta a ponta parte da última entrada do turno,
    # a que o cliente está esperando responder.
    meter = metrics.TurnMeter()
    meter.received_at = max(message.created_at for message in inbound)
    conversation._meter = meter
    # O nome que a casa conhece desta conversa sai de todo texto que vai a um leitor
    # de IA no turno (Jev, leitura de partes), pelo redator, sem a triagem saber dele.
    names_token = observation_privacy.bind_known_names(conversation.customer_name or "")
    try:
        assert_turn_authority(conversation, for_mutation=False)
        from . import triage as triage_module

        # Triagem (D32): toda entrada ganha intenção, urgência e destino antes da
        # leitura em partes, pela regra local e pelo Jev (sem modelo de texto).
        from .turn_outcome import collapse_repeats

        turn_text = "\n".join(
            collapse_repeats(
                (message.text for message in inbound),
                limited=bool(getattr(conversation, "_limited_event_assurance", False)),
            )
        )
        previous_triage = (conversation.flags or {}).get("triage")
        from . import cancellation

        concierge_answers = ""
        if cancellation.is_pending_answer(conversation, turn_text):
            concierge_answers = "cancel_answer"
        elif cancellation.asks_to_cancel(turn_text) and cancellation.self_cancellable(conversation, turn_text):
            # Cancelamento que o cliente poderia fazer pelo site: a Concierge
            # pergunta e cancela. Fora da janela, a triagem manda para a equipe (R4).
            concierge_answers = "self_cancel"
        from . import login_door

        # O pedido de entrada no site não é conversa (dono, 25/11/2026): não passa pela
        # triagem, que o lia como "falar com uma pessoa", e é atendido abaixo, sem modelo.
        login_message = login_door.is_login(turn_text)
        decision = None
        if not login_message:
            with meter.stage("triage"):
                decision = triage_module.decide(
                    turn_text,
                    context=triage_module.context_for(conversation),
                    previous=previous_triage,
                    message_ids=ids,
                    commercial_authority=bool(conversation._commercial_authority),
                    contender=metrics.triage_contender_for(meter, triage_client),
                    channel_ref=str(conversation.channel_ref or config().get("channel_ref") or ""),
                    concierge_answers=concierge_answers,
                )
            meter.triage_source = decision.source
            triage_module.record(conversation, inbound, decision)
        result.triage = decision
        from . import intents as intents_module

        # Intenções no plural (OBS0310-Q), o único caminho (WP-08): a parte sensível não
        # cala as outras. A decisão de equipe vai junto para o turno, que responde as
        # dúvidas simples, não mexe no pedido e chama a equipe (decisão do dono, 03/10/2026).
        if binding.identity_assurance != ConversationBinding.IdentityAssurance.VERIFIED_CUSTOMER:
            # Ingresso sem identificador de mensagem (o do ManyChat, ADR-050): a identidade vem
            # do provedor pelo assinante (``getInfo`` no ManyChat), nunca do perfil que veio no
            # corpo. Sem isto, o vínculo verificado nunca nascia por esse ingresso, e a sacola
            # do ADR-050 não abria para ninguém.
            limited = conversation._limited_event_assurance
            identify(conversation, binding, {} if limited else (inbound[0].envelope.get("profile") or {}))
            # O nome que a identificação trouxe agora também sai do que vai à leitura.
            observation_privacy.bind_known_names(conversation.customer_name or "")
            verified = bool(conversation.customer_ref and binding.identity_assurance == "verified_customer")
            conversation._commercial_authority = verified and not limited
            conversation._cart_authority = conversation._cart_authority or (verified and not _read_only(binding))
        assert_turn_authority(conversation, for_mutation=False)
        if all(
            (message.envelope or {}).get("message_type", "text") not in CONVERSATIONAL_MESSAGE_TYPES
            for message in inbound
        ):
            outcome = TurnOutcome(
                reply_text=copy_message("CONCIERGE_MEDIA_UNSUPPORTED"), layer=metrics.LAYER_MEDIA
            )
            result.fallback = "media"
        elif _bump_turn_counter(conversation) > int(config().get("max_turns_per_day") or 80):
            outcome = TurnOutcome(
                reply_text=copy_message("CONCIERGE_TURN_LIMIT"), layer=metrics.LAYER_TURN_LIMIT
            )
            result.fallback = "turn_limit"
        elif login_message:
            login = login_door.answer(conversation, binding, turn_text)
            if not login:
                # A entrada saiu pela casa (a mensagem do link de acesso, com o botão): a Nice
                # não responde por cima. O turno só consome a mensagem, como o do motor.
                meter.layer = metrics.LAYER_CONTEXT
                with transaction.atomic():
                    Conversation.objects.select_for_update().get(pk=conversation.pk)
                    assert_turn_authority(conversation, for_mutation=False)
                    ConversationMessage.objects.filter(
                        pk__in=ids, binding=binding, consumed_by__isnull=True
                    ).update(consumed_by=conversation.turn_fence)
                    Conversation.objects.filter(pk=conversation.pk).update(consecutive_failures=0)
                result.processed_message_ids = ids
                result.replies = []
                return result
            outcome = TurnOutcome(reply_text=login, layer=metrics.LAYER_CONTEXT)
        elif (arrival := _cart_arrival(conversation, binding, turn_text)) is not None:
            # A sacola da loja pelo código NB de "Continuar pelo WhatsApp" (OC-16): o
            # aceite é do serviço de transferência, e a frase é da casa, sem modelo.
            outcome = arrival
        else:
            # N9b: o turno pelo motor do framework, só onde a loja ligou a classe e a casa tem a
            # frase de hoje (``turn_framework``). Com as chaves desligadas, nada muda. Feito pelo
            # motor, a resposta já saiu pelo mesmo caminho do envio; aqui só se fecha o turno.
            # A passagem entre a conversa e o site (OC-18) é do motor: o link, a sacola trazida e o
            # aviso de onde ela está, pelos atos do framework (DEV-2026-139).
            framework = _framework_turn(conversation, inbound)
            if framework is not None:
                meter.layer = metrics.LAYER_FRAMEWORK
                with transaction.atomic():
                    Conversation.objects.select_for_update().get(pk=conversation.pk)
                    assert_turn_authority(conversation, for_mutation=False)
                    ConversationMessage.objects.filter(
                        pk__in=ids, binding=binding, consumed_by__isnull=True
                    ).update(consumed_by=conversation.turn_fence)
                    Conversation.objects.filter(pk=conversation.pk).update(consecutive_failures=0)
                result.processed_message_ids = ids
                result.replies = [framework.text] if framework.text else []
                handoff = getattr(conversation, "_framework_handoff", None)
                if handoff:
                    # O motor encaminhou (``handoff``): a MESMA entrega à equipe de hoje, depois do turno fechado,
                    # com o cartão de "cliente esperando atendente". O aviso ao cliente foi a frase do motor.
                    # Assunto de outra mesa (vaga, parceria, fornecedor, encomenda especial): o cartão vai ao lugar
                    # certo pela triagem de hoje (``turn_framework.handoff_triage``).
                    from .turn_framework import handoff_triage

                    mark_handoff(conversation, binding, FRAMEWORK_HANDOFF_REASONS.get(handoff, FRAMEWORK_HANDOFF_REASON),
                                 triage=handoff_triage(handoff))
                    result.handoff = True
                    return result
                result.pending_more = bool(unanswered_inbound(conversation, binding))
                return result
            # O caminho antigo, enquanto existir (sai no corte, O7), mantém a passagem dele: a cliente pediu o
            # site ou a sacola de volta, ou a sacola foi aceita no site e o turno diz, uma vez, onde ela está.
            passage = _site_passage(conversation, binding, turn_text, decision)
            passage_lead = "" if passage is not None else _site_passage_lead(conversation, binding)
            try:
                if passage is not None:
                    outcome = passage
                else:
                    outcome = intents_module.run(
                        conversation, binding=binding, decision=decision, client=intents_client
                    )
                    meter.intents = getattr(outcome, "intents", {}) or {}
                if passage_lead:
                    from . import site_passage

                    outcome = site_passage.with_lead(outcome, passage_lead)
            except TurnRevoked:
                raise
            except Exception:
                logger.error("concierge.turn_failed conversation=%s", conversation.pk)
                Conversation.objects.filter(pk=conversation.pk).update(
                    consecutive_failures=F("consecutive_failures") + 1
                )
                failures = Conversation.objects.filter(pk=conversation.pk).values_list(
                    "consecutive_failures", flat=True
                ).first() or 0
                if failures >= FAILURES_BEFORE_TEAM:
                    # Triagem (D32): duas tentativas sem resposta útil vão para
                    # a equipe, agora, em vez de repetir "indisponível".
                    escalation = triage_module.after_failures(
                        (conversation.flags or {}).get("triage"), turn_text
                    )
                    triage_module.record(conversation, inbound, escalation)
                    meter.layer = metrics.LAYER_TEAM
                    mark_handoff(
                        conversation,
                        binding,
                        escalation.reason_line(),
                        consumed_ids=ids,
                        triage=escalation,
                        meter=meter,
                    )
                    return TurnResult(
                        conversation.pk, handoff=True, processed_message_ids=ids, triage=escalation
                    )
                _alert(
                    conversation,
                    "concierge_unavailable",
                    "Resposta automática indisponível; contexto preservado.",
                )
                outcome = TurnOutcome(
                    reply_text=copy_message("CONCIERGE_UNAVAILABLE"), layer=metrics.LAYER_ERROR
                )
                result.fallback = "error"
        meter.layer = outcome.layer
        from . import house_rules
        from .transport import semantic_blocks

        if getattr(outcome, "triage_update", None) is not None:
            triage_module.record(conversation, inbound, outcome.triage_update)
        if outcome.handoff:
            team = getattr(outcome, "team_triage", None)
            ack_text = ""
            if team is not None:
                # Intenções no plural: o cartão leva cada parte, e o aviso ao cliente leva as
                # dúvidas já respondidas mais a frase de que a equipe foi chamada.
                triage_module.record(conversation, inbound, team)
                result.triage = team
                if outcome.reply_text:
                    reviewed_ack = house_rules.review(
                        [outcome.reply_text],
                        house_rules.ReplyContext(
                            receipts=house_rules.receipts_for(outcome, handoff=True),
                            customer_text=turn_text,
                            house_contacts=house_rules.house_contacts(),
                        ),
                    )
                    ack_text = "" if reviewed_ack.held else reviewed_ack.texts[0]
            else:
                meter.layer = metrics.LAYER_HANDOFF
                # Quem chamou a equipe pode ter montado o aviso com o motivo (a
                # Concierge recusando o acréscimo numa encomenda): ele substitui o
                # padrão e passa pelas regras da casa em ``_prepare_reply``.
                ack_text = getattr(outcome, "handoff_ack", "") or ""
            mark_handoff(
                conversation,
                binding,
                outcome.handoff_reason or "pedido do cliente",
                consumed_ids=ids,
                meter=meter,
                triage=team,
                ack_text=ack_text,
            )
            return TurnResult(conversation.pk, handoff=True, processed_message_ids=ids, triage=team)

        # Regras da casa (OBS0310-M): toda resposta do turno, inclusive a montada
        # pelo sistema, passa pela tabela antes de ser gravada. O que ela segura
        # não sai: a conversa vai para a equipe, e o aviso de handoff é verdade.
        receipts = house_rules.receipts_for(outcome, team_notified=result.fallback == "error")
        reviewed = house_rules.review(
            [outcome.reply_text, *outcome.extra_replies],
            house_rules.ReplyContext(
                receipts=receipts,
                customer_text=turn_text,
                house_contacts=house_rules.house_contacts(),
            ),
        )
        if reviewed.held:
            logger.warning(
                "concierge.house_rule_held conversation=%s rules=%s",
                conversation.pk,
                ",".join(sorted({v.rule for v in reviewed.held})),
            )
            meter.layer = metrics.LAYER_HOUSE_RULE
            mark_handoff(
                conversation,
                binding,
                reviewed.reason_line(),
                consumed_ids=ids,
                meter=meter,
                house_rules_held=reviewed.as_envelope(),
            )
            return TurnResult(conversation.pk, handoff=True, processed_message_ids=ids)
        reply_text, *extra_replies = reviewed.texts
        if reply_text and any((message.envelope or {}).get("correlation_ref") == LATE_SOURCE for message in inbound):
            # A mensagem chegou pela varredura (o webhook a perdeu): a resposta sai atrasada,
            # e a casa diz, numa frase, antes de responder (dono, 24/11/2026).
            apology = (copy_message(LATE_REPLY_COPY_KEY) or "").strip()
            reply_text = "\n".join(part for part in (apology, reply_text) if part)
        # A conferência antes do envio (dono, 21/11/2026), em sombra: correta, útil e
        # aceitável. Roda fora da transação (o juiz é rede) e nunca derruba o turno; o
        # veredito vai para o envelope e o placar de conversa mede antes de ela valer.
        from . import conference as conference_module

        conference = conference_module.confer_turn(
            conversation=conversation,
            outcome=outcome,
            customer_text=turn_text,
            texts=reviewed.texts,
            held=False,
            meter=meter,
        )
        primary = semantic_blocks(binding, reply_text) if reply_text else []
        extras = [
            block
            for text in extra_replies
            if text and text.strip()
            for block in semantic_blocks(binding, text)
        ]
        texts = [*primary, *extras]
        with transaction.atomic():
            Conversation.objects.select_for_update().get(pk=conversation.pk)
            assert_turn_authority(conversation, for_mutation=False)
            _save_memory(conversation, outcome)
            _remember_unclear(conversation, outcome)
            from . import verification

            # "Vou verificar" (WP-05): a pergunta à equipe nasce com a resposta, no
            # mesmo fence; turno revogado não grava nem cria cartão.
            verifying = verification.record_turn(conversation, outcome)
            prepared = []
            for index, text in enumerate(texts):
                prepared.append(
                    _prepare_reply(
                        conversation,
                        binding,
                        text,
                        quote_token=(
                            getattr(outcome, "quote_token", "")
                            if index == len(primary) - 1
                            else ""
                        ),
                        disclosure=(
                            getattr(outcome, "disclosure", {})
                            if index == len(primary) - 1
                            else {}
                        ),
                        depends_on=prepared[-1].pk if prepared else None,
                        window_evidence=window_evidence,
                        # Um registro por turno: o primeiro bloco leva a conta toda.
                        meter=meter if index == 0 else None,
                        receipts=receipts,
                        customer_text=turn_text,
                        # O que a tabela já consertou no turno vai no primeiro bloco.
                        house_rules_found=reviewed.violations if index == 0 else (),
                        conference=conference.as_record() if conference is not None and index == 0 else None,
                    )
                )
            if not prepared:
                _alert(
                    conversation,
                    "concierge_empty_output",
                    "Entrada sem resposta útil; atendimento necessário.",
                )
                Conversation.objects.filter(pk=conversation.pk).update(
                    state=Conversation.State.HANDOFF
                )
                return result
            ConversationMessage.objects.filter(
                pk__in=ids, binding=binding, consumed_by__isnull=True
            ).update(consumed_by=conversation.turn_fence)
            Conversation.objects.filter(pk=conversation.pk).update(
                consecutive_failures=(
                    0 if not result.fallback else F("consecutive_failures")
                ),
                last_order_ref=outcome.order_ref or conversation.last_order_ref,
            )
        result.processed_message_ids = ids
        for message in prepared:
            _dispatch_reply(conversation, message)
        verification.notify_team(conversation, verifying)
        result.replies = texts
        # A escada, em sombra e DEPOIS do envio (o cliente não espera): se a conferência
        # reprovou, o que a reescrita teria mandado fica no envelope para o placar comparar.
        conference_module.shadow_climb(
            conversation=conversation,
            message_pk=prepared[0].pk,
            outcome=outcome,
            customer_text=turn_text,
            house_text="\n".join(text for text in reviewed.texts if text),
            house_conference=conference,
        )
    except TurnRevoked:
        result.fallback = "revoked"
    finally:
        observation_privacy.release_known_names(names_token)
        Conversation.objects.filter(
            pk=conversation.pk, turn_fence=conversation.turn_fence
        ).update(claim_until=None)
    result.pending_more = bool(unanswered_inbound(conversation, binding))
    return result


def _remember_unclear(conversation: Conversation, outcome) -> None:
    """A casa disse "não entendi": a conversa guarda, com o fence do turno (no máximo uma vez)."""
    if not getattr(outcome, "unclear", False):
        return
    from .intents import UNCLEAR_FLAG

    fence = getattr(conversation, "_turn_fence", conversation.turn_fence)
    locked = Conversation.objects.filter(pk=conversation.pk, turn_fence=fence).first()
    if locked is None:
        return
    flags = dict(locked.flags or {})
    flags[UNCLEAR_FLAG] = True
    Conversation.objects.filter(pk=conversation.pk, turn_fence=fence).update(flags=flags)
    conversation.flags = flags


def _save_memory(conversation: Conversation, outcome) -> None:
    """Memória da conversa (``dialogue``), na mesma transação e com o mesmo fence da resposta."""
    memory = getattr(outcome, "memory", None)
    if memory is None:
        return
    from . import dialogue

    memos = [memo for memo in getattr(outcome, "memory_memos", []) if memo]
    open_refs = [
        ref for ref, status in memory.facts.order_status.items() if status in dialogue.OPEN_ORDER_STATUSES
    ]
    dialogue.save_turn(conversation, memos, previous=memory.state, open_order_refs=open_refs)


def _prepare_reply(
    conversation,
    binding,
    text,
    *,
    quote_token="",
    disclosure=None,
    depends_on=None,
    purpose="reply",
    window_evidence=None,
    meter=None,
    receipts=frozenset(),
    customer_text="",
    house_rules_held=None,
    house_rules_found=(),
    conference=None,
    send_key="",
):
    """Grava a resposta para envio. Toda resposta passa aqui, e aqui passa pelas regras da casa.

    Na última trava só o conserto vale (R2, R10, R12) e a forma é medida (R11): o
    que precisa SEGURAR a resposta foi decidido antes, em ``run_turn``, onde a
    conversa ainda pode ir para a equipe. O que escapar até aqui é gravado no
    envelope e no log, para a régua contar.
    """
    from . import house_rules

    if purpose == "handoff_ack":
        receipts = frozenset(receipts) | {house_rules.HANDOFF, house_rules.TEAM_NOTIFIED}
    reviewed = house_rules.review(
        [text],
        house_rules.ReplyContext(
            receipts=frozenset(receipts),
            customer_text=customer_text,
            house_contacts=house_rules.house_contacts(),
        ),
    )
    text = reviewed.texts[0] if reviewed.texts else text
    if reviewed.held:
        logger.error(
            "concierge.house_rule_unenforced conversation=%s purpose=%s rules=%s",
            conversation.pk,
            purpose,
            ",".join(sorted({v.rule for v in reviewed.held})),
        )
    rules_envelope = house_rules.Review(
        violations=[*house_rules_found, *reviewed.violations]
    ).as_envelope()
    if house_rules_held:
        # O aviso de handoff que substituiu uma resposta segurada guarda o porquê.
        rules_envelope["replaced"] = house_rules_held
    return ConversationMessage.objects.create(
        conversation=conversation,
        binding=binding,
        role=ConversationMessage.Role.ASSISTANT,
        kind=ConversationMessage.Kind.REPLY,
        text=text,
        content=[{"type": "text", "text": text}],
        transport_state="prepared",
        envelope={
            "version": 3,
            "connection_key": binding.connection_key,
            "turn_fence": conversation.turn_fence,
            "purpose": purpose,
            "quote_token": quote_token,
            "disclosure": disclosure or {},
            "depends_on": depends_on,
            "inbound_max_id": getattr(conversation, "_inbound_max_id", None),
            "window_evidence": window_evidence,
            "content_hash": hashlib.sha256(text.encode()).hexdigest(),
            "house_rules": rules_envelope,
            # O que de fato aconteceu no turno (``house_rules``: verify, handoff, order...). O
            # corpus anonimizado lê daqui o resultado da conversa (``concierge/corpus``).
            "receipts": sorted(receipts),
            # A conferência antes do envio, em sombra (``concierge/conference``): só no
            # primeiro bloco do turno.
            **({"conference": conference} if conference else {}),
            # A chave de envio do motor do framework (``send:<decisão>``): a mesma chave nunca
            # envia duas vezes (``send_out_of_turn``).
            **({"send_key": send_key} if send_key else {}),
        },
        usage=_turn_usage(meter),
    )


def _turn_usage(meter) -> dict:
    """A régua do turno para ``ConversationMessage.usage``; medir nunca derruba o turno."""
    if meter is None:
        return {}
    try:
        return meter.as_usage(received_at=getattr(meter, "received_at", None))
    except Exception:
        logger.warning("concierge.metrics_failed", exc_info=True)
        return {}


def _next_attempt_no(message: ConversationMessage) -> int:
    current = message.outbound_attempts.aggregate(value=Max("attempt_no"))["value"] or 0
    return current + 1


@_observed("output")
def _dispatch_reply(conversation, message):
    from shopman.storefront.concierge import transport

    with transaction.atomic():
        current = Conversation.objects.select_for_update().get(pk=conversation.pk)
        message = ConversationMessage.objects.select_for_update().get(pk=message.pk)
        binding = ConversationBinding.objects.select_for_update().get(pk=message.binding_id)
        if message.transport_state != "prepared":
            return message
        purpose = message.envelope.get("purpose") or "reply"
        handoff_ack = purpose == "handoff_ack" and current.state == Conversation.State.HANDOFF
        enabled = (
            bool(
                config().get("enabled")
                and config().get("contract_version") == 3
                and operation_mode() == "assist"
            )
            if handoff_ack
            else is_enabled()
        )
        predecessor = message.envelope.get("depends_on")
        code = ""
        if operation_mode() == "observe":
            code = "observation_mode_cancelled"
        elif predecessor and not current.messages.filter(
            pk=predecessor, transport_state="accepted"
        ).exists():
            code = "preceding_block_pending"
        elif (
            not enabled
            or not is_allowed(binding)
            or (current.state != Conversation.State.ACTIVE and not handoff_ack)
            or message.envelope.get("connection_key") != binding.connection_key
        ):
            code = "contained"
        elif current.turn_fence != message.envelope.get("turn_fence"):
            code = "stale_turn"
        else:
            authorization = transport.response_authorization(
                binding,
                message.envelope.get("window_evidence"),
                timezone.now(),
                purpose=purpose,
            )
            if not authorization.allowed:
                code = authorization.code
        attempt = OutboundAttempt.objects.create(
            message=message,
            binding=binding,
            attempt_no=_next_attempt_no(message),
            state=(
                OutboundAttempt.State.NOT_APPLIED
                if code
                else OutboundAttempt.State.EXECUTING
            ),
            code=code,
            payload_hash=message.envelope.get("content_hash")
            or hashlib.sha256(message.text.encode()).hexdigest(),
            completed_at=timezone.now() if code else None,
        )
        message.transport_state = attempt.state
        message.envelope = {**message.envelope, "code": code, "attempt_no": attempt.attempt_no}
        message.save(update_fields=["transport_state", "envelope"])
    if attempt.state != OutboundAttempt.State.EXECUTING:
        # Entrar em observação é uma contenção deliberada. Não cria mensagem,
        # alerta ou tarefa para o operador e a saída cancelada não será revivida.
        if code != "observation_mode_cancelled":
            _alert(
                current,
                "concierge_output_blocked",
                "Resposta preparada e contida; verificar próxima ação de atendimento.",
            )
        return message
    try:
        outcome = transport.send_for(binding, message.text)
    except Exception as exc:
        logger.warning(
            "concierge.dispatch.acceptance_unconfirmed conversation=%s message=%s exception_type=%s",
            current.pk,
            message.pk,
            type(exc).__name__,
        )
        from .contracts import SendOutcome

        outcome = SendOutcome("unknown", "acceptance_unconfirmed")
    completed_at = timezone.now()
    try:
        with transaction.atomic():
            attempt = OutboundAttempt.objects.select_for_update().get(pk=attempt.pk)
            if attempt.state == OutboundAttempt.State.EXECUTING:
                attempt.state = outcome.state
                attempt.code = outcome.code
                attempt.provider_receipt_ref = outcome.provider_receipt_ref
                attempt.completed_at = completed_at
                attempt.save(
                    update_fields=["state", "code", "provider_receipt_ref", "completed_at"]
                )
                ConversationMessage.objects.filter(pk=message.pk).update(
                    transport_state=outcome.state,
                    envelope={**message.envelope, "code": outcome.code},
                )
    except IntegrityError:
        OutboundAttempt.objects.filter(pk=attempt.pk).update(
            state=OutboundAttempt.State.UNKNOWN,
            code="provider_receipt_conflict",
            provider_receipt_ref="",
            completed_at=completed_at,
        )
        ConversationMessage.objects.filter(pk=message.pk).update(
            transport_state=OutboundAttempt.State.UNKNOWN
        )
        outcome = type(outcome)("unknown", "provider_receipt_conflict")
    message.refresh_from_db()
    if outcome.state == "accepted":
        Conversation.objects.filter(pk=current.pk).update(last_outbound_at=completed_at)
        ConversationBinding.objects.filter(pk=binding.pk).update(last_outbound_at=completed_at)
    else:
        _alert(
            current,
            "concierge_output_pending",
            f"Resposta com resultado {outcome.state}; consultar evidência antes de agir.",
        )
    return message


def _send_reply(
    conversation: Conversation, binding: ConversationBinding, text: str, *, window_evidence=None
) -> ConversationMessage:
    return _dispatch_reply(
        conversation,
        _prepare_reply(
            conversation, binding, text, window_evidence=window_evidence
        ),
    )


def send_out_of_turn(
    conversation: Conversation, text: str, *, purpose: str = "reply", receipts=frozenset(), send_key: str = ""
) -> ConversationMessage | None:
    """Uma mensagem da casa ao cliente FORA de um turno, pelo mesmo caminho da resposta.

    A resposta da equipe a uma verificação (WP-05) e os avisos dos prazos (WP-06):
    nada aqui é texto de modelo. Vale tudo o que vale para a resposta do turno: as
    regras da casa (``_prepare_reply``, com os ``receipts`` de quem chama), a conversa
    ativa (``handoff_ack`` só com ela na equipe), o vínculo liberado e a janela de 24
    horas do WhatsApp (``transport.response_authorization``), com a prova de janela
    da última entrada do cliente. Não mexe no ``turn_fence``: um turno em andamento
    segue valendo. Devolve a mensagem com o desfecho do envio (``transport_state`` e
    ``envelope["code"]``), ou ``None`` quando a conversa não tem entrada por vínculo ativo.

    ``send_key``: a chave de envio do motor do framework. Com ela, a mesma chave devolve a
    mensagem já gravada e nunca grava outra (a conferência é feita com a conversa travada); se
    a gravada ficou só preparada (o processo caiu antes do envio), o envio dela é retomado.
    """
    with transaction.atomic():
        current = Conversation.objects.select_for_update().get(pk=conversation.pk)
        sent = (current.messages.filter(kind=ConversationMessage.Kind.REPLY, envelope__send_key=send_key).first()
                if send_key else None)
        if sent is not None:
            message = sent
        else:
            message = _prepare_out_of_turn(current, text, purpose=purpose, receipts=receipts, send_key=send_key)
            if message is None:
                return None
    return _dispatch_reply(current, message)  # só envia o que ainda está ``prepared``


def _prepare_out_of_turn(current, text, *, purpose, receipts, send_key):
    """A mensagem fora de turno, preparada com a conversa já travada por quem chama."""
    inbound = list(
        current.messages.filter(
            kind=ConversationMessage.Kind.INBOUND,
            binding__status=ConversationBinding.Status.ACTIVE,
        ).order_by("-pk")[:20]
    )
    if not inbound:
        return None
    binding = ConversationBinding.objects.get(pk=inbound[0].binding_id)
    evidence = _best_window_evidence(
        binding, [message for message in inbound if message.binding_id == binding.pk], purpose=purpose
    )
    current._inbound_max_id = inbound[0].pk
    return _prepare_reply(
        current, binding, text, purpose=purpose, window_evidence=evidence, receipts=frozenset(receipts),
        send_key=send_key,
    )


# ── Handoff ───────────────────────────────────────────────────────────


def _execute_handoff(binding: ConversationBinding, on: bool):
    """Sincroniza a atribuição idempotente e conserva incerteza por vínculo."""
    from shopman.storefront.concierge import transport

    ConversationBinding.objects.filter(pk=binding.pk).update(
        handoff_sync_state="executing"
    )
    try:
        outcome = transport.handoff_for(binding, on)
    except Exception as exc:
        logger.warning(
            "concierge.handoff.acceptance_unconfirmed binding=%s exception_type=%s",
            binding.pk,
            type(exc).__name__,
        )
        from .contracts import HandoffOutcome

        outcome = HandoffOutcome("unknown", "acceptance_unconfirmed")
    ConversationBinding.objects.filter(pk=binding.pk).update(
        handoff_sync_state=outcome.state
    )
    return outcome


def mark_handoff(
    conversation: Conversation,
    causal_binding: ConversationBinding,
    reason: str,
    *,
    consumed_ids=(),
    triage=None,
    meter=None,
    house_rules_held=None,
    ack_text: str = "",
    notify_team: bool = True,
) -> bool:
    """Transfere a posse local e sincroniza cada vínculo ativo.

    ``ack_text`` substitui o aviso de atendimento humano da casa
    (``CONCIERGE_HANDOFF_ACK``): intenções no plural, em que o aviso leva as dúvidas
    já respondidas e a frase de que a equipe foi chamada, e a Concierge recusando o
    acréscimo numa encomenda (o motivo e "já chamei a equipe"). Passa pelas regras
    da casa como qualquer aviso de handoff.

    ``meter`` (a régua do turno) vai para o aviso de handoff, quando há aviso.
    ``house_rules_held`` é a resposta que as regras da casa seguraram
    (``house_rules.Review.as_envelope``), gravada no envelope do aviso.

    ``notify_team=False`` quando quem passa a conversa à equipe JÁ é a equipe (alguém
    assumiu pelo cartão da verificação): sem cartão de "cliente esperando atendente".
    """
    with transaction.atomic():
        current = Conversation.objects.select_for_update().get(pk=conversation.pk)
        current.state = Conversation.State.HANDOFF
        current.turn_fence += 1
        current.claim_until = None
        current.handoff_reason = (reason or "")[:200]
        current.handoff_at = timezone.now()
        current.save(
            update_fields=[
                "state",
                "turn_fence",
                "claim_until",
                "handoff_reason",
                "handoff_at",
                "updated_at",
            ]
        )
        bindings = list(
            current.transport_bindings.select_for_update().filter(
                status=ConversationBinding.Status.ACTIVE
            )
        )
        ConversationBinding.objects.filter(pk__in=[item.pk for item in bindings]).update(
            handoff_sync_state="executing"
        )
        current.messages.filter(
            pk__in=consumed_ids,
            binding=causal_binding,
            kind=ConversationMessage.Kind.INBOUND,
            consumed_by__isnull=True,
        ).update(consumed_by=current.turn_fence)
        ConversationMessage.objects.create(
            conversation=current,
            role=ConversationMessage.Role.ASSISTANT,
            kind=ConversationMessage.Kind.NOTE,
            text="Atendimento humano solicitado. Contexto preservado.",
            envelope={
                "version": 3,
                "session_key": current.session_key,
                "order_ref": current.last_order_ref,
                "turn_fence": current.turn_fence,
            },
        )
    accepted = True
    for binding in bindings:
        outcome = _execute_handoff(binding, True)
        accepted &= outcome.state == "accepted"
    if not notify_team:
        pass
    elif triage is not None:
        _triage_alert(current, triage, synced=accepted)
    else:
        _alert(
            current,
            "concierge_handoff",
            (f"{reason}. " if house_rules_held else "")
            + "Atendimento solicitado; sincronização "
            + ("aceita em todos os vínculos." if accepted else "pendente em pelo menos um vínculo."),
        )
    if consumed_ids:
        consumed = list(
            ConversationMessage.objects.filter(
                pk__in=consumed_ids,
                binding=causal_binding,
                kind=ConversationMessage.Kind.INBOUND,
            ).order_by("pk")
        )
        current._inbound_max_id = max(consumed_ids)
        evidence = _best_window_evidence(
            causal_binding,
            consumed,
            purpose="handoff_ack",
        )
        ack = (ack_text or "").strip() or copy_message("CONCIERGE_HANDOFF_ACK")
        if ack:
            _dispatch_reply(
                current,
                _prepare_reply(
                    current,
                    causal_binding,
                    ack,
                    purpose="handoff_ack",
                    window_evidence=evidence,
                    meter=meter,
                    house_rules_held=house_rules_held,
                ),
            )
    conversation.refresh_from_db()
    return accepted


#: ``ConversationMessage.envelope["kind"]`` da nota da devolução. Ver docs/reference/data-schemas.md.
RETURN_NOTE = "returned_from_team"


def return_to_concierge(
    conversation: Conversation, *, answer_waiting: bool = False, reason: str = "", note: str = ""
) -> bool:
    """Reativa somente após aceite remoto em todos os vínculos ativos.

    A Concierge retoma relendo o domínio, não o diálogo (OC-13, J8 do plano omnicanal):
    o ManyChat não entrega ao Shopman o que a equipe escreve no Live Chat (D6: a Page API
    não tem leitura de mensagens nem assinatura de evento,
    ``evidence/conversational/whatsapp-window/message-identity-audit.json``; o External
    Request só dispara com a fala do cliente), então nada do que a casa perguntou antes
    da equipe vale. A
    memória recomeça do pedido aberto (``dialogue.after_team``), a pergunta de
    cancelamento no ar cai, e a nota da devolução grava o que o domínio dizia na hora
    (sacola, pedido aberto, avisos que saíram enquanto a equipe atendia).

    ``answer_waiting=False`` (a equipe devolveu, pelo Admin ou pela porta do framework):
    o que o cliente escreveu até aqui foi lido e respondido pela equipe, e a Concierge
    não executa de novo (N19). ``True`` só na volta sozinha do "vou verificar" vencido
    (#2836): ninguém da equipe assumiu, e a mensagem que acabou de chegar é respondida.

    ``reason`` e ``note``: a volta que não foi gesto de ninguém diz por que na nota do
    histórico (``handoff_deadlines``: o prazo sem atividade da equipe, #3583).
    """
    if not config().get("human_return_enabled") or not is_enabled():
        return False
    with transaction.atomic():
        current = Conversation.objects.select_for_update().get(pk=conversation.pk)
        bindings = list(
            current.transport_bindings.select_for_update().filter(
                status=ConversationBinding.Status.ACTIVE
            )
        )
        if (
            current.state != Conversation.State.HANDOFF
            or not bindings
            or any(not is_allowed(binding) for binding in bindings)
            or any(binding.handoff_sync_state == "executing" for binding in bindings)
        ):
            return False
        fence = current.turn_fence
        ConversationBinding.objects.filter(pk__in=[item.pk for item in bindings]).update(
            handoff_sync_state="executing"
        )
    outcomes = []
    for binding in bindings:
        outcome = _execute_handoff(binding, False)
        outcomes.append((binding, outcome))
    synced = all(outcome.state == "accepted" for _, outcome in outcomes)
    if not synced:
        # Retorno parcial pode deixar um canal com bot e outro com humano. Repor
        # a posse humana nos vínculos já aceitos é a compensação conservadora.
        for binding, outcome in outcomes:
            if outcome.state != "accepted":
                continue
            _execute_handoff(binding, True)
    restore_after_revalidation = False
    with transaction.atomic():
        current = Conversation.objects.select_for_update().get(pk=conversation.pk)
        if current.turn_fence != fence:
            return False
        bindings = list(
            current.transport_bindings.select_for_update().filter(
                status=ConversationBinding.Status.ACTIVE
            )
        )
        if synced and (not is_enabled() or any(not is_allowed(binding) for binding in bindings)):
            synced = False
            restore_after_revalidation = True
            ConversationBinding.objects.filter(pk__in=[item.pk for item in bindings]).update(
                handoff_sync_state="routing_mismatch"
            )
        if synced:
            from . import cancellation, dialogue, order_amendment

            team_since = current.handoff_at
            current.state = Conversation.State.ACTIVE
            current.turn_fence += 1
            current.handoff_reason = ""
            current.handoff_at = None
            # A equipe falou coisas que o sistema não vê (D6): a memória do diálogo cai e
            # recomeça do domínio, relido agora. A pergunta de cancelamento no ar cai junto:
            # um "sim" depois da volta nunca cancela pedido (C08). A alteração de pedido no ar
            # também (OC-11): um "confirmo" depois da volta nunca altera pedido.
            facts = dialogue.load_facts(current)
            flags = dict(current.flags or {})
            flags.pop(cancellation.PENDING_FLAG, None)
            flags.pop(order_amendment.PENDING_FLAG, None)
            memory = dialogue.after_team(facts, fence=current.turn_fence)
            if memory:
                flags[dialogue.FLAG_KEY] = memory
            else:
                flags.pop(dialogue.FLAG_KEY, None)
            current.flags = flags
            current.save(
                update_fields=[
                    "state",
                    "turn_fence",
                    "handoff_reason",
                    "handoff_at",
                    "flags",
                    "updated_at",
                ]
            )
            revoked = []
            if not answer_waiting:
                # O que o cliente escreveu até a devolução é do episódio da equipe: ela leu e
                # respondeu no Live Chat. A Concierge não executa de novo (N19).
                waiting = current.messages.filter(
                    kind=ConversationMessage.Kind.INBOUND, automation_eligible=True, consumed_by__isnull=True
                )
                revoked = list(waiting.order_by("pk").values_list("pk", flat=True))
                waiting.update(consumed_by=current.turn_fence)
            ConversationMessage.objects.create(
                conversation=current,
                role=ConversationMessage.Role.ASSISTANT,
                kind=ConversationMessage.Kind.NOTE,
                text=note or "Voltou para o concierge.",
                envelope={
                    "version": 3,
                    "kind": RETURN_NOTE,
                    "turn_fence": current.turn_fence,
                    "domain": _domain_on_return(current, facts, team_since=team_since),
                    "revoked_inbound_ids": revoked,
                    **({"reason": reason} if reason else {}),
                },
            )
            for binding in bindings:
                if unanswered_inbound(current, binding):
                    _enqueue_turn(current, binding)
    if restore_after_revalidation:
        for binding in bindings:
            _execute_handoff(binding, True)
    if not synced:
        _alert(
            current,
            "concierge_handoff_sync",
            "Retorno não confirmado em todos os vínculos. Atendimento humano mantido.",
        )
    conversation.refresh_from_db()
    if synced:
        # Voltou à Concierge: o cartão de atendimento humano desta conversa acabou.
        _close_card(conversation, "concierge_handoff", actor="concierge")
        _close_waiting_push(conversation)
    return synced


def _close_waiting_push(conversation: Conversation) -> None:
    """O aviso no bolso do dono de cliente esperando a equipe (#3583) acabou junto com o cartão."""
    from shopman.shop.services import concierge_handoff_alerts

    try:
        concierge_handoff_alerts.resolve(conversation.pk, outcome_code="returned_to_concierge")
    except Exception:
        logger.warning("concierge.waiting_push_close_failed conversation=%s", conversation.pk, exc_info=True)


def give_back_by_alert(alert_pk: int, *, actor: str):
    """O "Devolver à Concierge" do cartão do handoff no sino do Gestor (#3578): a mesma devolução do Admin
    (``return_to_concierge``), que fecha o cartão. Só a conversa daquele cartão, e só se ela está com a equipe."""
    from shopman.shop.concierge_verification import DeskResult

    conversation = (Conversation.objects.filter(**{f"flags__{ALERTS_FLAG}__concierge_handoff": int(alert_pk)})
                    .order_by("-pk").first())
    if conversation is None:
        return DeskResult(False, "not_found")
    if conversation.state != Conversation.State.HANDOFF:
        return DeskResult(False, "not_with_team")
    if not return_to_concierge(conversation):
        return DeskResult(False, "not_returned")
    logger.info("concierge.give_back conversation=%s actor=%s", conversation.pk, actor)
    return DeskResult(True)


def _domain_on_return(conversation: Conversation, facts, *, team_since) -> dict:
    """O que o domínio dizia na devolução: o que a Concierge relê, gravado para quem audita.

    Sacola e pedidos vêm dos fatos já lidos (``dialogue.load_facts``); os avisos de pedido
    são as notas que a notificação gravou na conversa (OC-10) desde que a equipe assumiu.
    """
    from shopman.shop.services.notification import ORDER_NOTICE_NOTE

    notices = []
    if team_since is not None:
        notices = [
            {"order_ref": (envelope or {}).get("order_ref", ""), "template": (envelope or {}).get("template", ""),
             "at": created_at.isoformat()}
            for envelope, created_at in conversation.messages.filter(
                kind=ConversationMessage.Kind.NOTE, envelope__kind=ORDER_NOTICE_NOTE, created_at__gte=team_since
            ).order_by("pk").values_list("envelope", "created_at")
        ]
    open_order = facts.open_order
    return {
        "session_key": conversation.session_key,
        "cart": [{"sku": sku, "qty": str(line.get("qty") or "")} for sku, line in facts.cart.items()],
        "open_order": {"ref": open_order.ref, "status": open_order.status} if open_order else None,
        "notices": notices,
    }


#: Falhas seguidas da resposta automática antes de a conversa ir para a equipe.
FAILURES_BEFORE_TEAM = 2


def _triage_alert(conversation: Conversation, triage, *, synced: bool) -> None:
    """O cartão do operador. Equipe vai ao sino do Gestor; outra mesa, ao Admin.

    O tipo decide o público (``OperatorAlert.audience_for_type``):
    ``concierge_handoff`` é de pedidos e aparece no sino do Gestor mesmo sem
    pedido na conversa; ``concierge_other_desk`` fica na operação geral, no
    Admin, e não acorda o balcão.
    """
    from .triage import OTHER_DESK, alert_message, handoff_message

    alert_type = "concierge_other_desk" if triage.destination == OTHER_DESK else "concierge_handoff"
    # O handoff traz só a fala do cliente: o título (quem e por quê) a projeção escreve,
    # e o botão diz onde responder. A outra mesa segue com o resumo para o Admin.
    if alert_type != "concierge_handoff":
        message = alert_message(conversation, triage)
    elif triage.escalated_by == "verification_timeout":
        # O prazo do "vou verificar" venceu: o motivo e a pergunta do cliente, juntos
        # (coordenação, 20/11/2026), pelo resumo que a verificação já escreve.
        message = triage.summary
    else:
        message = handoff_message(conversation)
    if not synced:
        message = "\n".join(
            line for line in (message, "O ManyChat não confirmou que a conversa passou para a equipe.") if line
        )
    _conversation_card(
        conversation,
        alert_type,
        message,
        intent=triage.intent,
        urgency=triage.urgency,
        destination=triage.destination,
    )


def _alert(conversation: Conversation, alert_type: str, message: str) -> None:
    _conversation_card(conversation, alert_type, message)


#: ``Conversation.flags["alerts"]`` = ``{tipo: pk}``: o cartão aberto de cada tipo da conversa.
ALERTS_FLAG = "alerts"
#: Os cartões que pedem gente agora: cor de erro e no topo do Gestor (``AlertSpec.on_screen``).
_URGENT_CARDS = frozenset({"concierge_handoff"})


def _conversation_card(conversation: Conversation, alert_type: str, message: str, **fields) -> None:
    """UM cartão aberto por conversa e tipo, e todo acontecimento novo o traz de volta.

    Medido em 19/11/2026 às 22h16Z: o handoff abriu e NENHUM aviso nasceu. O cartão de
    antes da mesma conversa ainda estava aberto (já visto), e o debounce por texto calou o
    novo. Agora o cartão aberto é reaberto (mensagem nova, sem o Visto, de novo na tela);
    fechado ou inexistente, nasce outro. O ``pk`` fica na conversa, e o botão "Abrir
    conversa" sai da projeção do sino por ele (sem caminho escrito na mensagem).
    """
    from shopman.shop.adapters import alert as alert_adapter

    severity = "error" if alert_type in _URGENT_CARDS else "warning"
    try:
        known = ((conversation.flags or {}).get(ALERTS_FLAG) or {}).get(alert_type)
        if known and alert_adapter.revise(int(known), message=message, severity=severity, reopen=True):
            return
        from shopman.shop.services.observability import create_operator_alert

        alert = create_operator_alert(
            type=alert_type,
            severity=severity,
            message=message,
            stamp_dedupe=False,
            order_ref=conversation.last_order_ref,
            conversation_id=conversation.pk,
            owner_role="atendimento",
            action="inspect_conversation",
            **fields,
        )
        if alert is None:
            return
        with transaction.atomic():
            locked = Conversation.objects.select_for_update().get(pk=conversation.pk)
            flags = dict(locked.flags or {})
            flags[ALERTS_FLAG] = {**(flags.get(ALERTS_FLAG) or {}), alert_type: alert.pk}
            Conversation.objects.filter(pk=conversation.pk).update(flags=flags)
            conversation.flags = flags
    except Exception:
        logger.warning("concierge.alert_failed type=%s conversation=%s", alert_type, conversation.pk, exc_info=True)


def _close_card(conversation: Conversation, alert_type: str, *, actor: str) -> None:
    """A causa do cartão acabou (a conversa voltou à Concierge): ele sai do sino e do topo."""
    from shopman.shop.adapters import alert as alert_adapter

    known = ((conversation.flags or {}).get(ALERTS_FLAG) or {}).get(alert_type)
    if not known:
        return
    try:
        alert_adapter.resolve_pk(int(known), actor=actor)
    except Exception:
        logger.warning("concierge.alert_close_failed type=%s conversation=%s", alert_type, conversation.pk, exc_info=True)


def recover_pending(*, limit=100):
    """Recupera claims e trabalho v3 sem repetir uma saída já iniciada."""
    from shopman.orderman.models import Directive

    now = timezone.now()
    stale_at = now - timedelta(seconds=120)
    counts = {"queued": 0, "unknown": 0}
    pending = ConversationMessage.objects.filter(conversation_id=OuterRef("pk")).filter(
        Q(
            kind=ConversationMessage.Kind.INBOUND,
            automation_eligible=True,
            envelope__version=3,
            consumed_by__isnull=True,
        )
        | Q(transport_state__in=["prepared", "executing"])
    )
    stale_handoff = ConversationBinding.objects.filter(
        conversation_id=OuterRef("pk"),
        handoff_sync_state="executing",
        updated_at__lte=stale_at,
    )
    ids = list(
        Conversation.objects.annotate(
            has_pending=Exists(pending), has_stale_handoff=Exists(stale_handoff)
        )
        .filter(Q(claim_until__isnull=True) | Q(claim_until__lte=now))
        .filter(
            Q(has_pending=True)
            | Q(has_stale_handoff=True)
            | Q(claim_until__lte=now)
        )
        .order_by("last_inbound_at", "id")
        .values_list("id", flat=True)[:limit]
    )
    for conversation_id in ids:
        prepared = []
        with transaction.atomic():
            conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
            if conversation.claim_until and conversation.claim_until > now:
                continue
            if conversation.claim_until:
                conversation.turn_fence += 1
                conversation.claim_until = None
                conversation.save(update_fields=["turn_fence", "claim_until"])
            attempts = OutboundAttempt.objects.select_for_update().filter(
                message__conversation=conversation,
                state=OutboundAttempt.State.EXECUTING,
            )
            unknown = attempts.update(
                state=OutboundAttempt.State.UNKNOWN,
                code="worker_interrupted",
                completed_at=now,
            )
            conversation.messages.filter(transport_state="executing").update(
                transport_state="unknown"
            )
            counts["unknown"] += unknown
            if unknown:
                _alert(
                    conversation,
                    "concierge_output_pending",
                    "Processo interrompido após iniciar envio. Resultado desconhecido; não repetir.",
                )
            ConversationBinding.objects.filter(
                conversation=conversation,
                handoff_sync_state="executing",
                updated_at__lte=stale_at,
            ).update(handoff_sync_state="unknown")
            Directive.objects.filter(
                topic=TURN_TOPIC,
                payload__conversation_id=conversation_id,
                status="running",
                started_at__lt=stale_at,
            ).update(
                status="failed",
                error_code="claim_expired",
                last_error="recovered by conversation fence",
            )
            if is_enabled() and conversation.state == Conversation.State.ACTIVE:
                for binding in conversation.transport_bindings.filter(
                    status=ConversationBinding.Status.ACTIVE
                ):
                    if unanswered_inbound(conversation, binding):
                        _enqueue_turn(conversation, binding)
                        counts["queued"] += 1
            prepared = list(
                conversation.messages.select_related("binding").filter(
                    transport_state="prepared", envelope__version=3
                )
            )
            for message in prepared:
                envelope = message.envelope
                max_id = envelope.get("inbound_max_id")
                unchanged = bool(max_id) and not conversation.messages.filter(
                    kind=ConversationMessage.Kind.INBOUND,
                    automation_eligible=True,
                    pk__gt=max_id,
                ).exists()
                quote_token = envelope.get("quote_token")
                if quote_token and quote_token != (conversation.quote or {}).get("token"):
                    unchanged = False
                if unchanged and conversation.state == Conversation.State.ACTIVE:
                    message.envelope = {
                        **envelope,
                        "previous_fence": envelope.get("turn_fence"),
                        "turn_fence": conversation.turn_fence,
                    }
                    message.save(update_fields=["envelope"])
                else:
                    message.transport_state = "not_applied"
                    message.envelope = {**envelope, "code": "stale_prepared_output"}
                    message.save(update_fields=["transport_state", "envelope"])
        for message in prepared:
            message.refresh_from_db()
            if message.transport_state == "prepared":
                _dispatch_reply(conversation, message)
    return counts


def retry_not_applied(conversation_id, message_id):
    """Nova tentativa somente quando o fornecedor comprovou não aplicação."""
    if not config().get("output_retry_enabled"):
        return False
    with transaction.atomic():
        conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
        message = conversation.messages.select_for_update().get(
            pk=message_id, kind=ConversationMessage.Kind.REPLY
        )
        binding = ConversationBinding.objects.select_for_update().filter(
            pk=message.binding_id,
            conversation=conversation,
        ).first()
        if (
            message.transport_state != "not_applied"
            or message.envelope.get("code") == "observation_mode_cancelled"
            or binding is None
            or conversation.state != Conversation.State.ACTIVE
            or not is_enabled()
            or not is_allowed(binding)
        ):
            return False
        last_attempt = message.outbound_attempts.order_by("-attempt_no").first()
        if last_attempt is None or last_attempt.state != OutboundAttempt.State.NOT_APPLIED:
            return False
        max_id = message.envelope.get("inbound_max_id")
        if not max_id or conversation.messages.filter(
            kind=ConversationMessage.Kind.INBOUND,
            automation_eligible=True,
            pk__gt=max_id,
        ).exists():
            return False
        quote_token = message.envelope.get("quote_token")
        if quote_token and quote_token != (conversation.quote or {}).get("token"):
            return False
        predecessor = message.envelope.get("depends_on")
        if predecessor and not conversation.messages.filter(
            pk=predecessor, transport_state="accepted"
        ).exists():
            return False
        message.transport_state = "prepared"
        message.envelope = {
            **message.envelope,
            "turn_fence": conversation.turn_fence,
            "explicit_retry": int(message.envelope.get("explicit_retry", 0)) + 1,
        }
        message.save(update_fields=["transport_state", "envelope"])
    message = _dispatch_reply(conversation, message)
    return message.transport_state == "accepted"


def apply_delivery_receipt(
    binding: ConversationBinding, provider_receipt_ref: str, state: str
) -> bool:
    """Aplica callback monotônico ao recibo exato do fornecedor."""
    from shopman.storefront.concierge import transport

    ranks = {"accepted": 1, "delivered": 2, "read": 3}
    adapter = transport.adapter_for(binding)
    if (
        state not in ranks
        or not provider_receipt_ref
        or adapter is None
        or not adapter.capabilities.delivery_receipts
    ):
        return False
    with transaction.atomic():
        attempt = (
            OutboundAttempt.objects.select_for_update()
            .select_related("message")
            .filter(binding=binding, provider_receipt_ref=provider_receipt_ref)
            .first()
        )
        if attempt is None or attempt.state not in ranks or ranks[state] < ranks[attempt.state]:
            return False
        if ranks[state] == ranks[attempt.state]:
            return True
        attempt.state = state
        attempt.completed_at = timezone.now()
        attempt.save(update_fields=["state", "completed_at"])
        attempt.message.transport_state = state
        attempt.message.save(update_fields=["transport_state"])
    return True
