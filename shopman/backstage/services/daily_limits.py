"""O limite por item e por dia: sugerido pelo histórico, aprovado num toque (n29-mais-de-99).

O número é o que a ficha já guarda, ``Recipe.meta["capacity_per_day"]``. Aqui
nasce a sugestão dele e o registro de quem decidiu (``Recipe.meta["daily_limit"]``).
Nada muda sozinho: a sugestão só vale depois do toque do dono ou do gerente.

**A conta (#5095).** O 5º melhor dia de venda dos 12 últimos meses de movimento:
um dia fora da curva não manda no número. Nunca abaixo do dia médio, nunca acima
do maior dia. Com menos de 30 dias de venda não há sugestão: vale o número da
ficha, dito provisório. O mês corrente fica de fora, então a sugestão só muda
quando o mês vira.

Sai da conta a linha vendida por 60% do preço usual ou menos (o pão da véspera a
metade do preço, que não é venda do dia) e o pedido do seed.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from statistics import median

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncMonth
from django.utils import timezone
from shopman.craftsman.models import Recipe

from shopman.backstage.services.exceptions import RecipeBookServiceError, RecipeSheetNotFound
from shopman.backstage.services.recipe_book import apply_execution_settings, translating_errors

logger = logging.getLogger(__name__)

#: O histórico mínimo para sugerir, a posição do dia que vira sugestão e os meses lidos.
MIN_DAYS, RANK, MONTHS = 30, 5, 12
#: Mês com menos que esta fração das vendas do maior mês não é mês de movimento (ensaio, férias, reforma).
MIN_MONTH_SHARE = Decimal("0.1")
#: Linha vendida por esta fração do preço usual, ou menos, não é venda do dia.
MARKDOWN = Decimal("0.6")

META_KEY = "daily_limit"
_CACHE_SECONDS = 3600


@dataclass(frozen=True)
class SalesEvidence:
    """O que a casa vendeu de um item, dia a dia, nos meses de movimento."""

    days: int
    mean: Decimal
    best_qty: Decimal
    best_day: date
    suggested: Decimal | None  # None = menos de ``MIN_DAYS`` dias de venda


def evidence_from(daily: dict[date, Decimal]) -> SalesEvidence:
    """A conta, sobre ``{dia: quantidade vendida}`` de um item."""
    ranked = sorted(daily.items(), key=lambda pair: (-pair[1], pair[0]))
    best_day, best_qty = ranked[0]
    mean = (sum(daily.values(), Decimal("0")) / len(daily)).quantize(Decimal("0.01"))
    suggested = None
    if len(ranked) >= MIN_DAYS:
        suggested = max(ranked[RANK - 1][1], mean).to_integral_value(rounding=ROUND_CEILING)
        suggested = min(suggested, best_qty)
    return SalesEvidence(len(ranked), mean, best_qty, best_day, suggested)


def _seed_order_ids(day_from: date, day_to: date) -> set[int]:
    from shopman.orderman.models import Order

    return set(
        Order.objects.filter(
            snapshot__has_key="seed", created_at__date__range=(day_from, day_to + timedelta(days=1)),
        ).values_list("pk", flat=True)
    )


def movement_months(*, today: date) -> list[tuple[int, int]]:
    """Os ``MONTHS`` meses fechados mais recentes em que a casa de fato vendeu, em ordem."""
    from shopman.orderman.models import Order

    from shopman.backstage.models import HistoricalSale

    orders = Order.objects.exclude(status__in=(Order.Status.CANCELLED, Order.Status.RETURNED)).filter(
        snapshot__seed__isnull=True,
    )
    sales: dict[tuple[int, int], int] = defaultdict(int)
    for rows, moment in ((HistoricalSale.objects.all(), "occurred_at"), (orders, "created_at")):
        for month, count in (
            rows.annotate(month=TruncMonth(moment)).order_by().values("month").annotate(n=Count("pk")).values_list("month", "n")
        ):
            sales[(month.year, month.month)] += count
    closed = {month: count for month, count in sales.items() if month < (today.year, today.month)}
    floor = max(closed.values(), default=0) * MIN_MONTH_SHARE
    return sorted(month for month, count in closed.items() if count >= floor)[-MONTHS:]


def _read_evidence(today: date) -> dict[str, SalesEvidence]:
    from shopman.backstage.bi.canonical import read_sales
    from shopman.backstage.bi.sources.orderman import SOURCE

    months = movement_months(today=today)
    if not months:
        return {}
    (first_year, first_month), (last_year, last_month) = months[0], months[-1]
    day_from = date(first_year, first_month, 1)
    day_to = (date(last_year, last_month, 1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    window = read_sales(day_from, day_to)
    seeded = _seed_order_ids(day_from, day_to)
    sale_days = {
        key: sale.day for key, sale in window.sales_by_key().items()
        if (sale.day.year, sale.day.month) in months and not (key[0] == SOURCE and key[1] in seeded)
    }
    lines: dict[str, list[tuple[date, Decimal, Decimal]]] = defaultdict(list)
    for line in window.lines():
        day = sale_days.get((line.source, line.sale_key))
        qty = Decimal(str(line.qty))
        if day is not None and line.product_ref and qty > 0:
            lines[line.product_ref].append((day, qty, Decimal(line.line_total_q) / qty))
    evidence: dict[str, SalesEvidence] = {}
    for sku, rows in lines.items():
        usual = median(price for _day, _qty, price in rows)
        daily: dict[date, Decimal] = defaultdict(Decimal)
        for day, qty, price in rows:
            if not usual or price > usual * MARKDOWN:
                daily[day] += qty
        if daily:
            evidence[sku] = evidence_from(daily)
    return evidence


def sales_evidence() -> dict[str, SalesEvidence]:
    """A evidência de cada item, guardada por uma hora: são meses fechados, e aprovar usa a que a tela mostrou."""
    today = timezone.localdate()
    key = f"backstage:daily_limits:{today:%Y-%m}"
    found = cache.get(key)
    if found is None:
        found = _read_evidence(today)
        cache.set(key, found, _CACHE_SECONDS)
    return found


def limit_of(recipe: Recipe) -> Decimal | None:
    """O limite que vale. "Na hora" sem decisão segue sem limite: o número dela veio do cadastro inicial."""
    meta = recipe.meta or {}
    if recipe.production_mode == "made_to_order" and not isinstance(meta.get(META_KEY), dict):
        return None
    raw = meta.get("capacity_per_day")
    if raw in (None, ""):
        return None
    try:
        return Decimal(str(raw))
    except InvalidOperation:
        logger.warning("daily_limits.capacity_unreadable recipe=%s raw=%r", recipe.ref, raw)
        return None


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value.normalize(), "f")


def _lock(ref: str) -> Recipe:
    recipe = Recipe.objects.select_for_update().filter(ref=ref, is_active=True).first()
    if recipe is None:
        raise RecipeSheetNotFound("Esta ficha não está mais em uso. Atualize a tela.")
    return recipe


def _save(recipe: Recipe, meta: dict) -> Recipe:
    recipe.meta = meta
    with translating_errors():
        recipe.save()
    return recipe


@transaction.atomic
def decide(ref: str, *, limit, seen, actor: str, actor_name: str = "") -> Recipe:
    """Grava a decisão: ``limit`` por dia, ou ``None`` para seguir sem limite.

    ``seen`` é o limite que a tela mostrava: se outra pessoa o mudou no meio, a
    decisão é recusada em vez de passar por cima.
    """
    recipe = _lock(ref)
    current = limit_of(recipe)
    if str(seen or "") != (_text(current) or ""):
        raise RecipeBookServiceError(
            "O limite deste item mudou desde que você abriu a tela. Atualize e confira.", code="RECIPE_CHANGED",
        )
    before = dict(recipe.meta or {})
    previous = {key: before[key] for key in ("capacity_per_day", META_KEY) if key in before}
    if isinstance(previous.get(META_KEY), dict):
        previous[META_KEY] = {key: value for key, value in previous[META_KEY].items() if key != "previous"}
    evidence = sales_evidence().get(recipe.output_sku)
    meta = apply_execution_settings(before, {"capacityPerDay": limit}, actor=actor)
    meta[META_KEY] = {
        "limit": meta.get("capacity_per_day"),
        "suggested": _text(evidence.suggested) if evidence else None,
        "basis": {key: str(value) for key, value in asdict(evidence).items() if key != "suggested"} if evidence else None,
        "by": actor,
        "by_name": (actor_name or actor).strip(),
        "at": timezone.now().isoformat(),
        "previous": previous,
    }
    return _save(recipe, meta)


@transaction.atomic
def undo(ref: str) -> Recipe:
    """Desfaz a última decisão: volta o limite e a decisão que havia antes dela."""
    recipe = _lock(ref)
    meta = dict(recipe.meta or {})
    decision = meta.get(META_KEY)
    if not isinstance(decision, dict) or not isinstance(decision.get("previous"), dict):
        raise RecipeBookServiceError("Não há decisão a desfazer. Atualize a tela.", code="RECIPE_CHANGED")
    if str(meta.get("capacity_per_day") or "") != str(decision.get("limit") or ""):
        raise RecipeBookServiceError(
            "O limite deste item mudou depois da decisão. Atualize e confira.", code="RECIPE_CHANGED",
        )
    for key in ("capacity_per_day", META_KEY):
        meta.pop(key, None)
    meta.update(decision["previous"])
    return _save(recipe, meta)
