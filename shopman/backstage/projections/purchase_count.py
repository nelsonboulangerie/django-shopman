"""PurchaseCountProjection — read model da Contagem de insumos (aba Base do Compras).

A posição por insumo aqui é a soma CRUA do ledger (Σ quants físicos), não o
``available`` do board: a contagem física enxerga lote vencido na prateleira e
não desconta hold, e o ajuste do Stockman calcula o delta contra essa mesma
quantidade — se a tela mostrasse ``available``, a diferença exibida não bateria
com o Move lançado.

O insumo feito aqui (a massa, o creme) não tem cadastro de compra e entra quando tem saldo:
é por esta contagem que a sobra dele sai do estoque (#5904).

O insumo marcado como "a casa não compra nem conta" fica fora da lista, com ou sem saldo e
também quando é feito aqui.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

from django.apps import apps
from django.db.models import Sum

from shopman.shop.services.in_house_stock import in_house_materials
from shopman.shop.services.receiving_position import is_uncounted

logger = logging.getLogger(__name__)

MADE_HERE_CATEGORY = "Feito na casa"


@dataclass(frozen=True)
class CountItemProjection:
    sku: str
    name: str
    unit: str
    category: str
    isActive: bool
    systemQty: float


@dataclass(frozen=True)
class PurchaseCountProjection:
    items: tuple[CountItemProjection, ...]


def build_purchase_count() -> PurchaseCountProjection:
    Material = apps.get_model("buyman", "Material")
    materials = list(Material.objects.all().order_by("name"))
    made_here = in_house_materials()
    uncounted = {material.sku for material in materials if is_uncounted(material)}
    materials = [material for material in materials if material.sku not in uncounted]
    made_here = {sku: item for sku, item in made_here.items() if sku not in uncounted}
    system = system_qty_map(list({*(material.sku for material in materials), *made_here}))
    bought = {material.sku for material in materials if material.is_active}
    items = sorted(
        [
            CountItemProjection(
                sku=material.sku,
                name=material.name,
                unit=material.unit,
                category=_category(material),
                isActive=bool(material.is_active),
                systemQty=_number(system.get(material.sku, Decimal("0"))),
            )
            for material in materials
            # Inativo sem saldo não se conta; inativo COM saldo ainda ocupa prateleira.
            if (material.is_active or system.get(material.sku)) and material.sku not in made_here
        ] + [
            CountItemProjection(
                sku=item.sku,
                name=item.name,
                unit=item.unit,
                category=MADE_HERE_CATEGORY,
                isActive=item.is_active,
                systemQty=_number(system.get(item.sku, Decimal("0"))),
            )
            for item in made_here.values()
            if system.get(item.sku) or item.sku in bought
        ],
        key=lambda item: (item.category, item.name),
    )
    return PurchaseCountProjection(items=tuple(items))


def system_qty_map(skus: list[str]) -> dict[str, Decimal]:
    """Σ(quants físicos) por SKU — planejamento fica de fora, inclusive a fornada de hoje."""
    if not skus:
        return {}
    from shopman.stockman import stock

    rows = (
        stock.list_quants(include_future=False)
        .filter(sku__in=skus, target_date__isnull=True)
        .values("sku")
        .annotate(total=Sum("_quantity"))
    )
    return {row["sku"]: row["total"] or Decimal("0") for row in rows}


def _category(material) -> str:
    metadata = dict(getattr(material, "metadata", None) or {})
    nested = metadata.get("purchase")
    meta = {**metadata, **nested} if isinstance(nested, dict) else metadata
    value = meta.get("category")
    return str(value).strip() if value not in (None, "") else "Insumos"


def _number(value: Decimal) -> float:
    return float(value)
