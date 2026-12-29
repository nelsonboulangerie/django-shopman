"""
Notification service.

Adapter: get_adapter("notification", channel=...) → notification_manychat / email / console

- send(): ASYNC — cria Directive para processamento posterior pelo handler.
- deliver_order_notification(): SYNC — executa a cadeia de backends diretamente.
  Chamado pelo NotificationSendHandler após resolver o pedido.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.models import Directive
from shopman.utils.formatting import format_clock
from shopman.utils.monetary import format_money

from shopman.shop.notifications import notify
from shopman.shop.services.order_helpers import is_test_order

logger = logging.getLogger(__name__)

TOPIC = "notification.send"

#: O aviso que leva a cobrança do pedido remoto anotado no PDV.
PAYMENT_LINK_TEMPLATE = "payment_link_sent"
PAYMENT_PIX_TEMPLATE = "payment_requested"

#: Avisos CRÍTICOS: os que o cliente PRECISA receber para a venda acontecer.
#:
#: - ``payment_link_sent``: é a cobrança inteira do pedido remoto anotado no
#:   PDV. Se não chega, a casa espera um dinheiro que ninguém pediu (O3b, 30/09:
#:   "despachado 2×, entregue 0").
#: - ``order_accepted``: é a confirmação do pedido ("Pedido confirmado, o total
#:   é…"). Sem ela o cliente não sabe que a casa vai preparar.
#:
#: Só nestes a cadeia trata "aceito sem comprovante" e "aceite ambíguo" como
#: NÃO entregue e segue para o próximo canal (e-mail, SMS). É decisão do dono
#: (D3, 01/10/2026): recibo vale mais que silêncio, e a mensagem em dobro é o
#: preço aceito. Nos demais avisos o primeiro aceite encerra a cadeia, como
#: sempre: ligar o fallback em massa custaria SMS e viraria spam.
#: Estados e limites de cada canal: ``docs/reference/comprovante-de-entrega.md``.
CRITICAL_NOTIFICATION_TEMPLATES = frozenset({PAYMENT_LINK_TEMPLATE, "order_accepted"})

#: Comprovante de um envio aceito (``notification_delivery.proof``).
#: ``receipt``: o provedor devolveu identificador da mensagem;
#: ``no_receipt``: o provedor só disse "ok", sem identificador nenhum.
PROOF_RECEIPT = "receipt"
PROOF_NO_RECEIPT = "no_receipt"

#: Intervalo mínimo entre dois reenvios do MESMO aviso. Clique duplo, operador
#: ansioso e cliente que "ainda não viu" em 30 s não podem virar três mensagens.
RESEND_MIN_INTERVAL_SECONDS = 60

_ACTIVE_NOTIFICATION_TEMPLATES = frozenset(
    {
        "payment_requested",
        # Link de pagamento do pedido remoto anotado no PDV: é a cobrança inteira
        # — se não chega, a casa fica esperando um dinheiro que ninguém pediu.
        "payment_link_sent",
        "payment_failed",
        "order_ready",
        "order_ready_pickup",
        "order_ready_delivery",
        "order_dispatched",
        "order_delivered",
        "order_cancelled",
        "order_rejected",
        # Fila de espera (WP-P2E): os dois lados do "nunca silencioso". O
        # chamado tem prazo e a saída tira a vaga — nenhum dos dois pode
        # depender de o cliente abrir a tela por conta própria.
        "waitlist_available",
        "waitlist_released",
        # "Avisar o cliente" (WP-G07): o Caixa tocou para avisar. Sem canal, o
        # recibo diz que falhou; nunca some como "não precisava".
        "order_delayed",
        "order_item_missing",
        "order_reschedule_needed",
    }
)

_BACKEND_CHANNELS = {
    "manychat": "whatsapp",
    "sms": "sms",
    "email": "email",
    "push": "push",
    "webhook": "webhook",
    "console": "console",
}

_ORIGIN_CHANNELS = {"whatsapp", "instagram", "web"}

_DELIVERY_PAYLOAD_KEY = "notification_delivery"

_IDENTITY_KNOWN = "known"
_IDENTITY_ABSENT = "absent"
_IDENTITY_UNAVAILABLE = "unavailable"


def send(order, template: str, *, occurrence: str = "", **extra) -> None:
    """
    Schedule a notification for the order.

    Creates a Directive with topic="notification.send". The handler that
    processes the Directive resolves the adapter, builds context, and
    executes the configured fallback chain (for example, manychat → sms → email).

    ``occurrence`` distingue avisos legítimos repetidos do MESMO tipo no mesmo
    pedido (a segunda troca de data, a terceira edição): entra na chave de
    dedupe (``…:<template>:<occurrence>``). Sem ele, o aviso é um por pedido —
    o retry de quem chamou continua não mandando dois.

    ASYNC — does not block the request.
    """
    # Pedido de teste de marketplace: o payload de homologação traz um telefone
    # que não é do cliente nenhum (o 0800 do iFood). Ele passa pelo guarda de
    # pedido sem contato e a casa acaba mandando mensagem de verdade, pela API
    # do ManyChat, para o número de um terceiro.
    if is_test_order(order):
        logger.info(
            "notification.send: pedido de teste order=%s template=%s — aviso suprimido",
            order.ref,
            template,
        )
        return

    # Carga de dados não é pedido de ninguém: no processo do ``seed``
    # (``_external.suppress``) o aviso do cenário nem entra na fila. O handler já pula
    # o que o seed despacha na hora, mas o que fica na fila (criado dentro de outro
    # handler, sem despacho na hora) o worker mandaria depois, fora do seed, para os
    # telefones do cenário (DEV-2026-1376).
    from shopman.shop.adapters._external import suppressed_reason

    if suppressed_reason() is not None:
        logger.info(
            "notification.send: processo suprimido (%s) order=%s template=%s; aviso não se pede",
            suppressed_reason(),
            order.ref,
            template,
        )
        return

    template = _canonical_template(template)
    dedupe_key = _dedupe_key(order, template)
    if occurrence:
        dedupe_key = f"{dedupe_key}:{occurrence}"

    payload = {
        "order_ref": order.ref,
        "channel_ref": order.channel_ref or "",
        "template": template,
        "requires_active_notification": requires_active_notification(template),
    }
    payload.update(extra)

    # Include origin_channel for routing
    origin = (order.data or {}).get("origin_channel")
    if origin in _ORIGIN_CHANNELS:
        payload["origin_channel"] = origin

    customer_ref = _customer_ref(order)
    if customer_ref:
        payload["customer_ref"] = customer_ref

    from shopman.shop.directives import (
        NOTIFICATION_ORIGINAL_RECEIPT_SCOPE,
        create_persistently_deduped,
    )

    created = create_persistently_deduped(
        topic=TOPIC,
        payload=payload,
        dedupe_key=dedupe_key,
        receipt_scope=NOTIFICATION_ORIGINAL_RECEIPT_SCOPE,
    )
    if created is None:
        logger.info(
            "notification.send: skipped duplicate %s for order %s",
            template,
            order.ref,
        )
        return

    logger.info("notification.send: queued %s for order %s", template, order.ref)


class NotificationResendRefused(Exception):
    """Reenvio recusado por um guarda de negócio.

    ``code`` é estável (a tela decide por ele), ``message`` é a frase que o
    operador lê, ``status`` o HTTP que a view devolve. Não é erro de programa:
    é a casa dizendo por que NÃO vai mandar de novo.
    """

    def __init__(self, code: str, message: str, *, status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def latest_delivery(order, template: str) -> Directive | None:
    """A última Directive deste aviso para este pedido — envio original ou reenvio."""
    return (
        Directive.objects.filter(
            topic=TOPIC,
            payload__order_ref=order.ref,
            payload__template=_canonical_template(template),
        )
        .order_by("-created_at", "-pk")
        .first()
    )


def delivery_uncertainty_refusal(order, template: str) -> NotificationResendRefused | None:
    """Unresolved transport evidence fences a new gesture as well as a retry."""
    history = Directive.objects.filter(
        topic=TOPIC, payload__order_ref=order.ref,
        payload__template=_canonical_template(template),
    )
    uncertain = history.filter(payload__notification_delivery__status__in=["started", "unknown"]).exists()
    if not uncertain:
        for payload in history.filter(status=Directive.Status.FAILED).values_list("payload", flat=True):
            evidence = (payload or {}).get("notification_delivery") or {}
            if evidence.get("status") not in {"accepted", "skipped"} and evidence.get("outcome") != "not_applied":
                uncertain = True
                break
    if uncertain:
        latest = history.order_by("-created_at", "-pk").first()
        latest_evidence = ((latest.payload or {}).get("notification_delivery") or {}) if latest else {}
        # A única evidência incerta pode ser o texto livre do link, que a Meta pode
        # não entregar. Qualquer outro salto sem resposta (timeout, 5xx) ou falha
        # sem ``not_applied`` continua barrando o reenvio: ali não se sabe se a
        # mensagem saiu. O marcador nasce no adapter do ManyChat.
        only_free_text = True
        for directive in history.order_by("created_at", "pk"):
            evidence = (directive.payload or {}).get("notification_delivery") or {}
            status = evidence.get("status")
            if status in {"started", "unknown"}:
                if evidence.get("reason") != "free_text_unconfirmed":
                    only_free_text = False
                    break
                # A mesma Directive pode ter tentado outro canal antes ou depois
                # do texto livre: um salto unknown de timeout/5xx continua barrando.
                if any(
                    attempt.get("outcome") == "unknown" and attempt.get("error") != "free_text_unconfirmed"
                    for attempt in evidence.get("attempts") or []
                ):
                    only_free_text = False
                    break
            elif directive.status == Directive.Status.FAILED:
                if evidence.get("status") not in {"accepted", "skipped"} and evidence.get("outcome") != "not_applied":
                    only_free_text = False
                    break
        if (
            _canonical_template(template) == PAYMENT_LINK_TEMPLATE
            and latest_evidence.get("status") == "unknown"
            and latest_evidence.get("reason") == "free_text_unconfirmed"
            and only_free_text
        ):
            # O ManyChat aceitou o texto livre do link sem flow aprovado, e a Meta
            # pode não ter entregado. A operadora já foi avisada para perguntar ao
            # cliente; depois da resposta dele, o reenvio é a saída e não pode
            # ficar travado para sempre (O3).
            return None
        return NotificationResendRefused(
            "notification_acceptance_unknown",
            # Quem lê é o operador: a frase diz o que houve e o que fazer, sem mandar
            # a "o responsável", que não existe na tela (P2-22, #2705 item 4).
            "O envio anterior ficou sem resposta do provedor e pode ter chegado. "
            "Pergunte ao cliente antes de mandar de novo, para não chegar duas vezes.",
        )
    return None


def resend(order, template: str, *, min_interval_seconds: int = RESEND_MIN_INTERVAL_SECONDS) -> Directive:
    """Enfileira de novo um aviso já enviado, apesar do dedupe de ``send``.

    Cada reenvio é UMA Directive nova, com a chave de dedupe do envio original
    mais um sufixo de tentativa (``…:resend:<n>``, ``n`` = quantas Directives
    deste pedido+template já existem + 1). Assim retry, backoff e escalada para
    ``OperatorAlert`` vêm de graça do ``NotificationSendHandler``, e o dedupe do
    envio original fica intacto — um retry do PDV continua não mandando duas.

    Dois guardas, os dois sobre a HISTÓRIA e não sobre o pedido:

    - envio anterior ainda ``queued``/``running`` → recusa ``notification_send_pending``.
      Enfileirar por cima faria o cliente receber duas mensagens quando o worker
      voltasse (ou nenhuma, pelo mesmo motivo da primeira);
    - último envio há menos de ``min_interval_seconds`` → ``notification_resend_too_soon``.

    O clique duplo no MESMO segundo passa pelos dois guardas com o mesmo ``n``;
    o receipt permanente recusa o segundo INSERT e devolvemos a Directive que o
    primeiro criou — nunca duas.
    """
    template = _canonical_template(template)
    refusal = delivery_uncertainty_refusal(order, template)
    if refusal is not None:
        raise refusal
    history = Directive.objects.filter(topic=TOPIC, payload__order_ref=order.ref, payload__template=template)
    latest = history.order_by("-created_at", "-pk").first()
    if latest is not None:
        if latest.status in (Directive.Status.QUEUED, Directive.Status.RUNNING):
            raise NotificationResendRefused(
                "notification_send_pending",
                "O envio anterior ainda está em andamento. Aguarde um instante.",
            )
        age = (timezone.now() - latest.created_at).total_seconds()
        if age < min_interval_seconds:
            wait = max(1, int(min_interval_seconds - age))
            raise NotificationResendRefused(
                "notification_resend_too_soon",
                f"Acabamos de enviar. Aguarde {wait} s para reenviar.",
            )

    attempt = history.count() + 1
    dedupe_key = f"{_dedupe_key(order, template)}:resend:{attempt}"
    payload = {
        "order_ref": order.ref,
        "channel_ref": order.channel_ref or "",
        "template": template,
        "requires_active_notification": requires_active_notification(template),
    }
    origin = (order.data or {}).get("origin_channel")
    if origin in _ORIGIN_CHANNELS:
        payload["origin_channel"] = origin
    customer_ref = _customer_ref(order)
    if customer_ref:
        payload["customer_ref"] = customer_ref

    from shopman.shop.directives import (
        NOTIFICATION_RESEND_RECEIPT_SCOPE,
        create_persistently_deduped,
    )

    created = create_persistently_deduped(
        topic=TOPIC,
        payload=payload,
        dedupe_key=dedupe_key,
        receipt_scope=NOTIFICATION_RESEND_RECEIPT_SCOPE,
    )
    if created is None:
        # Corrida: o outro clique do mesmo segundo já enfileirou este reenvio.
        existing = Directive.objects.filter(topic=TOPIC, dedupe_key=dedupe_key).order_by("-pk").first()
        if existing is None:  # pragma: no cover — a constraint garante que existe
            raise NotificationResendRefused("notification_send_pending", "Reenvio já em andamento.")
        logger.info("notification.resend: joined in-flight resend %s for order %s", template, order.ref)
        return existing

    logger.info("notification.resend: queued %s #%d for order %s", template, attempt, order.ref)
    return created


#: O balcão recebeu e cancelou a cobrança digital (``payment.counter_takeover``).
PAYMENT_TAKEN_OVER_AT_COUNTER = "payment_taken_over_at_counter"


def _taken_over_at_counter_refusal() -> NotificationResendRefused:
    return NotificationResendRefused(
        PAYMENT_TAKEN_OVER_AT_COUNTER,
        "O cliente pagou no balcão: a cobrança online foi cancelada.",
    )


def payment_link_resend_refusal(order, *, check_delivery: bool = True) -> NotificationResendRefused | None:
    """Por que este pedido NÃO aceita reenvio do link — ou ``None`` se aceita.

    Só o que é do PEDIDO (forma, URL, cancelamento, captura, vencimento). Os
    guardas de cadência (envio em andamento, cedo demais) são de ``resend`` e
    só se decidem na hora do gesto. A projection do gestor usa esta função
    para mostrar ou esconder o botão; ``resend_payment_link`` usa a mesma para
    recusar — um dono só para a regra, e a tela nunca oferece o que o servidor
    vai negar.

    Reenvio manda a MESMA URL enquanto ela vale. Não existe regenerar: link
    vencido é pedido que a máquina de timeout cancela, e o caminho é refazer a
    venda.
    """
    payment = (order.data or {}).get("payment") or {}
    if payment.get("counter_takeover"):
        return _taken_over_at_counter_refusal()
    if str(payment.get("method") or "").strip().lower() != "link" or not payment.get("checkout_url"):
        return NotificationResendRefused("payment_link_unavailable", "Este pedido não tem link de pagamento.")
    if order.status == "cancelled":
        return NotificationResendRefused(
            "payment_link_order_cancelled",
            "Pedido cancelado: o link não vale mais. Refaça a venda para cobrar de novo.",
        )

    from shopman.shop.services import payment as payment_svc

    if payment_svc.has_sufficient_captured_payment(order):
        return NotificationResendRefused("payment_link_already_paid", "O cliente já pagou este pedido.")

    expires_at = _parse_expires_at(payment.get("expires_at"))
    if expires_at is not None and expires_at <= timezone.now():
        return NotificationResendRefused(
            "payment_link_expired",
            "O link venceu. Refaça a venda para gerar um novo.",
        )
    if check_delivery:
        refusal = delivery_uncertainty_refusal(order, PAYMENT_LINK_TEMPLATE)
        if refusal is not None:
            return refusal
    return None


def payment_link_revision(order) -> str:
    from shopman.shop.services.remote_mutations import mutation_fingerprint

    last = latest_delivery(order, PAYMENT_LINK_TEMPLATE)
    return mutation_fingerprint({"version": 1, "ref": order.ref, "status": order.status,
        "payment": (order.data or {}).get("payment"),
        "delivery": [last.pk, last.status, last.updated_at.isoformat()] if last else None})


@transaction.atomic
def resend_payment_link(order, *, expected_revision=None) -> Directive:
    """Reenvia o aviso ``payment_link_sent`` — o gesto do operador quando o cliente diz "não chegou".

    Guardas do pedido (``payment_link_resend_refusal``) e de cadência
    (``resend``); as recusas de cadência ganham o prefixo do link para a tela
    falar um vocabulário só (``payment_link_send_pending``,
    ``payment_link_resend_too_soon``).
    """
    from shopman.orderman.models import Order
    from shopman.payman.models import PaymentIntent

    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    list(PaymentIntent.objects.select_for_update().filter(order_ref=order.ref).order_by("pk"))
    if expected_revision is not None and payment_link_revision(order) != expected_revision:
        raise NotificationResendRefused("payment_link_changed", "O link ou envio mudou. Confira o estado atual antes de reenviar.")
    refusal = payment_link_resend_refusal(order)
    if refusal is not None:
        raise refusal
    try:
        return resend(order, PAYMENT_LINK_TEMPLATE)
    except NotificationResendRefused as exc:
        raise NotificationResendRefused(
            exc.code.replace("notification_", "payment_link_", 1), exc.message, status=exc.status
        ) from exc


def payment_notice_template(order) -> str:
    """Template de cobrança escolhido pelo servidor, nunca pelo navegador."""
    method = str(((order.data or {}).get("payment") or {}).get("method") or "").strip().lower()
    if method == "pix":
        return PAYMENT_PIX_TEMPLATE
    if method == "link":
        return PAYMENT_LINK_TEMPLATE
    return ""


def payment_notice_refusal(order) -> NotificationResendRefused | None:
    """Guarda comum do gesto de enviar/re-enviar uma cobrança do PDV."""
    if ((order.data or {}).get("payment") or {}).get("counter_takeover"):
        return _taken_over_at_counter_refusal()
    template = payment_notice_template(order)
    if not template:
        return NotificationResendRefused("payment_notice_unavailable", "Este pedido não tem cobrança que possa ser enviada.")
    if template == PAYMENT_LINK_TEMPLATE:
        return payment_link_resend_refusal(order, check_delivery=False)

    payment = (order.data or {}).get("payment") or {}
    if not payment.get("copy_paste"):
        return NotificationResendRefused("payment_pix_unavailable", "O código PIX ainda não está disponível.")
    if order.status == "cancelled":
        return NotificationResendRefused("payment_notice_order_cancelled", "Pedido cancelado: a cobrança não pode ser enviada.")
    from shopman.shop.services import payment as payment_svc

    if payment_svc.has_sufficient_captured_payment(order):
        return NotificationResendRefused("payment_notice_already_paid", "O cliente já pagou este pedido.")
    expires_at = _parse_expires_at(payment.get("expires_at"))
    if expires_at is not None and expires_at <= timezone.now():
        return NotificationResendRefused("payment_notice_expired", "A cobrança venceu. Gere um novo pagamento.")
    customer = (order.data or {}).get("customer") or {}
    if not isinstance(customer, dict):
        customer = {}
    if not (customer_contact_phone(order) or customer.get("email")):
        return NotificationResendRefused(
            "payment_notice_contact_required", "Identifique o cliente com WhatsApp ou e-mail para enviar a cobrança.",
        )
    return None


@transaction.atomic
def send_or_resend_payment_notice(order, *, action: str) -> Directive:
    """Executa o gesto explícito do POS com idempotência e guardas de cadência."""
    from shopman.orderman.models import Order

    order = Order.objects.select_for_update().get(pk=order.pk)
    refusal = payment_notice_refusal(order)
    if refusal is not None:
        raise refusal
    template = payment_notice_template(order)
    latest = latest_delivery(order, template)
    if action == "send":
        if latest is not None:
            return latest
        send(order, template)
        created = latest_delivery(order, template)
        if created is None:  # pragma: no cover - receipt persistente garante a linha
            raise NotificationResendRefused("payment_notice_not_queued", "Não foi possível colocar o envio na fila.")
        return created
    if action != "resend":
        raise NotificationResendRefused("payment_notice_action_invalid", "Escolha enviar ou reenviar.", status=400)
    try:
        return resend(order, template)
    except NotificationResendRefused as exc:
        raise NotificationResendRefused(
            exc.code.replace("notification_", "payment_notice_", 1), exc.message, status=exc.status,
        ) from exc


def _parse_expires_at(raw) -> datetime | None:
    if not raw:
        return None
    try:
        value = parse_datetime(str(raw))
    except (TypeError, ValueError):
        # O prazo gravado do aviso não se lê: a mensagem sai sem prazo.
        logger.warning("notification.expires_at_unreadable raw=%r", raw)
        return None
    if value is None:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value


def deliver_order_notification(order, template: str, payload: dict) -> tuple[bool, str | None]:
    """
    Entrega uma notificação de pedido para o cliente via cadeia de backends.

    Tenta cada backend na cadeia configurada pelo canal até um ter sucesso.
    Retorna (True, None) no sucesso ou (False, last_error) se todos falharem.

    SYNC — chamado pelo NotificationSendHandler durante o processamento de directives.
    """
    template = _canonical_template(template)
    critical = is_critical_notification(template)
    backend_chain = _resolve_backend_chain(order)
    requires_active = requires_active_notification(template, payload=payload)
    routing: dict[str, str] = {}
    backend_chain = _filter_backend_chain(
        order,
        backend_chain,
        payload=payload,
        requires_active=requires_active,
        routing=routing,
    )

    if not backend_chain or backend_chain == ["none"]:
        if routing.get("skip_reason") == "customer_opt_out":
            _record_delivery(payload, status="skipped", reason="customer_opt_out")
            return True, None
        if _expected_order_without_contact(order, template=template):
            _record_delivery(payload, status="skipped", reason="expected_no_contact")
            return True, None
        if requires_active:
            error = routing.get("error") or "no active notification channel available"
            _record_delivery(payload, status="failed", error=error)
            return False, error
        _record_delivery(payload, status="skipped", reason="notification_not_required")
        return True, None

    context = _build_context(order, payload, template)
    template = _qualify_template(template, context)
    context["template"] = template
    context.update(_fiscal_note_carriage(order, template, backend_chain, context))

    last_error: str | None = None
    any_attempted = False
    any_recipient = False
    last_attempted_backend = ""
    last_attempted_recipient = ""
    # Trilha de cada salto da cadeia: é ela que vira o comprovante consultável
    # no Gestor. Guarda fingerprint, nunca o contato.
    attempts: list[dict] = []
    # Em aviso crítico, "aceito sem comprovante" e "aceite ambíguo" NÃO encerram
    # a cadeia: guardamos o salto e seguimos para o próximo canal.
    accepted_without_receipt: tuple[str, str] | None = None
    ambiguous: tuple[str, str] | None = None
    for backend_name in backend_chain:
        if backend_name == "none":
            continue

        recipient = _resolve_recipient(order, backend_name)
        if not recipient:
            logger.debug("notification.deliver: no recipient for backend=%s order=%s, skipping", backend_name, order.ref)
            continue
        any_recipient = True

        from shopman.shop.notifications import get_backend as _get_backend
        backend_module = _get_backend(backend_name)
        if backend_module is None:
            logger.warning(
                "notification.deliver: backend=%s not registered, skipping order=%s",
                backend_name,
                order.ref,
            )
            continue
        if hasattr(backend_module, "is_available"):
            if not backend_module.is_available():
                logger.debug(
                    "notification.deliver: backend=%s not configured, skipping order=%s",
                    backend_name, order.ref,
                )
                continue

        any_attempted = True
        last_attempted_backend = backend_name
        last_attempted_recipient = recipient

        if backend_name == "manychat" and order.handle_type == "manychat":
            context["subscriber_id"] = order.handle_ref

        result = notify(event=template, recipient=recipient, context=context, backend=backend_name)
        message_id = str(getattr(result, "message_id", "") or "").strip()

        if result.success:
            # Aceite não é entrega. Só o identificador devolvido pelo provedor
            # é comprovante; "status: success" sozinho (o ManyChat) não é.
            proof = PROOF_RECEIPT if message_id else PROOF_NO_RECEIPT
            attempts.append(_attempt_record(backend_name, recipient, proof, message_id=message_id))
            if proof == PROOF_RECEIPT or not critical:
                _record_delivery(
                    payload,
                    status="accepted",
                    backend=backend_name,
                    recipient=recipient,
                    message_id=message_id,
                    proof=proof,
                    critical=critical,
                    attempts=attempts,
                )
                _note_in_conversation(order, template, backend_name, recipient, context)
                return True, None
            accepted_without_receipt = (backend_name, recipient)
            logger.info(
                "notification backend %s accepted critical %s for order %s without receipt, trying next in chain",
                backend_name, template, order.ref,
            )
            continue

        if getattr(result, "outcome_unknown", False):
            attempt_error = str(getattr(result, "error", "") or "acceptance_unconfirmed")
            attempts.append(_attempt_record(backend_name, recipient, "unknown", error=attempt_error))
            if not critical:
                _record_delivery(payload, status="unknown", backend=backend_name,
                                 recipient=recipient, reason=attempt_error,
                                 critical=critical, attempts=attempts)
                return False, "acceptance_unconfirmed"
            # Crítico: o cliente pode receber em dobro se o salto ambíguo de
            # fato entregou. Aceito pelo dono: recibo vale mais que silêncio.
            ambiguous = (backend_name, recipient, attempt_error)
            logger.info(
                "notification backend %s ambiguous for critical %s order %s, trying next in chain",
                backend_name, template, order.ref,
            )
            continue

        last_error = result.error or "unknown"
        attempts.append(_attempt_record(backend_name, recipient, "failed", error=last_error))
        logger.info(
            "notification backend %s failed for order %s, trying next in chain",
            backend_name, order.ref,
        )

    if accepted_without_receipt is not None:
        # Crítico que terminou a cadeia sem comprovante: o aviso saiu (ninguém
        # reenvia sozinho), e o handler alerta o operador para confirmar.
        backend_name, recipient = accepted_without_receipt
        _record_delivery(
            payload,
            status="accepted",
            backend=backend_name,
            recipient=recipient,
            proof=PROOF_NO_RECEIPT,
            critical=critical,
            attempts=attempts,
        )
        _note_in_conversation(order, template, backend_name, recipient, context)
        return True, None

    if ambiguous is not None:
        backend_name, recipient, reason = ambiguous
        _record_delivery(payload, status="unknown", backend=backend_name,
                         recipient=recipient, reason=reason,
                         critical=critical, attempts=attempts)
        return False, "acceptance_unconfirmed"

    if not any_attempted:
        if _expected_order_without_contact(order, template=template):
            _record_delivery(payload, status="skipped", reason="expected_no_contact")
            return True, None
        if requires_active:
            error = (
                "no active notification backend available"
                if any_recipient
                else "no active notification recipient available"
            )
            logger.warning(
                "notification.deliver: active notification not attempted (%s) order=%s template=%s",
                error,
                order.ref,
                template,
            )
            _record_delivery(
                payload,
                status="failed",
                error=error,
            )
            return False, error
        logger.info("notification.deliver: no recipient for any backend, skipping order=%s template=%s", order.ref, template)
        _record_delivery(payload, status="skipped", reason="notification_not_required")
        return True, None

    _record_delivery(
        payload,
        status="failed",
        backend=last_attempted_backend,
        recipient=last_attempted_recipient,
        error=last_error or "unknown",
        critical=critical,
        attempts=attempts,
    )
    return False, last_error


# ── O aviso na conversa da Concierge (OC-10) ──
#
# O aviso de pedido sai por este pipeline, à parte da conversa: sem a nota, a
# Concierge não sabia o que o cliente já tinha recebido ("cadê o Pix?" depois do
# aviso com o código). Entregue o aviso pelo WhatsApp, a MESMA conversa em que ela
# atende ganha uma nota com o texto e a hora. Só grava: nada é enviado de novo.

#: Backends cujo aviso cai no chat de WhatsApp em que a Concierge atende.
_CONVERSATION_BACKENDS = frozenset({"manychat", "whatsapp"})

#: ``ConversationMessage.envelope["kind"]`` da nota do aviso. Ver docs/reference/data-schemas.md.
ORDER_NOTICE_NOTE = "order_notice"


def _note_in_conversation(order, template: str, backend_name: str, recipient: str, context: dict) -> None:
    """Grava o aviso entregue como nota na conversa da Concierge com este contato.

    A conversa é a do chat que recebeu o aviso: o assinante do ManyChat (o
    ``subject`` do vínculo) ou o telefone. Contato sem conversa não grava nada.
    O aviso já saiu: falhar aqui só registra no log, nunca devolve erro (erro faria
    a directive tentar de novo e o cliente receber o aviso em dobro).
    """
    if backend_name not in _CONVERSATION_BACKENDS or not recipient:
        return
    try:
        from django.db.models import Q
        from shopman.utils.phone import normalize_phone

        from shopman.shop.adapters import notification_manychat
        from shopman.shop.models import Conversation, ConversationMessage

        recipient = str(recipient).strip()
        same_chat = Q(transport_bindings__subject=recipient)
        if recipient.startswith("+") or backend_name == "whatsapp":
            same_chat |= Q(phone=normalize_phone(recipient) or recipient)
        # Savepoint: a directive pode rodar dentro de uma transação, e um erro de banco
        # aqui não pode envenená-la.
        with transaction.atomic():
            conversation = (
                Conversation.objects.filter(same_chat)
                .exclude(state=Conversation.State.CLOSED)
                .order_by("-pk")
                .first()
            )
            if conversation is None:
                return
            approved_template = _sent_as_approved_template(backend_name, template, context, conversation)
            if approved_template:
                # O template aprovado na Meta não leva o código Pix (é longo e opcional,
                # docs/reference/whatsapp-templates-meta.md): a nota não pode dizer que levou.
                context = {**context, "pix_suffix": "", "copy_paste": ""}
            ConversationMessage.objects.create(
                conversation=conversation,
                role=ConversationMessage.Role.ASSISTANT,
                kind=ConversationMessage.Kind.NOTE,
                # O texto como a casa o monta, o mesmo do envio em texto livre.
                text=notification_manychat._build_message(template, context),
                envelope={
                    "version": 3,
                    "kind": ORDER_NOTICE_NOTE,
                    "order_ref": order.ref,
                    "template": template,
                    "backend": backend_name,
                    "approved_template": approved_template,
                },
            )
    except Exception:
        logger.exception(
            "notification.conversation_note_failed order=%s template=%s", getattr(order, "ref", ""), template
        )


def _sent_as_approved_template(backend_name: str, template: str, context: dict, conversation) -> bool:
    """O aviso saiu pelo template aprovado na Meta (texto fixo), e não em texto livre?"""
    if backend_name == "manychat":
        from shopman.shop.adapters import notification_manychat
        from shopman.shop.adapters._notification_templates import derive_context

        if not notification_manychat.sends_as_flow(template):
            return False
        chat = conversation.transport_bindings.filter(provider="manychat", transport_channel="whatsapp", status="active")
        subject = chat.values_list("subject", flat=True).first()
        config = notification_manychat._get_config()
        # A mesma decisão do envio: com a conversa aberta, foi o texto livre.
        return not notification_manychat.route(template, derive_context(context), subject, config)[3]
    from shopman.shop.adapters import notification_whatsapp

    return bool((notification_whatsapp._get_config().get("templates") or {}).get(template))


# ── private helpers ──


def _resolve_backend_chain(order) -> list[str]:
    """Resolve a cadeia de backends via ChannelConfig cascade."""
    from shopman.shop.config import ChannelConfig

    notifications = ChannelConfig.for_channel(order.channel_ref).notifications
    backend = notifications.backend or "manychat"
    chain = notifications.fallback_chain or []
    return [backend] + [b for b in chain if b != backend]


def _filter_backend_chain(
    order,
    backend_chain: list[str],
    *,
    payload: dict,
    requires_active: bool,
    routing: dict[str, str] | None = None,
) -> list[str]:
    """
    Keep notification routing aligned with customer channel preferences.

    Três estados, não dois — e confundir dois deles era o defeito:

    - **opt-in gravado** → o canal vale para tudo;
    - **opt-out gravado** (``revoked_at`` preenchido) → o canal está PROIBIDO, e
      nada o traz de volta: nem a origem do pedido, nem a natureza do aviso. Foi
      a pessoa que desligou o botão que a própria loja ofereceu;
    - **nenhum registro** (a pessoa nunca passou por Preferências) → o aviso do
      PRÓPRIO pedido sai, com base legal de execução de contrato (LGPD art. 7º
      V). "Seu pedido está pronto" não é marketing: é o combinado da compra que
      ela acabou de fazer, com o telefone que ela mesma deu para isso.

    O que estava errado, e por que os dois lados doíam:

    1. o bypass por origem (``origin == "whatsapp"``) reinstalava o WhatsApp
       DEPOIS do filtro de consentimento, sem olhar se havia opt-out. Como o
       login principal da loja é o link de acesso por WhatsApp, todo cliente
       logado carrega ``origin_channel = "whatsapp"`` — então o botão "receber
       atualizações por WhatsApp" não desligava nada. Com o ManyChat vivo em
       produção, isso é o consentimento coletado pela própria tela sendo
       ignorado, e é assim que um número vira reclamação e bloqueio no WhatsApp
       Business;
    2. na outra ponta, o consentimento só nasce em `/conta/preferencias` e nasce
       DESLIGADO nos quatro canais, e o fluxo de compra não passa por lá. Quem
       entrava por "Usar outro número" ficava com a cadeia VAZIA e não recebia
       nada — nem `order_received` — enquanto o acompanhamento promete seis
       vezes que "avisamos você". Com ``DEBUG=1`` o fallback de console
       mascarava, então a suíte nunca viu.

    Marketing continua opt-in puro: campanha não passa por aqui, monta público
    por `ConsentService.get_marketable_customers` (`services/audience.py`), que
    só devolve quem está ``opted_in``.
    """
    routing = routing if routing is not None else {}
    customer_ref = str(payload.get("customer_ref") or "").strip()
    identity_state = _IDENTITY_KNOWN if customer_ref else _IDENTITY_ABSENT
    if not customer_ref:
        identity_state, customer_ref = _resolve_customer_identity(order)
    if identity_state == _IDENTITY_UNAVAILABLE:
        routing["identity_lookup_failed"] = "true"
        routing["error"] = "notification customer identity unavailable"
        if dev_console_allowed(backend_chain):
            return [backend for backend in backend_chain if backend == "console"]
        return []
    if identity_state == _IDENTITY_ABSENT:
        return backend_chain

    available_channels = tuple(
        sorted(
            {
                channel
                for backend in backend_chain
                for channel in [_BACKEND_CHANNELS.get(backend)]
                if channel and channel not in {"console", "webhook"}
            }
        )
    )
    revoked_channels = _revoked_notification_channels(
        customer_ref,
        available_channels,
        routing=routing,
    )

    # A regra inteira em uma linha: o aviso do próprio pedido sai por qualquer
    # canal configurado, MENOS os que o titular revogou. "Ausente" e "revogado"
    # deixam de ser a mesma coisa — e é `toggle_notification_consent`
    # (`services/account.py`) que garante que o desligado na tela de
    # Preferências vire um opt-out gravado, e não uma ausência.
    allowed_channels = {
        channel for channel in available_channels if channel not in revoked_channels
    }

    if not allowed_channels and dev_console_allowed(backend_chain):
        return [backend for backend in backend_chain if backend == "console"]

    if not allowed_channels:
        if routing.get("consent_lookup_failed"):
            routing["error"] = "notification preferences unavailable"
        elif available_channels:
            routing["skip_reason"] = "customer_opt_out"
        return []

    filtered: list[str] = []
    for backend in backend_chain:
        channel = _BACKEND_CHANNELS.get(backend)
        if channel in allowed_channels:
            filtered.append(backend)
    # Dev local: o console entra no FIM, depois dos canais reais (beta 06/11,
    # PIXEXP-09). Sem isto o cliente sem opt-out perdia o console e o aviso
    # falhava, enquanto quem revogou tudo recebia pelo console. No fim ele não
    # engole WhatsApp nem SMS: só responde quando nenhum real atendeu.
    if dev_console_allowed(backend_chain) and "console" not in filtered:
        filtered.append("console")
    return filtered


def _build_context(order, payload: dict, template: str) -> dict:
    """Constrói contexto de notificação a partir dos dados do pedido."""
    from shopman.shop.services import order_composition

    fulfillment_type = order.data.get("fulfillment_type", "pickup")

    reason = payload.get("reason")
    context = {
        "order_ref": payload.get("order_ref"),
        "template": template,
        "order_status": order.status,
        # O total que VALE: a encomenda editada no balcão (ou alterada no iFood)
        # não fala mais pelo ``total_q`` selado.
        "total_q": order_composition.effective_total_q(order),
        "items": order.snapshot.get("items", []),
        "reason": reason,
        "fulfillment_type": fulfillment_type,
        "outside_business_hours": bool(order.data.get("outside_business_hours", False)),
    }

    customer_data = order.data.get("customer", {})
    if isinstance(customer_data, dict):
        context["customer_name"] = customer_data.get("name", "")
    context["customer_phone"] = (
        customer_data.get("phone", "") if isinstance(customer_data, dict) else ""
    )

    if context["total_q"]:
        # ⚠️ Era `:,.2f` cru — "R$ 38.00", ponto decimal americano, na mensagem
        # que o cliente recebe. O formatador da casa é um só.
        context["order_total_display"] = f"R$ {format_money(context['total_q'])}"

    # O valor DESTE estorno (``payment_refunded``): a devolução parcial devolve só
    # uma parte. Sem o valor no payload, o estorno é do total.
    refund_amount_q = payload.get("refund_amount_q")
    if refund_amount_q:
        context["refund_amount_display"] = f"R$ {format_money(int(refund_amount_q))}"
    else:
        context["refund_amount_display"] = context.get("order_total_display", "")

    from shopman.shop.services import storefront_links

    # Destino do aviso de fidelidade: os pontos são mostrados em /conta, e um aviso
    # que anuncia saldo sem dizer onde vê-lo é promessa sem porta.
    context["account_url"] = storefront_links.account_url()

    # Os links do aviso não levam credencial de login nem de conta (decisão D5 do dono,
    # OC-01): mensagem se encaminha, e um link que entrasse na conta entregaria a conta
    # a quem recebesse o encaminhamento. Desde 25/11/2026 (DEV-2026-093, atualização da
    # D5/X6) o link leva a CAPACIDADE DO PEDIDO (`/pedido/<ref>~<selo>`,
    # `order_view_link`): abre este pedido no navegador embutido do WhatsApp sem pedir
    # a entrada de novo, e não abre conta, sacola, histórico nem outro pedido. Cancelar,
    # avaliar e pedir de novo continuam pedindo a entrada.
    #
    # Acompanhar e pagar são a MESMA tela (PAYMENT-TRACKING-MERGE: o Pix e o cartão
    # vivem inline no acompanhamento, e o código Pix já vai no próprio texto do aviso).
    # Pedir de novo é o histórico da conta, o mesmo destino do botão fixo do template
    # aprovado no WhatsApp.
    from shopman.shop.services import order_view_link

    tracking_url = order_view_link.url_for(order)
    # O valor do botão aprovado na Meta (`/pedido/{{1}}`): o ref com o selo, no mesmo
    # segmento. O ManyChat grava ESTE valor no campo `order_ref` (que só vai em botão,
    # nunca no corpo), sem re-submeter modelo nenhum.
    context["order_link_ref"] = order_view_link.link_ref(order)
    context["tracking_url"] = tracking_url
    context["payment_url"] = tracking_url
    context["reorder_url"] = storefront_links.storefront_url(storefront_links.path_order_history())

    payment = order.data.get("payment")
    if payment:
        context["payment"] = payment
        copy_paste = payment.get("copy_paste")
        context["copy_paste"] = copy_paste or ""
        context["pix_suffix"] = f" Código PIX: {copy_paste}" if copy_paste else ""
        # A URL da COBRANÇA (sessão hospedada do cartão/link), distinta do
        # `payment_url`, que é o acompanhamento. O aviso do link de pagamento
        # manda o cliente para cá, não para a tela do pedido.
        context["checkout_url"] = str(payment.get("checkout_url") or "")
    else:
        context["pix_suffix"] = ""
        context["checkout_url"] = ""

    # Corrida externa (Machine): link de rastreio do entregador, quando existe.
    # Sufixo auto-suprimível (padrão pix_suffix) — some limpo em pedidos sem
    # corrida ou antes do aceite. Distinto do tracking_url (página do pedido).
    # Só o link casado com a parada DESTE pedido: numa corrida com várias
    # paradas, o link de outra parada mostra a entrega de outro cliente.
    from shopman.shop.services.courier import proven_tracking

    courier_tracking = proven_tracking(order.data.get("courier"))["url"]
    context["courier_tracking_url"] = courier_tracking
    context["courier_tracking_suffix"] = (
        f"\nAcompanhe o entregador: {courier_tracking}" if courier_tracking else ""
    )

    # A informação do pedido que muda de um para outro (hora prevista, motivo), numa
    # frase que NUNCA fica vazia: sem o dado, entra a frase-padrão. É o que a deixa
    # caber no template aprovado do WhatsApp, que não aceita variável vazia
    # (revisão do dono, 25/09/2026; texto em `shopman/shop/notification_copy.py`).
    context["status_note"] = _status_note(order, template, reason, note=payload.get("status_note"))
    if template == "waitlist_available":
        context["waitlist_deadline"] = payload.get("deadline") or ""
    # O nome da casa, para o aviso que se apresenta ("Aqui é da … 💛", WP-G07). A
    # chave existe sempre; a leitura da loja só acontece no aviso que a usa.
    context["shop_name"] = _shop_name() if _canonical_template(template) in _CUSTOMER_NOTICE_TEMPLATES else ""
    # A data da ENCOMENDA no aviso de confirmado ("confirmado para retirada amanhã,
    # a partir das 9h"). Auto-suprimível: pedido de hoje fica sem nada.
    context["commitment_suffix"] = _commitment_suffix(order)

    # A NFC-e autorizada (aviso ``fiscal_note_ready``): o link da DANFE que o
    # provedor hospeda, ou a consulta da SEFAZ do QR. Não é link pessoal (não
    # carrega ``?t=``), e sai vazio enquanto não há nota. A chave existe sempre;
    # o documento só é lido no aviso que a usa.
    context["danfe_url"] = ""
    if _canonical_template(template) == FISCAL_NOTE_TEMPLATE:
        from shopman.shop.services import fiscal

        document = fiscal.note(order)
        context["danfe_url"] = str((document.danfe_url or document.qrcode_url) if document is not None else "")
    focus_environment = str((getattr(settings, "SHOPMAN_FOCUS_NFE", {}) or {}).get("environment", "homologacao"))
    context["fiscal_test_note"] = (
        "" if "prod" in focus_environment.lower() else "\n(Nota de teste, sem valor fiscal.)"
    )

    return context


# ── A nota fiscal na mensagem do pedido ──────────────────────────────────
#
# Decisão do dono (25/09/2026): menos mensagens. O link da NFC-e da loja online
# vai DENTRO de uma mensagem que o cliente já recebe, quando a nota já existe no
# momento de montá-la; o aviso avulso ``fiscal_note_ready`` é só a rede, para a
# nota que autoriza DEPOIS da última mensagem que a levaria. Uma nota, no máximo
# uma menção por pedido.
#
# Onde a nota nasce (``lifecycle``) decide qual caminho é o normal:
# - retirada: na conclusão, depois do "pronto para retirada" → o avulso;
# - entrega que cobra na porta: no despacho → normalmente vai no "entregue"
#   (ou no "saiu para entrega", se a nota ganhar a corrida);
# - entrega paga antes: na conclusão, logo depois do "entregue" → vai nele se a
#   nota autorizar antes de a mensagem sair, senão o avulso.
#
# As duas pontas (montar a mensagem de status, autorizar a nota) decidem sob o
# lock da linha do pedido, então a corrida entre elas não produz nem duas
# menções nem nenhuma.

FISCAL_NOTE_TEMPLATE = "fiscal_note_ready"

#: Mensagens de status (nome já qualificado) que podem levar o link da nota.
FISCAL_NOTE_CARRIERS = frozenset(
    {"order_ready_pickup", "order_ready_delivery", "order_dispatched", "order_delivered"}
)

#: A ÚLTIMA mensagem do pedido que levaria a nota, por forma de receber:
#: ``(nome qualificado, nome do envio)``. O envio é o que ``send`` deduplica.
_LAST_CARRIER = {
    "pickup": ("order_ready_pickup", "order_ready"),
    "delivery": ("order_delivered", "order_delivered"),
}

#: Status em que a última mensagem que levaria a nota ainda VAI sair.
_LAST_CARRIER_AHEAD = {
    "pickup": frozenset({"new", "accepted", "preparing"}),
    "delivery": frozenset({"new", "accepted", "preparing", "ready", "dispatched"}),
}

#: Chave em ``Order.data``. Ver docs/reference/data-schemas.md.
FISCAL_NOTE_MESSAGE_KEY = "fiscal_note_message"


def _is_storefront_order(order) -> bool:
    storefront_channel = settings.SHOPMAN_STOREFRONT_CHANNEL_REF
    return (order.channel_ref or "") == storefront_channel


def _fiscal_note_url(order) -> str:
    """O link da nota autorizada e viva, ou ``""``."""
    from shopman.shop.services import fiscal

    if not fiscal.note_valid(order):
        return ""
    document = fiscal.note(order)
    return str(document.danfe_url or document.qrcode_url or "")


def _last_carrier(order_data: dict) -> tuple[str, str]:
    fulfillment_type = "delivery" if order_data.get("fulfillment_type") == "delivery" else "pickup"
    return _LAST_CARRIER[fulfillment_type]


def _write_fiscal_note_state(locked, state: dict) -> None:
    data = dict(locked.data or {})
    data[FISCAL_NOTE_MESSAGE_KEY] = state
    locked.data = data
    locked.save(update_fields=["data", "updated_at"])


def _fiscal_note_carriage(order, template: str, backend_chain: list[str], context: dict) -> dict:
    """O link da nota nesta mensagem de status, se ela for quem o leva.

    Devolve ``fiscal_note_url``/``fiscal_note_suffix`` (vazios quando não leva).
    Sob lock do pedido: reserva a menção (``sent_in``) quando leva, ou registra
    que a ÚLTIMA mensagem saiu sem nota (``last_sent_without``), que é o que
    libera o aviso avulso quando a nota autorizar depois. O retry da mesma
    mensagem leva o link de novo (a reserva é dela).
    """
    empty = {"fiscal_note_url": "", "fiscal_note_suffix": ""}
    if template not in FISCAL_NOTE_CARRIERS or not _is_storefront_order(order):
        return empty
    from shopman.orderman.models import Order

    # O texto de um flow aprovado é fixo no ManyChat: o link não chegaria.
    from shopman.shop.adapters import notification_manychat

    can_carry = not ("manychat" in backend_chain and notification_manychat.sends_as_flow(template))
    send_fallback = False
    with transaction.atomic():
        # Pelo ref (único): pedido que não está no banco não tem nota a levar.
        locked = Order.objects.select_for_update().filter(ref=order.ref).first()
        if locked is None:
            return empty
        data = locked.data or {}
        state = dict(data.get(FISCAL_NOTE_MESSAGE_KEY) or {})
        url = _fiscal_note_url(locked)
        sent_in = state.get("sent_in")
        if sent_in:
            carried = url if sent_in == template else ""
        elif url and can_carry:
            state["sent_in"] = template
            _write_fiscal_note_state(locked, state)
            carried = url
        else:
            carried = ""
            if template == _last_carrier(data)[0] and state.get("last_sent_without") != template:
                state["last_sent_without"] = template
                if url:
                    # A nota já existe, mas esta mensagem não pode levá-la (flow):
                    # ela é a última, então o avulso sai agora.
                    state["sent_in"] = FISCAL_NOTE_TEMPLATE
                    send_fallback = True
                _write_fiscal_note_state(locked, state)
        if send_fallback:
            send(locked, FISCAL_NOTE_TEMPLATE)
    order.data = {**(order.data or {}), FISCAL_NOTE_MESSAGE_KEY: state}
    if not carried:
        return empty
    return {
        "fiscal_note_url": carried,
        "fiscal_note_suffix": f"\n\nNota fiscal do pedido: {carried}{context.get('fiscal_test_note', '')}",
    }


def send_fiscal_note_unless_carried(order) -> bool:
    """NFC-e da loja online autorizada: o aviso avulso, só se nenhuma mensagem a levar.

    Chamado por ``handlers/fiscal.NFCeEmitHandler`` depois de gravar a nota.
    Agenda ``fiscal_note_ready`` só quando a última mensagem do pedido que a
    levaria já saiu sem ela, ou nunca vai sair (o pedido já passou do ponto
    dela sem mensagem nenhuma). Se ela ainda vai sair, a nota vai nela.
    Devolve se agendou. Idempotente: a menção reservada não se repete.
    """
    if not _is_storefront_order(order):
        return False
    from shopman.orderman.models import Order

    with transaction.atomic():
        locked = Order.objects.select_for_update().filter(ref=order.ref).first()
        if locked is None:
            return False
        data = locked.data or {}
        state = dict(data.get(FISCAL_NOTE_MESSAGE_KEY) or {})
        if state.get("sent_in") or not _fiscal_note_url(locked):
            return False
        if not state.get("last_sent_without") and _last_carrier_still_ahead(locked):
            logger.info(
                "notification.fiscal_note: a nota vai na próxima mensagem do pedido order=%s", locked.ref
            )
            return False
        state["sent_in"] = FISCAL_NOTE_TEMPLATE
        _write_fiscal_note_state(locked, state)
        send(locked, FISCAL_NOTE_TEMPLATE)
    order.data = {**(order.data or {}), FISCAL_NOTE_MESSAGE_KEY: state}
    return True


def _last_carrier_still_ahead(order) -> bool:
    """A última mensagem que levaria a nota ainda vai ser montada?

    Na fila (ou rodando sem ter chegado ao lock): sim. Já montada, ela teria
    gravado ``last_sent_without``. Sem Directive nenhuma, depende do status: o
    pedido ainda não chegou ao ponto dela.
    """
    data = order.data or {}
    _, send_template = _last_carrier(data)
    status = (
        Directive.objects.filter(topic=TOPIC, dedupe_key=_dedupe_key(order, send_template))
        .order_by("-pk")
        .values_list("status", flat=True)
        .first()
    )
    if status is not None:
        return status in ("queued", "running")
    fulfillment_type = "delivery" if data.get("fulfillment_type") == "delivery" else "pickup"
    return str(order.status) in _LAST_CARRIER_AHEAD[fulfillment_type]


def _status_note(order, template: str, reason, *, note=None) -> str:
    """A frase do pedido em ``{status_note}``, com a frase-padrão quando falta o dado.

    Preparo: a hora prevista, SEM ponto final (o ponto é do texto: o template da
    Meta não pode terminar em variável). Cancelado: a frase revisada da chave do
    motivo, pronta no payload. Não confirmado: o motivo.
    Pedido atualizado: a frase que a edição montou no momento do gesto (o que
    mudou, o total novo e a diferença — ``order_edit.customer_note``), que chega
    pronta no payload porque o "antes" não está mais no pedido quando o aviso sai.
    """
    template = _canonical_template(template)
    if template == "order_updated":
        return str(note or "").strip() or "Os detalhes estão no acompanhamento."
    if template == "order_preparing":
        clock = _eta_clock(order)
        if clock:
            return f"Previsto para ficar pronto às {clock}. Mas avisamos assim que estiver"
        return "Avisamos assim que estiver pronto"
    if template == "order_cancelled":
        # A frase inteira do motivo, já revisada (``services/cancel_reasons.py``).
        # Sem ela no payload (reenvio), a mesma frase sai da chave gravada no pedido.
        from shopman.shop.services import cancel_reasons

        if cancel_reasons.reason_key_of(order.data) == "customer_request":
            return cancel_reasons.customer_text(order.data)
        return str(note or "").strip() or cancel_reasons.customer_text(order.data)
    if template == "order_rejected":
        # A recusa usa a MESMA lista do cancelar: com a chave gravada, o cliente
        # lê a frase revisada dela.
        from shopman.shop.services import cancel_reasons

        if cancel_reasons.cancel_reason((order.data or {}).get("cancellation_reason_key")):
            return cancel_reasons.customer_text(order.data)
        return f"Motivo: {reason}." if reason else "Os detalhes estão no pedido."
    if template == "order_rescheduled":
        return _commitment_phrase(order) or "a nova data que está no pedido"
    if template in _CUSTOMER_NOTICE_TEMPLATES:
        # "Avisar o cliente" (WP-G07): a frase chega pronta no payload, montada no
        # gesto (``services/customer_notice``), porque é o Caixa quem escolhe a hora
        # nova e o que falta. A padrão só cobre um reenvio sem ela.
        return str(note or "").strip() or _CUSTOMER_NOTICE_TEMPLATES[template](order)
    if template == "order_accepted":
        # Só na ENCOMENDA: "retirada amanhã, a partir das 9h", sem ponto final. Vazio
        # no pedido do dia, e é esse vazio que faz o adapter manter o modelo
        # ``pedido_confirmado`` (``notification_manychat._preorder_accepted_variant``).
        return _commitment_note(order)
    if template == "payment_refunded":
        # Montada por quem estornou (sabe o meio); a padrão é a do meio desconhecido.
        return str(note or "").strip() or refund_arrival_note("")
    if template == "order_returned":
        return _returned_money_note(order)
    return ""


#: Por onde o dinheiro do estorno volta e quanto pode demorar, SEM ponto final
#: (o ponto é do texto). O prazo é do banco, não da casa: a frase diz que pode
#: demorar, nunca quando chega.
_REFUND_ARRIVAL_NOTES = {
    "pix": (
        "O valor volta por Pix para a conta que fez o pagamento. Costuma cair em instantes, "
        "mas pode demorar mais, conforme o banco"
    ),
    "card": (
        "O valor volta para o cartão usado no pagamento e pode levar alguns dias para aparecer "
        "na fatura, conforme o banco do cartão"
    ),
}
_REFUND_ARRIVAL_DEFAULT = (
    "O valor volta pela mesma forma de pagamento e pode levar alguns dias para aparecer, "
    "conforme o banco"
)


def refund_arrival_note(method: str) -> str:
    """A frase do ``payment_refunded`` para o meio do estorno (``pix``, ``card``…)."""
    return _REFUND_ARRIVAL_NOTES.get(str(method or "").strip().lower(), _REFUND_ARRIVAL_DEFAULT)


def _returned_money_note(order) -> str:
    """O que acontece com o dinheiro na devolução do pedido, sem ponto final.

    Gateway (Pix/cartão online): o estorno é automático e tem aviso próprio
    (``payment_refunded``), então a frase promete esse aviso. Pago no balcão
    (dinheiro, maquininha, Pix atestado): quem devolve é a equipe, e o sistema não
    finge que devolveu. iFood: o estorno é do iFood. Nada capturado: nada a devolver.
    """
    from shopman.shop.services.ifood_ingest import IFOOD_CHANNEL_REF

    if (getattr(order, "channel_ref", "") or "") == IFOOD_CHANNEL_REF:
        return "A devolução do valor é feita pelo iFood, pela forma de pagamento usada lá"

    from shopman.shop.services.order_edit import ROUTE_GATEWAY, refund_route

    try:
        from shopman.payman import PaymentService

        intents = list(PaymentService.get_by_order(order.ref).filter(status__in={"captured", "refunded"}))
    except Exception:
        logger.warning("notification: intents do pedido %s ilegíveis na devolução", order.ref, exc_info=True)
        intents = None
    if intents is None:
        return _REFUND_ARRIVAL_DEFAULT
    if not intents:
        return "Nada foi cobrado neste pedido, então não há valor a devolver"
    if any(refund_route(intent) == ROUTE_GATEWAY for intent in intents):
        return "O valor volta pela mesma forma de pagamento, e avisamos por aqui quando a devolução for feita"
    return "A devolução do valor é feita pela nossa equipe, na mesma forma de pagamento"


#: A frase-padrão de cada aviso do "Avisar o cliente", quando o payload vem sem
#: ela: sempre uma frase que cabe no {{3}} do modelo, nunca vazia.
_CUSTOMER_NOTICE_TEMPLATES = {
    "order_delayed": lambda order: "a que está no acompanhamento",
    "order_item_missing": lambda order: "que está no acompanhamento",
    "order_reschedule_needed": lambda order: _commitment_note(order) or "a data combinada",
}


def _commitment_phrase(order) -> str:
    """A data combinada por extenso, SEM ponto final: "sábado, 04/10, a partir das 9h".

    "hoje"/"amanhã" quando cabe — é como se fala. A janela sai do mesmo
    ``fulfillment_window.window_label`` que a tela e o papel usam, com a primeira
    letra minúscula porque entra no meio da frase.
    """
    from datetime import date as _date
    from datetime import timedelta as _timedelta

    from django.utils import formats

    from shopman.shop.services import fulfillment_window

    data = order.data or {}
    stored = data.get("delivery_date")
    raw = "" if stored is None else str(stored).strip()
    if not raw:
        return ""
    try:
        day = _date.fromisoformat(raw)
    except ValueError:
        # A data combinada está gravada e não se lê: o aviso sai sem ela.
        logger.warning("notification.commitment_date_unreadable order=%s raw=%r", order.ref, raw)
        return ""
    today = timezone.localdate()
    if day == today:
        phrase = "hoje"
    elif day == today + _timedelta(days=1):
        phrase = "amanhã"
    else:
        phrase = f"{formats.date_format(day, 'l')}, {formats.date_format(day, 'd/m')}"
    window = fulfillment_window.window_label(data.get("delivery_time_slot"), for_customer=True)
    if window:
        phrase = f"{phrase}, {window[:1].lower()}{window[1:]}"
    return phrase


def _commitment_note(order) -> str:
    """"retirada amanhã, a partir das 9h" quando o pedido é ENCOMENDA; senão "".

    A promessa da encomenda numa frase só, SEM ponto final, para duas bocas: o
    sufixo do texto livre (``_commitment_suffix``: "confirmado para …") e o
    ``{{2}}`` do modelo ``pedido_encomenda_confirmada`` ("confirmada para {{2}}."),
    via ``status_note`` do ``order_accepted``.

    Encomenda é ``is_preorder`` gravado no commit (data futura) ou data ainda à
    frente de hoje. Dia da semana leva o artigo ("no sábado", "na sexta-feira");
    "hoje" e "amanhã" vão sem. O recebimento diz o que acontece na data:
    retirada ou entrega.
    """
    from datetime import date as _date

    data = order.data or {}
    stored = data.get("delivery_date")
    raw = "" if stored is None else str(stored).strip()
    if not raw:
        return ""
    try:
        day = _date.fromisoformat(raw)
    except ValueError:
        logger.warning("notification.commitment_date_unreadable order=%s raw=%r", order.ref, raw)
        return ""
    from shopman.shop.services.order_helpers import is_preorder

    if not (is_preorder(order) or day > timezone.localdate()):
        return ""
    phrase = _commitment_phrase(order)
    if not phrase:
        return ""
    # O nome do dia vem com maiúscula do formatador; no meio da frase, minúscula.
    phrase = f"{phrase[:1].lower()}{phrase[1:]}"
    if not phrase.startswith(("hoje", "amanhã")):
        phrase = f"{'no' if phrase.startswith(('sábado', 'domingo')) else 'na'} {phrase}"
    receipt = "entrega" if data.get("fulfillment_type") == "delivery" else "retirada"
    return f"{receipt} {phrase}"


def _commitment_suffix(order) -> str:
    """" para retirada amanhã, a partir das 9h" quando o pedido é ENCOMENDA; senão "".

    Entra logo depois de "está confirmado", sem ponto final (o ponto é do texto).
    A frase é a de ``_commitment_note`` (uma fonte só).
    """
    note = _commitment_note(order)
    return f" para {note}" if note else ""


def _eta_clock(order) -> str:
    """A hora prevista do preparo ("18h20"), do MESMO ``_eta_at`` que a tela mostra.

    Aviso e tela dizendo horas diferentes para o mesmo pedido é pior que não dizer
    hora nenhuma. Só no preparo: no despacho o ``_eta_at`` é a hora de CHEGADA.
    """
    if order.status != "preparing":
        return ""
    from shopman.shop.projections.order_tracking import _eta_at

    eta_iso = _eta_at(order)
    eta = parse_datetime(eta_iso) if eta_iso else None
    if eta is None:
        return ""
    return format_clock(eta)


def _shop_name() -> str:
    from shopman.shop.models import Shop

    return str(Shop.load() or "").strip()


def _qualify_template(template: str, context: dict) -> str:
    """
    Qualifica o nome do template com base em atributos do pedido.

    order_ready → order_ready_pickup ou order_ready_delivery
    order_received → order_received_outside_hours (quando a flag está ativa),
        degrada silenciosamente pro `order_received` se a variante não existir.
    """
    template = _canonical_template(template)
    if template == "order_ready":
        ft = context.get("fulfillment_type", "pickup")
        suffix = "delivery" if ft == "delivery" else "pickup"
        return f"{template}_{suffix}"
    if template == "order_received" and context.get("outside_business_hours"):
        from shopman.shop.models import NotificationTemplate
        variant = "order_received_outside_hours"
        if NotificationTemplate.objects.filter(event=variant, is_active=True).exists():
            return variant
    return template


def _resolve_recipient(order, backend_name: str = "") -> str | None:
    """
    Resolve o destinatário com base no tipo de backend.

    manychat → handle_ref (subscriber_id) ou phone
    email    → email
    sms      → phone
    console  → phone ou qualquer identificador
    """
    customer_data = order.data.get("customer", {})
    if not isinstance(customer_data, dict):
        customer_data = {}

    if backend_name == "manychat":
        if order.handle_type == "manychat" and order.handle_ref:
            return order.handle_ref
        # ⚠️ O telefone vai em E.164 COM o "+". O contrato do adapter (e do
        # resolver do guestman) é: dígitos puros = `subscriber_id` do ManyChat;
        # "+55…" = telefone a resolver. O PDV grava o telefone sem o "+"
        # ("5543981234567"), e o adapter o tomava por subscriber_id — o ManyChat
        # respondia "Subscriber does not exist", a cadeia caía para o e-mail, e
        # um cliente COM WhatsApp cadastrado nunca recebia o link por lá.
        return _manychat_phone(customer_contact_phone(order))

    if backend_name == "email":
        email = customer_data.get("email")
        return email or None

    return (
        customer_contact_phone(order)
        or (order.handle_ref if order.handle_type in ("customer", "phone") else None)
    )


def customer_phone_is_platform_relay(order) -> bool:
    """O número deste pedido é relé da plataforma, e não o do cliente?

    Marketplace não entrega o telefone do cliente. O iFood devolve um 0800 da
    central dele mais um **localizador**: quem liga disca o 0800, digita o
    localizador e só então cai na pessoa. Isso é canal de VOZ da plataforma,
    para o operador usar à mão — não é contato do cliente, não serve para
    WhatsApp nem SMS, e não é nosso para usar em aviso automático.

    Dois sinais, ambos estruturais e nenhum deles uma lista de números (o iFood
    tem mais de um 0800 e eles mudam):

    - o ``phone_localizer`` gravado ao lado do número pelo mapeamento
      (``services/ifood_orders``) — é o próprio iFood dizendo que aquilo é relé;
    - a declaração do canal (``notifications.customer_phone = "relay"``), que
      sustenta o pedido em que a plataforma omitir o localizador: o número
      continua sendo dela.
    """
    customer_data = (order.data or {}).get("customer")
    if not isinstance(customer_data, dict):
        customer_data = {}
    if str(customer_data.get("phone_localizer") or "").strip():
        return True

    from shopman.shop.config import ChannelConfig

    config = ChannelConfig.for_channel(order.channel_ref)
    return config.notifications.customer_phone == "relay"


def customer_contact_phone(order) -> str:
    """O telefone por onde PODEMOS falar com o cliente — ``""`` quando não há.

    "Telefone preenchido" não é "temos como falar com o cliente": um relé de
    voz da plataforma ocupa o mesmo campo e não é destino de aviso nenhum.
    Todo ponto que resolve destinatário, identidade ou recusa de cobrança
    pergunta aqui — um campo, uma resposta.
    """
    data = order.data or {}
    customer_data = data.get("customer")
    if not isinstance(customer_data, dict):
        customer_data = {}
    phone = str(customer_data.get("phone") or data.get("customer_phone") or "").strip()
    if not phone:
        return ""
    if customer_phone_is_platform_relay(order):
        return ""
    return phone


def _manychat_phone(raw) -> str | None:
    """Telefone em E.164 com "+" para o ManyChat, ou ``None`` quando não há."""
    value = str(raw or "").strip()
    if not value:
        return None
    from shopman.utils.phone import normalize_phone

    normalized = normalize_phone(value)
    if normalized:
        return normalized
    digits = "".join(ch for ch in value if ch.isdigit())
    return f"+{digits}" if digits else None


def _canonical_template(template: str) -> str:
    return str(template or "").strip()


def requires_active_notification(template: str, *, payload: dict | None = None) -> bool:
    """O aviso precisa sair: sem canal, ele FALHA (retry e alerta), não é pulado.

    Crítico implica obrigatório (beta 06/11, W4): o ``order_accepted`` é crítico
    por decisão do dono e, sem canal, era gravado "não se aplica" e sumia em
    silêncio ao lado do selo "Crítico".
    """
    if payload and payload.get("requires_active_notification") is True:
        return True
    canonical = _canonical_template(template)
    return canonical in _ACTIVE_NOTIFICATION_TEMPLATES or canonical in CRITICAL_NOTIFICATION_TEMPLATES


def _dedupe_key(order, template: str) -> str:
    return f"{TOPIC}:{order.ref}:{_canonical_template(template)}"


def _resolve_customer_identity(order) -> tuple[str, str]:
    """Resolve cliente como conhecido, ausente ou temporariamente indisponível.

    Ausência confirmada permite o aviso transacional usando o contato do próprio
    pedido. Indisponibilidade é diferente: pode esconder um opt-out existente e,
    portanto, fecha os canais externos até a leitura se recuperar.
    """
    data = order.data or {}
    customer_ref = data.get("customer_ref")
    if customer_ref:
        return _IDENTITY_KNOWN, str(customer_ref)

    customer_data = data.get("customer", {})
    if not isinstance(customer_data, dict):
        customer_data = {}
    if customer_data.get("ref"):
        return _IDENTITY_KNOWN, str(customer_data["ref"])

    customer_uuid = customer_data.get("uuid")
    if customer_uuid:
        try:
            from shopman.guestman.services import customer as customer_service

            customer = customer_service.get_by_uuid(customer_uuid)
            if customer:
                return _IDENTITY_KNOWN, str(customer.ref)
        except Exception:
            logger.warning(
                "notification.customer_ref_uuid_lookup_failed order=%s",
                order.ref,
                exc_info=True,
            )
            return _IDENTITY_UNAVAILABLE, ""
        # UUID é identidade autenticada, não mero dado de contato. Se ele ficou
        # órfão/inativo, não podemos rebaixá-lo a guest (nem aceitar o telefone
        # possivelmente divergente) e ignorar um opt-out sem titular resolvível.
        logger.warning(
            "notification.customer_ref_uuid_unresolved order=%s",
            order.ref,
        )
        return _IDENTITY_UNAVAILABLE, ""

    # Relé da plataforma não identifica ninguém: procurar o cliente pelo 0800 da
    # central do iFood acharia, na melhor hipótese, nada — e na pior a ficha de
    # quem por acaso tiver aquele número.
    phone = customer_contact_phone(order)
    if phone:
        try:
            from shopman.guestman.services import customer as customer_service

            customer = customer_service.get_by_phone(phone)
            if customer:
                return _IDENTITY_KNOWN, str(customer.ref)
        except Exception:
            logger.warning(
                "notification.customer_ref_phone_lookup_failed order=%s",
                order.ref,
                exc_info=True,
            )
            return _IDENTITY_UNAVAILABLE, ""
    return _IDENTITY_ABSENT, ""


def _customer_ref(order) -> str:
    """Compatibilidade para callers que precisam apenas da ref, sem o estado."""
    _state, customer_ref = _resolve_customer_identity(order)
    return customer_ref


def _revoked_notification_channels(
    customer_ref: str,
    channels: tuple[str, ...],
    *,
    routing: dict[str, str] | None = None,
) -> frozenset[str]:
    """Canais que o titular DESLIGOU. Falha de leitura silencia o canal.

    O fallback é o oposto do de `enabled`: se não dá para saber, não manda. Errar
    para o lado de mandar sobre um opt-out é violar o consentimento; errar para o
    lado de não mandar é um aviso perdido, e o `requires_active` faz o handler
    reclamar alto em vez de fingir sucesso.
    """
    if not channels:
        return frozenset()
    try:
        from shopman.guestman.contrib.consent import ConsentService
        from shopman.guestman.contrib.consent.models import ConsentStatus

        wanted = set(channels)
        return frozenset(
            consent.channel
            for consent in ConsentService.get_consents(customer_ref)
            if consent.channel in wanted and consent.status == ConsentStatus.OPTED_OUT
        )
    except Exception:
        logger.warning(
            "notification.revoked_channels_failed customer=%s",
            customer_ref,
            exc_info=True,
        )
        if routing is not None:
            routing["consent_lookup_failed"] = "true"
        return frozenset(channels)


def lock_subscription_channel(channel_ref: str) -> None:
    """Serialize subscription creation/claims; caller owns the short transaction."""
    from shopman.shop.models import Channel
    Channel.objects.select_for_update().get(ref=channel_ref)


def subscription_notification_allowed(*, customer_ref: str, phone: str) -> bool:
    """Reuse revocation policy; missing/failed identity resolution is fail-closed."""
    try:
        if not customer_ref:
            from shopman.guestman.services import customer as customers
            owner = customers.get_by_phone(phone)
            customer_ref = owner.ref if owner else ""
        return not _revoked_notification_channels(customer_ref, ("whatsapp",))
    except Exception:
        logger.warning("notification.subscription_eligibility_failed", exc_info=True)
        return False


def dev_console_allowed(backend_chain: list[str]) -> bool:
    return bool(getattr(settings, "DEBUG", False) and "console" in backend_chain)


def _expected_order_without_contact(order, *, template: str) -> bool:
    """Whether this channel legitimately accepts an anonymous order.

    Counter and marketplace orders may have no customer destination because the
    hand-off happens in person or in the marketplace itself. A payment link is a
    deliberate exception: even at the counter, no destination means the customer
    was never charged, so that template must fail loudly. A remote first-party
    order without contact is likewise an operational failure.

    "Sem destino" é o que ``customer_contact_phone`` responde, não "campo
    vazio": o pedido do iFood chega com o 0800 da central preenchido e mesmo
    assim não tem como alcançar o cliente.
    """
    data = order.data or {}
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    has_contact = bool(
        customer_contact_phone(order)
        or customer.get("email")
        or (
            getattr(order, "handle_ref", "")
            and getattr(order, "handle_type", "") in {"customer", "phone", "manychat"}
        )
    )
    if has_contact:
        return False

    if template in {PAYMENT_LINK_TEMPLATE, "payment_requested"}:
        return False

    origin = str(data.get("origin_channel") or "").strip().lower()
    channel = str(getattr(order, "channel_ref", "") or "").strip().lower()
    return origin in {"pos", "pdv", "counter", "balcao", "ifood"} or channel in {
        "pos",
        "pdv",
        "ifood",
    }


def is_critical_notification(template: str) -> bool:
    """Este aviso segue a cadeia até ter comprovante? Ver ``CRITICAL_NOTIFICATION_TEMPLATES``."""
    return _canonical_template(template) in CRITICAL_NOTIFICATION_TEMPLATES


def _recipient_fingerprint(recipient: str) -> str:
    return hashlib.sha256(recipient.strip().lower().encode("utf-8")).hexdigest()[:16]


def _attempt_record(backend: str, recipient: str, outcome: str, *, message_id: str = "", error: str = "") -> dict:
    """Um salto da cadeia, para a trilha do comprovante. Sem o contato em claro."""
    record = {
        "backend": backend,
        "outcome": outcome,
        "recorded_at": timezone.now().isoformat(),
        "recipient_fingerprint": _recipient_fingerprint(recipient),
    }
    if message_id:
        record["message_id"] = message_id[:200]
    if error:
        record["error"] = error[:200]
    return record


def _record_delivery(
    payload: dict,
    *,
    status: str,
    backend: str = "",
    recipient: str = "",
    message_id: str = "",
    reason: str = "",
    error: str = "",
    proof: str = "",
    critical: bool = False,
    attempts: list[dict] | None = None,
) -> None:
    """Persistable evidence for the directive without copying contact data."""
    record = {
        "status": status,
        "recorded_at": timezone.now().isoformat(),
    }
    if proof:
        record["proof"] = proof
    if critical:
        record["critical"] = True
    if attempts:
        record["attempts"] = [dict(item) for item in attempts]
    if status == "failed":
        record["outcome"] = "not_applied"
    if backend:
        record["backend"] = backend
    if recipient:
        record["recipient_fingerprint"] = _recipient_fingerprint(recipient)
    if message_id:
        record["message_id"] = message_id[:200]
    if reason:
        record["reason"] = reason
    if error:
        record["error"] = error[:500]
    payload[_DELIVERY_PAYLOAD_KEY] = record
