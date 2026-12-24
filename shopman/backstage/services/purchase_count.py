"""Contagem de insumos — write-side da aba Contagem do Compras.

Traduz a contagem física do dono em ajustes do ledger do Stockman, sempre pelo
caminho canônico (``stock.adjust``/``stock.receive``), nunca escrevendo no
Quant. Cada divergência exige motivo e sai como ``Move kind=adjust`` com o
usuário que contou — a trilha de auditoria é o próprio ledger.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from django.apps import apps
from django.db import transaction
from django.utils import timezone

from shopman.backstage.presentation.quantity import join_qty
from shopman.backstage.projections.purchase_count import (
    PurchaseCountProjection,
    build_purchase_count,
    system_qty_map,
)
from shopman.backstage.services.purchase import (
    PurchaseError,
    parse_qty_input,
)
from shopman.shop.services.receiving_position import receiving_position

logger = logging.getLogger(__name__)



@dataclass(frozen=True)
class ResolvedCountLine:
    material: Any
    counted: Decimal
    reason: str


def submit_count(payload: dict[str, Any], *, user) -> tuple[PurchaseCountProjection, str, bool]:
    """Aplica a contagem física: divergência vira ajuste no Stockman.

    O terceiro valor diz se sobrou saldo em lote vencido num insumo contado: a
    mensagem o descreve, e a tela a segura até a pessoa resolver ou fechar.
    """
    lines = _resolve_lines(payload)
    adjusted = 0
    with transaction.atomic():
        for line in lines:
            if _apply_count(line, user=user):
                adjusted += 1
    if adjusted:
        plural = "s" if adjusted > 1 else ""
        message = f"Contagem registrada: {adjusted} ajuste{plural} lançado{plural} no estoque."
    else:
        message = "Contagem registrada sem divergência. Nenhum ajuste foi necessário."
    expired = _expired_notice(lines)
    if expired:
        message = f"{message} {expired}"
    return build_purchase_count(), message, bool(expired)


def _expired_lots(sku: str) -> dict[str, date]:
    """Os lotes vencidos do SKU e o vencimento de cada um, pela régua da venda e da produção."""
    from shopman.stockman.models import Batch

    return dict(
        Batch.objects.filter(sku=sku, expiry_date__lt=timezone.localdate()).values_list("ref", "expiry_date")
    )


def _expired_notice(lines: list[ResolvedCountLine]) -> str:
    """O saldo contado que ficou em lote vencido, e como tirá-lo dali; "" quando não há."""
    from shopman.stockman import stock

    parts = []
    for line in lines:
        lots = _expired_lots(line.material.sku)
        held = [
            (quant.quantity, lots[quant.batch])
            for quant in stock.list_quants(line.material.sku, include_future=False).filter(batch__in=lots)
        ]
        if held:
            qty = f"{sum(qty for qty, _ in held):,.3f}".rstrip("0").rstrip(".")
            qty = qty.translate(str.maketrans(",.", ".,"))
            since = min(expiry for _, expiry in held)
            parts.append(f"{line.material.name}, {join_qty(qty, line.material.unit)}, vencido desde {since:%d/%m/%Y}")
    if not parts:
        return ""
    return (
        f"Ficou saldo em lote vencido, que a venda e a produção não usam: {'; '.join(parts)}. "
        "Se jogou fora, conte de novo só o que está na validade. "
        "Se está em uso e ainda vale, lance a compra em Receber e conte de novo."
    )


def _resolve_lines(payload: dict[str, Any]) -> list[ResolvedCountLine]:
    Material = apps.get_model("buyman", "Material")
    raw_lines = payload.get("counts")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise PurchaseError("Informe ao menos um insumo contado.", code="count_empty", field="counts")

    system = system_qty_map(list(Material.objects.values_list("sku", flat=True)))
    resolved: list[ResolvedCountLine] = []
    seen: set[str] = set()
    for entry in raw_lines:
        entry = entry if isinstance(entry, dict) else {}
        sku = str(entry.get("materialSku") or entry.get("material_sku") or "").strip()
        if not sku:
            raise PurchaseError("Linha de contagem sem insumo.", code="count_material_required", field="materialSku")
        if sku in seen:
            raise PurchaseError(
                f"O insumo {sku} aparece duas vezes na contagem.",
                code="count_material_duplicated",
                field="materialSku",
            )
        seen.add(sku)
        material = Material.objects.filter(sku=sku).first()
        if material is None:
            raise PurchaseError(
                f"Insumo {sku} não existe na base de Compras.",
                code="count_material_not_found",
                field="materialSku",
                status_code=404,
            )
        counted = _parse_qty(entry.get("countedQty", entry.get("counted_qty")))
        if counted is None:
            raise PurchaseError(
                f"Quantidade contada inválida para {material.name}.",
                code="count_qty_invalid",
                field="countedQty",
            )
        reason = str(entry.get("reason") or "").strip()
        if counted != system.get(sku, Decimal("0")) and not reason:
            raise PurchaseError(
                f"Divergência em {material.name} exige um motivo.",
                code="count_reason_required",
                field="reason",
            )
        resolved.append(ResolvedCountLine(material=material, counted=counted, reason=reason))
    return resolved


def _apply_count(line: ResolvedCountLine, *, user) -> bool:
    """Leva o saldo do SKU ao contado. Retorna True quando lançou ajuste."""
    from shopman.stockman import Move, stock

    sku = line.material.sku
    quants = list(
        stock.list_quants(sku, include_future=False).order_by("created_at", "pk")
    )
    system = sum((quant.quantity for quant in quants), Decimal("0"))
    delta = line.counted - system
    if delta == 0:
        return False
    # O saldo pode ter mudado entre carregar a tela e confirmar: a divergência
    # real é a de agora, e ela continua exigindo motivo.
    if not line.reason:
        raise PurchaseError(
            f"Divergência em {line.material.name} exige um motivo.",
            code="count_reason_required",
            field="reason",
        )

    if delta > 0:
        # Sobra encontrada entra no quant mais novo que ainda vale: no vencido a
        # venda e a produção não a tiram. Sem quant que valha, nasce onde o
        # recebimento a poria — pelo papel do SKU, kind=ADJUST.
        target = _newest_usable(sku, quants)
        if target is not None:
            stock.adjust(target, target.quantity + delta, line.reason, user=user)
        else:
            stock.receive(
                quantity=delta,
                sku=sku,
                position=receiving_position(sku),
                user=user,
                reason=f"Ajuste: {line.reason}",
                kind=Move.Kind.ADJUST,
            )
    else:
        # Falta some do estoque mais antigo primeiro (consumo é FIFO, a quebra
        # também): zera quant a quant até cobrir a diferença.
        remaining = -delta
        for quant in quants:
            if remaining <= 0:
                break
            take = min(quant.quantity, remaining)
            stock.adjust(quant, quant.quantity - take, line.reason, user=user)
            remaining -= take

    logger.info(
        "purchase.count_adjusted",
        extra={"sku": sku, "system": str(system), "counted": str(line.counted), "delta": str(delta)},
    )
    return True


def _newest_usable(sku: str, quants: list):
    """O quant mais novo que não venceu, nem pelo lote nem pela idade do saldo; ``None`` se todos venceram."""
    from shopman.stockman.shelflife import is_valid_for_date, shelf_life_days_for

    expired = _expired_lots(sku)
    shelf_life = SimpleNamespace(shelf_life_days=shelf_life_days_for(sku))
    today = timezone.localdate()
    usable = (q for q in reversed(quants) if q.batch not in expired and is_valid_for_date(q, shelf_life, today))
    return next(usable, None)


#: O parser da quantidade digitada mora em `services.purchase` — a contagem e o
#: estoque mínimo leem o mesmo teclado, e duas cópias divergiriam em silêncio.
_parse_qty = parse_qty_input
