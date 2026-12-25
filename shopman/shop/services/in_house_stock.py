"""O insumo feito aqui parado no estoque: qual é, quando vence e quanto custou.

A massa que sobra vence no depósito e a ficha não a usa mais. A baixa é a Contagem do
Compras (``backstage/services/purchase_count.py``), que marca a saída com
:data:`COUNT_SOURCE` (#5904). Aqui moram as perguntas que ela faz sobre esse insumo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

#: ``Move.metadata["source"]`` da falta que a Contagem baixa no insumo feito aqui.
COUNT_SOURCE = "in_house_count"
#: Os motivos com que a Produção põe um lote no estoque: o fim diz de que fornada ele é.
_LOT_ORIGIN = re.compile(r"^(?:Recebido de produção: Finalização do lote|Correção de qualidade): (?P<ref>\S+)$")


@dataclass(frozen=True)
class InHouseMaterial:
    sku: str
    name: str
    unit: str
    is_active: bool
    shelf_life_days: int | None


def in_house_materials(skus=None) -> dict[str, InHouseMaterial]:
    """O insumo feito aqui: tem ficha, ou é massa velha, e não tem cadastro de venda.

    Ficha desligada só conta sem cadastro de compra: com ele, o insumo hoje se compra.
    """
    from shopman.buyman.models import Material
    from shopman.craftsman.models import Recipe
    from shopman.offerman.models import Product
    from shopman.stockman.models import Batch

    recipes = Recipe.objects.order_by("is_active", "-pk")  # a ativa por último: é ela que fica
    old_dough = Batch.objects.filter(metadata__resource_kind="old_dough").order_by("pk")
    if skus is not None:
        recipes, old_dough = recipes.filter(output_sku__in=skus), old_dough.filter(sku__in=skus)
    found = {
        sku: InHouseMaterial(sku, str((meta or {}).get("ingredient_name") or sku), "g", True, None)
        for sku, meta in old_dough.values_list("sku", "metadata")
    }
    for recipe in recipes:
        meta = recipe.meta or {}
        days = meta.get("shelf_life_days")
        found[recipe.output_sku] = InHouseMaterial(
            recipe.output_sku, recipe.name, str(meta.get("output_unit") or "un"), recipe.is_active,
            days if isinstance(days, int) else None,
        )
    sold = set(Product.objects.filter(sku__in=found).values_list("sku", flat=True))
    bought = set(Material.objects.filter(sku__in=found).values_list("sku", flat=True))
    return {
        sku: item for sku, item in found.items() if sku not in sold and (item.is_active or sku not in bought)
    }


def expired_stock(materials: dict[str, InHouseMaterial]) -> list[tuple]:
    """``(saldo físico, último dia em que valia)`` do que venceu, do mais antigo ao mais novo.

    Vale a validade do lote. Saldo sem ela vence pela validade da ficha, contada de :func:`_held_since`.
    """
    from shopman.stockman.models import Batch, Quant

    expiries = {
        (sku, ref): expiry
        for sku, ref, expiry in Batch.objects.filter(sku__in=materials, expiry_date__isnull=False).values_list(
            "sku", "ref", "expiry_date"
        )
    }
    today = timezone.localdate()
    out = []
    for quant in Quant.objects.filter(sku__in=materials, target_date__isnull=True, _quantity__gt=0):
        until = expiries.get((quant.sku, quant.batch))
        days = materials[quant.sku].shelf_life_days
        if until is None and days is not None:
            until = _held_since(quant) + timedelta(days=days)
        if until is not None and until < today:
            out.append((quant, until))
    return sorted(out, key=lambda row: (row[1], materials[row[0].sku].name, row[0].pk))


def _held_since(quant) -> date:
    """O dia da última entrada do saldo sem validade de lote.

    A sobra de contagem não renova o que já estava ali: só vale como entrada se o saldo era zero.
    """
    from shopman.stockman.models import Move

    since, balance = quant.created_at, Decimal("0")
    moves = Move.objects.filter(quant=quant).order_by("timestamp", "pk").values_list("delta", "timestamp", "kind", "reason")
    for delta, when, kind, reason in moves:
        counted = kind == Move.Kind.ADJUST and reason.startswith("Ajuste: ")
        if delta > 0 and (balance <= 0 or not counted):
            since = when
        balance += delta
    return timezone.localdate(since)


def count_metadata(quant, quantity: Decimal) -> dict:
    """O que a falta guarda além do movimento: a fornada do lote e o custo congelado da parte que saiu.

    ``cost_q`` é ``None`` sem custo congelado, ou quando o lote não diz uma fornada só.
    """
    from shopman.craftsman.models import WorkOrder
    from shopman.stockman.models import Move

    from shopman.shop.adapters.cost import SNAPSHOT_KEY

    refs: set[str] = set()
    if quant.batch:
        reasons = Move.objects.filter(quant__sku=quant.sku, quant__batch=quant.batch, delta__gt=0)
        refs = {
            found.group("ref")
            for reason in reasons.values_list("reason", flat=True).distinct()
            if (found := _LOT_ORIGIN.match(reason))
        }
    work_order = WorkOrder.objects.filter(ref=next(iter(refs))).first() if len(refs) == 1 else None
    total_q = ((work_order.meta or {}).get(SNAPSHOT_KEY) or {}).get("total_q") if work_order else None
    cost_q = None
    if total_q is not None and work_order.finished:
        cost_q = int((Decimal(total_q) * quantity / work_order.finished).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return {"source": COUNT_SOURCE, "work_order_ref": work_order.ref if work_order else "", "cost_q": cost_q}
