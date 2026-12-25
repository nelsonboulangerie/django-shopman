"""O insumo feito aqui parado no estoque: qual é, quando vence e quanto custou.

A massa que sobra vence no depósito e a ficha não a usa mais. Quem dá baixa é a Contagem do
Compras (``backstage/services/purchase_count.py``) e o fechamento do dia, só do vencido
(``backstage/services/closing.py``). As duas saem por :func:`take_out`, marcadas com
:data:`COUNT_SOURCE`, e o B.I. da Produção as lê dali. Aqui moram também as perguntas que
as pontas fazem (#5904).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

#: ``Move.metadata["source"]`` da baixa do insumo feito aqui, na Contagem ou no fechamento.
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
            until = timezone.localdate(_held_since(quant)) + timedelta(days=days)
        if until is not None and until < today:
            out.append((quant, until))
    return sorted(out, key=lambda row: (row[1], materials[row[0].sku].name, row[0].pk))


def _held_since(quant, before: int | None = None) -> datetime:
    """Quando entrou o mais novo do saldo sem validade de lote.

    Mudar de lugar não renova: a entrada por transferência traz a data de onde saiu. A sobra
    de contagem também não: só vale como entrada se o saldo era zero.
    """
    from shopman.stockman.models import Move

    since, balance = quant.created_at, Decimal("0")
    moves = Move.objects.filter(quant=quant).order_by("pk")
    for move in moves.filter(pk__lt=before) if before else moves:
        entered = move.timestamp
        if move.delta > 0 and move.kind == Move.Kind.TRANSFER:
            origin = Move.objects.filter(
                kind=Move.Kind.TRANSFER, delta=-move.delta, quant__sku=quant.sku, quant__batch=quant.batch, pk__lt=move.pk,
            ).select_related("quant").order_by("-pk").first()
            entered = _held_since(origin.quant, origin.pk) if origin else entered
        counted = move.kind == Move.Kind.ADJUST and move.reason.startswith("Ajuste: ")
        if move.delta > 0 and balance <= 0:
            since = entered
        elif move.delta > 0 and not counted:
            since = max(since, entered)
        balance += move.delta
    return since


def take_out(quant, quantity: Decimal, *, expired: bool, reason: str, user) -> None:
    """Tira do estoque o insumo feito aqui: perda se venceu, diferença de contagem se ainda valia."""
    from shopman.stockman import Move, stock

    kind = Move.Kind.WASTE if expired else Move.Kind.ADJUST
    stock.issue(quantity, quant, user=user, reason=reason, kind=kind, metadata=count_metadata(quant, quantity))


def count_metadata(quant, quantity: Decimal) -> dict:
    """O que a falta guarda além do movimento: a fornada do lote e o custo congelado da parte que saiu.

    ``cost_q`` é ``None`` sem custo congelado, quando o lote não diz uma fornada só, ou na massa
    velha tirada de uma fornada que se conta em peça: não há como ratear peça em grama.
    """
    from shopman.craftsman.models import WorkOrder
    from shopman.stockman.models import Batch
    from shopman.utils import units

    from shopman.shop.adapters.cost import SNAPSHOT_KEY

    lot = Batch.objects.filter(ref=quant.batch).first() if quant.batch else None
    source = (lot.metadata or {}).get("source_work_order_ref") if lot else None
    refs = {source} if source else _lot_work_orders(quant)
    work_order = WorkOrder.objects.select_related("recipe").filter(ref=next(iter(refs))).first() if len(refs) == 1 else None
    total_q = ((work_order.meta or {}).get(SNAPSHOT_KEY) or {}).get("total_q") if work_order else None
    if source and work_order:
        try:
            quantity = units.convert(quantity, "g", work_order.recipe._declared_output_unit())
        except units.UnitError:
            total_q = None
    cost_q = None
    if total_q is not None and work_order.finished:
        cost_q = int((Decimal(total_q) * quantity / work_order.finished).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return {"source": COUNT_SOURCE, "work_order_ref": work_order.ref if work_order else "", "cost_q": cost_q}


def lot_on_hand(work_order) -> Decimal:
    """O que ainda há em estoque da fornada ``work_order``, em qualquer posição. Saldo sem lote conta como dela."""
    from shopman.stockman.models import Quant

    quants = Quant.objects.filter(sku=work_order.output_sku, target_date__isnull=True, _quantity__gt=0)
    return sum((q.quantity for q in quants if not q.batch or work_order.ref in _lot_work_orders(q)), Decimal("0"))


def _lot_work_orders(quant) -> set[str]:
    """As fornadas que puseram o lote no estoque, pelo motivo da entrada."""
    from shopman.stockman.models import Move

    if not quant.batch:
        return set()
    entries = Move.objects.filter(quant__sku=quant.sku, quant__batch=quant.batch, delta__gt=0)
    found = (_LOT_ORIGIN.match(reason) for reason in entries.values_list("reason", flat=True).distinct())
    return {match.group("ref") for match in found if match}
