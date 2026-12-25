"""Production alert handlers for operator surfaces."""

from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.utils import timezone

from shopman.shop.adapters import alert as alert_adapter
from shopman.shop.directives import PRODUCTION_LATE_CHECK
from shopman.shop.handlers._resilient import resilient_receiver
from shopman.shop.handlers.alert_resolution import work_order_alert_end
from shopman.shop.production_config import ProductionConfig
from shopman.shop.services.production_needs import settle_ingredients_already_out

logger = logging.getLogger(__name__)

# Marcador durável em ``WorkOrder.meta`` (mesmo padrão dos carimbos
# ``stock_consumed_at``/``stock_realized_at`` da ponte craftsman→stockman):
# uma WO iniciada cuja data passou gera UM alerta, para sempre. Dedup por
# janela (12h, como os demais alertas) re-alertaria a mesma fornada todo
# turno até alguém agir — a WO fica ``started`` até o operador decidir, e a
# decisão (concluir tarde ou cancelar) é dele, não do relógio.
UNFINISHED_ALERTED_KEY = "unfinished_alerted_at"

_RESOLVED_ALERT_TYPES_BY_ACTION = {
    "started": ("production_forgotten",),
    "finished": (
        "production_late",
        "production_forgotten",
        "production_unfinished",
        "production_stock_short",
        "production_batch_traceability",
    ),
    "voided": (
        "production_late",
        "production_forgotten",
        "production_unfinished",
        "production_stock_short",
        "production_batch_traceability",
    ),
}


def connect() -> None:
    """Connect production alert receivers to Craftsman lifecycle signals."""
    from shopman.craftsman.signals import production_changed, production_stock_shortfall

    production_changed.connect(
        on_production_changed,
        dispatch_uid="shopman.shop.handlers.production_alerts.on_production_changed",
        weak=False,
    )
    production_stock_shortfall.connect(
        on_production_stock_shortfall,
        dispatch_uid="shopman.shop.handlers.production_alerts.on_production_stock_shortfall",
        weak=False,
    )


@resilient_receiver
def on_production_changed(sender, product_ref, date, action, work_order, **kwargs):
    """Create operator alerts for production lifecycle events.

    Não-crítico: um alerta que falha não pode derrubar o ``finish`` da fornada
    nem abortar o sync de pedido, que roda logo em seguida (ver
    :func:`shopman.shop.handlers._resilient.resilient_receiver`).
    """
    ensure_late_check_scheduled()
    _resolve_obsolete_alerts(action, work_order)
    if action == "voided":
        settle_ingredients_already_out(work_order)
    if action == "finished":
        maybe_create_low_yield_alert(work_order)
        notify_quality_reviewers(work_order)
    elif action == "quality_reviewed":
        resolve_quality_review_notifications(work_order)


def notify_quality_reviewers(work_order) -> int:
    """Notify every QC-capable manager as soon as a batch is finished.

    This is a personal, persistent notification (SSE + Web Push when the user
    enabled it), not only an operational log row.  The immutable work-order id
    deduplicates signal retries and links the alert to the QC tab.
    """
    from django.contrib.auth import get_user_model

    from shopman.shop.models import NotificationCategory, NotificationSeverity
    from shopman.shop.services.user_notifications import (
        OWNER_PRODUCTION,
        PRODUCTION_QUALITY_REVIEW,
        create_condition_alert,
    )

    managers = get_user_model().objects.with_perm(
        "backstage.correct_production_qc",
        is_active=True,
        backend="django.contrib.auth.backends.ModelBackend",
    )
    source_ref = f"work_order:{work_order.pk}"
    name = str(getattr(getattr(work_order, "recipe", None), "name", "") or "").strip()
    label = name or str(getattr(work_order, "output_sku", "") or work_order.ref)
    created = 0
    for manager in managers.iterator():
        result = create_condition_alert(
            user=manager,
            category=NotificationCategory.PRODUCTION,
            title="Lote aguardando revisão de qualidade",
            message=(
                f"{label} foi finalizado e entrou na fila da Qualidade. "
                "Confirme a revisão para liberar os avisos autorizados pelos clientes."
            ),
            source_condition=PRODUCTION_QUALITY_REVIEW,
            source_ref=source_ref,
            source_version=1,
            action_data={"work_order_id": work_order.pk, "tab": "quality"},
            severity=NotificationSeverity.ACTION_REQUIRED,
            owner_role=OWNER_PRODUCTION,
            escalation_role="ops",
        )
        created += int(result.created)
    if not created and not managers.exists():
        logger.warning("production.quality_review_no_manager work_order=%s", work_order.ref)
    return created


