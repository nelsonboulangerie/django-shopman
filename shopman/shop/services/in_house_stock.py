"""O insumo feito aqui parado no estoque: qual é, quando vence e quanto custou.

A massa que sobra vence no depósito e a ficha não a usa mais. Quem dá baixa é a Contagem do
Compras (``backstage/services/purchase_count.py``) e o fechamento do dia, só do vencido
(``backstage/services/closing.py``). As duas saem por :func:`take_out`, marcadas com
:data:`COUNT_SOURCE`, e o B.I. da Produção as lê dali. Aqui moram também as perguntas que
as pontas fazem, e o aviso de que há vencido parado (#5904).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

#: ``Move.metadata["source"]`` da baixa do insumo feito aqui, na Contagem ou no fechamento.
COUNT_SOURCE = "in_house_count"
EXPIRED_ALERT = "in_house_stock_expired"
#: O começo do motivo da perda que o fechamento baixa. O resto é o dia fechado; o movimento guarda a hora do toque.
CLOSING_EXPIRED, CLOSING_NONCONFORMING = _CLOSING = ("perda_vencido:", "perda_nao_conformidade:")
#: Toda perda baixada por um fechamento, de qualquer dia.
CLOSING_LOSS = Q(reason__startswith=CLOSING_EXPIRED) | Q(reason__startswith=CLOSING_NONCONFORMING)
_ALERT_KEYS = re.compile(r"Dedupe: in_house_expired:(?P<keys>[^\n]*):fim")
_ALERT_NAMES = 5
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


def expired_stock(materials: dict[str, InHouseMaterial], day: date | None = None) -> list[tuple]:
    """``(saldo físico, último dia em que valia)`` do que venceu em ``day`` (hoje, sem ele), do mais antigo ao mais novo.

    Vale a validade do lote. Saldo sem ela vence pela validade da ficha, contada de :func:`_held_since`.
    """
    from shopman.stockman.models import Batch, Quant

    expiries = {
        (sku, ref): expiry
        for sku, ref, expiry in Batch.objects.filter(sku__in=materials, expiry_date__isnull=False).values_list(
            "sku", "ref", "expiry_date"
        )
    }
    day = day or timezone.localdate()
    out = []
    for quant in Quant.objects.filter(sku__in=materials, target_date__isnull=True, _quantity__gt=0):
        until = expiries.get((quant.sku, quant.batch))
        days = materials[quant.sku].shelf_life_days
        if until is None and days is not None:
            until = timezone.localdate(_held_since(quant)) + timedelta(days=days)
        if until is not None and until < day:
            out.append((quant, until))
    return sorted(out, key=lambda row: (row[1], materials[row[0].sku].name, row[0].pk))


def expired_off_shelf(materials: dict[str, InHouseMaterial], day: date | None = None) -> list[tuple]:
    """O vencido fora da vitrine, que o fechamento do dia pergunta à parte. O da vitrine sai na contagem dela."""
    return [row for row in expired_stock(materials, day) if not (row[0].position and row[0].position.is_saleable)]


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


def loss_day(reason: str) -> date | None:
    """O dia que o fechamento baixou; ``None`` se a baixa não é de fechamento."""
    prefix = next((p for p in _CLOSING if reason.startswith(p)), None)
    return date.fromisoformat(reason.removeprefix(prefix)) if prefix else None


def losses_of(first: date, last: date) -> Q:
    """As perdas dos fechamentos de ``first`` a ``last``, baixadas a qualquer hora."""
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    return Q(reason__in=[f"{prefix}{day}" for prefix in _CLOSING for day in days])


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


def _lot_work_orders(quant) -> set[str]:
    """As fornadas que puseram o lote no estoque, pelo motivo da entrada."""
    from shopman.stockman.models import Move

    if not quant.batch:
        return set()
    entries = Move.objects.filter(quant__sku=quant.sku, quant__batch=quant.batch, delta__gt=0)
    found = (_LOT_ORIGIN.match(reason) for reason in entries.values_list("reason", flat=True).distinct())
    return {match.group("ref") for match in found if match}


def tell_expired() -> None:
    """Um aviso aberto para quem fecha o dia, com o insumo da casa que venceu fora da vitrine. Nunca levanta.

    Venceu outro: o aviso volta à tela de quem já o viu. Não há mais nenhum: ele se fecha.
    """
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    try:
        with transaction.atomic():
            message, keys = _expired_message()
            rows = alert_adapter.open_rows(EXPIRED_ALERT)
            if not keys:
                for pk, _ref, _text in rows:
                    alert_adapter.resolve_pk(pk, actor="sistema: sem insumo da casa vencido")
                return
            marker = f"in_house_expired:{','.join(sorted(keys))}:fim"
            text = f"{message}\n\nDedupe: {marker}"
            if not rows:
                create_operator_alert(type=EXPIRED_ALERT, severity="warning", message=message, dedupe_key=marker)
            elif rows[0][2] != text:
                seen = _ALERT_KEYS.search(rows[0][2])
                known = set(seen.group("keys").split(",")) if seen else set()
                alert_adapter.revise(rows[0][0], message=text, reopen=bool(keys - known))
    except Exception:
        logger.exception("in_house_stock.expired_alert_failed")


def _expired_message() -> tuple[str, set[str]]:
    """O texto, por insumo e dia, e as chaves. A chave é o lote, não o lugar: mudar de posição não é fato novo.

    Saldo sem lote se identifica pelo dia em que venceu.
    """
    materials = in_house_materials()
    totals: dict[tuple[str, date], Decimal] = {}
    keys = set()
    for quant, until in expired_off_shelf(materials):
        totals[quant.sku, until] = totals.get((quant.sku, until), Decimal("0")) + quant.quantity
        keys.add(f"{quant.sku}@{until:%Y%m%d}#{quant.batch}")
    parts = [
        f"{materials[sku].name}, {_amount(total, materials[sku].unit)}, valia até {day:%d/%m/%Y}"
        for (sku, day), total in list(totals.items())[:_ALERT_NAMES]
    ]
    if len(totals) > _ALERT_NAMES:
        parts.append(f"e mais {len(totals) - _ALERT_NAMES}")
    return (
        f"Insumo da casa vencido no estoque: {'; '.join(parts)}. "
        "No fechamento do dia, informe quanto foi para o lixo. "
        "O aviso fecha sozinho quando o vencido sair do estoque."
    ), keys


def _amount(quantity: Decimal, unit: str) -> str:
    text = f"{quantity:,.3f}".rstrip("0").rstrip(".")
    return f"{text.translate(str.maketrans(',.', '.,'))} {unit}"
