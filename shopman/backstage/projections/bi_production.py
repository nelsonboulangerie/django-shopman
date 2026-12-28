"""B.I. de produção — leitura analítica (ADR-021, BI-PLAN §5/F3).

Responde perguntas de TENDÊNCIA (série diária de aproveitamento/perda/qualidade e
tempo real de forno), não perguntas do turno — essas seguem nas projections
operacionais (`build_production_reports`, `build_qc_kiosk`). Tudo calculado na
leitura (ADR-021 §3): nenhuma tabela de agregação; janela limitada por default.

Honestidade da métrica: o tempo de forno só existe onde o par armar→Concluir
foi declarado, e o relatório carrega a COBERTURA (fornadas medidas ÷ fornadas
finalizadas) em vez de fingir completude.

Aproveitamento e perda seguem o vocabulário do lote (UX-PROD-AF): a base é o
PREVISTO (``started_qty``, o que entrou em produção), nunca o planejado.
Aproveitamento = realizado ÷ previsto; perda = previsto − realizado, por lote
(a mesma conta de ``WorkOrder.loss``/``WorkOrder.yield_rate`` do Craftsman).
Lote finalizado sem confirmação declarada tem o previsto assumido igual ao
planejado, e o relatório CONTA esses lotes (``batches_started_assumed``) em vez
de apresentá-los como declarados.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone
from shopman.utils.formatting import format_clock

from shopman.shop.services.in_house_stock import COUNT_SOURCE, in_house_materials

from .production import (
    LOSS_PART_LABELS,
    LossPartProjection,
    _amount_display,
    _lot_loss,
    _ReportLookup,
    _waste_items_prefetch,
    _wo_started_assumed,
    _wo_started_qty,
)

# Janela default e teto. O teto cobre o histórico inteiro da casa (Yooga
# começa em jul/2024) — a leitura segue on-the-fly; se a janela máxima um dia
# passar do p95 de 2s, é o gatilho de materialização da ADR-021 §3.
DEFAULT_WINDOW_DAYS = 28
MAX_WINDOW_DAYS = 1830


@dataclass(frozen=True)
class BIOvenTimeRow:
    """Tempo de forno agregado por receita ou por forno."""

    ref: str
    label: str
    runs: int
    avg_minutes: str
    p50_minutes: str
    p90_minutes: str
    avg_planned_minutes: str


@dataclass(frozen=True)
class BILossPart:
    """Uma parte da perda do dia, com a causa, quem fechou e a hora.

    Espelho do ``LossPartProjection`` dos Relatórios: o B.I. lê a mesma conta
    do lote e não inventa uma segunda. ``counts_as_loss`` é falso só para
    "Rendeu mais", que aparece com a causa e não abate a perda.
    """

    kind: str
    kind_label: str
    quantity: str
    quantity_display: str
    cause: str
    who: str
    at: str
    counts_as_loss: bool


@dataclass(frozen=True)
class BIProductionDay:
    """Um dia da série: produção finalizada e o mix comercial da qualidade."""

    date: str
    planned: str
    #: Previsto: o que entrou em produção (``started_qty``), base do aproveitamento.
    started: str
    finished: str
    #: Perda = declarada + rendeu menos, a mesma conta dos Relatórios.
    loss: str
    #: Aproveitamento = realizado ÷ previsto, em %.
    yield_percent: int | None
    full_price: str
    discounted: str
    #: As partes da perda do dia, cada uma com a causa; a soma das que contam é ``loss``.
    loss_parts: tuple[BILossPart, ...] = ()


@dataclass(frozen=True)
class BIProductionPrevious:
    """O período de mesmo tamanho imediatamente anterior (F7 — comparação)."""

    date_from: str
    date_to: str
    batches_finished: int
    started_total: str
    finished_total: str
    loss_total: str
    finished_by_day: tuple[str, ...]  # alinhado posicionalmente com `days`


@dataclass(frozen=True)
class BIProductionBatchMargin:
    """Custo congelado e receita rastreada de um lote finalizado.

    A margem é da FORNADA INTEIRA (decisão do dono, 11/11/2026): a receita que a
    baixa do lote identifica, do fechamento até o lote encerrar, menos o custo
    congelado total (sobra e perda incluídas). Quem diz quando o lote encerra é
    a validade dele (``Batch.expiry_date``, da ``shelf_life_days`` da ficha), ou
    o estoque zerado, se esgotar antes. Lote ainda em venda não tem margem.
    """

    ref: str
    recipe: str
    date: str
    revenue_q: int
    total_q: int | None
    margin_q: int | None
    cost_status: str
    gaps: tuple[str, ...]
    #: Unidades que a fornada produziu (soma das saídas).
    output_quantity: str
    #: Unidades vendidas cuja baixa identifica o lote desta fornada, até agora.
    traced_quantity: str
    #: ``material`` (insumo da casa, que não se vende: sem margem) ·
    #: ``closed`` (venceu ou esgotou) · ``open`` (ainda em venda) ·
    #: ``untraceable`` (o estoque não separa esta fornada: lote diário,
    #: compartilhado ou sem lote).
    lot_status: str
    #: Último dia de venda do lote (a validade), quando o lote tem uma.
    sells_until: str | None


@dataclass(frozen=True)
class BIStockLoss:
    """O insumo feito aqui que a Contagem do Compras ou o fechamento tirou do estoque, ou que se achou a mais.

    Fica fora da perda do dia, que é da fornada e em peça: aqui é o que ficou pronto e se
    perdeu depois, na unidade do insumo.
    """

    date: str
    at: str
    name: str
    lot: str
    quantity_display: str
    #: ``expired`` (saiu do vencido) · ``difference`` (a contagem deu menos) ·
    #: ``surplus`` (deu mais: aparece e não abate nada).
    kind: str
    kind_label: str
    #: O motivo que a pessoa escreveu.
    cause: str
    who: str
    #: Custo congelado da parte que saiu; ``None`` quando o lote não tem.
    cost_q: int | None


@dataclass(frozen=True)
class BIProductionReport:
    date_from: str
    date_to: str
    days: tuple[BIProductionDay, ...]
    oven_time_by_recipe: tuple[BIOvenTimeRow, ...]
    oven_time_by_oven: tuple[BIOvenTimeRow, ...]
    batches_finished: int
    #: Lotes finalizados sem confirmação declarada: previsto assumido igual ao planejado.
    batches_started_assumed: int
    batches_measured: int
    oven_coverage_percent: int
    previous: BIProductionPrevious
    batch_margins: tuple[BIProductionBatchMargin, ...]
    stock_losses: tuple[BIStockLoss, ...]


def build_bi_production(
    *, date_from: date | None = None, date_to: date | None = None
) -> BIProductionReport:
    from shopman.craftsman.models import WorkOrder

    from shopman.backstage.models import OvenRun

    date_from, date_to = _normalize_window(date_from, date_to)

    work_orders = list(
        _with_started_events(
            WorkOrder.objects.filter(
                target_date__range=(date_from, date_to),
                status=WorkOrder.Status.FINISHED,
            ).select_related("recipe")
        ).prefetch_related(_waste_items_prefetch())
    )
    work_orders = _counted_in_units(work_orders)

    days = _daily_series(work_orders, date_from=date_from, date_to=date_to)

    runs = _measured_runs(date_from=date_from, date_to=date_to, oven_run_model=OvenRun)
    wo_by_ref = {wo.ref: wo for wo in work_orders}
    measured_refs = {run.work_order_ref for run in runs}
    batches_finished = len(work_orders)
    batches_measured = sum(1 for ref in wo_by_ref if ref in measured_refs)

    quality_by_day = _quality_mix_by_day(work_orders=work_orders)
    days = tuple(
        BIProductionDay(
            date=day.date,
            planned=day.planned,
            started=day.started,
            finished=day.finished,
            loss=day.loss,
            yield_percent=day.yield_percent,
            full_price=_qty(quality_by_day.get(day.date, {}).get("full_price", Decimal(0))),
            discounted=_qty(quality_by_day.get(day.date, {}).get("discounted", Decimal(0))),
            loss_parts=day.loss_parts,
        )
        for day in days
    )

    return BIProductionReport(
        date_from=date_from.isoformat(),
        date_to=date_to.isoformat(),
        days=days,
        oven_time_by_recipe=_oven_rows(runs, wo_by_ref, group="recipe"),
        oven_time_by_oven=_oven_rows(runs, wo_by_ref, group="oven", names=_position_names(runs)),
        batches_finished=batches_finished,
        batches_started_assumed=sum(1 for wo in work_orders if _wo_started_assumed(wo)),
        batches_measured=batches_measured,
        oven_coverage_percent=(
            round(batches_measured * 100 / batches_finished) if batches_finished else 0
        ),
        previous=_production_previous(date_from, date_to),
        batch_margins=_batch_margins(date_from, date_to),
        stock_losses=_stock_losses(date_from, date_to),
    )


STOCK_LOSS_LABELS = {"expired": "Venceu", "difference": "Diferença de contagem", "surplus": "Sobra de contagem"}


def _stock_losses(date_from: date, date_to: date) -> tuple[BIStockLoss, ...]:
    from django.db.models import Q
    from shopman.stockman.models import Move

    from shopman.backstage.bi.canonical import local_window
    from shopman.backstage.services.closing import loss_day

    start, end = local_window(date_from, date_to)
    materials = in_house_materials()
    # Um dia a mais: a perda do último dia pode ter sido baixada depois da meia-noite.
    counted = Move.objects.filter(timestamp__gte=start, timestamp__lt=end + timedelta(days=1)).filter(
        Q(metadata__source=COUNT_SOURCE)
        | Q(
            delta__gt=0, kind=Move.Kind.ADJUST, reason__startswith="Ajuste: ", user__isnull=False,
            quant__sku__in=materials,
        )
    )
    lookup = _ReportLookup()
    rows = []
    for move in counted.select_related("quant", "user").order_by("-timestamp", "-pk"):
        kind = "surplus" if move.delta > 0 else "expired" if move.kind == Move.Kind.WASTE else "difference"
        material = materials.get(move.quant.sku)
        when = timezone.localtime(move.timestamp)
        closed_day = loss_day(move.reason)
        day = closed_day or when.date()
        if not date_from <= day <= date_to:
            continue
        rows.append(
            BIStockLoss(
                date=day.isoformat(),
                at=format_clock(when),
                name=material.name if material else move.quant.sku,
                lot=move.quant.batch,
                quantity_display=_amount_display(material.unit if material else "", abs(move.delta)),
                kind=kind,
                kind_label=STOCK_LOSS_LABELS[kind],
                cause="Baixado no fechamento do dia" if closed_day else move.reason.removeprefix("Ajuste: "),
                who=lookup.who(move.user.get_username()) if move.user else "",
                cost_q=(move.metadata or {}).get("cost_q"),
            )
        )
    return tuple(rows)


# Motivo gravado por StockPlanning.realize na entrada física do Craftsman.
_PRODUCTION_RECEIPT = "Recebido de produção: Finalização do lote: "


def _batch_margins(date_from: date, date_to: date) -> tuple[BIProductionBatchMargin, ...]:
    from django.db.models import Q
    from shopman.craftsman.models import WorkOrder

    from shopman.backstage.bi.canonical import local_window

    start, end = local_window(date_from, date_to)
    work_orders = list(
        WorkOrder.objects.filter(status=WorkOrder.Status.FINISHED)
        .filter(
            Q(finished_at__gte=start, finished_at__lt=end)
            | Q(finished_at__isnull=True, target_date__range=(date_from, date_to))
        )
        .select_related("recipe")
        .order_by("-finished_at", "-target_date", "-pk")
    )
    batch_owners = _stock_batch_owners(work_orders)
    lots = _lot_state(batch_owners)
    today = timezone.localdate()
    # A receita é a das baixas dos lotes da fornada, venda criada quando for: a
    # margem da mesma fornada não muda com o filtro de datas (#3427).
    revenue, traced = _batch_revenue(batch_owners) if batch_owners else ({}, {})
    materials = in_house_materials({wo.output_sku for wo in work_orders})

    rows = []
    for wo in work_orders:
        snapshot = (wo.meta or {}).get("cost_snapshot")
        total_q = snapshot["total_q"] if snapshot is not None else None
        revenue_q = revenue.get(wo.ref, 0)
        traced_qty = traced.get(wo.ref, Decimal(0))
        cost_status = "complete"
        if snapshot is None:
            cost_status = "missing"
        elif total_q is None:
            cost_status = "incomplete"
        sells_until = None
        if wo.output_sku in materials:
            # O custo dela já está na ficha que a usou; a sobra que se perdeu, em `stock_losses`.
            lot_status = "material"
        elif wo.ref not in lots:
            lot_status = "untraceable"
        else:
            balance, sells_until = lots[wo.ref]
            expired = sells_until is not None and sells_until < today
            lot_status = "closed" if expired or balance <= 0 else "open"
        rows.append(
            BIProductionBatchMargin(
                ref=wo.ref,
                recipe=wo.recipe.name,
                date=(timezone.localdate(wo.finished_at) if wo.finished_at else wo.target_date).isoformat(),
                revenue_q=revenue_q,
                total_q=total_q,
                margin_q=revenue_q - total_q if total_q is not None and lot_status == "closed" else None,
                cost_status=cost_status,
                gaps=tuple(snapshot["gaps"]) if snapshot is not None else (),
                output_quantity=_qty(Decimal(wo.finished or 0)),
                traced_quantity=_qty(traced_qty),
                lot_status=lot_status,
                sells_until=sells_until.isoformat() if sells_until else None,
            )
        )
    return tuple(rows)


def _lot_state(batch_owners: dict[str, str]) -> dict[str, tuple[Decimal, date | None]]:
    """Por fornada: o saldo que ainda resta nos lotes dela e a validade mais longa."""
    from django.db.models import Sum
    from shopman.stockman.models import Batch, Quant

    if not batch_owners:
        return {}
    balance: dict[str, Decimal] = defaultdict(Decimal)
    for batch, quantity in (
        Quant.objects.filter(batch__in=batch_owners).values("batch").annotate(total=Sum("_quantity"))
        .values_list("batch", "total")
    ):
        balance[batch_owners[batch]] += quantity or Decimal(0)
    known = dict(Batch.objects.filter(ref__in=batch_owners).values_list("ref", "expiry_date"))
    expiries: dict[str, list[date | None]] = defaultdict(list)
    for batch, ref in batch_owners.items():
        expiries[ref].append(known.get(batch))
    # Lote sem validade deixa a fornada sem validade (só encerra esgotando);
    # com várias, vale a mais longa: a fornada vende até o último lote dela vencer.
    expiry = {ref: None if None in dates else max(dates) for ref, dates in expiries.items()}
    return {ref: (balance.get(ref, Decimal(0)), expiry[ref]) for ref in expiry}


def _stock_batch_owners(work_orders) -> dict[str, str]:
    """Só atribui lote de estoque com origem única, inclusive fora da janela."""
    from shopman.stockman.models import Move

    if not work_orders:
        return {}

    receipts = Move.objects.filter(kind=Move.Kind.MAKE, delta__gt=0).exclude(quant__batch="")
    refs_by_reason = {_PRODUCTION_RECEIPT + wo.ref: wo.ref for wo in work_orders}
    candidates = receipts.filter(reason__in=refs_by_reason).order_by().values("quant__batch")
    reasons_by_batch: dict[str, set[str]] = defaultdict(set)
    for batch, reason in receipts.filter(quant__batch__in=candidates).order_by().values_list(
        "quant__batch", "reason"
    ).distinct():
        reasons_by_batch[batch].add(reason)
    return {
        batch: refs_by_reason[reason]
        for batch, reasons in reasons_by_batch.items()
        for reason in reasons
        if len(reasons) == 1 and reason in refs_by_reason
    }


def _batch_revenue(batch_owners: dict[str, str]) -> tuple[dict[str, int], dict[str, Decimal]]:
    """Rateia a linha conciliada pela quantidade baixada de cada lote.

    Parte das baixas dos lotes (o hold cumprido no lote de estoque da fornada) e
    só delas acha os pedidos e as linhas de venda. Antes partia dos pedidos
    CRIADOS na janela, e a margem da mesma fornada mudava com o filtro: a
    encomenda de quinta atendida pela fornada de sábado sumia filtrando sábado
    (#3427).

    Devolve a receita e as unidades rastreadas por fornada; uma linha que não
    fecha (baixa maior que o vendido) não entra em nenhuma das duas.
    """
    from shopman.orderman.models import Order
    from shopman.stockman import Hold, HoldStatus

    from shopman.backstage.bi.sources import orderman

    holds = list(Hold.objects.filter(
        metadata__reference__startswith="order:",
        status=HoldStatus.FULFILLED,
        quant__batch__in=batch_owners,
    ).values_list("pk", "sku", "quant__batch", "metadata__reference"))
    if not holds:
        return {}, {}

    refs = {str(reference).removeprefix("order:") for _, _, _, reference in holds}
    order_by_reference: dict[str, int] = {}
    holds_by_order = {}
    for order_id, ref, entries in Order.objects.filter(ref__in=refs).values_list("pk", "ref", "data__hold_ids"):
        order_by_reference[f"order:{ref}"] = order_id
        holds_by_order[order_id] = {
            entry["hold_id"]: Decimal(str(entry["qty"]))
            for entry in entries or ()
            if entry.get("hold_id") and entry.get("qty") is not None
        }

    quantities: dict[tuple[int, str], dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for hold_id, sku, batch, reference in holds:
        order_id = order_by_reference.get(reference)
        if order_id is None:
            continue
        quantity = holds_by_order.get(order_id, {}).get(f"hold:{hold_id}", Decimal(0))
        if quantity > 0:
            quantities[order_id, sku][batch_owners[batch]] += quantity

    totals: dict[tuple[int, str], tuple[Decimal, int]] = defaultdict(lambda: (Decimal(0), 0))
    for line in orderman.read_lines_for_refs(refs):
        key = (line.sale_key, line.product_ref)
        if key in quantities:
            qty, total_q = totals[key]
            totals[key] = qty + line.qty, total_q + line.line_total_q

    revenue: dict[str, int] = defaultdict(int)
    traced: dict[str, Decimal] = defaultdict(Decimal)
    for key, (qty, total_q) in totals.items():
        allocated = quantities[key]
        if qty <= 0 or sum(allocated.values()) > qty:
            continue
        cumulative = Decimal(0)
        previous_q = 0
        for ref, quantity in sorted(allocated.items()):
            cumulative += quantity
            cumulative_q = int((total_q * cumulative / qty).quantize(Decimal(1), rounding=ROUND_HALF_UP))
            revenue[ref] += cumulative_q - previous_q
            traced[ref] += quantity
            previous_q = cumulative_q
    return revenue, traced


def _counted_in_units(work_orders: list) -> list:
    """Só os lotes cuja saída se conta em peça: a leitura de produção é em unidades.

    Preparo (massa, levain, autolisada) e produto vendido por peso declaram a saída
    em massa (``Recipe._declared_output_unit``: o catálogo, ou ``meta.output_unit``
    do pré-preparo). Somá-los com a peça que vai à vitrine dava "159.758 un." num
    dia de ~300 (grandezas somadas, beta 05/11, ge:BI-12). Saída sem unidade
    declarada conta como peça, como sempre contou.
    """
    from shopman.utils import units

    by_recipe: dict[int, bool] = {}
    kept = []
    for wo in work_orders:
        counted = by_recipe.get(wo.recipe_id)
        if counted is None:
            counted = units.dimension(wo.recipe._declared_output_unit()) in ("", units.COUNT)
            by_recipe[wo.recipe_id] = counted
        if counted:
            kept.append(wo)
    return kept


def _production_previous(date_from: date, date_to: date) -> BIProductionPrevious:
    from shopman.craftsman.models import WorkOrder

    prev_from, prev_to = _previous_window(date_from, date_to)
    work_orders = list(
        _with_started_events(
            WorkOrder.objects.filter(
                target_date__range=(prev_from, prev_to),
                status=WorkOrder.Status.FINISHED,
            ).select_related("recipe")
        ).prefetch_related(_waste_items_prefetch())
    )
    work_orders = _counted_in_units(work_orders)
    finished_by_day: dict[date, Decimal] = defaultdict(Decimal)
    started_total = Decimal(0)
    finished_total = Decimal(0)
    loss_total = Decimal(0)
    lookup = _ReportLookup()
    for wo in work_orders:
        started, finished, _ = batch_outcome(wo)
        declared, shortfall, _overshoot, _parts = _lot_loss(wo, lookup)
        finished_by_day[wo.target_date] += finished
        started_total += started
        finished_total += finished
        loss_total += declared + shortfall

    series = []
    day = prev_from
    while day <= prev_to:
        series.append(_qty(finished_by_day.get(day, Decimal(0))))
        day += timedelta(days=1)

    return BIProductionPrevious(
        date_from=prev_from.isoformat(),
        date_to=prev_to.isoformat(),
        batches_finished=len(work_orders),
        started_total=_qty(started_total),
        finished_total=_qty(finished_total),
        loss_total=_qty(loss_total),
        finished_by_day=tuple(series),
    )


# ── Janela ───────────────────────────────────────────────────────────────────


def _previous_window(date_from: date, date_to: date) -> tuple[date, date]:
    """O período de MESMO tamanho imediatamente anterior (F7 — comparação)."""
    length = (date_to - date_from).days + 1
    return date_from - timedelta(days=length), date_from - timedelta(days=1)


def _normalize_window(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    today = timezone.localdate()
    date_to = date_to or today
    date_from = date_from or date_to - timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    # O B.I. lê o que aconteceu; o futuro é da Projeção. Um período depois de hoje
    # (colado na URL) cai no último dia lido, em vez de responder "nenhuma venda"
    # como se o dia tivesse passado vazio (ge:BI-14).
    date_to = min(date_to, today)
    date_from = min(date_from, date_to)
    if (date_to - date_from).days >= MAX_WINDOW_DAYS:
        date_from = date_to - timedelta(days=MAX_WINDOW_DAYS - 1)
    return date_from, date_to


# ── Série diária ─────────────────────────────────────────────────────────────


def _with_started_events(work_orders):
    """Prefetch dos eventos de abertura e fechamento: sem uma consulta por lote."""
    from django.db.models import Prefetch
    from shopman.craftsman.models import WorkOrderEvent

    return work_orders.prefetch_related(
        Prefetch(
            "events",
            queryset=WorkOrderEvent.objects.filter(
                kind__in=(WorkOrderEvent.Kind.STARTED, WorkOrderEvent.Kind.FINISHED)
            ),
        )
    )


def batch_outcome(wo) -> tuple[Decimal, Decimal, Decimal]:
    """``(previsto, realizado, perda)`` de um lote finalizado.

    Mesma conta de ``WorkOrder.loss``/``WorkOrder.yield_rate`` (Craftsman):
    previsto = quantidade da abertura (ou o planejado, quando ninguém a
    declarou); perda = previsto − realizado, nunca negativa.
    """
    started = _wo_started_qty(wo) or wo.quantity or Decimal(0)
    finished = wo.finished or Decimal(0)
    return started, finished, max(Decimal(0), started - finished)


def _bi_loss_part(part: LossPartProjection) -> BILossPart:
    """O contrato do B.I. para uma parte da perda, sem uma segunda conta."""
    return BILossPart(
        kind=part.kind,
        kind_label=part.kind_label or LOSS_PART_LABELS.get(part.kind, part.kind),
        quantity=part.quantity,
        quantity_display=part.quantity_display,
        cause=part.cause,
        who=part.who,
        at=part.at,
        counts_as_loss=part.counts_as_loss,
    )


def _daily_series(work_orders, *, date_from: date, date_to: date) -> tuple[BIProductionDay, ...]:
    planned_by_day: dict[date, Decimal] = defaultdict(Decimal)
    started_by_day: dict[date, Decimal] = defaultdict(Decimal)
    finished_by_day: dict[date, Decimal] = defaultdict(Decimal)
    loss_by_day: dict[date, Decimal] = defaultdict(Decimal)
    parts_by_day: dict[date, list[BILossPart]] = defaultdict(list)
    lookup = _ReportLookup()
    for wo in work_orders:
        # `batch_outcome` dá previsto e realizado; a perda vem de `_lot_loss`, a
        # mesma conta dos Relatórios, porque `started - finished` esconde a perda
        # declarada quando o lote também rendeu mais.
        started, finished, _ = batch_outcome(wo)
        declared, shortfall, _overshoot, parts = _lot_loss(wo, lookup)
        planned_by_day[wo.target_date] += wo.quantity
        started_by_day[wo.target_date] += started
        finished_by_day[wo.target_date] += finished
        loss_by_day[wo.target_date] += declared + shortfall
        parts_by_day[wo.target_date].extend(_bi_loss_part(part) for part in parts)

    days = []
    day = date_from
    while day <= date_to:
        planned = planned_by_day.get(day, Decimal(0))
        started = started_by_day.get(day, Decimal(0))
        finished = finished_by_day.get(day, Decimal(0))
        days.append(
            BIProductionDay(
                date=day.isoformat(),
                planned=_qty(planned),
                started=_qty(started),
                finished=_qty(finished),
                loss=_qty(loss_by_day.get(day, Decimal(0))),
                yield_percent=round(finished * 100 / started) if started else None,
                full_price="0",
                discounted="0",
                loss_parts=tuple(parts_by_day.get(day, ())),
            )
        )
        day += timedelta(days=1)
    return tuple(days)


def _quality_mix_by_day(*, work_orders):
    """Effective OUTPUT by day, split by the lot's frozen commercial markdown."""
    from shopman.shop.services import quality as quality_service

    partitions = quality_service.effective_partitions(work_orders, include_loss=False)
    mix: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for work_order in work_orders:
        for group in partitions.get(work_order.pk, []):
            quantity = Decimal(str(group.get("quantity") or "0"))
            bucket = "discounted" if int(group.get("markdown_percent") or 0) else "full_price"
            mix[work_order.target_date.isoformat()][bucket] += quantity
    return mix


# ── Tempo de forno ───────────────────────────────────────────────────────────


def _measured_runs(*, date_from: date, date_to: date, oven_run_model):
    tz = timezone.get_current_timezone()
    start = datetime.combine(date_from, time.min, tzinfo=tz)
    end = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=tz)
    return list(
        oven_run_model.objects.filter(
            status="concluded", armed_at__gte=start, armed_at__lt=end
        )
    )