def resolve_quality_review_notifications(work_order) -> int:
    """Close every manager's personal alert after canonical QC confirmation."""
    from shopman.shop.models import NotificationLifecycle
    from shopman.shop.services.user_notifications import (
        PRODUCTION_QUALITY_REVIEW,
        reconcile_condition,
    )

    return reconcile_condition(
        source_condition=PRODUCTION_QUALITY_REVIEW,
        source_ref=f"work_order:{work_order.pk}",
        state=NotificationLifecycle.RESOLVED,
        outcome_code="production_quality_reviewed",
    )


def _resolve_obsolete_alerts(action: str, work_order) -> int:
    """Close transient alerts when the WO lifecycle proves their cause ended."""
    alert_types = _RESOLVED_ALERT_TYPES_BY_ACTION.get(action, ())
    return sum(
        alert_adapter.resolve(
            alert_type,
            order_ref=work_order.ref,
            actor="system:production-lifecycle",
        )
        for alert_type in alert_types
    )


def on_production_stock_shortfall(sender, work_order, shortfalls, **kwargs):
    """A ponte craftsman→stockman baixou menos insumo que a ficha pede.

    A ponte é core e não importa o shop; ela anuncia por ``production_stock_shortfall``
    e a tradução para OperatorAlert vive aqui, do lado do shop.
    """
    create_stock_shortfall_alert(
        work_order_ref=work_order.ref,
        output_sku=work_order.output_sku,
        shortfalls=shortfalls,
    )


def ensure_late_check_scheduled() -> bool:
    """Arma o heartbeat ``production.late_check`` se não houver um vivo.

    Chamado em qualquer ``production_changed``: loja com produção ativa sempre
    tem o heartbeat armado — nenhuma tela precisa estar aberta para o operador
    ser avisado de atraso ou esquecimento. Cadence 0 desliga.
    """
    cadence = _alerts_config().late_check_cadence_minutes
    if cadence <= 0:
        return False

    from shopman.orderman.models import Directive

    if Directive.objects.filter(
        topic=PRODUCTION_LATE_CHECK, status__in=("queued", "running")
    ).exists():
        return False

    Directive.objects.create(
        topic=PRODUCTION_LATE_CHECK,
        payload={},
        available_at=timezone.now() + timedelta(minutes=cadence),
    )
    return True


class ProductionLateCheckHandler:
    """Heartbeat de alertas de produção. Topic: production.late_check

    Auto-reagendável: roda as varreduras (started além da janela, planned
    esquecida, started com a data vencida sem conclusão) e reenfileira a si
    mesmo no cadence do ``ProductionConfig``,
    zerando ``attempts`` — um heartbeat perpétuo nunca esgota retries. Falha
    transitória segue o retry/backoff padrão do worker; se o heartbeat morrer
    (max attempts), o próximo ``production_changed`` rearma.

    Cadence 0 = desligado: conclui sem reagendar. Duplicatas colapsam
    mantendo a mais antiga viva.
    """

    topic = PRODUCTION_LATE_CHECK

    def handle(self, *, message, ctx: dict) -> None:
        from shopman.orderman.models import Directive

        if (
            Directive.objects.filter(
                topic=self.topic, status__in=("queued", "running"), pk__lt=message.pk
            )
            .exclude(pk=message.pk)
            .exists()
        ):
            return  # duplicata — o worker marca done; a mais antiga segue viva

        cadence = _alerts_config().late_check_cadence_minutes
        if cadence <= 0:
            return  # desligado — o worker marca done; production_changed rearma

        late = check_late_started_orders()
        forgotten = check_forgotten_planned_orders()
        unfinished = check_unfinished_started_orders()
        _announce_late_lots_to_orders()
        _requeue_short_lots()
        if late or forgotten or unfinished:
            logger.info(
                "production.late_check: %d atrasada(s), %d esquecida(s), %d sem conclusão",
                late,
                forgotten,
                unfinished,
            )

        message.status = "queued"
        message.attempts = 0
        message.available_at = timezone.now() + timedelta(minutes=cadence)
        message.save(update_fields=["status", "attempts", "available_at", "updated_at"])


