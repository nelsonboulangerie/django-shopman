"""Contagem de insumos — write-side da aba Contagem do Compras.

Traduz a contagem física do dono em ajustes do ledger do Stockman, sempre pelo
caminho canônico (``stock.adjust``/``stock.receive``), nunca escrevendo no
Quant. Cada divergência exige motivo e sai como ``Move kind=adjust`` com o
usuário que contou — a trilha de auditoria é o próprio ledger.

O insumo feito aqui (``in_house_stock``) se conta junto. A falta dele leva no movimento a
fornada e o custo congelado, e o que sai do vencido é perda (``kind=waste``); o B.I. da
Produção separa as duas.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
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
from shopman.shop.services.in_house_stock import (
    InHouseMaterial,
    expired_stock,
    in_house_materials,
    take_out,
    tell_expired,
)
from shopman.shop.services.made_to_order import in_consumption_order
from shopman.shop.services.receiving_position import receiving_position

logger = logging.getLogger(__name__)



@dataclass(frozen=True)
class ResolvedCountLine:
    material: Any
    counted: Decimal
    reason: str
    #: O insumo feito aqui; ``None`` no comprado.
    in_house: InHouseMaterial | None = None


def submit_count(payload: dict[str, Any], *, user) -> tuple[PurchaseCountProjection, str, bool, list[str], bool]:
    """Aplica a contagem física: divergência vira ajuste no Stockman.

    O terceiro valor diz se sobrou saldo em lote vencido num insumo contado: a
    mensagem o descreve, e a tela a segura até a pessoa resolver ou fechar. O
    quarto diz, por insumo em falta, quanto baixou e de qual saldo. O quinto, se o
    vencido que sobrou tem comprado no meio, que se acerta em Receber.
    """
    lines = _resolve_lines(payload)
    adjusted = 0
    taken: list[str] = []
    with transaction.atomic():
        # Todos de uma vez e na mesma ordem: duas contagens juntas esperam, nunca se travam.
        for sku in sorted(line.material.sku for line in lines):
            _lock_sku(sku)
        for line in lines:
            out = _apply_count(line, user=user)
            if out is not None:
                adjusted += 1
            if out:
                taken.append(out)
    if any(line.in_house for line in lines):
        tell_expired()
    if adjusted:
        plural = "s" if adjusted > 1 else ""
        message = f"Contagem registrada: {adjusted} ajuste{plural} lançado{plural} no estoque."
    else:
        message = "Contagem registrada sem divergência. Nenhum ajuste foi necessário."
    expired, to_receive = _expired_notice(lines)
    if expired:
        message = f"{message} {expired}"
    return build_purchase_count(), message, bool(expired), taken, to_receive


def _on_hand(sku: str):
    """O saldo físico: a fornada planejada para hoje ainda não é coisa que se conte."""
    from shopman.stockman import stock

    return stock.list_quants(sku, include_future=False).filter(target_date__isnull=True)


def _expired_lots(sku: str) -> dict[str, date]:
    """Os lotes vencidos do SKU e o vencimento de cada um, pela régua da venda e da produção."""
    from shopman.stockman.models import Batch

    return dict(
        Batch.objects.filter(sku=sku, expiry_date__lt=timezone.localdate()).values_list("ref", "expiry_date")
    )


def _qty(qty: Decimal, unit: str) -> str:
    text = f"{qty:,.3f}".rstrip("0").rstrip(".")
    return join_qty(text.translate(str.maketrans(",.", ".,")), unit)


def _reserved(quants: list, unit: str) -> str:
    """Quanto dos ``quants`` está em reserva e para quem; "" quando nada está."""
    from shopman.stockman.models import Hold

    holds = list(Hold.objects.filter(quant__in=quants).active())
    if not holds:
        return ""
    owners = set()
    for hold in holds:
        kind, _, ref = str((hold.metadata or {}).get("reference") or "").partition(":")
        owners.add(f"o pedido {ref}" if kind == "order" and ref else "produção ou sacola aberta")
    return f"{_qty(sum(hold.quantity for hold in holds), unit)} em reserva para {', '.join(sorted(owners))}"


def _expired_notice(lines: list[ResolvedCountLine]) -> tuple[str, bool]:
    """O saldo contado que ficou vencido e como tirá-lo dali ("" quando não há), e se há comprado nele."""

    parts, bought = [], []
    for line in lines:
        quants = list(_on_hand(line.material.sku))
        spoiled = _spoiled(line, quants)
        quants = [quant for quant in quants if quant.pk in spoiled]
        if quants:
            bought.append(line.in_house is None)
            qty = _qty(sum(quant.quantity for quant in quants), line.material.unit)
            since = min(since for _, since in spoiled.values())
            reserved = _reserved(quants, line.material.unit)
            parts.append(
                f"{line.material.name}, {qty}, vencido desde {since:%d/%m/%Y}"
                + (f" ({reserved}: só sai depois de concluir ou cancelar a reserva)" if reserved else "")
            )
    if not parts:
        return "", False
    notice = f"Ficou saldo vencido: {'; '.join(parts)}. Se jogou fora, conte de novo só o que está na validade."
    if any(bought):
        subject = "está" if all(bought) else "o insumo comprado está"
        notice += f" Se {subject} em uso e ainda vale, lance a compra em Receber e conte de novo."
    return notice, any(bought)


def _resolve_lines(payload: dict[str, Any]) -> list[ResolvedCountLine]:
    Material = apps.get_model("buyman", "Material")
    raw_lines = payload.get("counts")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise PurchaseError("Informe ao menos um insumo contado.", code="count_empty", field="counts")

    in_house = in_house_materials()
    system = system_qty_map(list({*Material.objects.values_list("sku", flat=True), *in_house}))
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
        material = in_house.get(sku) or Material.objects.filter(sku=sku).first()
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
        resolved.append(ResolvedCountLine(material=material, counted=counted, reason=reason, in_house=in_house.get(sku)))
    return resolved


def _lock_sku(sku: str) -> None:
    """Põe em fila quem conta o mesmo SKU, inclusive com o estoque zerado (a abertura).

    Sem saldo não havia linha a travar, e dois envios juntos liam zero e somavam os dois.
    O SKU que nunca teve saldo ganha aqui o seu, em zero: contar zero também diz ao Stockman
    que ele tem controle. Sem isso, o contado em zero seguia à venda sem limite.
    """
    from shopman.stockman.models import Quant

    physical = Quant.objects.filter(sku=sku, target_date__isnull=True).order_by("pk")
    if not physical.exists():
        Quant.objects.get_or_create(sku=sku, position=receiving_position(sku), target_date=None, batch="")
    list(physical.select_for_update().values_list("pk", flat=True))


def _apply_count(line: ResolvedCountLine, *, user) -> str | None:
    """Leva o saldo do SKU ao contado. ``None`` sem ajuste; na falta, o texto do que baixou; na sobra, ""."""
    from shopman.stockman import Move, stock

    sku = line.material.sku
    quants = list(
        # Lido depois da trava: a mesma contagem lançada duas vezes juntas não vale por duas.
        _on_hand(sku).order_by("created_at", "pk").select_for_update()
    )
    system = sum((quant.quantity for quant in quants), Decimal("0"))
    delta = line.counted - system
    if delta == 0:
        return None
    # O saldo pode ter mudado entre carregar a tela e confirmar: a divergência
    # real é a de agora, e ela continua exigindo motivo.
    if not line.reason:
        raise PurchaseError(
            f"Divergência em {line.material.name} exige um motivo.",
            code="count_reason_required",
            field="reason",
        )

    taken = ""
    if delta > 0:
        # Sobra encontrada entra no quant mais novo que ainda vale: no vencido a
        # venda e a produção não a tiram. Sem quant que valha, nasce onde o
        # recebimento a poria — pelo papel do SKU, kind=ADJUST.
        target = _newest_usable(line, quants)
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
        taken = _take_shortage(line, quants, -delta, user=user)

    logger.info(
        "purchase.count_adjusted",
        extra={"sku": sku, "system": str(system), "counted": str(line.counted), "delta": str(delta)},
    )
    return taken


def _take_shortage(line: ResolvedCountLine, quants: list, missing: Decimal, *, user) -> str:
    """Baixa a falta: o vencido primeiro, depois na ordem da baixa normal. Diz quanto saiu de cada saldo.

    O reservado não sai (``stock.issue`` recusa). Falta que não cabe no vencido livre,
    com vencido reservado, não é lançada: baixar do que vale deixaria o vencido para trás.
    """
    from shopman.stockman import stock

    sku, unit = line.material.sku, line.material.unit
    spoiled = _spoiled(line, quants)
    ordered = in_consumption_order(sku, _on_hand(sku)).select_related("position")
    expired = sorted((quant for quant in ordered if quant.pk in spoiled), key=lambda quant: spoiled[quant.pk][0])
    trapped = any(quant.held > 0 for quant in expired)
    good = [] if trapped else [quant for quant in ordered if quant.pk not in spoiled]
    origins: dict[str, Decimal] = {}
    for quant in expired + good:
        take = min(missing, max(quant.available, Decimal("0")))
        if take <= 0:
            continue
        reason = f"Ajuste: {line.reason}"
        if line.in_house:
            take_out(quant, take, expired=quant.pk in spoiled, reason=reason, user=user)
        else:
            stock.issue(take, quant, user=user, reason=reason)
        missing -= take
        rank, day = spoiled.get(quant.pk, (2, quant._batch_expiry))
        if day is None:
            origin = f"sem data de validade, no estoque desde {timezone.localdate(quant.created_at):%d/%m/%Y}"
        else:
            origin = f"{('do lote vencido', 'vencido', 'do lote que vence')[rank]} em {day:%d/%m/%Y}"
        origin += f" ({quant.position.name})" if quant.position else ""
        origins[origin] = origins.get(origin, Decimal("0")) + take
    if missing > 0:
        raise PurchaseError(
            f"{line.material.name} tem {_reserved(quants, unit)}, e a contagem não tira o reservado. "
            "Confira o que contou. Se falta mesmo, conclua ou cancele o pedido ou a produção que reservou e conte "
            "de novo. Nada foi lançado.",
            code="count_reserved",
            field="countedQty",
        )
    return f"{line.material.name}: {'; '.join(f'{_qty(qty, unit)} {origin}' for origin, qty in origins.items())}"


def _spoiled(line: ResolvedCountLine, quants: list) -> dict[int, tuple[int, date]]:
    """Os quants vencidos, por ``pk``, e desde quando: 0 pela data do lote, 1 pela idade no cadastro."""
    from shopman.stockman.shelflife import is_valid_for_date, shelf_life_days_for

    sku = line.material.sku
    if line.in_house:
        return {quant.pk: (0 if quant.batch else 1, until) for quant, until in expired_stock({sku: line.in_house})}
    expired = _expired_lots(sku)
    shelf_life = SimpleNamespace(shelf_life_days=shelf_life_days_for(sku))
    today = timezone.localdate()
    return {
        quant.pk: (0, expired[quant.batch])
        if quant.batch in expired
        else (1, (quant.target_date or timezone.localdate(quant.created_at)) + timedelta(days=shelf_life.shelf_life_days or 0))
        for quant in quants
        if quant.batch in expired or not is_valid_for_date(quant, shelf_life, today)
    }


def _newest_usable(line: ResolvedCountLine, quants: list):
    """O quant mais novo que não venceu, nem pelo lote nem pela idade; ``None`` se todos venceram."""
    spoiled = _spoiled(line, quants)
    return next((quant for quant in reversed(quants) if quant.pk not in spoiled), None)


#: O parser da quantidade digitada mora em `services.purchase` — a contagem e o
#: estoque mínimo leem o mesmo teclado, e duas cópias divergiriam em silêncio.
_parse_qty = parse_qty_input