def _position_names(runs) -> dict[str, str]:
    """O nome da posição de cada forno: o gestor lê "Forno", não o ref "producao"."""
    from shopman.stockman.models import Position

    refs = {run.oven_ref for run in runs if run.oven_ref}
    return dict(Position.objects.filter(ref__in=refs).values_list("ref", "name")) if refs else {}


def _oven_rows(runs, wo_by_ref, *, group: str, names: dict[str, str] | None = None) -> tuple[BIOvenTimeRow, ...]:
    grouped: dict[tuple[str, str], list] = defaultdict(list)
    for run in runs:
        wo = wo_by_ref.get(run.work_order_ref)
        if group == "recipe":
            if wo is None:
                continue  # run de fornada fora da janela/estado; sem receita não agrega
            key = (wo.recipe.ref, wo.recipe.name)
        else:
            oven = run.oven_ref or ""
            if not oven:
                continue  # sem forno atribuído: a cobertura já declara o buraco
            key = (oven, (names or {}).get(oven) or oven)
        grouped[key].append(run)

    rows = []
    for (ref, label), group_runs in sorted(grouped.items()):
        elapsed = sorted(run.elapsed_seconds for run in group_runs)
        planned = [run.planned_seconds for run in group_runs]
        rows.append(
            BIOvenTimeRow(
                ref=ref,
                label=label,
                runs=len(group_runs),
                avg_minutes=_minutes(sum(elapsed) / len(elapsed)),
                p50_minutes=_minutes(_percentile(elapsed, 50)),
                p90_minutes=_minutes(_percentile(elapsed, 90)),
                avg_planned_minutes=_minutes(sum(planned) / len(planned)),
            )
        )
    return tuple(rows)


def _percentile(sorted_values, pct: int):
    """Percentil por vizinho mais próximo — honesto para amostras pequenas."""
    if not sorted_values:
        return 0
    index = min(len(sorted_values) - 1, max(0, round(pct / 100 * (len(sorted_values) - 1))))
    return sorted_values[index]


def _minutes(seconds) -> str:
    return format(Decimal(seconds) / 60, ".1f")


def _qty(value: Decimal) -> str:
    if not value:
        return "0"
    return format(Decimal(value).quantize(Decimal("0.001")).normalize(), "f")
