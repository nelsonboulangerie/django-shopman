"""O que um lote tira do estoque: a massa registrada primeiro, a ficha dela no que faltar.

A conta única de abrir, fechar, abrir embalagem e consumir (DEV-2026-1667). A primeira volta
é a ficha congelada no lote, na BRUTA e sem opcionais, a base do REQUIREMENT do Core. O insumo
feito aqui (``in_house_material_skus``) sai do saldo que a ficha pode consumir; o que faltar
vira os insumos da ficha vigente dele, em cadeia. Vendável ou comprado em falta e ficha em
ciclo ficam com o próprio nome: é isso que a guarda recusa.

O lote da massa em aberto, com data até hoje, conta como massa, como já contava. No registrado
depois de o pão fechar, a Produção pergunta se é a mesma massa: é a marca ``from_preparos`` que diz.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from django.utils import timezone

_GRAIN = Decimal("0.001")


@dataclass
class Need:
    """Um insumo do lote. ``preparos``: quanto dele entrou pela ficha de cada um, em toda a cadeia."""

    sku: str
    unit: str
    quantity: Decimal = Decimal(0)
    net_quantity: Decimal = Decimal(0)
    #: Preparo que sai do saldo registrado: já foi medido, a guarda não o mede de novo.
    in_stock: bool = False
    #: A casa não compra nem conta (a água): não falta e o consumo não a tira.
    uncounted: bool = False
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
    if not any(need.preparos or need.uncounted for need in needs):
        return None
    return [
        {"item_ref": n.sku, "quantity": n.quantity, "unit": n.unit, "meta": n.meta()} for n in needs if not n.uncounted
    ]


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
                item["input_sku"],
                item.get("unit", "un"),
                # Sem a bruta o Core recusa a baixa; aqui a líquida só não esconde a falta.
                Decimal(str(item.get("gross_quantity") or item["quantity"])) * coefficient,
                Decimal(str(item["quantity"])) * coefficient,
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
    quants = _consumable_quants(sku).order_by("pk")
    return sum((max(q.available, Decimal(0)) for q in (quants.select_for_update(of=("self",)) if lock else quants)), Decimal(0))


def _consumable_quants(sku: str):
    """De onde a fornada tira ``sku`` hoje: a régua do consumo do Core, que o orquestrador não importa de ``contrib``.

    Lote vencido não conta, e a vitrine só com ``CONSUME_FROM_SALEABLE_POSITIONS``.
    """
    from shopman.craftsman.conf import get_setting
    from shopman.stockman.models import Batch
    from shopman.stockman.services.queries import StockQueries

    expired = Batch.objects.filter(sku=sku, expiry_date__lt=timezone.localdate())
    quants = StockQueries.list_quants(sku, include_future=False).exclude(batch__in=expired.values("ref"))
    return quants if get_setting("CONSUME_FROM_SALEABLE_POSITIONS") else quants.exclude(position__is_saleable=True)


def work_order_needs(work_order, *, quantity=None, lock: bool = False) -> list[Need]:
    """O que o lote tira do estoque agora. ``lock`` segura o saldo dos preparos até o commit."""
    return _needs(_formula_lines(work_order, quantity), lock=lock)


def dough_needs(sku: str, quantity: Decimal, unit: str) -> list[Need]:
    """O que ``quantity`` de um preparo tira do estoque, fora de um lote: ele mesmo e, no que faltar, a ficha dele."""
    return _needs([_Line(sku, unit, quantity, quantity)], lock=True)


def preparos_of(work_order) -> list[tuple[str, str, Decimal]]:
    """``(sku, unidade, quantidade bruta)`` do que a ficha do lote usa e a casa faz."""
    from shopman.shop.services.receiving_position import in_house_material_skus

    lines = _formula_lines(work_order, None)
    made_here = in_house_material_skus({line.sku for line in lines})
    return [(line.sku, line.unit, line.gross) for line in lines if line.sku in made_here]


def take(need: Need, *, reason: str, metadata: dict, user=None) -> Decimal:
    """Tira ``need`` do estoque na ordem do consumo, fora do fechamento de um lote; devolve o que faltou."""
    from shopman.stockman.models import Move
    from shopman.stockman.services.movements import StockMovements

    from shopman.shop.services.made_to_order import in_consumption_order

    missing = Decimal(0) if need.uncounted else need.quantity
    for quant in in_consumption_order(need.sku, _consumable_quants(need.sku)):
        amount = min(missing, quant.available)
        if amount > 0:
            StockMovements.issue(
                quantity=amount, quant=quant, user=user, reason=reason, kind=Move.Kind.MAKE, metadata=metadata,
            )
            missing -= amount
    return missing


def _needs(pending: list[_Line], *, lock: bool) -> list[Need]:
    from shopman.craftsman.models import Recipe

    from shopman.shop.services.receiving_position import in_house_material_skus, uncounted_material_skus

    recipes: dict[str, object] = {}
    left: dict[str, Decimal] = {}
    seen: set[str] = set()
    uncounted: set[str] = set()
    needs: dict[tuple[str, str], Need] = {}

    def add(line: _Line, gross: Decimal, net: Decimal, *, in_stock: bool = False) -> None:
        need = needs.setdefault((line.sku, line.unit), Need(line.sku, line.unit, in_stock=in_stock, uncounted=line.sku in uncounted))
        need.quantity += gross
        need.net_quantity += net
        need.in_stock = need.in_stock and in_stock
        for preparo in line.path:
            need.preparos[preparo] = need.preparos.get(preparo, Decimal(0)) + gross

    while pending:
        unread = {line.sku for line in pending} - seen
        seen |= unread
        uncounted |= uncounted_material_skus(unread)
        preparos = in_house_material_skus(unread) - uncounted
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
                taken, missing = line.gross, Decimal(0)
            if taken > 0:
                left[line.sku] = max(left[line.sku] - taken, Decimal(0))
                add(line, taken, taken * line.net / line.gross, in_stock=True)
            if missing:
                following += _recipe_lines(recipe, missing, (*line.path, line.sku))
        pending = following

    for need in needs.values():
        need.quantity, need.net_quantity = need.quantity.quantize(_GRAIN), need.net_quantity.quantize(_GRAIN)
    return [need for need in needs.values() if need.quantity > 0]