def maybe_create_low_yield_alert(work_order) -> bool:
    """Record and notify a low-yield outcome without inventing an open cause.

    O operador já informou a quantidade e o motivo no fechamento. Portanto,
    yield baixo é um fato histórico/BI, não uma pendência que possa ser
    "resolvida" depois. Rupturas reais de estoque/pedido têm alertas próprios.
    """
    if work_order.finished is None:
        return False

    base_qty = work_order.started_qty or work_order.quantity
    if not base_qty:
        return False

    yield_rate = work_order.finished / base_qty
    if yield_rate >= _alerts_config().low_yield_threshold_decimal:
        return False

    message = (
        f"Lote {work_order.ref} ({work_order.output_sku}) fechou com "
        f"aproveitamento de {int(yield_rate * 100)}%."
    )
    if alert_adapter.exists(
        "production_low_yield",
        order_ref=work_order.ref,
    ):
        return False
    alert_adapter.create(
        "production_low_yield",
        "warning",
        message,
        order_ref=work_order.ref,
    )
    _notify_operator(
        "production_low_yield",
        severity="warning",
        context={
            "message": message,
            "work_order_ref": work_order.ref,
            "output_sku": work_order.output_sku,
            "yield_percent": int(yield_rate * 100),
        },
    )
    alert_adapter.resolve(
        "production_low_yield",
        order_ref=work_order.ref,
        actor="system:production-outcome-recorded",
    )
    return True


def _announce_late_lots_to_orders() -> int:
    """O lote que passou da hora com encomenda esperando vira fato do pedido (#2594).

    Na mesma batida do heartbeat: nenhuma tela precisa estar aberta. Falhar aqui
    não derruba as outras varreduras nem o reagendamento.
    """
    from shopman.shop.services import production_promise

    try:
        return production_promise.announce_late_lots()
    except Exception:
        logger.warning("production.late_check: falha ao avisar os pedidos do lote atrasado", exc_info=True)
        return 0


def _requeue_short_lots() -> int:
    """A fornada curta cujo sinal do ``finish`` se perdeu ganha a tarefa do aviso nesta batida (#5649)."""
    from shopman.shop.handlers._stock_receivers import requeue_short_lots_without_task

    try:
        return requeue_short_lots_without_task()
    except Exception:
        logger.warning("production.late_check: falha ao repescar o lote curto", exc_info=True)
        return 0


