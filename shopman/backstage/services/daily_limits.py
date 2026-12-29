"""O limite por item e por dia: sugerido pelo histórico, aprovado num toque (n29-mais-de-99).

O número é ``Recipe.meta["capacity_per_day"]``. A única porta que o muda, ``set_daily_limit``, deixa uma linha
em ``LogEntry`` por mudança, com o nome de quem mudou. A linha é do usuário do sistema: o Django apaga as
linhas junto com a conta da pessoa.

**A conta (#5095).** O 5º melhor dia de venda dos 12 últimos meses fechados de movimento. Abaixo da média, as
vendas são irregulares e não há sugestão; com menos de 30 dias de venda também não. O pão da véspera, a 60% do
preço usual ou menos, não entra na conta, nem o dia que só teve ele.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from statistics import median

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncMonth
from django.utils import timezone
from shopman.craftsman.models import Recipe

from shopman.backstage.services.exceptions import RecipeBookServiceError

MIN_DAYS, RANK, MONTHS = 30, 5, 12
#: Fração das vendas do maior mês que faz um mês de movimento; fração do preço usual que marca o pão da véspera.
MIN_MONTH_SHARE, MARKDOWN = Decimal("0.1"), Decimal("0.6")
VALUE_KEY = "capacity_per_day"
CENT = Decimal("0.01")  # as casas que ``parse_limit`` aceita
#: Verdadeiro = alguém escolheu o número, na tela ou na ficha. Sem ela, é só o do cadastro inicial.
APPROVED_KEY = "daily_limit_approved"
_ACTION, _SYSTEM_USER = "recipe.daily_limit", "sistema"


def _plain(number) -> str:
    """O número como se lê: ``80.0`` vira ``80``. O que não se lê volta como está."""
    try:
        return f"{Decimal(str(number)).normalize():f}"
    except InvalidOperation:
        return str(number)


@dataclass(frozen=True)
class SalesEvidence:
    """O que a casa vendeu de um item, dia a dia, nos meses de movimento."""
    days: int
    mean: Decimal
    best_qty: Decimal
    best_day: date
    suggested: str | None  # None = menos de ``MIN_DAYS`` dias de venda, ou vendas irregulares


def evidence_from(daily: dict[date, Decimal]) -> SalesEvidence:
    ranked = sorted(daily.items(), key=lambda pair: (-pair[1], pair[0]))
    best_day, best_qty = ranked[0]
    total, suggested = sum(daily.values(), Decimal("0")), None
    # Compara os números exatos; só a sugestão se arredonda, para baixo.
    if len(ranked) >= MIN_DAYS and (fifth := ranked[RANK - 1][1]) * len(ranked) >= total and fifth >= CENT:
        suggested = _plain(fifth.quantize(CENT, ROUND_DOWN))
    return SalesEvidence(len(ranked), (total / len(ranked)).quantize(CENT), best_qty, best_day, suggested)


def movement_months(*, today: date) -> list[tuple[int, int]]:
    """Os ``MONTHS`` meses fechados mais recentes em que a casa de fato vendeu, em ordem."""
    from shopman.orderman.models import Order

    from shopman.backstage.models import HistoricalSale
    void, sales = (Order.Status.CANCELLED, Order.Status.RETURNED), defaultdict(int)
    orders = Order.objects.exclude(status__in=void).filter(snapshot__seed__isnull=True)
    for rows, moment in ((HistoricalSale.objects.all(), "occurred_at"), (orders, "created_at")):
        counts = rows.annotate(month=TruncMonth(moment)).order_by().values("month").annotate(n=Count("pk"))
        for month, count in counts.values_list("month", "n"):
            sales[(month.year, month.month)] += count
    closed = {month: count for month, count in sales.items() if month < (today.year, today.month)}
    floor = max(closed.values(), default=0) * MIN_MONTH_SHARE
    return sorted(month for month, count in closed.items() if count >= floor)[-MONTHS:]


def _read_evidence(today: date) -> dict[str, SalesEvidence]:
    from shopman.orderman.models import Order

    from shopman.backstage.bi.canonical import read_sales
    from shopman.backstage.bi.sources.orderman import SOURCE

    months = movement_months(today=today)
    if not months:
        return {}
    window = read_sales(date(*months[0], 1), today.replace(day=1) - timedelta(days=1))
    seeded = set(Order.objects.filter(snapshot__has_key="seed").values_list("pk", flat=True))
    sale_days = {
        key: sale.day for key, sale in window.sales_by_key().items()
        if (sale.day.year, sale.day.month) in months and not (key[0] == SOURCE and key[1] in seeded)
    }
    lines: dict[str, list[tuple[date, Decimal, Decimal]]] = defaultdict(list)
    for line in window.lines():
        day, qty = sale_days.get((line.source, line.sale_key)), Decimal(str(line.qty))
        if day is not None and line.product_ref and qty > 0:
            lines[line.product_ref].append((day, qty, Decimal(line.line_total_q) / qty))
    evidence = {}
    for sku, rows in lines.items():
        usual, daily = median(price for _day, _qty, price in rows), defaultdict(Decimal)
        for day, qty, price in rows:
            if not usual or price > usual * MARKDOWN:
                daily[day] += qty
        if daily:
            evidence[sku] = evidence_from(daily)
    return evidence


def sales_evidence() -> dict[str, SalesEvidence]:
    """A evidência de cada item, guardada por uma hora: são meses fechados, e aprovar usa a que a tela mostrou."""
    today = timezone.localdate()
    return cache.get_or_set(f"backstage:daily_limits:{today:%Y-%m}", lambda: _read_evidence(today), 3600)


def stored_limit(recipe: Recipe) -> str:
    """O número cru da ficha. É ele que a tela viu e devolve ao mudar."""
    return "" if (raw := (recipe.meta or {}).get(VALUE_KEY)) is None else str(raw)


def limit_of(recipe: Recipe) -> str | None:
    """O limite que vale, para mostrar. "Na hora" sem escolha segue sem limite: o número veio do cadastro inicial."""
    chosen = recipe.production_mode != "made_to_order" or (recipe.meta or {}).get(APPROVED_KEY)
    return (_plain(stored_limit(recipe)) or None) if chosen else None


def parse_limit(value, *, field: str) -> str | None:
    """O número digitado, inteiro ou com até duas casas; vazio é sem limite. O que não se lê é recusado, nunca ajustado."""
    typed = "" if value is None else str(value).strip().replace(",", ".")
    if typed and (not re.fullmatch(r"[0-9]{1,9}([.][0-9]{1,2})?", typed) or not Decimal(typed)):
        raise RecipeBookServiceError("Digite um número maior que zero, sem ponto de milhar. Exemplo: 1200 ou 2,5.", field=field)
    return _plain(typed) or None


def last_changes(recipes) -> dict[int, dict]:
    """A última linha de cada ficha, com quem (``by``, ``by_name``) e quando (``at``), se o número ainda é o que ela gravou."""
    stored = {str(recipe.pk): stored_limit(recipe) for recipe in recipes}
    rows = LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(Recipe), object_id__in=list(stored),
        change_message__startswith=json.dumps({"action": _ACTION})[:-1],
    ).order_by("pk")
    last = {row.object_id: {**json.loads(row.change_message), "at": row.action_time} for row in rows}
    return {int(pk): line for pk, line in last.items() if stored[pk] == ("" if line["to"] is None else str(line["to"]))}


@transaction.atomic
def set_daily_limit(recipe: Recipe, value, *, seen, actor: str, kind: str, approved: bool = True) -> Recipe:
    """A única porta que muda o limite: confere o número cru visto na tela, grava o novo e escreve a linha."""
    recipe = Recipe.objects.select_for_update().get(pk=recipe.pk)
    if seen is None or str(seen) != stored_limit(recipe):
        raise RecipeBookServiceError(
            "O limite deste item mudou desde que você abriu a tela. Atualize e confira.", code="RECIPE_CHANGED",
        )
    if (user := get_user_model().objects.filter(username=actor).first()) is None:
        raise RecipeBookServiceError("Entre com o seu usuário: a mudança do limite guarda quem a fez.")
    meta = dict(recipe.meta or {})
    evidence = sales_evidence().get(recipe.output_sku)
    line = {
        "action": _ACTION, "kind": kind, "by": actor, "by_name": user.get_full_name() or actor, "from": meta.pop(VALUE_KEY, None), "to": value, "approved": approved,
        "was_approved": bool(meta.pop(APPROVED_KEY, False)), "basis": asdict(evidence) if evidence else {"suggested": None},
    }
    recipe.meta = meta | ({} if value is None else {VALUE_KEY: value}) | ({APPROVED_KEY: True} if approved else {})
    recipe.save()
    system = get_user_model().objects.get_or_create(username=_SYSTEM_USER, defaults={"is_active": False, "password": "!"})[0]
    LogEntry.objects.log_actions(system.pk, [recipe], CHANGE, change_message=json.dumps(line, default=str))
    return recipe


def change_in_sheet(recipe: Recipe, data: dict, *, actor: str, new: bool = False) -> Recipe:
    """``capacityPerDay`` da ficha, pela mesma porta. Ficha que já existe pede a revisão, que quem chama conferiu."""
    stored, sent = stored_limit(recipe), data.get("capacityPerDay")
    typed, shown = "" if sent is None else str(sent).strip().replace(",", "."), _plain(stored)
    # O formulário da ficha mostra o zero como vazio.
    if "capacityPerDay" not in data or typed == ("" if shown == "0" else shown):
        return recipe
    value, seen = parse_limit(sent, field="capacityPerDay"), stored if new or data.get("expectedRevision") else None
    return set_daily_limit(recipe, value, seen=seen, actor=actor, kind="sheet")


def decide(recipe: Recipe, *, limit, seen, actor: str) -> Recipe:
    """A decisão de quem gere: ``limit`` por dia, ou ``None`` para vender sem limite."""
    return set_daily_limit(recipe, parse_limit(limit, field="limit"), seen=seen, actor=actor, kind="decide")


@transaction.atomic
def undo(recipe: Recipe, *, seen, actor: str) -> Recipe:
    """Volta o número de antes da última decisão, se foi a própria pessoa que a tomou. Deixa a sua linha também."""
    recipe = Recipe.objects.select_for_update().get(pk=recipe.pk)
    last = last_changes([recipe]).get(recipe.pk)
    if last is None or last["kind"] != "decide" or last["by"] != actor:
        raise RecipeBookServiceError(
            "A última mudança deste limite não é a sua decisão. Atualize e confira.", code="RECIPE_CHANGED",
        )
    return set_daily_limit(recipe, last["from"], seen=seen, actor=actor, kind="undo", approved=last["was_approved"])
