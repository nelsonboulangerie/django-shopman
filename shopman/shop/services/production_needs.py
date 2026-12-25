"""O que um lote tira do estoque: a massa registrada primeiro, a ficha dela no que faltar.

A conta única de abrir, fechar, abrir embalagem e consumir (DEV-2026-1667). A primeira volta
é a ficha congelada no lote, na BRUTA e sem opcionais, a base do REQUIREMENT do Core. O insumo
feito aqui (``in_house_material_skus``) sai do saldo que a ficha pode consumir; o que faltar
vira os insumos da ficha vigente dele, em cadeia. Vendável ou comprado em falta e ficha em
ciclo ficam com o próprio nome: é isso que a guarda recusa.

O lote da massa em aberto, com data até hoje, conta como massa, como a guarda e o consumo do
Core já contavam. O lote registrado depois de o pão fechar tira os insumos outra vez: quem
diz é :func:`tell_ingredients_already_out`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

_GRAIN = Decimal("0.001")
_ZERO = Decimal("0")


@dataclass
class Need:
    """Um insumo do lote. ``preparos``: quanto dele entrou pela ficha de cada um, em toda a cadeia."""

    sku: str
    unit: str
    quantity: Decimal = _ZERO
    net_quantity: Decimal = _ZERO
    #: Preparo que sai do saldo registrado: já foi medido, a guarda não o mede de novo.
    in_stock: bool = False
    preparos: dict[str, Decimal] = field(default_factory=dict)

    def meta(self) -> dict:
        """O carimbo da linha CONSUMPTION: o aproveitamento, como o Core grava, e a origem."""
        meta: dict = {}
        if self.net_quantity < self.quantity:
            factor = (self.net_quantity / self.quantity).quantize(Decimal("0.0001"))
            meta = {"net_quantity": str(self.net_quantity), "usable_factor": str(factor), "approximate": True}
        if self.preparos:
            meta["from_preparos"] = {sku: str(amount.quantize(_GRAIN)) for sku, amount in self.preparos.items()}
        return meta


def consumed(needs: list[Need]) -> list[dict] | None:
    """O ``consumed`` do Core; ``None`` (a ficha do lote, como sempre) se nada se desdobrou."""
    if not any(need.preparos for need in needs):
        return None
    return [{"item_ref": n.sku, "quantity": n.quantity, "unit": n.unit, "meta": n.meta()} for n in needs]


@dataclass(frozen=True)
class _Line:
    sku: str
    unit: str
    gross: Decimal
    net: Decimal
    path: tuple[str, ...] = ()
    fixed: bool = False


def _formula_lines(work_order, quantity) -> list[_Line]:
    snapshot = (work_order.meta or {}).get("_recipe_snapshot")
    started = quantity if quantity is not None else (work_order.started_qty or work_order.quantity)
    if snapshot:
        coefficient = Decimal(str(started)) / Decimal(str(snapshot["batch_size"]))
        return [
            _Line(
                sku=item["input_sku"],
                unit=item.get("unit", "un"),
                # Sem a bruta o Core recusa a baixa; aqui a líquida só não esconde a falta.
                gross=Decimal(str(item.get("gross_quantity") or item["quantity"])) * coefficient,
                net=Decimal(str(item["quantity"])) * coefficient,
                fixed=bool((item.get("meta") or {}).get("batch_ref")),
            )
            for item in snapshot.get("items") or []
        ]
    return _recipe_lines(work_order.recipe, Decimal(str(started)), ())


def _recipe_lines(recipe, quantity: Decimal, path: tuple[str, ...]) -> list[_Line]:
    coefficient = quantity / recipe.batch_size
    return [
        _Line(item.input_sku, item.unit, item.gross_quantity * coefficient, item.quantity * coefficient, path)
        for item in sorted(recipe.items.all(), key=lambda item: item.sort_order)
        if not item.is_optional
    ]


def _registered(sku: str, *, lock: bool) -> Decimal:
    """O saldo livre do preparo que a ficha consome: o físico e o lote em aberto até hoje."""
    from shopman.craftsman.contrib.stockman.handlers import consumable_quants

    quants = consumable_quants(sku).filter(Q(target_date__isnull=True) | Q(target_date__lte=timezone.localdate()))
    return sum((max(q.available, _ZERO) for q in (quants.select_for_update(of=("self",)) if lock else quants)), _ZERO)


def work_order_needs(work_order, *, quantity=None, lock: bool = False) -> list[Need]:
    """O que o lote tira do estoque agora. ``lock`` segura o saldo dos preparos até o commit.

    As leituras são por nível da ficha e por preparo, nunca por insumo.
    """
    from shopman.craftsman.models import Recipe

    from shopman.shop.services.receiving_position import in_house_material_skus

    pending = _formula_lines(work_order, quantity)
    recipes: dict[str, object] = {}
    left: dict[str, Decimal] = {}
    seen: set[str] = set()
    needs: dict[tuple[str, str], Need] = {}

    def add(line: _Line, gross: Decimal, net: Decimal, *, in_stock: bool = False) -> None:
        need = needs.setdefault((line.sku, line.unit), Need(line.sku, line.unit, in_stock=in_stock))
        need.quantity += gross
        need.net_quantity += net
        need.in_stock = need.in_stock and in_stock
        for preparo in line.path:
            need.preparos[preparo] = need.preparos.get(preparo, _ZERO) + gross

    while pending:
        unread = {line.sku for line in pending} - seen
        if unread:
            seen |= unread
            preparos = in_house_material_skus(unread)
            if preparos:
                rows = Recipe.objects.filter(output_sku__in=preparos, is_active=True).prefetch_related("items")
                recipes.update({recipe.output_sku: recipe for recipe in rows})
                left.update({sku: _registered(sku, lock=lock) for sku in sorted(preparos)})
        following: list[_Line] = []
        for line in pending:
            recipe = recipes.get(line.sku)
            opens = recipe is not None and any(not item.is_optional for item in recipe.items.all())
            if line.fixed or not opens or line.sku in line.path:
                add(line, line.gross, line.net)
                continue
            taken = min(left[line.sku], line.gross)
            missing = line.gross - taken
            if missing < _GRAIN / 2:
                taken, missing = line.gross, _ZERO
            if taken > 0:
                left[line.sku] = max(left[line.sku] - taken, _ZERO)
                add(line, taken, taken * line.net / line.gross, in_stock=True)
            if missing:
                following += _recipe_lines(recipe, missing, (*line.path, line.sku))
        pending = following

    for need in needs.values():
        need.quantity = need.quantity.quantize(_GRAIN)
        need.net_quantity = need.net_quantity.quantize(_GRAIN)
    return [need for need in needs.values() if need.quantity > 0]


def tell_ingredients_already_out(work_order, *, finished: bool = False) -> None:
    """Avisa que os insumos deste preparo saíram pela ficha num lote fechado até um dia antes de ele existir.

    A data-alvo não conta: a massa se registra na manhã seguinte ou para amanhã. Nunca levanta.
    """
    from shopman.craftsman.models import WorkOrder, WorkOrderItem

    from shopman.shop.services.observability import create_operator_alert

    try:
        with transaction.atomic():
            lots = WorkOrder.objects.filter(
                finished_at__range=(work_order.created_at - timedelta(days=1), work_order.created_at),
                items__kind=WorkOrderItem.Kind.CONSUMPTION, items__meta__from_preparos__has_key=work_order.output_sku,
            )
            refs = ", ".join(sorted(set(lots.values_list("ref", flat=True))))
            if not refs:
                return
            name = work_order.recipe.name
            message = f"Os insumos de {name} já tinham saído do estoque pela ficha ({refs}). " + (
                f"O lote {work_order.ref} tirou os insumos outra vez. Se é a mesma massa, sobra no estoque: conte os "
                f"insumos e {name}. Se é outra, está certo. O aviso fecha com a contagem deles."
                if finished
                else f"Se o lote {work_order.ref} é a mesma massa, cancele-o antes de finalizar. Se é outra, siga."
            )
            settle_ingredients_already_out(work_order)
            create_operator_alert(
                type="stock_discrepancy", severity="warning", message=message, order_ref=work_order.ref,
                dedupe_key=f"ingredients_already_out:{work_order.ref}:{'fechado' if finished else 'aberto'}",
            )
    except Exception:
        logger.exception("production_needs.already_out_alert_failed", extra={"work_order": work_order.ref})


def settle_ingredients_already_out(work_order) -> None:
    """O lote foi cancelado, ou o aviso de abertura deu lugar ao de fechamento."""
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve_matching(
        "stock_discrepancy", message_contains=f"ingredients_already_out:{work_order.ref}:aberto",
        order_ref=work_order.ref, actor="system:production-lifecycle",
    )