def check_late_started_orders(*, selected_date=None) -> int:
    """Create alerts for started work orders beyond their target window.

    Lote cujo aviso um fato já encerra (:func:`work_order_alert_end`, a mesma
    regra do resolvedor) não vira aviso.
    """
    from shopman.craftsman.models import WorkOrder

    qs = WorkOrder.objects.filter(status=WorkOrder.Status.STARTED).select_related("recipe")
    if selected_date is not None:
        qs = qs.filter(target_date=selected_date)

    created = 0
    now = timezone.now()
    for work_order in qs:
        started_at = work_order.started_at or work_order.created_at
        target_minutes = _target_minutes(work_order)
        if started_at > now - timedelta(minutes=target_minutes):
            continue
        if work_order_alert_end("production_late", work_order):
            continue
        if _recent_exists("production_late", work_order.ref):
            continue
        elapsed_minutes = int((now - started_at).total_seconds() // 60)
        message = (
            f"Produção {work_order.ref} ({work_order.output_sku}) está há "
            f"{elapsed_minutes} min em andamento."
        )
        alert_adapter.create(
            "production_late",
            "warning",
            message,
            order_ref=work_order.ref,
        )
        _notify_operator(
            "production_late",
            severity="warning",
            context={
                "message": message,
                "work_order_ref": work_order.ref,
                "output_sku": work_order.output_sku,
                "elapsed_minutes": elapsed_minutes,
                "target_minutes": target_minutes,
            },
        )
        created += 1
    return created


def check_forgotten_planned_orders(*, today=None) -> int:
    """Create alerts for planned work orders whose target date has passed.

    Lote cujo aviso um fato já encerra (:func:`work_order_alert_end`) não vira aviso.
    """
    from shopman.craftsman.models import WorkOrder

    today = today or timezone.localdate()
    qs = (
        WorkOrder.objects.filter(status=WorkOrder.Status.PLANNED, target_date__lt=today)
        .select_related("recipe")
    )

    created = 0
    for work_order in qs:
        if work_order_alert_end("production_forgotten", work_order):
            continue
        if _recent_exists("production_forgotten", work_order.ref):
            continue
        message = (
            f"Lote {work_order.ref} ({work_order.output_sku}) planejado para "
            f"{work_order.target_date:%d/%m} nunca foi confirmado."
        )
        alert_adapter.create(
            "production_forgotten",
            "warning",
            message,
            order_ref=work_order.ref,
        )
        _notify_operator(
            "production_forgotten",
            severity="warning",
            context={
                "message": message,
                "work_order_ref": work_order.ref,
                "output_sku": work_order.output_sku,
                "target_date": work_order.target_date.isoformat(),
            },
        )
        created += 1
    return created


def check_unfinished_started_orders(*, today=None) -> int:
    """Create ONE alert per started work order whose target date has passed.

    O trio de estagnação: ``production_late`` cobre a fornada que passou da
    janela de MINUTOS no mesmo dia; ``production_forgotten`` cobre a planejada
    cuja data passou sem nunca iniciar; este cobre a INICIADA cuja data passou
    sem conclusão. É o caso que promete estoque fantasma — o quant
    ``batch='started'`` conta como ``in_production`` no ``total_promisable``
    até a shelf-life vencer, e nenhuma varredura automática pode zerá-lo
    enquanto a WO vive (concluir tarde precisa do quant lá). Só o operador
    resolve: fechar com a quantidade realizada (o Fechamento aceita lote de
    ontem) ou cancelar, o que dispara a baixa via ``production_changed``.

    Idempotente por WO via marcador ``unfinished_alerted_at`` em
    ``WorkOrder.meta`` — ver o comentário do :data:`UNFINISHED_ALERTED_KEY`.
    """
    from shopman.craftsman.models import WorkOrder

    today = today or timezone.localdate()
    qs = (
        WorkOrder.objects.filter(status=WorkOrder.Status.STARTED, target_date__lt=today)
        .exclude(meta__has_key=UNFINISHED_ALERTED_KEY)
        .select_related("recipe")
    )

    created = 0
    for work_order in qs:
        if work_order_alert_end("production_unfinished", work_order):
            continue
        if _recent_exists("production_unfinished", work_order.ref):
            # Guarda de corrida entre dois heartbeats: o marcador é gravado
            # depois do alerta, então a janela curta ainda pede dedup.
            _stamp_meta(work_order, UNFINISHED_ALERTED_KEY)
            continue
        message = (
            f"Lote {work_order.ref} ({work_order.output_sku}) em produção para "
            f"{work_order.target_date:%d/%m} nunca foi finalizado. Finalize com a "
            f"quantidade realizada ou cancele para liberar o estoque em produção."
        )
        alert_adapter.create(
            "production_unfinished",
            "warning",
            message,
            order_ref=work_order.ref,
        )
        _stamp_meta(work_order, UNFINISHED_ALERTED_KEY)
        _notify_operator(
            "production_unfinished",
            severity="warning",
            context={
                "message": message,
                "work_order_ref": work_order.ref,
                "output_sku": work_order.output_sku,
                "target_date": work_order.target_date.isoformat(),
            },
        )
        created += 1
    return created


def _stamp_meta(work_order, key: str) -> None:
    """Carimba ``WorkOrder.meta[key]`` durável, sem tocar em mais nada.

    ``update()`` de propósito, como ``_stamp_leg`` na ponte craftsman→stockman:
    ``save()`` dispararia ``auto_now`` no ``updated_at`` (que as telas de
    operação leem como "mexeu agora") e reescreveria o objeto inteiro por cima
    de quem estiver editando o meta em paralelo.
    """
    from shopman.craftsman.models import WorkOrder

    meta = dict(work_order.meta or {})
    if meta.get(key):
        return
    meta[key] = timezone.now().isoformat()
    work_order.meta = meta
    WorkOrder.objects.filter(pk=work_order.pk).update(meta=meta)


def create_batch_traceability_alert(*, work_order_ref: str, output_sku: str, error: str) -> None:
    """Alerta quando a tentativa de fechamento não conseguiu gravar os LOTES.

    Com a partição (ADR-017), N lotes carregam desconto e validade. A transação
    reverte o fechamento inteiro para STARTED e o operador tenta novamente no
    Fechamento; o ``finished`` bem-sucedido seguinte resolve este alerta.
    """
    if _recent_exists("production_batch_traceability", work_order_ref):
        return
    message = (
        f"Lote {work_order_ref} ({output_sku}) fechou, mas a rastreabilidade não foi "
        f"gravada: {error}"
    )
    alert_adapter.create(
        "production_batch_traceability",
        "error",
        message,
        order_ref=work_order_ref,
    )
    _notify_operator(
        "production_batch_traceability",
        severity="error",
        context={
            "message": message,
            "work_order_ref": work_order_ref,
            "output_sku": output_sku,
            "error": error,
        },
    )


def create_stock_short_alert(*, work_order_ref: str, output_sku: str, error: str) -> None:
    """Create an alert for a failed finish caused by stock/inventory shortage."""
    if _recent_exists("production_stock_short", work_order_ref):
        return
    message = f"Produção {work_order_ref} ({output_sku}) falhou por estoque insuficiente: {error}"
    alert_adapter.create(
        "production_stock_short",
        "error",
        message,
        order_ref=work_order_ref,
    )
    _notify_operator(
        "production_stock_short",
        severity="error",
        context={
            "message": message,
            "work_order_ref": work_order_ref,
            "output_sku": output_sku,
            "error": error,
        },
    )


def create_stock_shortfall_alert(*, work_order_ref: str, output_sku: str, shortfalls: list[dict]) -> None:
    """Alerta quando o FECHAMENTO baixou MENOS insumo que a ficha pede.

    Distinto de :func:`create_stock_short_alert` (``production_stock_short``), que
    é o fechamento barrado por falta, antes do finish (``check_finish_materials``
    sem ``force``). Este é a falta REAL, já commitada
    dentro da ponte craftsman→stockman: acontece quando não houve pré-checagem
    (sem ``INVENTORY_BACKEND``) ou quando a concorrência divergiu do previsto. A
    fornada NÃO falha (o insumo pré-go-live é best-effort), mas a sub-baixa
    precisa GRITAR: o estoque de insumo no livro ficou ACIMA do real e alguém
    precisa recontar. Tipo próprio para não colidir com o dedup do outro alerta.

    ``shortfalls``: lista de ``{sku, needed, issued, short}`` — os insumos que a
    baixa não cobriu por inteiro.
    """
    if not shortfalls:
        return
    if _recent_exists("production_stock_shortfall", work_order_ref):
        return
    detail = "; ".join(f"{s['sku']} (faltou {s['short']})" for s in shortfalls)
    message = (
        f"Produção {work_order_ref} ({output_sku}) baixou menos insumo do que a "
        f"ficha pede: {detail}. O estoque desses insumos no sistema pode não bater com "
        f"a prateleira. Conte-os no Compras ou lance a compra que faltou: o aviso fecha "
        f"sozinho quando o estoque de cada um for acertado."
    )
    alert_adapter.create(
        "production_stock_shortfall",
        "error",
        message,
        order_ref=work_order_ref,
    )
    _notify_operator(
        "production_stock_shortfall",
        severity="error",
        context={
            "message": message,
            "work_order_ref": work_order_ref,
            "output_sku": output_sku,
            "shortfalls": [
                {
                    "sku": s["sku"],
                    "needed": str(s["needed"]),
                    "issued": str(s["issued"]),
                    "short": str(s["short"]),
                }
                for s in shortfalls
            ],
        },
    )


#: Cada insumo na frase da sub-baixa (``SKU (faltou N)``): quem fecha o aviso lê daqui.
_SHORTFALL_SKU = re.compile(r"(?:: |; )(?P<sku>[^\s;()]+) \(faltou ")


def shortfall_skus(message: str) -> list[str]:
    """Os insumos que a sub-baixa nomeou, na ordem da frase."""
    return [found.group("sku") for found in _SHORTFALL_SKU.finditer(message or "")]


def _notify_operator(event: str, *, severity: str, context: dict) -> bool:
    """Enfileira ``notification.send`` de sistema quando a config permite.

    O par tela+notificação: todo alerta de produção vira ``OperatorAlert``
    incondicionalmente; a notificação ativa (email→console, via directive com
    retry) é opt-in por ``production.notifications`` — ``enabled`` liga,
    ``severities`` filtra. A dedup fica no alerta (quem chega aqui já passou).
    """
    try:
        config = ProductionConfig.load().notifications
    except Exception:
        logger.warning("production_alerts.notifications_config_failed", exc_info=True)
        return False
    if not (config.enabled and severity in config.severities):
        return False

    from shopman.orderman.models import Directive

    from shopman.shop.directives import NOTIFICATION_SEND

    Directive.objects.create(
        topic=NOTIFICATION_SEND,
        payload={"event": event, "context": context},
    )
    return True


def _target_minutes(work_order) -> int:
    try:
        raw = (work_order.recipe.meta or {}).get("max_started_minutes")
        if raw not in (None, ""):
            value = int(raw)
            if value > 0:
                return value
    except Exception:
        logger.warning("production_alerts.invalid_target_minutes work_order=%s", work_order.pk, exc_info=True)
    return _alerts_config().default_max_started_minutes


def _alerts_config() -> ProductionConfig.Alerts:
    try:
        return ProductionConfig.load().alerts
    except Exception:
        logger.warning("production_alerts.config_load_failed", exc_info=True)
        return ProductionConfig.Alerts()


def _recent_exists(alert_type: str, work_order_ref: str) -> bool:
    return alert_adapter.recent_exists(
        alert_type,
        timezone.now() - timedelta(hours=12),
        message_contains=work_order_ref,
    )
