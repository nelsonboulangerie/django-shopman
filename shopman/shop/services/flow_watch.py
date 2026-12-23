"""O fluxo que parou vira aviso que chega a alguém (DEV-2026-265, fatia 2 da #3960).

Dono, 03/12: "Watchman, ou algo que o valha, deveria ter ciência de quando uma coisa pára
de funcionar". A fatia 1 (``observability.observe_webhook_response``) cobre a porta que
recusa; esta cobre a porta que se cala e o processo que para:

- **webhook calado**: o ``WebhookRejectionWatchMiddleware`` anota a hora de cada entrega
  aceita (2xx) em ``WatchedFlow``; o comando ``check_stopped_flows`` (ciclo do
  ``maintenance_worker``) confere o silêncio em horas de loja aberta
  (``business_calendar.next_operational_deadline``) e abre o ``webhook_failed`` crítico;
- **maintenance_worker parado**: a Directive perpétua ``flow_watch.maintenance_worker``,
  rodada pelo ``process_directives``, confere o batimento dele e abre o
  ``directive_worker_stale`` crítico; confere também, de fora dele, o ciclo concluído e as
  partidas: o batimento segue vivo nos passos rápidos e a cada partida, então o processo que
  morre no meio do ciclo e volta (#5737) só aparece por aqui.

O aviso do Admin e o e-mail saem por ``create_operator_alert``; o gerente recebe o sino
(``flow_stopped``). Os dois somem sozinhos quando o fluxo volta. Limiares em
``Shop.defaults["flow_watch"]`` (``docs/reference/data-schemas.md``).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone
from shopman.utils.formatting import format_local

from shopman.shop.directives import FLOW_WATCH_MAINTENANCE_WORKER

logger = logging.getLogger("shopman.operational")

#: Entregas mais próximas que isso não regravam a hora (o freio mora no cache).
RECORD_EVERY = timedelta(seconds=60)
#: De quanto em quanto o vigia do maintenance_worker confere.
WATCH_EVERY = timedelta(minutes=5)

FLOW_STOPPED = "flow_stopped"
CONDITIONS = (FLOW_STOPPED,)
PERMISSION = "shop.manage_orders"
OWNER_ORDERS = "orders"

WORKER = "maintenance_worker"
WORKER_FLOW = f"worker:{WORKER}"
WORKER_ALERT = "directive_worker_stale"
WORKER_DEDUPE = f"directive_worker_stale:{WORKER}"
WORKER_MARKER = f"Dedupe: {WORKER_DEDUPE}"
WEBHOOK_ALERT = "webhook_failed"
_WEBHOOK = "webhook:"
_SILENCE = ":sem_entregas"

#: Sem ciclo concluído há mais que isso, o aviso abre mesmo com o batimento em dia (#5737).
CYCLE_STALE = timedelta(minutes=15)
#: Tantas partidas nesta janela, sem ciclo concluído depois da primeira, é o processo morrendo no ciclo.
RESTARTS_WINDOW = timedelta(minutes=30)
RESTARTS_LIMIT = 2
_STARTS = f"flow_watch:{WORKER}:starts"
_CYCLE_DONE = f"flow_watch:{WORKER}:cycle_done"

_DEFAULT_HOURS = 24
_DEFAULT_MINUTES = 60
_MAX_HOURS = 8760  # um ano; acima disso o timedelta estouraria
_MAX_MINUTES = 10080  # uma semana


# ── Configuração ─────────────────────────────────────────────────────────


def _config() -> dict:
    """``Shop.defaults["flow_watch"]``; sem loja ou torto, ``{}`` (todos os padrões)."""
    from shopman.shop.models import Shop

    shop = Shop.load()
    defaults = getattr(shop, "defaults", None)
    raw = defaults.get("flow_watch") if isinstance(defaults, dict) else None
    return raw if isinstance(raw, dict) else {}


def _valid(value, ceiling: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= ceiling


def _webhook_hours(config: dict, provider: str) -> int:
    general = config.get("webhook_open_hours")
    hours = general if _valid(general, _MAX_HOURS) else _DEFAULT_HOURS
    if hours == 0:
        # 0 no geral desliga todos: um limiar por provedor esquecido não reacende o vigia.
        return 0
    by_provider = config.get("webhook_open_hours_by_provider")
    own = by_provider.get(provider) if isinstance(by_provider, dict) else None
    return own if _valid(own, _MAX_HOURS) else hours


def _worker_minutes(config: dict) -> int:
    minutes = config.get("maintenance_worker_minutes")
    return minutes if _valid(minutes, _MAX_MINUTES) else _DEFAULT_MINUTES


def _when(moment) -> str:
    return format_local(moment, "%d/%m às {clock}")


# ── Movimento do webhook ─────────────────────────────────────────────────


def record_webhook_delivery(provider: str) -> None:
    """Uma entrega aceita do provedor: grava a hora, no máximo uma vez por minuto.

    Provedor que não cabe em ``WatchedFlow.ref`` é recusado antes de qualquer escrita:
    sem isso, o 2xx de uma rota longa estouraria o ``varchar(80)`` no PostgreSQL e o
    fluxo sumiria do vigia sem ninguém saber. O middleware já transforma a exceção em
    ``flow_watch.record_failed`` e devolve o mesmo status ao provedor.
    """
    from shopman.shop.models import WatchedFlow

    ref = f"{_WEBHOOK}{provider}"
    limite = WatchedFlow._meta.get_field("ref").max_length
    if len(ref) > limite:
        raise ValueError(f"provedor com {len(provider)} caracteres não cabe no ref de {limite} caracteres")

    now = timezone.now()
    key = f"flow_watch:recorded:{provider}"
    last = cache.get(key)
    if last is not None and now - last < RECORD_EVERY:
        return
    WatchedFlow.objects.update_or_create(ref=f"{_WEBHOOK}{provider}", defaults={"last_seen_at": now})
    cache.set(key, now, None)


def watched_providers() -> list[str]:
    from shopman.shop.models import WatchedFlow

    refs = WatchedFlow.objects.filter(ref__startswith=_WEBHOOK).order_by("ref").values_list("ref", flat=True)
    return [ref.removeprefix(_WEBHOOK) for ref in refs]


def _silence_marker(provider: str) -> str:
    return f"Dedupe: {provider}{_SILENCE}"


def _silenced_provider(message: str) -> str:
    """O provedor de um aviso de silêncio (mensagem que termina com o marcador), ou ``""``."""
    _head, separator, tail = str(message or "").rpartition("Dedupe: ")
    if not separator or not tail.endswith(_SILENCE):
        return ""
    return tail.removesuffix(_SILENCE)


def _open_pk(rows, marker: str) -> int | None:
    for pk, _order_ref, message in rows:
        if marker in message:
            return pk
    return None


def webhook_back(provider: str) -> None:
    """Um 2xx com ``webhook_failed`` aberto: o silêncio acabou. O aviso fecha logo depois,
    pelo ``record_webhook_success`` que a observabilidade já chama.

    Nunca levanta: a falha vira ``flow_watch.check_failed`` e o aviso fecha do mesmo jeito.
    O fato vem antes do sino, então o sino que falha não o perde (a leitura o fecha depois).
    """
    from shopman.shop.adapters import alert as alert_adapter

    flow = f"{_WEBHOOK}{provider}"
    try:
        if _open_pk(alert_adapter.open_rows(WEBHOOK_ALERT), _silence_marker(provider)) is not None:
            _event("flow.resumed", flow=flow)
        resolve(flow, outcome_code="webhook_back")
    except Exception:
        logger.exception("flow_watch.check_failed", extra={"event": "flow_watch.check_failed", "flow": flow})


def check_webhooks(now=None) -> int:
    """Confere o silêncio de cada webhook vigiado. Devolve quantos avisos novos nasceram."""
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.models import WatchedFlow

    now = now or timezone.now()
    config = _config()
    rows = alert_adapter.open_rows(WEBHOOK_ALERT)
    silenced = {provider for _pk, _ref, message in rows if (provider := _silenced_provider(message))}
    last_seen = {
        ref.removeprefix(_WEBHOOK): seen
        for ref, seen in WatchedFlow.objects.filter(ref__startswith=_WEBHOOK).values_list("ref", "last_seen_at")
    }
    created = 0
    for provider in sorted({*watched_providers(), *silenced}):
        try:
            created += _check_webhook(provider, now=now, config=config, rows=rows, seen=last_seen.get(provider))
        except Exception:
            flow = f"{_WEBHOOK}{provider}"
            logger.exception("flow_watch.check_failed", extra={"event": "flow_watch.check_failed", "flow": flow})
    return created


def _check_webhook(provider: str, *, now, config: dict, rows, seen) -> int:
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services import business_calendar, observability

    flow = f"{_WEBHOOK}{provider}"
    marker = _silence_marker(provider)
    open_pk = _open_pk(rows, marker)
    hours = _webhook_hours(config, provider)

    def close(actor: str, outcome_code: str) -> None:
        alert_adapter.resolve_matching(WEBHOOK_ALERT, message_contains=marker, actor=actor)
        resolve(flow, outcome_code=outcome_code)

    if hours == 0:
        if open_pk is not None:
            close(f"sistema: vigia do webhook {provider} desligado", "watch_off")
        return 0
    if _open_pk(rows, f"Dedupe: {provider}:recusa_em_serie") is not None:
        if open_pk is not None:
            close(f"sistema: a recusa em série do webhook {provider} já avisa", "superseded")
        return 0
    if seen is None:
        return 0
    deadline = business_calendar.next_operational_deadline(timeout=timedelta(hours=hours), now=seen)[0]
    if deadline is None or now < deadline:
        if open_pk is not None:
            alert = alert_adapter.get(open_pk)
            created_at = getattr(alert, "created_at", None)
            if created_at is not None and seen > created_at:
                close(f"sistema: webhook {provider} voltou a entregar", "webhook_back")
                _event("flow.resumed", flow=flow)
            else:
                close(f"sistema: limite do vigia do webhook {provider} mudou", "threshold_changed")
        return 0

    label, action = _provider_text(provider)
    title = f"{label[0].upper()}{label[1:]}: nada chega ao sistema"
    bell = (
        f"Desde {_when(seen)}, nada chega de {label}, e a loja já ficou aberta {hours} h desde então. "
        f"{action} Quem cuida do sistema também recebeu este aviso. "
        "Ele some sozinho quando voltar a chegar."
    )
    if open_pk is not None:
        notify(flow, alert_pk=open_pk, title=title, message=bell)
        return 0
    text = (
        f"Webhook {provider} falhou (sem entregas): nenhuma entrega aceita desde {_when(seen)}, "
        f"e a loja já ficou aberta {hours} h desde então. Confira no painel do provedor se o webhook "
        "continua cadastrado e apontando para nós. Se esta entrada deixou de ser usada, desligue o "
        f'vigia dela com {{"{provider}": 0}} em flow_watch.webhook_open_hours_by_provider (Shop.defaults).'
    )
    alert = _create_alert(
        flow,
        lambda: observability.create_operator_alert(
            type=WEBHOOK_ALERT, severity="critical", dedupe_key=f"{provider}{_SILENCE}", message=text
        ),
    )
    if alert is None:
        return 0
    _event("flow.stopped", level=logging.WARNING, flow=flow, since=seen.isoformat(), threshold_hours=hours)
    notify(flow, alert_pk=alert.pk, title=title, message=bell)
    return 1


# ── O maintenance_worker ─────────────────────────────────────────────────


def record_worker_start() -> None:
    """O worker partiu: a hora entra na lista das partidas recentes (as da janela e a última)."""
    now = timezone.now()
    done = cache.get(_CYCLE_DONE)
    # Sem ciclo concluído depois, a partida mais antiga fica lembrada: é de onde a regra dos 15 min mede.
    starts = [s for s in cache.get(_STARTS) or [] if now - s < RESTARTS_WINDOW or done is None or s > done]
    cache.set(_STARTS, [*starts, now][-50:], None)  # 50: o worker que reinicia sem parar não a faz crescer


def record_cycle_done() -> None:
    """O worker concluiu um ciclo inteiro (os passos rápidos não contam)."""
    cache.set(_CYCLE_DONE, timezone.now(), None)


def _cycle_trouble(now, done) -> tuple[str, str, object, int]:
    """(motivo do Admin, começo do sino, desde quando, limite em min) quando o ciclo não conclui ou o worker
    reinicia em série; motivo vazio, senão.

    Sem a chave (cache perdido, dev/CI em locmem) é "desconhecido": não avisa, como o batimento.
    """
    starts = [s for s in cache.get(_STARTS) or [] if now - s < RESTARTS_WINDOW and (done is None or s > done)]
    if len(starts) >= RESTARTS_LIMIT:
        return (
            f"O {WORKER} partiu {len(starts)} vezes desde {_when(starts[0])} sem concluir um ciclo",
            f"Desde {_when(starts[0])}, as rotinas automáticas do sistema reiniciam sem terminar uma volta:",
            starts[0],
            RESTARTS_WINDOW.seconds // 60,
        )
    remembered = cache.get(_STARTS) or []
    if done is None and remembered and now - min(remembered) > CYCLE_STALE:
        # Nenhum ciclo concluído conhecido: o aviso só fecha com um (nunca porque as partidas saíram da janela).
        first = min(remembered)
        return (
            f"O {WORKER} não conclui um ciclo desde a partida de {_when(first)} (limite: {CYCLE_STALE.seconds // 60} min), "
            "com o batimento em dia",
            f"Desde {_when(first)}, as rotinas automáticas do sistema começam e não terminam:",
            first,
            CYCLE_STALE.seconds // 60,
        )
    if done is not None and now - done > CYCLE_STALE:
        return (
            f"O {WORKER} não conclui um ciclo desde {_when(done)} (limite: {CYCLE_STALE.seconds // 60} min), "
            "com o batimento em dia",
            f"Desde {_when(done)}, as rotinas automáticas do sistema começam e não terminam:",
            done,
            CYCLE_STALE.seconds // 60,
        )
    return "", "", None, 0


def check_maintenance_worker(now=None) -> int:
    """Confere o batimento do maintenance_worker. 1 se o aviso nasceu, senão 0."""
    from shopman.orderman import worker_heartbeat

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services import observability

    now = now or timezone.now()
    minutes = _worker_minutes(_config())
    open_pk = _open_pk(alert_adapter.open_rows(WORKER_ALERT), WORKER_MARKER)

    def close(actor: str, outcome_code: str) -> None:
        alert_adapter.resolve_matching(WORKER_ALERT, message_contains=WORKER_MARKER, actor=actor)
        resolve(WORKER_FLOW, outcome_code=outcome_code)

    if minutes == 0:
        if open_pk is not None:
            close(f"sistema: vigia do {WORKER} desligado", "watch_off")
        return 0
    beat = worker_heartbeat.last_beat(WORKER)
    if beat is None:
        return 0
    done = cache.get(_CYCLE_DONE)
    if now - beat >= timedelta(minutes=minutes):
        reason = f"O {WORKER} não roda um ciclo desde {_when(beat)} (limite: {minutes} min)"
        lead = f"Desde {_when(beat)}, as rotinas automáticas do sistema não rodam:"
        since, limit = beat, minutes
    else:
        reason, lead, since, limit = _cycle_trouble(now, done)
    if not reason:
        if open_pk is not None:
            created_at = getattr(alert_adapter.get(open_pk), "created_at", None)
            # Voltou: um batimento ou um ciclo concluído depois do aviso (o ciclo não bate de novo ao terminar).
            if created_at is not None and max(beat, done or beat) > created_at:
                close(f"sistema: o {WORKER} voltou a rodar", "worker_back")
                _event("flow.resumed", flow=WORKER_FLOW)
            else:
                close(f"sistema: limite do vigia do {WORKER} mudou", "threshold_changed")
        return 0

    title = "Rotinas automáticas do sistema: paradas"
    bell = (
        f"{lead} reserva vencida não volta ao estoque e vários avisos deixam de sair. Não há o que fazer no "
        "balcão. Quem cuida do sistema também recebeu este aviso. Ele some sozinho quando elas voltarem a rodar."
    )
    if open_pk is not None:
        notify(WORKER_FLOW, alert_pk=open_pk, title=title, message=bell)
        return 0
    text = (
        f"{reason}. Sem ele, reserva "
        "vencida não volta ao estoque, Pix pago com webhook perdido não é resgatado e as conferências que "
        "viram aviso param, inclusive a do processo de tarefas de fundo. Confira o log e os reinícios do "
        f"processo {WORKER}."
    )
    alert = _create_alert(
        WORKER_FLOW,
        lambda: observability.create_operator_alert(
            type=WORKER_ALERT, severity="critical", dedupe_key=WORKER_DEDUPE, message=text
        ),
    )
    if alert is None:
        return 0
    _event(
        "flow.stopped", level=logging.WARNING, flow=WORKER_FLOW, since=since.isoformat(), threshold_minutes=limit
    )
    notify(WORKER_FLOW, alert_pk=alert.pk, title=title, message=bell)
    return 1


def ensure_maintenance_watch() -> bool:
    """Arma o vigia perpétuo do maintenance_worker se não há um vivo."""
    from shopman.orderman.models import Directive

    if Directive.objects.filter(topic=FLOW_WATCH_MAINTENANCE_WORKER, status__in=("queued", "running")).exists():
        return False
    Directive.objects.create(
        topic=FLOW_WATCH_MAINTENANCE_WORKER, payload={}, available_at=timezone.now() + WATCH_EVERY
    )
    return True


# ── Aviso e fato ─────────────────────────────────────────────────────────


def _create_alert(flow: str, create):
    """Roda ``create`` (que grava o aviso crítico) com a vez tomada; sem a vez, ``None``.

    O tipo do aviso fica literal em quem chama, onde a varredura dos tipos o lê.
    """
    turn = f"flow_watch:alerting:{flow}"
    if not cache.add(turn, 1, timeout=60):
        return None
    try:
        return create()
    finally:
        cache.delete(turn)


def _event(event: str, **fields) -> None:
    from shopman.shop.services.observability import operational_event

    operational_event(event, **fields)


# ── Sino do gerente ──────────────────────────────────────────────────────


def _provider_text(provider: str) -> tuple[str, str]:
    from shopman.shop.services import webhook_rejection_alerts

    return webhook_rejection_alerts.provider_text(provider)


def notify(flow: str, *, alert_pk: int, title: str, message: str) -> int:
    """O fluxo parou (aviso ``alert_pk``): avisa quem gerencia pedidos. Devolve quantos nasceram."""
    from django.contrib.auth import get_user_model

    from shopman.shop.models import NotificationCategory, NotificationSeverity
    from shopman.shop.services.user_notifications import create_condition_alert

    managers = get_user_model().objects.with_perm(
        PERMISSION,
        is_active=True,
        backend="django.contrib.auth.backends.ModelBackend",
    )
    created = 0
    for manager in managers.iterator():
        result = create_condition_alert(
            user=manager,
            category=NotificationCategory.SYSTEM,
            title=title,
            message=message,
            source_condition=FLOW_STOPPED,
            source_ref=flow,
            source_version=alert_pk,
            action_data={},
            severity=NotificationSeverity.CRITICAL,
            owner_role=OWNER_ORDERS,
        )
        created += int(result.created)
    return created


def resolve(flow: str, *, outcome_code: str) -> int:
    """O fluxo voltou (ou o vigia saiu): o sino some. Barato quando não há nenhum."""
    from shopman.shop.models import NotificationLifecycle
    from shopman.shop.services.user_notifications import reconcile_condition

    return reconcile_condition(
        source_condition=FLOW_STOPPED,
        source_ref=flow,
        state=NotificationLifecycle.RESOLVED,
        outcome_code=outcome_code,
    )


def reconcile(source_condition: str, value: str) -> int:
    """Rede de recuperação na leitura do sino: sem aviso aberto no Admin, o sino fecha."""
    from shopman.shop.adapters import alert as alert_adapter

    value = str(value or "")
    provider = value.removeprefix(_WEBHOOK) if value.startswith(_WEBHOOK) else ""
    if value == WORKER_FLOW:
        alert_type, marker = WORKER_ALERT, WORKER_MARKER
    elif provider:
        alert_type, marker = WEBHOOK_ALERT, _silence_marker(provider)
    else:
        return resolve(value, outcome_code="alert_closed")
    if _open_pk(alert_adapter.open_rows(alert_type), marker) is not None:
        return 0
    return resolve(value, outcome_code="alert_closed")


__all__ = [
    "CONDITIONS",
    "FLOW_STOPPED",
    "RECORD_EVERY",
    "WATCH_EVERY",
    "check_maintenance_worker",
    "check_webhooks",
    "ensure_maintenance_watch",
    "record_cycle_done",
    "record_worker_start",
    "notify",
    "reconcile",
    "record_webhook_delivery",
    "resolve",
    "watched_providers",
    "webhook_back",
]
