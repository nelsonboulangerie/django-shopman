"""Durable critical email paging, debounced by type + order; unknown delivery is fenced.

Dois caminhos de saída, a mesma Directive:

- ``enqueue`` — o normal. O e-mail vira ``notification.send`` e sai pelo
  despacho da fila (signal no commit, ou o ``process_directives``).
- ``deliver_now`` — para o alerta que fala DA fila (worker parado, backlog).
  Esse não pode depender dela: quem avisa que o worker parou não pode esperar
  o worker para sair. A Directive é a mesma (trilha, debounce e cerca de
  entrega desconhecida iguais), mas o envio roda ali, no processo que mediu.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError
from shopman.orderman.models import Directive, IdempotencyKey
from shopman.utils.formatting import format_local

from shopman.shop.directives import NOTIFICATION_SEND
from shopman.shop.notifications import notify

logger = logging.getLogger(__name__)


def _debounce_key(alert, paging_key: str = "") -> str:
    # A trava é a identidade da causa: o provedor que declarou a série, o pedido do
    # aviso, ou o tipo quando o aviso é do sistema inteiro. Sem isso, duas séries de
    # provedores diferentes em 15 min deixavam um só e-mail (#4376).
    if paging_key:
        return f"{alert.type}:{paging_key}"
    order_ref = str(getattr(alert, "order_ref", "") or "").strip()
    return f"{alert.type}:{order_ref}" if order_ref else alert.type


#: O passo quando não há endereço para pôr no e-mail: diz onde olhar, em palavras.
NO_LINK_STEP = "Abra o Admin e procure este alerta em Alertas operacionais."


#: As chaves do texto de hoje (``notification_email``) que nunca saem vazias. O contexto
#: que não as tem foi gravado com o texto de antes. ``order_line`` é vazio de propósito
#: sem pedido: basta estar lá.
EMAIL_KEYS = ("what", "since", "place", "step")


def _email_context(alert) -> dict:
    """O que parou, desde quando e onde resolver (O2), só com vocabulário do sistema.

    A mensagem do aviso pode levar erro de provedor ou dado de cliente: ela fica no
    Admin, a um toque do endereço que o e-mail traz, e nunca entra aqui.
    """
    from shopman.shop.adapters import alert as alert_adapter

    try:
        place, label, href = alert_adapter.email_home(alert)
    except Exception:
        # Sem o lugar o e-mail ainda sai: calar o aviso crítico é pior que apontar o Admin.
        logger.exception("operator_alert.email_home_failed")
        place, label, href = "Admin", "", ""
    what = str(alert.get_type_display())
    order_ref = str(alert.order_ref or "").strip()
    return {
        "alert_type": alert.type,
        "order_ref": alert.order_ref,
        # Tipo sem nome no catálogo devolve o próprio código, que não vai ao texto.
        "what": "Alerta sem nome" if what == alert.type else what,
        "since": format_local(alert.created_at, "%d/%m às {clock}"),
        "order_line": f"\nPedido: {order_ref}." if order_ref else "",
        "place": place,
        "step": f"{label}: {href}" if href else NO_LINK_STEP,
    }


def enqueue(alert, *, paging_key: str = ""):
    recipient = str(getattr(settings, "SHOPMAN_ALERT_EMAIL", "") or "").strip()
    if not recipient:
        # Alerta crítico sem ninguém para receber o e-mail: só o Admin e o
        # sino sem recorte (``scope``) sabem dele.
        # Isto é defeito de configuração, e grita (o `operator_alert.created`
        # é rastro justamente porque conta com este e-mail).
        logger.error(
            "operator_alert.external_recipient_missing: SHOPMAN_ALERT_EMAIL vazio; "
            "alerta %s sem e-mail, só no Admin e no sino",
            getattr(alert, "type", ""),
        )
        return None
    with transaction.atomic():
        receipt, created = IdempotencyKey.objects.get_or_create(
            scope="operator_critical_email", key=_debounce_key(alert, paging_key),
            defaults={"status": "in_progress", "expires_at": None},
        )
        receipt = IdempotencyKey.objects.select_for_update().get(pk=receipt.pk)
        now = timezone.now()
        if not created and receipt.expires_at and receipt.expires_at > now:
            return None
        task = Directive.objects.create(topic=NOTIFICATION_SEND, payload={
            "event": "operator_critical", "recipient": recipient, "backends": ["email"],
            "alert_id": alert.pk,
            "context": _email_context(alert),
        })
        receipt.status = "done"
        receipt.expires_at = now + timedelta(minutes=15)
        receipt.response_body = {"directive_id": task.pk}
        receipt.save(update_fields=["status", "expires_at", "response_body"])
        return task


def _delivery_context(payload) -> tuple[dict, str]:
    """O contexto a mandar: o gravado, completado pelo aviso quando veio do texto de antes.

    A Directive gravada antes de o texto mudar leva só as chaves daquele texto; mandada
    como está, sairia com ``{what}`` e ``{step}`` crus (#4345). O gravado segue sendo o
    fato do ``enqueue``: só o que vai ao envio é completado. Sem o aviso, devolve o
    motivo de não mandar nada.
    """
    from shopman.shop.adapters import alert as alert_adapter

    if not payload.get("alert_id"):
        return {}, "no_alert_id"
    alert = alert_adapter.get(payload["alert_id"])
    if alert is None:
        return {}, "alert_deleted"
    context = dict(payload.get("context") or {})
    if "order_line" in context and all(str(context.get(key) or "").strip() for key in EMAIL_KEYS):
        return context, ""
    return {**context, **_email_context(alert)}, ""


def deliver(message):
    from shopman.shop.adapters import notification_email

    with transaction.atomic():
        task = Directive.objects.select_for_update().get(pk=message.pk)
        payload = dict(task.payload or {})
        state = payload.get("critical_delivery")
        if state in {"accepted", "skipped"}:
            return
        if state in {"started", "unknown"}:
            raise DirectiveTerminalError("critical email acceptance unconfirmed; inspect original delivery")
        context, skip_reason = _delivery_context(payload)
        if skip_reason:
            # Sem o aviso o passo apontaria para uma página que não existe. Nada sai,
            # e o porquê fica gravado na Directive.
            task.payload = {**payload, "critical_delivery": "skipped", "critical_skip_reason": skip_reason}
            task.save(update_fields=["payload", "updated_at"])
            return
        if not notification_email.is_available(payload["recipient"]):
            raise DirectiveTransientError("critical email backend unavailable")
        payload["critical_delivery"] = "started"
        task.payload = payload
        task.save(update_fields=["payload", "updated_at"])
    result = notify(event="operator_critical", recipient=payload["recipient"],
                    context=context, backend="email")
    state = "accepted" if result.success else "unknown" if result.outcome_unknown else "rejected"
    with transaction.atomic():
        task = Directive.objects.select_for_update().get(pk=message.pk)
        task.payload = {**task.payload, "critical_delivery": state}
        task.save(update_fields=["payload", "updated_at"])
    if state == "unknown":
        raise DirectiveTerminalError("critical email acceptance unconfirmed; inspect original delivery")
    if state == "rejected":
        raise DirectiveTransientError("critical email rejected")


#: Prazo até a próxima tentativa quando o envio síncrono falha de forma
#: transitória. O próximo ciclo do comando de saúde tenta de novo.
INLINE_RETRY_SECONDS = 60


def _existing_task(alert):
    return (
        Directive.objects.filter(
            topic=NOTIFICATION_SEND,
            payload__event="operator_critical",
            payload__alert_id=alert.pk,
        )
        .order_by("pk")
        .first()
    )


def _run_inline(task) -> str:
    """Executa a Directive de e-mail aqui mesmo, com o mesmo claim do despacho.

    O ``UPDATE`` condicional (``queued`` → ``running``) é o que impede o envio em
    dobro quando o despacho por signal ou o worker chegam junto.
    """
    from shopman.orderman.dispatch import MAX_ATTEMPTS

    now = timezone.now()
    claimed = Directive.objects.filter(pk=task.pk, status="queued").update(
        status="running", attempts=F("attempts") + 1, started_at=now, updated_at=now,
    )
    if not claimed:
        task.refresh_from_db(fields=["status"])
        return task.status
    task.refresh_from_db()
    try:
        deliver(task)
    except DirectiveTerminalError as exc:
        status, code, error = "failed", "terminal", exc
    except Exception as exc:  # noqa: BLE001 — transitório ou inesperado: tenta no próximo ciclo
        if not isinstance(exc, DirectiveTransientError):
            logger.exception("operator_alert.inline_delivery_crashed")
        exhausted = task.attempts >= MAX_ATTEMPTS
        status = "failed" if exhausted else "queued"
        code = "terminal" if exhausted else "transient"
        error = exc
    else:
        Directive.objects.filter(pk=task.pk).update(status="done", updated_at=timezone.now())
        return "done"
    Directive.objects.filter(pk=task.pk).update(
        status=status,
        error_code=code,
        last_error=str(error)[:500],
        available_at=timezone.now() + timedelta(seconds=INLINE_RETRY_SECONDS),
        updated_at=timezone.now(),
    )
    logger.error(
        "operator_alert.inline_delivery_failed: alerta %s, directive #%s, %s",
        task.payload.get("context", {}).get("alert_type", ""), task.pk, status,
    )
    return status


def deliver_now(alert):
    """Envia o e-mail do alerta sem passar pelo worker de directives.

    Reaproveita a Directive que ``create_operator_alert`` já criou (alerta
    crítico) ou cria uma pelo ``enqueue`` (alerta de outra severidade que fala
    da fila). O debounce é o do ``enqueue``: dentro da janela, nada sai.
    Devolve o status final da Directive, ou ``None`` quando nada saiu.
    """
    if alert is None:
        return None
    task = _existing_task(alert)
    # O alerta crítico já passou pelo ``enqueue`` em ``create_operator_alert``:
    # sem Directive aqui, foi debounce ou falta de destinatário, e chamar de
    # novo só repetia o mesmo ERROR no log (beta 06/11, W6).
    if task is None and getattr(alert, "severity", "") != "critical":
        task = enqueue(alert)
    if task is None:
        return None
    return _run_inline(task)


def deliver_pending(alert_types, *, limit: int = 5) -> int:
    """Retenta, aqui, os e-mails desses tipos que ficaram na fila.

    O alerta é debounced (15 min) e não renasce no ciclo seguinte; o e-mail que
    falhou de forma transitória fica ``queued``. Sem isto, ele esperaria o
    worker que o próprio alerta diz estar parado.
    """
    tasks = Directive.objects.filter(
        topic=NOTIFICATION_SEND,
        status="queued",
        payload__event="operator_critical",
        payload__context__alert_type__in=list(alert_types),
        available_at__lte=timezone.now(),
    ).order_by("available_at", "pk")[:limit]
    return sum(1 for task in list(tasks) if _run_inline(task) == "done")
