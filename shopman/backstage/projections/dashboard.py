"""DashboardProjection — read models for the admin dashboard.

O dashboard do Admin é uma landing de configuração e auditoria: a operação ao
vivo (pedidos, produção) mora nos apps Nuxt (Gestor/PDV/KDS/Produção). Aqui
ficam apenas os dados de atenção/auditoria: alertas de estoque e alertas
do operador.

Never imports from ``shopman.backstage.views.*``.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Sum
from shopman.utils.formatting import format_local

logger = logging.getLogger(__name__)


# ── Projections ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class StockAlertRowProjection:
    """A stock alert row."""

    sku: str
    current: str
    minimum: str
    deficit: str
    position: str


@dataclass(frozen=True)
class OperatorAlertProjection:
    """An unacknowledged operator alert."""

    pk: int
    type: str
    severity: str
    message: str
    order_ref: str
    created_at_display: str


@dataclass(frozen=True)
class RatingRowProjection:
    """One recent customer rating — stars + comment for the dashboard."""

    rating: int
    stars: str
    comment: str
    order_ref: str
    submitted_at_display: str
    is_low: bool


@dataclass(frozen=True)
class DashboardProjection:
    """Top-level read model for the admin dashboard (config + auditoria)."""

    stock_alerts: tuple[StockAlertRowProjection, ...]
    kpi_stock_alerts: int
    kpi_operator_alerts: int
    operator_alerts: tuple[OperatorAlertProjection, ...]
    # Avaliações do cliente: agregado (média móvel + contagens) e os últimos
    # comentários. Fecha o loop — a nota escrita no storefront finalmente é lida.
    rating_average: str
    rating_count: int
    rating_low_count: int
    recent_ratings: tuple[RatingRowProjection, ...]


# ── Builder ────────────────────────────────────────────────────────────


def build_dashboard(user=None) -> DashboardProjection:
    """Build the admin dashboard projection.

    ``user`` recorta os alertas pelo público que ele lê
    (``visible_alert_audiences``): o financeiro panorâmico, como a diferença do
    caixa, é só de quem audita o caixa. ``None`` é o sistema (vê tudo).
    """
    stock_alerts = _stock_alerts()
    operator_alerts = _operator_alerts(user)
    rating_average, rating_count, rating_low_count, recent_ratings = _customer_ratings()

    return DashboardProjection(
        stock_alerts=tuple(stock_alerts),
        kpi_stock_alerts=len(stock_alerts),
        kpi_operator_alerts=len(operator_alerts),
        operator_alerts=tuple(operator_alerts),
        rating_average=rating_average,
        rating_count=rating_count,
        rating_low_count=rating_low_count,
        recent_ratings=tuple(recent_ratings),
    )


# ── Row builders ───────────────────────────────────────────────────────


def _quantity_display(value: Decimal | int | float) -> str:
    """A quantidade na menor forma decimal, igual em SQLite e Postgres.

    ``Sum`` sobre ``DecimalField(decimal_places=3)`` devolve ``5`` no SQLite e
    ``5.000`` no Postgres. A tela é a mesma; a forma canônica não pode depender
    do banco. ``normalize()`` tira os zeros à direita e ``format(..., "f")``
    evita a notação científica que ele produz para potências de dez.
    """
    return format(Decimal(str(value)).normalize(), "f")


def _stock_alerts() -> list[StockAlertRowProjection]:
    try:
        from shopman.stockman.models import Quant, StockAlert
    except ImportError:
        return []

    alerts = list(StockAlert.objects.filter(is_active=True).select_related("position")[:10])
    if not alerts:
        return []

    # Uma agregação para todos os alertas substitui a consulta por linha. O
    # agrupamento por posição também permite reconstruir o total global do SKU
    # sem uma segunda ida ao banco.
    totals_by_position: dict[tuple[str, int | None], Decimal] = {}
    totals_by_sku: defaultdict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    quant_totals = (
        Quant.objects.filter(sku__in={alert.sku for alert in alerts})
        .values("sku", "position_id")
        .annotate(total=Sum("_quantity"))
    )
    for item in quant_totals:
        total = item["total"] or Decimal("0")
        totals_by_position[(item["sku"], item["position_id"])] = total
        totals_by_sku[item["sku"]] += total

    rows: list[StockAlertRowProjection] = []
    for alert in alerts:
        if alert.position_id:
            total_qty = totals_by_position.get((alert.sku, alert.position_id), Decimal("0"))
        else:
            total_qty = totals_by_sku[alert.sku]

        if total_qty < alert.min_quantity:
            rows.append(StockAlertRowProjection(
                sku=alert.sku,
                current=_quantity_display(total_qty),
                minimum=str(alert.min_quantity),
                deficit=str(alert.min_quantity - total_qty),
                position=str(alert.position) if alert.position else "Todas",
            ))

    return rows


def _customer_ratings() -> tuple[str, int, int, list[RatingRowProjection]]:
    """Aggregate customer ratings for the dashboard.

    Média móvel + últimos comentários sobre uma janela recente (as últimas
    avaliações), lendo direto de ``Order.data["customer_rating"]`` — a nota
    escrita pelo storefront finalmente vira leitura para a loja.
    """
    try:
        from django.utils.dateparse import parse_datetime
        from shopman.orderman.models import Order
    except ImportError:
        return "—", 0, 0, []

    # Janela recente: as avaliações são raras, mas varrer todo o histórico não
    # escala. As últimas 200 (por criação do pedido) dão uma média móvel honesta
    # e barata. A nota int mora em data.customer_rating.rating (>=1 filtra os
    # pedidos que têm nota, robusto em SQLite e Postgres).
    rated = (
        Order.objects.filter(data__customer_rating__rating__gte=1)
        .order_by("-created_at")[:200]
    )

    scores: list[int] = []
    rows: list[RatingRowProjection] = []
    for order in rated:
        rating_data = (order.data or {}).get("customer_rating") or {}
        score = rating_data.get("rating")
        if not isinstance(score, int) or score < 1 or score > 5:
            continue
        scores.append(score)
        submitted_at = parse_datetime(str(rating_data.get("submitted_at") or "")) or None
        rows.append(RatingRowProjection(
            rating=score,
            stars="★" * score + "☆" * (5 - score),
            comment=str(rating_data.get("comment") or "").strip(),
            order_ref=order.ref,
            submitted_at_display=format_local(submitted_at, "%d/%m {clock}") if submitted_at else "—",
            is_low=score <= 2,
        ))

    if not scores:
        return "—", 0, 0, []

    average = sum(scores) / len(scores)
    low_count = sum(1 for s in scores if s <= 2)
    # ``rows`` já vem em ordem decrescente de criação do pedido (a query ordena
    # por -created_at), então os primeiros são os mais recentes — os "últimos
    # comentários". Sem re-sort pela string de exibição, que não ordena no tempo.
    return f"{average:.1f}", len(scores), low_count, rows[:8]


def _operator_alerts(user=None) -> list[OperatorAlertProjection]:
    try:

        from shopman.backstage.models import OperatorAlert
        from shopman.backstage.permissions import can_audit_cash
        from shopman.backstage.projections.alerts import display_message
        from shopman.backstage.services.alerts import visible_alert_audiences

        owner = bool(user is not None and can_audit_cash(user))
        # "Visto" silencia o toque, não cura a causa. O painel só retira o
        # alerta quando o lifecycle grava ``resolved_at``.
        qs = (
            OperatorAlert.objects.filter(
                resolved_at__isnull=True,
                audience__in=visible_alert_audiences(user),
            )
            .order_by("-created_at")[:20]
        )
        return [
            OperatorAlertProjection(
                pk=a.id,
                type=a.type,
                severity=a.severity,
                message=display_message(a, owner=owner),
                order_ref=a.order_ref or "",
                created_at_display=format_local(a.created_at, "%d/%m {clock}") if a.created_at else "—",
            )
            for a in qs
        ]
    except Exception:
        logger.debug("operator_alerts_load_failed", exc_info=True)
        return []
