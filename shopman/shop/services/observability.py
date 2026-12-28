"""Operational observability helpers.

These helpers keep production signals boring and durable: structured log events
for machines, debounced OperatorAlert rows for humans.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("shopman.operational")
_operation_context: ContextVar[dict | None] = ContextVar("shopman_operation_context", default=None)


@contextmanager
def operational_context(**fields):
    """Correlação da execução atual; não persiste dados nem cruza requests."""
    context = {**(_operation_context.get() or {}), **fields}
    token = _operation_context.set(context)
    try:
        yield context
    finally:
        _operation_context.reset(token)


def current_operational_context() -> dict:
    return dict(_operation_context.get() or {})


def operational_event(event: str, *, level: int = logging.INFO, **fields: Any) -> None:
    """Emit a structured operational event."""
    payload = {"event": event, **_compact(current_operational_context())}
    payload.update(_compact(fields))
    logger.log(level, event, extra=payload)


def operational_event_on_commit(event: str, **fields) -> None:
    """Capture metadados agora; só anuncie o fato se a transação confirmar."""
    snapshot = {**current_operational_context(), **fields}
    transaction.on_commit(lambda: operational_event(event, **snapshot), robust=True)


def create_operator_alert(
    *,
    type: str,
    severity: str,
    message: str,
    order_ref: str = "",
    debounce_minutes: int = 15,
    dedupe_key: str = "",
    paging_key: str = "",
    respond_by=None,
    stamp_dedupe: bool = True,
    technical_detail: str = "",
    **fields: Any,
):
    """Create a debounced OperatorAlert and log the decision.

    ``stamp_dedupe=False``: quem chama já garante um aviso por causa (guarda o ``pk``),
    e a mensagem é só o que o operador lê. Nem o marcador "Dedupe:" vai para o texto, nem
    o debounce por texto, que calaria a segunda pessoa com a mesma pergunta.

    ``technical_detail``: rastro de engenharia, gravado no campo próprio do alerta e
    lido só por quem audita o caixa. Não entra na mensagem que a operação lê.

    ``paging_key``: identidade da causa no e-mail crítico, quando o tipo do aviso não basta
    (a série de recusas é uma por provedor); sem ela, o e-mail continua preso ao tipo.
    """
    message = str(message or "").strip()
    if not message:
        return None

    dedupe_text = _dedupe_text(message, dedupe_key)
    cutoff = timezone.now() - timedelta(minutes=max(1, int(debounce_minutes)))

    try:
        from shopman.shop.adapters import alert as alert_adapter

        if stamp_dedupe and alert_adapter.recent_exists(
            type,
            cutoff,
            message_contains=dedupe_text or None,
            order_ref=order_ref or None,
        ):
            operational_event(
                "operator_alert.debounced",
                level=logging.INFO,
                alert_type=type,
                severity=severity,
                order_ref=order_ref,
                dedupe_key=dedupe_text,
                **fields,
            )
            return None

        alert = alert_adapter.create(
            type,
            severity,
            _alert_message(message, dedupe_text=dedupe_text) if stamp_dedupe else message,
            order_ref=order_ref,
            respond_by=respond_by,
            technical_detail=technical_detail,
        )
    except Exception:
        logger.exception(
            "operator_alert.create_failed",
            extra={
                "event": "operator_alert.create_failed",
                "alert_type": type,
                "severity": severity,
                "order_ref": order_ref,
                **_compact(fields),
            },
        )
        return None

    # O registro do alerta é rastro (WARNING), em qualquer severidade. O humano
    # é avisado pelo próprio alerta: na tela sempre e, quando crítico, pelo
    # e-mail durável do `critical_alerts` ao SHOPMAN_ALERT_EMAIL. Um ERROR aqui
    # virava evento no Sentry — que manda e-mail para a MESMA caixa — e juntava
    # todo alerta crítico de todo tipo numa issue só (SHOPMAN-A): o mesmo aviso
    # duas vezes, sem dizer nada que o e-mail do alerta já não diga.
    operational_event(
        "operator_alert.created",
        level=logging.WARNING,
        alert_type=type,
        severity=severity,
        order_ref=order_ref,
        alert_id=getattr(alert, "pk", None),
        dedupe_key=dedupe_text,
        **fields,
    )
    if severity == "critical":
        try:
            from shopman.shop.services.critical_alerts import enqueue

            enqueue(alert, paging_key=paging_key)
        except Exception:
            logger.exception("operator_alert.external_enqueue_failed")
    return alert


class AlertNotRecorded(RuntimeError):
    """O aviso que o gesto deve deixar não está no banco: quem chama não dá o gesto por feito."""


def ensure_operator_alert(*, type: str, message: str, order_ref: str = "", dedupe_key: str = "", **fields: Any) -> None:
    """Grava o aviso ou levanta :class:`AlertNotRecorded` (#5661, #5673).

    ``create_operator_alert`` engole a falha da gravação e devolve ``None``, o mesmo ``None``
    do debounce. Quem desempata é o banco, pelo critério do próprio debounce (aviso ABERTO com
    a mesma chave; um resolvido não conta). Para quem só pode confirmar o gesto com o aviso
    gravado: o evento do iFood, que sem ele fica sem ACK e é reentregue.
    """
    from shopman.shop.adapters import alert as alert_adapter

    if create_operator_alert(type=type, message=message, order_ref=order_ref, dedupe_key=dedupe_key, **fields) is not None:
        return
    dedupe_text = _dedupe_text(str(message or "").strip(), dedupe_key)
    if not dedupe_text or not alert_adapter.recent_exists(
        type, timezone.now(), message_contains=dedupe_text, order_ref=order_ref or None,
    ):
        raise AlertNotRecorded(f"aviso {type} não gravado ({dedupe_text[:80]})")


def _dedupe_text(message: str, dedupe_key: str) -> str:
    return (dedupe_key or message[:120]).strip()


def record_webhook_failure(
    *,
    provider: str,
    reason: str,
    status_code: int = 0,
    external_ref: str = "",
    order_ref: str = "",
    severity: str = "error",
    exc: BaseException | None = None,
    context: dict[str, Any] | None = None,
    text: str = "",
):
    """Log e aviso de uma entrega de webhook que falhou.

    ``text`` é o que aconteceu e o que fazer, nas palavras da casa: quem chama sabe o pedido
    e o gesto (DEV-2026-1369). Sem ela, vale a frase do provedor. O rastro de engenharia
    (provedor, motivo, referência, status) vai ao detalhe técnico, fora da frase.
    """
    exception_class = exc.__class__.__name__ if exc else ""
    details = {
        "provider": provider,
        "reason": reason,
        "status_code": status_code,
        "external_ref": external_ref,
        "order_ref": order_ref,
        "exception_class": exception_class,
        "context": context or {},
    }
    operational_event("webhook.failed", level=logging.ERROR, **details)
    return create_operator_alert(
        type="webhook_failed",
        severity=severity,
        order_ref=order_ref,
        message=str(text or "").strip() or _webhook_failure_text(provider),
        technical_detail=(
            f"Webhook {provider} falhou ({reason}). "
            f"external_ref={external_ref or '-'} status={status_code or '-'}"
        ),
        dedupe_key=f"{provider}:{reason}:{external_ref or order_ref or exception_class}",
        **_without_order_ref(details),
    )


def _webhook_failure_text(provider: str) -> str:
    """A frase de quem chama sem o pedido nem o gesto: o provedor nas palavras da casa."""
    from shopman.shop.services.webhook_rejection_alerts import provider_text

    label, action = provider_text(provider)
    return (
        f"Chegou um aviso de {label} e o sistema não conseguiu registrá-lo. "
        f"Este aviso fecha sozinho quando o próximo entrar. {action}"
    )


def record_webhook_success(provider: str) -> int:
    """Uma entrega do provedor deu certo: o ``webhook_failed`` dele deixa de ser verdade.

    Fato do domínio, não relógio (#3096): o aviso de falha fica aberto até o mesmo
    provedor voltar a entregar, e fecha aí, com o sistema como quem fechou. Nunca
    levanta: a entrega que deu certo não pode cair por causa do aviso.

    Casa pelo marcador ``Dedupe: <provedor>:``, que os três avisos do provedor gravam (a
    falha de uma entrega, a recusa em série e o silêncio), e não pela frase, que é da casa.
    """
    from shopman.shop.adapters import alert as alert_adapter

    try:
        return alert_adapter.resolve_matching(
            "webhook_failed",
            message_contains=f"Dedupe: {provider}:",
            actor=f"sistema: webhook {provider} voltou a entregar",
        )
    except Exception:
        logger.exception("observability.webhook_success_resolve_failed", extra={"provider": provider})
        return 0


# ── Recusa em série num webhook de entrada (DEV-2026-230, #3960) ───────

#: Quinta recusa seguida do mesmo provedor vira aviso; menos que isso é ruído de varredura.
WEBHOOK_REJECTION_THRESHOLD = 5
#: Duas recusas com mais que isso entre elas são séries diferentes.
WEBHOOK_REJECTION_GAP = timedelta(minutes=60)

_ACAO_CREDENCIAL = (
    "Confira o segredo deste webhook no painel do provedor e no cofre: "
    "o que ele manda não confere com o nosso."
)


def observe_webhook_response(provider: str, status_code: int) -> None:
    """A resposta de um webhook de entrada: conta a recusa em série e fecha o aviso no 2xx.

    Recusa é 401, 403 ou 5xx; só o 2xx quebra a série; todo outro status não mexe nela.
    A série mora no cache (perdê-la recomeça a conta, o aviso só atrasa). Nunca levanta.
    """
    try:
        status_code = int(status_code)
        if 200 <= status_code < 300:
            _webhook_delivered(provider)
        elif status_code in (401, 403):
            _webhook_rejected(provider, status_code, "credencial")
        elif 500 <= status_code <= 599:
            _webhook_rejected(provider, status_code, "servidor")
    except Exception:
        logger.exception("webhook_watch.failed", extra={"event": "webhook_watch.failed", "provider": provider})


def observe_provider_response(provider: str, status_code: int) -> None:
    """A resposta de um provedor à NOSSA chamada (saída): 401/403 em série viram aviso e o 2xx fecha.

    É o motor da entrada com a direção na chave, ``saida:<provider>``: o ManyChat é entrada e
    saída, e ``record_integration_success`` fecha por prefixo, então sem a direção as séries
    colidiriam. 400/422/429 são do destinatário e não contam; 5xx fica de fora. Nunca levanta.
    """
    from shopman.shop.services.webhook_rejection_alerts import OUTBOUND

    try:
        status_code = int(status_code)
        if 200 <= status_code < 300:
            _webhook_delivered(f"{OUTBOUND}{provider}")
        elif status_code in (401, 403):
            _webhook_rejected(f"{OUTBOUND}{provider}", status_code, "credencial")
    except Exception:
        logger.exception("provider_watch.failed", extra={"event": "provider_watch.failed", "provider": provider})


def _rejection_key(provider: str) -> str:
    return f"webhook_rejections:{provider}"


def _rejection_timeout() -> int:
    # O padrão do cache (300 s) apagaria a série antes da hora, e o timeout igual ao
    # intervalo a expiraria na borda dos 60 min. Quem decide é a hora da última recusa.
    return int(WEBHOOK_REJECTION_GAP.total_seconds()) + 60


def _rejection_keys(provider: str) -> dict[str, str]:
    base = _rejection_key(provider)
    names = ("count", "first", "klass", "pk", "bell", "alerting", "version")
    return {"last": base, **{name: f"{base}:{name}" for name in names}}


def _count_key(provider: str, version: str) -> str:
    """A conta vive na versão da série: o recomeço estreia chave nova, sem apagar a do outro."""
    return f"{_rejection_key(provider)}:count:{version}"


def _series_version(provider: str, *, last, now) -> str:
    """A versão da série; o recomeço é elegido, não apagado.

    Quem leu o mesmo ``last`` vencido chega à MESMA versão pelo ``get_or_set`` do marcador
    daquele instante: a conta nova nasce em chave própria e as duas respostas somam nela.
    """
    keys = _rejection_keys(provider)
    timeout = _rejection_timeout()
    restarted = last is not None and now - last > WEBHOOK_REJECTION_GAP
    if restarted:
        # O marcador elege a versão E o primeiro instante: quem perdeu a eleição usa o
        # mesmo ``first`` e não reescreve o fato da primeira recusa.
        marker = f"{keys['last']}:reset:{last.isoformat()}"
        state = cache.get_or_set(marker, {"version": uuid4().hex, "first": now}, timeout=timeout)
        version = state["version"]
        # A série nova começa do zero: some a marca do aviso/sino da série anterior.
        cache.delete_many([keys["pk"], keys["bell"], keys["alerting"], keys["count"]])
        cache.set(keys["first"], state["first"], timeout=timeout)
    else:
        version = cache.get(keys["version"])
        if version is None:
            candidate = uuid4().hex
            if cache.add(keys["version"], candidate, timeout=timeout):
                version = candidate
            else:
                version = cache.get(keys["version"]) or candidate
    cache.set(keys["version"], version, timeout=timeout)
    return version


def _webhook_delivered(provider: str) -> None:
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services import flow_watch, webhook_rejection_alerts

    keys = _rejection_keys(provider)
    version = cache.get(keys["version"])
    count_key = _count_key(provider, version) if version else ""
    if cache.get(keys["last"]) is not None or (count_key and cache.get(count_key) is not None):
        cache.delete_many([*keys.values(), *([count_key] if count_key else [])])
    # O fecho não depende do cache: aviso aberto, cache perdido e 2xx fecham do mesmo jeito.
    alert_type = webhook_rejection_alerts.alert_type(provider)
    if alert_adapter.open_pk(alert_type) is None:
        return
    if alert_type == "webhook_failed":
        flow_watch.webhook_back(provider)
        record_webhook_success(provider)
        webhook_rejection_alerts.resolve(provider, outcome_code="webhook_back")
    elif alert_adapter.resolve_matching(
        alert_type,
        message_contains=f"Dedupe: {_series_marker(provider)}",
        actor=f"sistema: {_outbound_label(provider)} voltou a aceitar a nossa credencial",
    ):
        webhook_rejection_alerts.resolve(provider, outcome_code="provider_back")


def _series_marker(provider: str) -> str:
    return f"{provider}:recusa_em_serie"


def _open_series_alert(provider: str) -> int | None:
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.webhook_rejection_alerts import alert_type

    marker = f"Dedupe: {_series_marker(provider)}"
    for pk, _order_ref, message in alert_adapter.open_rows(alert_type(provider)):
        if marker in message:
            return pk
    return None


def _outbound_label(series: str) -> str:
    name = series.partition(":")[2]
    return _INTEGRATION_PROVIDER_LABELS.get(name, name)


def _series_text(provider: str, *, count: int, status_code: int, since, klass: str) -> str:
    from shopman.utils.formatting import format_local

    from shopman.shop.services.webhook_rejection_alerts import OUTBOUND

    if provider.startswith(OUTBOUND):
        label = _outbound_label(provider)
        return (
            f"Integração {label} recusa a nossa credencial (recusa em série): {count} recusas seguidas, "
            f"a última com {status_code}, desde {format_local(since, '%d/%m às {clock}')}. Confira a "
            f"credencial de {label} no painel do provedor e no cofre: a que mandamos não confere com a dele."
        )
    action = (
        _ACAO_CREDENCIAL if klass == "credencial" else f"A falha é do nosso lado: veja o log do webhook {provider}."
    )
    return (
        f"Webhook {provider} falhou (recusa em série): {count} recusas seguidas, "
        f"a última com {status_code}, desde {format_local(since, '%d/%m às {clock}')}. {action}"
    )


def _webhook_rejected(provider: str, status_code: int, klass: str) -> None:
    """Uma recusa: a conta e cada marca da série são chaves próprias do cache.

    Nenhuma resposta regrava o estado inteiro: a conta é atômica (``add``/``incr``), o
    ``pk`` do aviso só é escrito por quem ganhou a vez, e o resto é a marca do momento.
    Duas respostas simultâneas não perdem recusa nem apagam o aviso uma da outra.
    """
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services import webhook_rejection_alerts

    now = timezone.now()
    keys = _rejection_keys(provider)
    timeout = _rejection_timeout()
    last = cache.get(keys["last"])
    version = _series_version(provider, last=last, now=now)
    count_key = _count_key(provider, version)
    if cache.add(count_key, 1, timeout=timeout):
        count = 1
    else:
        try:
            count = cache.incr(count_key)
            cache.touch(count_key, timeout=timeout)
        except ValueError:
            cache.set(count_key, 1, timeout=timeout)
            count = 1
    cache.add(keys["first"], now, timeout=timeout)
    # Enquanto a série vive, as marcas dela vivem: renova o prazo de cada uma que existe.
    for name in ("first", "pk", "bell", "alerting"):
        cache.touch(keys[name], timeout=timeout)
    first = cache.get(keys["first"]) or now
    previous_klass = cache.get(keys["klass"]) or klass
    cache.set(keys["last"], now, timeout=timeout)
    cache.set(keys["klass"], klass, timeout=timeout)
    operational_event(
        "webhook.rejected",
        level=logging.WARNING,
        provider=provider,
        status_code=status_code,
        count=count,
        since=first.isoformat(),
    )

    def text() -> str:
        return _series_text(provider, count=count, status_code=status_code, since=first, klass=klass)

    pk = cache.get(keys["pk"])
    if pk is not None:
        if _open_series_alert(provider) != pk:
            # Fechado no Admin com a recusa de pé: a causa viva não fica sem aviso.
            cache.delete_many([keys["pk"], keys["bell"], keys["alerting"]])
            pk = None
        elif previous_klass != klass:
            alert_adapter.revise(pk, message=f"{text()}\n\nDedupe: {_series_marker(provider)}")

    if pk is None and count >= WEBHOOK_REJECTION_THRESHOLD:
        if cache.add(keys["alerting"], 1, timeout=timeout):
            # O tipo é literal no ponto de gravação: a varredura dos tipos registrados o lê daqui.
            series_type = (
                "integration_failed" if provider.startswith(webhook_rejection_alerts.OUTBOUND) else "webhook_failed"
            )
            alert = create_operator_alert(
                type=series_type,
                severity="critical",
                message=text(),
                dedupe_key=_series_marker(provider),
                paging_key=_series_marker(provider),
            )
            if alert is not None:
                pk = alert.pk
                operational_event(
                    "webhook.rejection_series",
                    level=logging.WARNING,
                    provider=provider,
                    status_code=status_code,
                    count=count,
                    since=first.isoformat(),
                )
            else:
                # Aviso ainda aberto (a série perdeu o cache): adota-o. Sem aviso: a criação falhou.
                pk = _open_series_alert(provider)
                if pk is None:
                    cache.delete(keys["alerting"])
            if pk is not None:
                cache.set(keys["pk"], pk, timeout=timeout)

    if pk is not None and not cache.get(keys["bell"]):
        try:
            webhook_rejection_alerts.notify(provider, alert=SimpleNamespace(pk=pk), since=first)
            cache.set(keys["bell"], True, timeout=timeout)
        except Exception:
            logger.exception("webhook_rejection.bell_failed", extra={"provider": provider})


#: Nome legível de cada integração externa nos alertas/notificações. Fallback é
#: o próprio ``provider`` — um slug cru ainda é melhor que aviso nenhum.
_INTEGRATION_PROVIDER_LABELS = {
    "google_geocoding": "Google Geocoding",
    "viacep": "Busca de CEP (ViaCEP)",
    "fiscal": "Nota fiscal (NFC-e)",
    "comtele_sms": "SMS de login (Comtele)",
    "manychat": "WhatsApp (ManyChat)",
    "efi": "Pix (Efí)",
    "stripe": "Cartão online (Stripe)",
    "redis": "Tempo real das telas (Redis)",
}


def record_integration_failure(
    *,
    provider: str,
    operation: str,
    detail: str,
    severity: str = "error",
    exc: BaseException | None = None,
    context: dict[str, Any] | None = None,
):
    """Log e alerta de falha em integração EXTERNA de saída (Google, etc.).

    Espelha ``record_webhook_failure``: evento estruturado para máquinas +
    ``OperatorAlert`` com debounce para humanos. Quando o alerta é NOVO (não
    debounced), também notifica os gestores por ``UserNotification`` + push SSE
    no canal pessoal — falha de saída não pode morar só no ``logger.warning``.

    Nunca levanta: observabilidade não derruba a request do cliente.
    """
    exception_class = exc.__class__.__name__ if exc else ""
    detail = str(detail or "").strip() or exception_class or "falha desconhecida"
    details = {
        "provider": provider,
        "operation": operation,
        "detail": detail,
        "exception_class": exception_class,
        "context": context or {},
    }
    operational_event("integration.failed", level=logging.ERROR, **details)
    label = _INTEGRATION_PROVIDER_LABELS.get(provider, provider)
    alert = create_operator_alert(
        type="integration_failed",
        severity=severity,
        message=f"Integração {label} falhando ({operation}): {detail}",
        dedupe_key=f"{provider}:{operation}:{detail}",
        **details,
    )
    if alert is not None:
        _notify_integration_failure_admins(
            provider_label=label, operation=operation, detail=detail
        )
    return alert


def record_integration_success(provider: str, operation: str = "") -> int:
    """A integração respondeu: o ``integration_failed`` dela deixa de ser verdade (#3097).

    Fecha os avisos abertos cujo marcador começa por ``<provider>:`` (ou
    ``<provider>:<operation>:``). Fato do domínio, não relógio. Nunca levanta e só
    escreve quando há aviso aberto: roda no caminho feliz de cada chamada.
    """
    from shopman.shop.adapters import alert as alert_adapter

    marker = f"Dedupe: {provider}:" + (f"{operation}:" if operation else "")
    try:
        if alert_adapter.open_pk("integration_failed") is None:
            return 0
        label = _INTEGRATION_PROVIDER_LABELS.get(provider, provider)
        return alert_adapter.resolve_matching(
            "integration_failed", message_contains=marker, actor=f"sistema: {label} voltou a responder"
        )
    except Exception:
        logger.exception("observability.integration_success_resolve_failed", extra={"provider": provider})
        return 0


def _notify_integration_failure_admins(*, provider_label: str, operation: str, detail: str) -> None:
    """Avisar quem gerencia pedidos, NA HORA, pelo canal pessoal.

    Precedente: ``sign_in_audit._notify_badge_reissue`` (with_perm + UserNotification
    + push SSE ``user-<id>``). A permissão é ``shop.manage_orders`` — a mesma régua
    do Gestor, a superfície onde o sino pessoal está montado. Defensivo por
    construção: falha aqui vira log, nunca 500 no checkout do cliente.
    """
    try:
        from django.contrib.auth import get_user_model

        from shopman.shop.models import NotificationCategory, UserNotification
        from shopman.shop.services.campaign import push_user_notification

        managers = get_user_model().objects.with_perm(
            "shop.manage_orders",
            is_active=True,
            backend="django.contrib.auth.backends.ModelBackend",
        )
        for manager in managers:
            notification = UserNotification.objects.create(
                user=manager,
                category=NotificationCategory.SYSTEM,
                title=f"Integração {provider_label} falhando",
                message=(
                    f"{operation}: {detail}\n"
                    "Veja os alertas operacionais no Gestor ou no Admin."
                ),
            )
            push_user_notification(notification)
    except Exception:
        logger.exception(
            "integration_failure.notify_failed",
            extra={
                "event": "integration_failure.notify_failed",
                "provider_label": provider_label,
                "operation": operation,
            },
        )


def record_payment_reconciliation_failure(
    *,
    gateway: str,
    intent_ref: str = "",
    order_ref: str = "",
    code: str = "",
    context: dict[str, Any] | None = None,
    exc: BaseException | None = None,
):
    """Log and alert a payment reconciliation drift."""
    exception_class = exc.__class__.__name__ if exc else ""
    details = {
        "gateway": gateway,
        "intent_ref": intent_ref,
        "order_ref": order_ref,
        "code": code,
        "exception_class": exception_class,
        "context": context or {},
    }
    operational_event("payment_reconciliation.failed", level=logging.ERROR, **details)
    return create_operator_alert(
        type="payment_reconciliation_failed",
        severity="critical",
        order_ref=order_ref,
        message=(
            f"Reconciliação de pagamento falhou ({gateway}). "
            f"intent={intent_ref or '-'} code={code or exception_class or '-'}"
        ),
        dedupe_key=f"{gateway}:{intent_ref}:{code or exception_class}",
        **_without_order_ref(details),
    )


def _alert_message(message: str, *, dedupe_text: str) -> str:
    if not dedupe_text or dedupe_text in message:
        return message
    return f"{message}\n\nDedupe: {dedupe_text}"


def _compact(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if value not in ("", None, {}, [])}


def _without_order_ref(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if key != "order_ref"}


__all__ = [
    "create_operator_alert",
    "operational_event",
    "operational_context",
    "operational_event_on_commit",
    "current_operational_context",
    "observe_webhook_response",
    "record_integration_failure",
    "record_payment_reconciliation_failure",
    "record_webhook_failure",
]
