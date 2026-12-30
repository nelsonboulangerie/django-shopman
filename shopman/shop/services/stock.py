"""
Stock orchestration service.

Core: StockService (holds), CatalogService (expand bundles)
Adapter: get_adapter("stock") → stock

The order lifecycle is:

  cart-add → services.availability.reserve(session_key)        [creates PENDING hold]
  checkout → CommitService creates Order with session_key
  commit (in-transaction, non-external channels) →
             lifecycle.secure_stock → hold(order, require_all=True)
             [adopts session holds; shortfall irrecuperável DESFAZ o commit]
  on_commit → services.stock.hold(order)                       [idempotente: no-op se o
             gate já reservou; external channels reservam aqui, best-effort]
  on_paid/on_accepted → services.stock.fulfill(order)          [PENDING→CONFIRMED→FULFILLED]
  cancel   → services.stock.release(order)                     [release adopted holds]

`hold(order)` ADOPTS session holds **by quantity, not by SKU-first**: multiple
session holds for the same SKU are summed up to meet the ordered qty, and a
fresh hold is created via the adapter for any unmet remainder. This is the
fix for the sangria where a stepper that created two holds of qty=2 each
ended up adopting only one of them.
"""

from __future__ import annotations

import hashlib
import logging
import re
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from shopman.shop.adapters import get_adapter
from shopman.shop.policies import order_date_before_batch as batch_gate
from shopman.shop.protocols import ReserveRefusal
from shopman.shop.services import lead_time as lead_time_service
from shopman.shop.services.order_helpers import get_commitment_date, is_test_order

logger = logging.getLogger(__name__)


def untracked_hold_entry(sku: str) -> dict:
    """Persist the canonical marker for a SKU without a Stockman ledger."""
    return {
        "sku": sku,
        "hold_id": None,
        "qty": 0,
        "is_tracked": False,
    }


def is_untracked_hold_entry(entry: dict) -> bool:
    """Return whether a ``hold_ids`` entry uses the canonical untracked marker."""
    return entry.get("is_tracked") is False


def hold_pks(entries) -> list[int]:
    """PKs das reservas de ``order.data["hold_ids"]``, só no formato canônico.

    Cada entrada é ``{sku, hold_id: "hold:N", qty}`` ou o marcador de SKU sem
    ledger (:func:`untracked_hold_entry`, que não tem reserva). Qualquer outra
    forma (lista de ids, ``hold_id`` sem prefixo) não é dado que este sistema
    grava: falha gritando, em vez de ler zero reservas em silêncio.
    """
    pks: list[int] = []
    for entry in entries or ():
        if not isinstance(entry, dict):
            raise ValueError(f"hold_ids fora do formato canônico: {entry!r}")
        if is_untracked_hold_entry(entry):
            continue
        raw = entry.get("hold_id")
        prefix, sep, number = str(raw or "").partition(":")
        if prefix != "hold" or not sep or not number.isdigit():
            raise ValueError(f"hold_id fora do formato canônico: {raw!r}")
        pks.append(int(number))
    return pks


#: O aviso à Produção: encomenda que registrou demanda acima do plano da data (#2559).
DEMAND_OVER_PLAN_ALERT = "order_demand_over_plan"


def held_supply_by_sku(order) -> dict[str, dict[str, Decimal]]:
    """Por SKU, quanto da reserva do pedido tem lastro e quanto é demanda sem fornada.

    ``backed``: reserva presa a um saldo (vitrine ou fornada planejada da data).
    ``demand``: reserva sem saldo (``quant=None``), o "registra a demanda" da
    encomenda para uma data sem plano que cubra. É a diferença que a decisão de
    disponibilidade e o aviso à Produção precisam enxergar.
    """
    hold_ids = [
        entry.get("hold_id")
        for entry in (order.data or {}).get("hold_ids") or ()
        if isinstance(entry, dict) and entry.get("hold_id")
    ]
    if not hold_ids:
        return {}
    # Pela porta do estoque, como o resto deste módulo: o formato do id é dela.
    backing = get_adapter("stock").hold_backing(hold_ids)
    supply: dict[str, dict[str, Decimal]] = {}
    for info in (backing or {}).values():
        if not isinstance(info, dict):
            continue
        bucket = supply.setdefault(info["sku"], {"backed": Decimal("0"), "demand": Decimal("0")})
        bucket["backed" if info["backed"] else "demand"] += Decimal(str(info["quantity"]))
    return supply


def _free_supply_on(order, skus, target) -> dict[str, Decimal]:
    """O que a data ainda tem livre por SKU (vitrine + fornada planejada), já sem
    as reservas, este pedido incluído. Só é perguntado quando há demanda."""
    if not skus:
        return {}
    from shopman.shop.services import availability

    try:
        answers = availability.decide_many(
            [(sku, Decimal("1")) for sku in skus],
            channel_ref=getattr(order, "channel_ref", None),
            target_date=target,
        )
    except Exception:
        logger.warning("stock.free_supply_on: decide_many failed order=%s", order.ref, exc_info=True)
        return {}
    free: dict[str, Decimal] = {}
    for sku, answer in zip(skus, answers, strict=True):
        raw = answer.get("available_qty")
        free[sku] = max(Decimal("0"), Decimal(str(raw))) if raw is not None else Decimal("0")
    return free


def availability_decisions_from_holds(order) -> list[dict]:
    """A decisão de disponibilidade que o pedido realmente teve, item a item.

    O canal sem portão de estoque no commit (PDV, marketplace pago) gravava
    ``available_qty`` igual ao pedido, sempre: a encomenda PDV-261116-K16 saiu
    com ``available_qty 200`` para 200 baguetes contra um plano de 22 (#2559).
    Aqui o disponível vem das reservas: o que tem lastro é ``available_qty``; o
    que é demanda sem fornada aparece em ``demand_qty`` e no ``reason_code``.
    """
    supply = held_supply_by_sku(order)
    target = get_commitment_date(order)
    free = _free_supply_on(order, [sku for sku, held in supply.items() if held["demand"] > 0], target)
    decisions = []
    for item in (getattr(order, "snapshot", None) or {}).get("items", []):
        sku = item.get("sku")
        requested = Decimal(str(item.get("qty") or 0))
        held = supply.get(sku)
        if held is None:
            # Sem reserva rastreada (SKU sem ledger, item de serviço): nada a
            # medir; vale o pedido, como antes.
            available, demand = requested, Decimal("0")
        else:
            demand = held["demand"]
            # O que a data tinha para este pedido: o que a reserva prendeu mais o
            # que ainda está livre no plano (a demanda não se ancora sozinha).
            available = min(requested, held["backed"] + free.get(sku, Decimal("0")))
        decisions.append({
            "approved": True,
            "sku": sku,
            "requested_qty": item.get("qty"),
            "available_qty": float(available),
            "demand_qty": float(demand),
            "reason_code": "demand_over_plan" if demand > 0 else None,
            "is_paused": False,
            "is_planned": demand > 0,
            "target_date": target.isoformat() if target else None,
            "failed_sku": None,
            "source": "stock.hold",
        })
    return decisions


def alert_demand_over_plan(order) -> int:
    """Avisa a Produção da encomenda que passou do plano da data. Devolve quantos avisos.

    A reserva sem fornada só aparecia para quem abrisse o planejamento: o pedido
    fechava, a cliente recebia a confirmação com "200x Baguette de Tradition" e
    ninguém na Produção ficava sabendo (#2559). Um aviso por pedido e item, ao
    público ``production``, com o pedido, a data e os dois números.
    """
    from shopman.shop.services.observability import create_operator_alert

    target = get_commitment_date(order)
    if target is None or target <= timezone.localdate():
        # Venda de hoje acima do saldo é o ``stock_hold_gap`` do balcão.
        return 0
    supply = held_supply_by_sku(order)
    over = [sku for sku, held in supply.items() if held["demand"] > 0]
    if not over:
        return 0
    free = _free_supply_on(order, over, target)
    created = 0
    day = target.strftime("%d/%m")
    for item in (getattr(order, "snapshot", None) or {}).get("items", []):
        sku = item.get("sku")
        held = supply.get(sku)
        if not held or held["demand"] <= 0:
            continue
        name = str(item.get("name") or sku)
        requested = Decimal(str(item.get("qty") or 0))
        covered = min(requested, held["backed"] + free.get(sku, Decimal("0")))
        missing = max(Decimal("0"), requested - covered)
        alert = create_operator_alert(
            type=DEMAND_OVER_PLAN_ALERT,
            severity="warning",
            message=(
                f"Encomenda {order.ref}: {_qty_text(requested)} {name} para {day}, e o plano da "
                f"data cobre {_qty_text(covered)}. Planeje mais {_qty_text(missing)} para {day} "
                "ou combine outra data com o cliente."
            ),
            order_ref=order.ref,
            dedupe_key=f"{name} para {day}",
            debounce_minutes=24 * 60,
            sku=sku,
        )
        if alert is not None:
            created += 1
    return created


def _qty_text(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(value.quantize(Decimal("1")))
    return format(value.normalize(), "f").replace(".", ",")


def plan_backing_on(skus, day, *, channel_ref: str | None = None) -> dict[str, dict[str, Decimal]]:
    """O lastro de cada SKU numa data de ENCOMENDA: o lote planejado e o que dele está sem encomenda.

    ``planned_qty`` é o lote planejado para a data; ``unclaimed_qty``, o que desse
    lote ainda não está preso a outra encomenda (nunca maior que o planejado). A
    régua é só o plano DA DATA: a sobra de hoje e a vitrine não lastreiam
    encomenda (dono, 18/11/2026: "não oferecemos pães de um dia para o outro!").
    SKU sem lote planejado na data fica de fora (data sem plano, WP-E3).

    É o que o PDV mostra na linha da encomenda e o que decide se a encomenda
    passa do plano (WP-E2, D-041). Hoje não é encomenda: devolve vazio.
    ``channel_ref`` não recorta: o plano da data é da casa, não do canal.
    """
    wanted = [sku for sku in dict.fromkeys(skus or ()) if sku]
    if day is None or day <= timezone.localdate() or not wanted:
        return {}
    backing: dict[str, dict[str, Decimal]] = {}
    for sku, info in get_adapter("stock").planned_on_date(wanted, day).items():
        planned = info["planned_qty"]
        if planned <= 0:
            continue
        unclaimed = min(planned, max(Decimal("0"), planned - info["held_qty"]))
        backing[sku] = {"planned_qty": planned, "unclaimed_qty": unclaimed}
    return backing


def closed_on(skus, day) -> set[str]:
    """Os SKUs cujo lote de ``day`` (data FUTURA) já foi produzido, sem nenhum em aberto.

    O que o lote tem livre segue à venda para o dia dele, e a mais ninguém vende, nem o
    gerente (dono, 29/12/2026: "nem por remanejamento. As quantidades já estão
    consolidadas"). O livre é um só em toda porta (``adapters.stock.free_of_closed_lot``);
    a recusa é de ``beyond_closed_lots``. Hoje devolve vazio.
    """
    wanted = sorted({sku for sku in skus or () if sku})
    production = get_adapter("production")
    if day is None or day <= timezone.localdate() or not wanted or production is None:
        return set()
    finished = {sku for sku, _at in production.get_finished_work_orders_for_day(wanted, day)}
    return finished and finished - {sku for sku, _at in production.get_open_work_orders_for_day(sorted(finished), day)}


def open_bundles(lines) -> list[tuple[str, str, Decimal]]:
    """``[(sku, nome, quantidade)]`` com o combo aberto nos itens dele: quem tem lote é o item, não o combo."""
    wanted = [(sku, str(name or sku), Decimal(str(qty))) for sku, name, qty in lines if sku and qty]
    bundles = get_adapter("catalog").bulk_bundle_skus([sku for sku, _name, _qty in wanted])
    return [
        (part["sku"], str(part.get("name") or name), Decimal(str(part["qty"])))
        for sku, name, qty in wanted
        for part in (_expand_if_bundle(sku, qty) if sku in bundles else [{"sku": sku, "qty": qty}])
    ]


def beyond_closed_lots(lines, day, *, channel_ref: str | None = None, before=(), lock: bool = False) -> list[dict]:
    """O que ``[(sku, nome, quantidade)]`` pede além do que o lote já produzido de ``day`` tem livre.

    ``before`` é o que o pedido já tinha, na mesma forma: isso ele não perde, e só o que
    cresce se compara com o livre. ``lock`` segura o saldo até o fim da transação de quem
    chama, para o livre medido aqui não sair por outro pedido antes da reserva.
    """
    had = _sum_by_sku(open_bundles(before))
    opened = open_bundles(lines)
    names = {sku: name for sku, name, _qty in reversed(opened)}
    more = {sku: qty - had.get(sku, Decimal("0")) for sku, qty in _sum_by_sku(opened).items()}
    closed = closed_on([sku for sku, qty in more.items() if qty > 0], day)
    if not closed:
        return []
    adapter = get_adapter("stock")
    free = {
        sku: max(adapter.free_of_closed_lot(sku, day=day, channel_ref=channel_ref, lock=lock)[0], Decimal("0"))
        for sku in sorted(closed)
    }
    return [
        {"sku": sku, "name": names[sku], "free_qty": free[sku], "has_some": sku in had}
        for sku, qty in more.items() if sku in closed and qty > free[sku]
    ]


def _sum_by_sku(lines) -> dict[str, Decimal]:
    total: dict[str, Decimal] = {}
    for sku, _name, qty in lines:
        total[sku] = total.get(sku, Decimal("0")) + qty
    return total


def closed_lot_message(beyond: list[dict], day) -> str:
    """A frase da recusa de ``beyond_closed_lots``, com quanto resta quando resta algo; vazio se nada passa."""
    if not beyond:
        return ""
    said = []
    for line in beyond:
        left = ""
        if line["free_qty"] > 0:
            verb = "resta" if line["free_qty"] <= 1 else "restam"
            besides = " além do que este pedido já tem" if line.get("has_some") else ""
            left = f" e {verb} {_qty_text(line['free_qty'])}{besides}"
        said.append(f"O lote de {line['name']} de {day:%d/%m} já foi produzido{left}.")
    way_out = "Diminua a quantidade ou combine" if any(line["free_qty"] > 0 for line in beyond) else "Combine"
    return " ".join([*said, f"{way_out} outra data."])


def _closed_lot_error(beyond: list[dict], day):
    from shopman.orderman.exceptions import ValidationError

    return ValidationError(ReserveRefusal.INSUFFICIENT_SUPPLY.value, closed_lot_message(beyond, day), {"lot_closed": True})


def refuse_closed_lots(items: list[dict], day, *, before: list[dict] | None = None, channel_ref: str | None = None) -> None:
    """Recusa o que passa do livre do lote já produzido. Para dentro da transação que vai reservar."""
    def lines(payload):
        return [(item["sku"], item.get("name"), item["qty"]) for item in payload or ()]

    beyond = beyond_closed_lots(lines(items), day, channel_ref=channel_ref, before=lines(before), lock=True)
    if beyond:
        raise _closed_lot_error(beyond, day)


def takes_closed_lot(order) -> bool:
    """O pedido leva algum item cujo lote da data dele já foi produzido (``closed_on``)?"""
    day = get_commitment_date(order)
    if day is None or day <= timezone.localdate():
        return False
    return bool(closed_on(_component_quantities(_items_to_hold(order)), day))


def with_closed_lots(readings: dict, day, *, channel_ref: str | None = None) -> dict:
    """As leituras do Stockman para ``day``, com o livre do lote já produzido no lugar do saldo.

    A leitura do Stockman soma tudo o que vale na data, inclusive o lote pronto do dia
    seguinte, e não vê o lote do item que só vale no dia em que sai. Quem devolve à sacola o
    que é dela (``session_room``) vem DEPOIS desta conta. ``without_plan``: a sacola não tem
    como prender o que falta, e quem reserva é o pedido.
    """
    # ``closed_lot`` responde uma vez por leitura: quem passa por aqui de novo não pergunta outra vez.
    asked = [sku for sku, info in readings.items() if info and not info.get("is_paused") and "closed_lot" not in info]
    counted = readings | {sku: {**readings[sku], "closed_lot": False} for sku in asked}
    for sku in sorted(closed_on(asked, day)):
        info = readings[sku]
        free, at_hand = get_adapter("stock").free_of_closed_lot(sku, day=day, channel_ref=channel_ref)
        left = max(free - Decimal(str(info.get("safety_margin") or 0)), Decimal("0"))
        counted[sku] = {
            **info,
            "availability_policy": "planned_ok", "is_tracked": True, "closed_lot": True,
            "without_plan": free > at_hand,
            "ready_physical": free + Decimal(str(info.get("held_ready") or 0)),
            "available": left, "total_available": left, "expected": left, "total_promisable": left,
            "planned": Decimal("0"),
            "breakdown": {"ready": free, "in_production": Decimal("0"), "planned": Decimal("0")},
        }
    return counted


def unplanned_on(skus, day) -> set[str]:
    """Os SKUs que a casa produz em lote e que ainda não têm lote planejado PARA ``day``.

    Encomenda para essa data vira pedido à Produção (WP-E3; D2 do dono, 16/11/2026):
    não é "sem saldo", porque ninguém planejou a data ainda. A reserva fica como
    demanda sem lote até o teto proposto (``proposed_ceiling_on``, #3687), a sugestão da Produção a conta (``committed``) e o aviso sai no
    fechamento (``alert_demand_over_plan``). Plano esgotado é outra coisa: a data tem
    lote planejado e ele acabou, e acima dele só o gerente libera (WP-E2).

    Revenda (sem ficha) e "Na hora" ficam de fora: a Produção não planeja lote deles,
    e o zero ali é falta de verdade. Hoje não é encomenda: vazio.
    """
    wanted = [sku for sku in dict.fromkeys(skus or ()) if sku]
    if day is None or day <= timezone.localdate() or not wanted:
        return set()
    production = get_adapter("production")
    if not production:
        return set()
    batch = production.get_batch_produced_skus(wanted)
    if not batch:
        return set()
    planned = plan_backing_on(sorted(batch), day)
    return {sku for sku in batch if sku not in planned} - closed_on(batch, day)


def over_plan_approved_skus(order, day) -> set[str]:
    """Os SKUs que o gerente liberou acima do plano de ``day`` NESTE pedido (D-041).

    O PDV grava a liberação em ``session.data["preorder_over_plan"]`` (``pos.
    build_session_ops``), e o commit a sela inteira em ``Order.snapshot["data"]``.
    Só vale a linha da mesma data: liberar 60 para segunda não libera terça.
    """
    if day is None:
        return set()
    sealed = ((getattr(order, "snapshot", None) or {}).get("data") or {}).get("preorder_over_plan")
    if not isinstance(sealed, dict) or not sealed.get("approved_by"):
        return set()
    return {
        str(line.get("sku") or "")
        for line in sealed.get("lines") or ()
        if isinstance(line, dict) and line.get("sku") and str(line.get("date") or "") == day.isoformat()
    }


def plan_locked_skus(order, skus, day) -> set[str]:
    """Os SKUs cuja encomenda para ``day`` não pode passar do plano da data.

    O plano é o teto da venda (dono, 28/11/2026: "o sistema de disponibilidade,
    que considera o planejado, deve travar"): com lote planejado para a data, o
    que passa dele não vira demanda sem lote, em canal nenhum. A única saída é a
    liberação do gerente no PDV (``over_plan_approved_skus``). Data SEM lote tem
    outra régua, o teto proposto (``proposed_ceiling_on``).
    """
    planned = plan_backing_on(list(skus or ()), day)
    if not planned:
        return set()
    return set(planned) - over_plan_approved_skus(order, day)


def _positive_decimal(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        # A capacidade gravada não se lê: a encomenda fica sem teto na data.
        logger.warning("stock.capacity_unreadable raw=%r", value)
        return None
    return number if number.is_finite() and number > 0 else None


def approved_limits(skus) -> dict[str, tuple[str, Decimal | None]]:
    """``{sku: (modo da ficha, limite por dia)}`` dos itens cujo limite alguém decidiu em "Limites por dia".

    A decisão é ``Recipe.meta.daily_limit_approved``, e capacidade em branco nela é "sem limite". Zero,
    ou número que não se lê, é zero: nunca vira "sem limite". Item sem decisão fica de fora:
    o ``capacity_per_day`` do cadastro é provisório e não manda sozinho.
    """
    from shopman.craftsman.models import Recipe

    return {
        sku: (mode, None if meta.get("capacity_per_day") in (None, "") else _positive_decimal(meta["capacity_per_day"]) or Decimal("0"))
        for sku, mode, meta in Recipe.objects.filter(is_active=True, output_sku__in=list(skus)).values_list(
            "output_sku", "production_mode", "meta",
        )
        if (meta or {}).get("daily_limit_approved") is True
    }


def proposed_ceiling_on(skus, day, *, readings: dict | None = None) -> dict[str, dict[str, Decimal]]:
    """O teto da encomenda para ``day`` dos SKUs ainda sem lote planejado na data.

    Dono, 28/11/2026 (#3687): "Vende até o teto proposto (nunca acima)". Quem diz
    é o SKU:

    - ``demand_ok`` segue livre (fica de fora daqui);
    - ``stock_only`` nunca aceita encomenda: teto zero;
    - ``planned_ok`` vende até o limite por dia aprovado (``approved_limits``), menos o
      que já está prometido para a data (dono, 29/12/2026: "sem planejamento,
      quantidades grandes são possiveis"). Enquanto ninguém aprovou o item, vale o
      lote que a Produção proporia: o menor entre a capacidade da ficha e a sugestão
      da data (``production.suggest_for``); sem sugestão, a capacidade; sem nenhum
      dos dois, zero.
    - "Na hora" não tem lote: com limite aprovado, vale o limite menos o prometido em
      qualquer data futura; sem aprovação, segue livre;
    - item aprovado "sem limite" fica de fora daqui, como o livre.

    A sugestão já soma o prometido (``basis["committed"]``), por isso o teto é
    "lote proposto menos prometido" e não "sugestão" solta: somar as duas vezes
    deixaria cada encomenda abrir espaço para a próxima até a capacidade.

    Aprovar acima é planejar o lote no Planejamento; com lote, vale o plano da
    data (``plan_locked_skus``). Dos feitos em lote, só os de ``unplanned_on``.
    ``readings``: as leituras do Stockman para a data, de quem já as fez.

    Devolve ``{sku: {"proposed_qty", "promised_qty", "ceiling_qty"}}``.
    """
    wanted = [sku for sku in dict.fromkeys(skus or ()) if sku]
    if day is None or day <= timezone.localdate() or not wanted:
        return {}
    from shopman.craftsman.models import ProductionMode, Recipe
    from shopman.stockman.services.availability import (
        _policy_promisable_qty,
        decision_from_availability,
        promise_for_sku,
    )

    from shopman.shop.adapters.demand import LedgerAwareDemandBackend

    limits = approved_limits(wanted)
    unplanned = unplanned_on(wanted, day)
    on_demand = {
        sku for sku, (mode, limit) in limits.items() if mode == ProductionMode.MADE_TO_ORDER and limit is not None
    }
    if not unplanned and not on_demand:
        return {}

    # A política é do Stockman (Constituição C5): ele diz quem tem teto finito
    # (``orderable_ceiling`` None é o ``demand_ok``, livre) e quanto de um lote
    # planejado a política promete (``stock_only`` não promete nada dele).
    known = readings or {}
    decisions = {
        sku: decision_from_availability(sku, Decimal("0"), known[sku], target_date=day) if known.get(sku)
        else promise_for_sku(sku, Decimal("0"), target_date=day)
        for sku in unplanned | on_demand
    }
    gated = sorted(sku for sku in unplanned if decisions[sku].orderable_ceiling is not None)
    gated += sorted(sku for sku in on_demand if _sells_planned(decisions[sku].availability_policy))
    if not gated:
        return {}
    promised_by_sku = LedgerAwareDemandBackend().committed_by_ref(gated, day)
    ceilings: dict[str, dict[str, Decimal]] = {}
    undecided = [sku for sku in gated if sku not in limits]
    capacity = {
        sku: _positive_decimal((meta or {}).get("capacity_per_day"))
        for sku, meta in Recipe.objects.filter(
            is_active=True, production_mode=ProductionMode.BATCH, output_sku__in=undecided,
        ).values_list("output_sku", "meta")
    }
    suggestion = _suggested_lots(undecided, day, recent=readings is not None) if undecided else {}
    for sku in gated:
        if sku in limits and limits[sku][1] is None and _sells_planned(decisions[sku].availability_policy):
            continue
        promised = promised_by_sku.get(sku, Decimal("0"))
        candidates = [limits[sku][1]] if sku in limits else [capacity.get(sku), suggestion.get(sku)]
        proposals = [qty for qty in candidates if qty is not None]
        proposed = _policy_promisable_qty(
            decisions[sku].availability_policy,
            available=Decimal("0"),
            expected=Decimal("0"),
            planned=min(proposals) if proposals else Decimal("0"),
        )
        ceilings[sku] = {
            "proposed_qty": proposed,
            "promised_qty": promised,
            "ceiling_qty": max(Decimal("0"), proposed - promised),
        }
    return ceilings


def _sells_planned(policy: str | None) -> bool:
    """A política do item promete o que ainda vai ser feito? Quem responde é o Stockman (C5)."""
    from shopman.stockman.services.availability import _policy_promisable_qty

    zero = Decimal("0")
    return _policy_promisable_qty(policy or "", available=zero, expected=zero, planned=Decimal("1")) > 0


def _suggested_lots(skus: list[str], day, *, recent: bool) -> dict[str, Decimal]:
    """O lote que a Produção sugere para ``day``, dos itens com amostra.

    ``recent``: a vitrine lê o cardápio inteiro a cada abertura, e a conta varre semanas de
    venda; ali serve a de até cinco minutos atrás. O pedido faz sempre a conta de agora.
    """
    from django.core.cache import cache

    from shopman.shop.services.production import suggest_for

    key = f"shop:suggested_lots:{day.isoformat()}:{hashlib.sha256('|'.join(sorted(skus)).encode()).hexdigest()[:16]}"
    found = cache.get(key) if recent else None
    if found is None:
        found = {
            line.recipe.output_sku: Decimal(str(line.quantity))
            for line in suggest_for(day, output_skus=skus)
            if int((line.basis or {}).get("sample_size") or 0) > 0
        }
        if recent:
            cache.set(key, found, 300)
    return found


def with_open_day(readings: dict, day, *, channel_ref: str | None = None) -> dict:
    """As leituras do Stockman para ``day``, com o que a casa aceita num dia ainda sem plano.

    O Stockman responde zero no dia que ninguém planejou, e o portão do pedido aceita até
    ``proposed_ceiling_on``: a vitrine e a sacola diziam "não tem" e o envio dizia "tem".
    Aqui a leitura passa a dizer o número do portão, marcada ``without_plan`` (não há lote
    a reservar na sacola: quem reserva é o pedido). Item que dura e já tem mais pronto do
    que isso segue com o que tem. Fica como veio o item pausado, sem ledger,
    já planejado, dentro da antecedência ou de canal que não aceita encomenda.
    """
    from shopman.craftsman.models import ProductionMode

    from shopman.shop.config import ChannelConfig

    if day is None or day <= timezone.localdate() or not readings:
        return readings
    readings = with_closed_lots(readings, day, channel_ref=channel_ref)
    if channel_ref and not ChannelConfig.for_channel(channel_ref).stock.preorder:
        return readings
    known = {
        sku: info for sku, info in readings.items() if info and info.get("is_tracked") and not info.get("is_paused")
    }
    limits = approved_limits(known)
    ceilings = proposed_ceiling_on(list(known), day, readings=known)
    unlimited = unplanned_on([sku for sku, (_mode, limit) in limits.items() if limit is None], day)
    opened = dict(readings)
    for sku in {*ceilings, *unlimited}:
        info = known[sku]
        if not _sells_planned(info.get("availability_policy")) or day < lead_time_service.earliest_allowed_date(sku, channel_ref):
            continue
        if sku in unlimited:
            opened[sku] = {**info, "availability_policy": "demand_ok", "without_plan": True}
            continue
        qty = ceilings[sku]["ceiling_qty"]
        on_demand = limits.get(sku, ("", None))[0] == ProductionMode.MADE_TO_ORDER
        total = qty if on_demand else max(qty, Decimal(str(info.get("total_promisable") or 0)))
        opened[sku] = {
            **info,
            # O limite aprovado é teto também do "Na hora", que o Stockman deixa livre.
            "availability_policy": "planned_ok",
            "planned": qty, "total_promisable": total, "is_planned": qty > 0, "without_plan": True,
            "breakdown": {**(info.get("breakdown") or {}), "planned": qty},
        }
    return opened


def beyond_suggestion(lines, day) -> bool:
    """O pedido é grande para a casa: leva mais do que ela já faria de algum item no dia sem plano?

    Dono, 29/12/2026: pedido grande pede remanejar a produção, e "geralmente falamos "sem
    horario", ou seja, avisamos assim que ficar pronto (dentro do expediente, claro)".
    ``lines``: ``[(sku, quantidade)]``, e o mesmo SKU soma, solto ou dentro de um combo. A
    régua é a sugestão do dia menos o já prometido, que ela conta. Item planejado, ou sem
    amostra de venda, não faz pedido grande.
    """
    from shopman.shop.adapters.demand import LedgerAwareDemandBackend

    if day is None or day <= timezone.localdate():
        return False
    asked = [{"sku": sku, "qty": qty} for sku, qty in lines or () if sku and qty]
    # Só combo se abre, e quem é combo se pergunta uma vez: a tela não paga consulta por item.
    combos = get_adapter("catalog").bulk_bundle_skus([line["sku"] for line in asked])
    wanted = _component_quantities([line for line in asked if line["sku"] in combos])
    for line in asked:
        if line["sku"] not in combos:
            wanted[line["sku"]] = wanted.get(line["sku"], Decimal("0")) + Decimal(str(line["qty"]))
    unplanned = sorted(unplanned_on(list(wanted), day))
    if not unplanned:
        return False
    suggested = _suggested_lots(unplanned, day, recent=True)
    promised = LedgerAwareDemandBackend().committed_by_ref(unplanned, day)
    return any(wanted[sku] > max(Decimal("0"), lot - promised.get(sku, Decimal("0"))) for sku, lot in suggested.items())


def over_proposed_ceiling(sku: str, qty, day) -> bool:
    """A encomenda de ``qty`` para ``day`` passa do teto proposto (data sem lote)?"""
    ceiling = proposed_ceiling_on([sku], day).get(sku)
    return ceiling is not None and Decimal(str(qty)) > ceiling["ceiling_qty"]


def over_on_demand_limit(sku: str, qty, day) -> bool:
    """A encomenda de um item "Na hora" passa do limite por dia aprovado?"""
    from shopman.craftsman.models import ProductionMode

    mode, limit = approved_limits([sku]).get(sku, ("", None))
    return mode == ProductionMode.MADE_TO_ORDER and limit is not None and over_proposed_ceiling(sku, qty, day)


def over_plan_lines(lines, day, *, channel_ref: str | None = None) -> list[dict]:
    """As linhas da encomenda que passam do plano da data, com os números.

    ``lines`` é ``[(sku, nome, quantidade)]``; o mesmo SKU em duas linhas soma.
    Passa do plano quando o pedido é maior que o que o lote da data ainda tem sem
    encomenda: duas encomendas de 20 contra 22 planejadas não passam as duas sem
    gerente. Encomenda acima do plano BLOQUEIA e só o gerente libera, vendo os
    números (D-041).
    """
    requested: dict[str, Decimal] = {}
    names: dict[str, str] = {}
    for sku, name, qty in lines:
        if not sku or qty is None:
            continue
        requested[sku] = requested.get(sku, Decimal("0")) + Decimal(str(qty))
        names.setdefault(sku, str(name or sku))
    backing = plan_backing_on(list(requested), day, channel_ref=channel_ref)
    over = []
    for sku, qty in requested.items():
        info = backing.get(sku)
        if info is None or qty <= info["unclaimed_qty"]:
            continue
        over.append({
            "sku": sku,
            "name": names[sku],
            "requested_qty": qty,
            "planned_qty": info["planned_qty"],
            "unclaimed_qty": info["unclaimed_qty"],
            "date": day.isoformat(),
        })
    return over


def _items_to_hold(order) -> list[dict]:
    """As linhas que a reserva cobre: as que VALEM agora.

    No commit é o snapshot (o pedido nunca foi alterado). Depois de uma edição
    (``order_composition``), o snapshot guarda o pedido como nasceu, e reservar
    por ele traria de volta o item que o cliente tirou: foi o que a remarcação
    fez, recusando por um produto que já não estava na encomenda (29/09/2026).
    """
    from shopman.shop.services import order_composition

    if order_composition.is_adjusted(order):
        return [order_composition.as_payload(item) for item in order_composition.effective_items(order)]
    return (order.snapshot or {}).get("items", [])


def hold(order, *, require_all: bool = False) -> None:
    """
    Reserve stock for all order items, expanding bundles.

    Strategy:
      1. Look up session holds tagged with order.session_key (created by
         services.availability.reserve at cart-add time), indexed per SKU as
         a FIFO list of `(hold_id, qty)` pairs.
      2. For each order component, consume holds from the bucket until the
         component's required qty is met (possibly adopting multiple holds).
      3. Create a fresh hold via the adapter for any unmet remainder (POS,
         marketplace, reorder, or partial session coverage).
      4. Release any session holds not consumed (e.g. items removed before
         checkout that weren't reconciled on the cart side).

    Saves the resulting hold_ids in order.data["hold_ids"]. SYNC.

    Idempotente: se ``order.data["hold_ids"]`` já existe, a fase já rodou (gate de
    commit em transação, re-dispatch de on_commit após falha parcial, comando de
    diagnóstico). Reexecutar sobrescreveria a chave e deixaria os holds da 1ª passada
    órfãos — dupla reserva até o backstop de 48h. A presença da chave (não seu valor)
    é o sinal de "já executou".

    ``require_all=True`` (gate de commit, ``lifecycle.secure_stock``): componente
    rastreado sem reserva possível levanta a recusa externa de falta de estoque
    em vez do caminho brando (alerta + continue). Chamado DENTRO da transação do
    ``CommitService._do_commit`` — a exceção desfaz o pedido inteiro, e é isso que
    impede o oversell: o ``select_for_update`` de Quant no Stockman serializa os
    commits concorrentes do mesmo SKU, e quem chega sem estoque falha ANTES do
    pedido existir.

    Dois gates de política de canal vivem aqui, no mesmo molde do
    recusa de falta de estoque (falha limpa no require_all: sem pedido, sem hold;
    alerta de operador no caminho brando):

    - ``unknown_sku``: SKU fora do CATÁLOGO em canal com
      ``stock.allow_untracked=False`` — typo de SKU não pode virar pedido sem
      reserva. Produto que existe no catálogo mas não é rastreado pelo
      Stockman segue passando como untracked.
    - ``lead_time``: registro de DEMANDA (encomenda para data sem fornada
      planejada) para data mais cedo que ``lead_time.earliest_allowed_date``.
      Encomenda com Quant planejado da data segue valendo (o hold ancora no
      plano e o gate nem dispara); venda imediata de estoque de hoje idem.

    E um gate da sacola, "um pedido, uma data": reserva da sessão presa a um
    Quant planejado de data POSTERIOR à data do pedido (o Kuro Pan de quarta
    num pedido para retirar hoje), de um item QUE ESTÁ no pedido, não é
    adotada. No ``require_all`` o pedido reserva de novo na data dele, sem
    registro de demanda: com saldo de verdade nessa data (fornada extra, pão
    pronto) o pedido vale e a reserva tardia é solta; sem saldo, recusa
    (``order_date_before_batch``, com o item e o dia da fornada). No caminho
    brando a reserva tardia só é solta. Reserva tardia de item que
    não está no pedido (sobra não reconciliada) só é solta no fim, como toda
    sobra. Sem sessão (PDV, iFood) o gate nem olha.

    O pedido para o DIA da fornada adota a reserva que a sacola já tem nesse
    lote: é a vaga do próprio cliente. Reservar de novo disputaria o lote com
    a reserva dele mesmo, e com a fornada cheia o pedido cairia em demanda sem
    lote enquanto a vaga era solta para o próximo.
    """
    # Pedido de teste de marketplace (homologação) não reserva: a reserva sai
    # do estoque de venda da padaria e pode derrubar o cliente real que compra
    # o mesmo pão no mesmo minuto. Sem hold aqui, o fulfill adiante também não
    # tem o que baixar.
    if is_test_order(order):
        logger.info("stock.hold: pedido de teste order=%s — reserva suprimida", order.ref)
        return

    if "hold_ids" in (order.data or {}):
        logger.info("stock.hold: skip (holds já criados) order=%s", order.ref)
        return

    items = _items_to_hold(order)
    if not items:
        return

    target_date = get_commitment_date(order)
    adopt_session_holds = target_date in (None, timezone.localdate())
    # Encomenda: pedido para data FUTURA não adota os holds da sacola que miram
    # a produção de HOJE: reserva na data-alvo, e quando não há plano para ela
    # o canal com preorder REGISTRA A DEMANDA (hold quant=None) em vez de
    # recusar. Os holds de hoje da sessão caem no leftover-release no fim desta
    # função. Produto pausado continua recusando (gate do Stockman). A exceção
    # é a reserva da sacola presa à fornada DA data do pedido: essa é adotada
    # (``batch_holds_by_sku`` abaixo).
    allow_demand = (
        not adopt_session_holds
        and target_date is not None
        and _channel_allows_preorder(order)
    )
    allow_untracked = _channel_allows_untracked(order)
    session_key = getattr(order, "session_key", None)
    session_holds_by_sku = _load_session_holds(session_key) if session_key else {}

    adapter = get_adapter("stock")

    # Um pedido, uma data: a reserva da sacola presa a uma fornada que só sai
    # DEPOIS da data do pedido não cobre esse pedido (Kuro Pan de quarta num
    # pedido para retirar hoje, beta 09/11). No gate de commit é recusa limpa,
    # com o item e a data; no caminho brando (pedido que já existe) a reserva
    # não é adotada e volta para a fornada dela.
    #
    # A fornada da sacola não é piso absoluto (dono, 10/11/2026): se a data do
    # pedido tem saldo de verdade (fornada extra planejada depois, pão pronto),
    # o pedido vale e a reserva MUDA para lá. Por isso o gate de commit não
    # recusa de saída: tira a reserva tardia do que pode ser adotado, reserva
    # de novo na data do pedido SEM registro de demanda, e só recusa (com o
    # item e o dia da fornada) se essa reserva não couber. A reserva tardia é
    # solta no fim, quando o pedido já tem a dele; se o commit falhar, a
    # transação a devolve.
    too_late: list = []
    late_skus: set[str] = set()
    late_ids: set[str] = set()
    order_day = target_date or timezone.localdate()
    if session_key:
        too_late = batch_gate.late_holds_of_order(session_key, order_day, items)
        if too_late:
            late_ids = {hold_id for hold_id, _sku, _batch_date in too_late}
            for sku_key, pairs in list(session_holds_by_sku.items()):
                session_holds_by_sku[sku_key] = [pair for pair in pairs if pair[0] not in late_ids]
            if require_all:
                late_skus = {sku for _hold_id, sku, _batch_date in too_late}
            else:
                adapter.release_holds(sorted(late_ids))
                late_ids = set()
    # O que o pedido pode adotar da sacola. Pedido de hoje: tudo o que sobrou
    # acima. Encomenda: só a reserva presa à fornada do dia do pedido (a vaga
    # que a fila já guardou para esse cliente); o resto segue para a sobra.
    if adopt_session_holds:
        adoptable_by_sku = session_holds_by_sku
    else:
        batch_ids = _session_holds_on_batch(session_key, target_date) if session_key else set()
        adoptable_by_sku = {
            sku_key: [pair for pair in pairs if pair[0] in batch_ids]
            for sku_key, pairs in session_holds_by_sku.items()
        }
        session_holds_by_sku = {
            sku_key: [pair for pair in pairs if pair[0] not in batch_ids]
            for sku_key, pairs in session_holds_by_sku.items()
        }
    hold_ids: list[dict] = []
    # Só a venda já consumada fora (``payment.timing == "external"``: balcão,
    # marketplace pago) e só para hoje: encomenda não tirou pão de ninguém.
    cede_cart_holds = (
        not require_all
        and adopt_session_holds
        and _sale_consummated_outside(order)
    )
    ceded_holds: list[dict] = []
    hold_gaps: list[dict] = []

    # Prior availability decisions (from _check_availability at on_commit).
    # Keyed by item SKU. Empty for channels that skip the availability gate (e.g. POS).
    prior_decisions = {
        d["sku"]: d
        for d in (order.data or {}).get("availability_decision", {}).get("decisions", [])
        if d.get("sku")
    }

    channel_ref = getattr(order, "channel_ref", None)
    components_by_item, sellability = _sellability_reads_for_hold(
        items, adapter, channel_ref, need_sellability=require_all,
    )

    # Lote da data já produzido: o pedido leva o que está livre nele, e no portão o resto não vira demanda.
    closed = closed_on(
        [comp["sku"] for components in components_by_item for comp in components or ()], target_date,
    )
    baked = _session_holds_on_batch(session_key, target_date, baked=True) if closed and session_key else set()
    for comp_sku in sorted(closed):
        if require_all:
            # Trava na mesma ordem de toda porta (``beyond_closed_lots``), antes da primeira reserva.
            adapter.free_of_closed_lot(comp_sku, day=target_date, channel_ref=channel_ref, lock=True)
        # A vaga que a sacola tinha no lote que saiu menor não é pão: solta-se, e a conta diz o que há.
        waiting = adoptable_by_sku.get(comp_sku, [])
        adoptable_by_sku[comp_sku] = [pair for pair in waiting if pair[0] in baked]
        session_holds_by_sku.setdefault(comp_sku, []).extend(pair for pair in waiting if pair[0] not in baked)

    for item, components in zip(items, components_by_item, strict=True):
        if components is None:
            continue
        sku = item["sku"]
        qty = Decimal(str(item["qty"]))

        # Existing reservations secure quantity, not permission to sell. Recheck
        # the current offering before adopting them (including the bundle root).
        if require_all:
            require_current_sellability(
                adapter, item, sku, qty, channel_ref=channel_ref,
                listing_item=sellability["listing"].get(sku),
                known=sellability["known"].get(sku),
                availability_info=sellability["availability"].get(sku),
            )

        for comp in components:
            comp_sku = comp["sku"]
            comp_qty = Decimal(str(comp["qty"]))
            if require_all and comp_sku != sku:
                require_current_sellability(
                    adapter, item, comp_sku, comp_qty, channel_ref=channel_ref,
                    listing_item=sellability["listing"].get(comp_sku),
                    known=sellability["known"].get(comp_sku),
                    availability_info=sellability["availability"].get(comp_sku),
                )

            # "Na hora" com limite por dia aprovado: o Stockman reserva demanda sem teto,
            # e a recusa acima do limite é daqui. Em lote, quem recusa é o teto mais abaixo.
            if require_all and allow_demand and over_on_demand_limit(comp_sku, comp_qty, target_date):
                raise _insufficient_supply_error(item, comp_sku, comp_qty, ReserveRefusal.INSUFFICIENT_SUPPLY)

            # SKUs not tracked by Stockman need no hold — skip silently.
            # Exceção (canal gated): SKU fora do CATÁLOGO não pode virar
            # pedido sem reserva quando stock.allow_untracked=False.
            if _is_untracked(
                comp_sku, prior_decisions, adapter,
                availability_info=sellability["availability"].get(comp_sku),
            ):
                known_for_comp = sellability["known"].get(comp_sku)
                if known_for_comp is None:
                    known_for_comp = _sku_known_to_catalog(comp_sku)
                if not allow_untracked and not known_for_comp:
                    if require_all:
                        raise _unknown_sku_error(item, comp_sku)
                    # Pedido já existe (caminho brando pós-commit, ex.: canal
                    # externo) — não dá para recusar; alertar o operador.
                    _alert_unknown_sku(order, comp_sku, item)
                hold_ids.append(untracked_hold_entry(comp_sku))
                continue
            # O mesmo SKU fora do catálogo, quando o Stockman o lê como pausado
            # (o contrato de oferta não o conhece): a reserva falharia com
            # ``product_not_found`` e o aviso diria "sem reserva" sem dizer por
            # quê. No pedido que já existe (iFood: item sem ``externalCode`` ou
            # com código velho), é o aviso de SKU fora do catálogo, com o item.
            if not require_all and not allow_untracked and _sku_absent_from_catalog(comp_sku):
                _alert_unknown_sku(order, comp_sku, item)
                hold_ids.append(untracked_hold_entry(comp_sku))
                continue

            # 1) Adopt session holds by quantity until comp_qty is met.
            adopted_pairs, unmet_qty, overshoot_ids = _adopt_holds_for_qty(
                adoptable_by_sku, comp_sku, comp_qty,
            )
            # Release surplus holds (holds beyond the one that covered
            # the requirement).
            if overshoot_ids:
                adapter.release_holds(overshoot_ids)
            for hid, hqty in adopted_pairs:
                if not _retag_hold_for_order(hid, order.ref, target_date=target_date):
                    # A reserva deixou de valer entre a leitura da sacola e a
                    # adoção: venceu, ou cedeu a uma venda de balcão no mesmo
                    # instante (``reserve_ceding_cart_holds``). Registrá-la
                    # daria ao pedido uma reserva morta — pedido pago sem
                    # baixa. O que ela cobria volta a faltar e segue o
                    # caminho de sempre: nova reserva ou "esgotou".
                    logger.info(
                        "stock.hold: hold da sacola perdido na adoção order=%s hold=%s qty=%s",
                        order.ref, hid, hqty,
                    )
                    unmet_qty += hqty
                    continue
                hold_ids.append(
                    {"sku": comp_sku, "hold_id": hid, "qty": float(hqty)}
                )

            if unmet_qty <= 0:
                continue

            # Lead time (política de encomenda): registrar DEMANDA só dentro
            # da antecedência do produto/canal. O plano da data segue valendo:
            # com Quant planejado o create_hold ancora nele e sucede — o gate
            # só morde quando a reserva viraria demanda (quant=None).
            comp_allow_demand = allow_demand and comp_sku not in late_skus
            lead_time_earliest = None
            if comp_allow_demand and target_date is not None:
                channel_ref = getattr(order, "channel_ref", None)
                earliest = lead_time_service.earliest_allowed_date(comp_sku, channel_ref)
                if target_date < earliest:
                    comp_allow_demand = False
                    lead_time_earliest = earliest

            # 2) Fallback: create a fresh hold via the adapter for the remainder.
            # channel_ref aplica o escopo de POSIÇÕES do canal (excluded_positions,
            # posições staff-only). apply_safety_margin=False: a margem é buffer
            # de vitrine — um pedido JÁ commitado pode consumi-la.
            # O dono é o PEDIDO desde já: vale o mesmo backstop longo do hold
            # adotado da sacola (``_retag_hold_for_order``). Com o TTL de
            # carrinho (30 min) a reserva vencia no meio de um PIX lento ou de
            # uma confirmação manual, o sweep a soltava, e o ``fulfill`` falhava
            # sem re-reservar (``hold_ids`` já existe) — pão vendido duas vezes.
            # Reserva sem prazo (fornada/demanda) segue sem prazo: o adapter
            # zera ``expires_at`` dela.
            order_hold_kwargs = {
                "reference": f"order:{order.ref}",
                "target_date": target_date,
                "channel_ref": getattr(order, "channel_ref", None),
                "ttl_minutes": _order_hold_ttl_minutes(target_date),
                "apply_safety_margin": False,
                "priority": _ORDER_HOLD_PRIORITY,
            }
            if comp_sku in closed and comp_sku not in late_skus:
                # O que a sacola prendia e não serve a este pedido ela solta antes da conta: é dela mesma.
                adapter.release_holds([hold_id for hold_id, _qty in session_holds_by_sku.pop(comp_sku, ())])
                parts = adapter.hold_closed_lot(sku=comp_sku, qty=unmet_qty, **order_hold_kwargs)
                if not parts and require_all:
                    ours = sum((Decimal(str(held["qty"])) for held in hold_ids if held["sku"] == comp_sku), Decimal("0"))
                    free, _at_hand = adapter.free_of_closed_lot(comp_sku, day=target_date, channel_ref=channel_ref)
                    free = max(free, Decimal("0"))
                    name = str(comp.get("name") or item.get("name") or comp_sku)
                    raise _closed_lot_error([{"sku": comp_sku, "name": name, "free_qty": ours + free}], target_date)
                hold_ids.extend(
                    {"sku": comp_sku, "hold_id": part_id, "qty": float(part_qty)} for part_id, part_qty in parts
                )
                if parts:
                    continue
            if comp_allow_demand:
                # Encomenda: primeiro o que a data TEM. A reserva que não cabe
                # num saldo só prende, em pedaços, o que a fornada da data
                # ainda cobre; só o que sobra é demanda sem fornada (#2685).
                # Registrar tudo como demanda deixava a fornada livre para
                # outro pedido, e a encomenda liberada ficava sem nada.
                result = adapter.create_hold(sku=comp_sku, qty=unmet_qty, **order_hold_kwargs)
                if not result.get("success") and result.get("error_code") == ReserveRefusal.INSUFFICIENT_SUPPLY:
                    for part_id, part_qty in adapter.create_holds_up_to(
                        sku=comp_sku, qty=unmet_qty, **order_hold_kwargs,
                    ):
                        hold_ids.append({"sku": comp_sku, "hold_id": part_id, "qty": float(part_qty)})
                        unmet_qty -= part_qty
                    if unmet_qty <= 0:
                        continue
                    if require_all and (
                        comp_sku in plan_locked_skus(order, [comp_sku], target_date)
                        or over_proposed_ceiling(comp_sku, unmet_qty, target_date)
                    ):
                        # Data SEM lote: o teto é o proposto (#3687, dono 28/11:
                        # "Vende até o teto proposto (nunca acima)"), na mesma
                        # recusa. Aprovar acima dele é planejar o lote.
                        #
                        # A data TEM lote planejado e ele acabou: o plano é o teto
                        # da venda (dono, 28/11/2026). No portão de commit (loja,
                        # WhatsApp, remarcação) o que passa dele não vira demanda;
                        # a recusa é a mesma do Stockman. Só passa a encomenda que
                        # o gerente liberou no PDV (``preorder_over_plan``).
                        #
                        # Fora do portão (``require_all=False``) a venda já está
                        # consumada (PDV, iFood): recusar cancelaria uma venda real,
                        # e o PDV já trava antes, no gerente (D-041). Ali o excedente
                        # segue como demanda, que é o que a Produção planeja e o que
                        # o Gestor vê como Promessa em risco: a exceção da exceção.
                        result = {"success": False, "error_code": ReserveRefusal.INSUFFICIENT_SUPPLY}
                    else:
                        result = adapter.create_hold(
                            sku=comp_sku, qty=unmet_qty, allow_demand=True, **order_hold_kwargs,
                        )
            else:
                result = adapter.create_hold(sku=comp_sku, qty=unmet_qty, **order_hold_kwargs)
            if not result.get("success") and require_all and (
                result.get("error_code") == ReserveRefusal.INSUFFICIENT_SUPPLY
            ):
                # O Stockman ancora cada reserva em UM saldo; o estoque
                # dividido (vitrine + depósito, lote de ontem + de hoje) cobre
                # o pedido somando saldos. Reparte, tudo ou nada: se a soma
                # não cobre, solta os pedaços e a recusa segue como sempre.
                parts = _hold_across_quants_or_nothing(
                    adapter, comp_sku, unmet_qty, order_hold_kwargs,
                )
                if parts:
                    for part_id, part_qty in parts:
                        hold_ids.append({
                            "sku": comp_sku,
                            "hold_id": part_id,
                            "qty": float(part_qty),
                        })
                    continue
            if not result.get("success"):
                logger.warning(
                    "stock.hold: create_hold failed sku=%s qty=%s code=%s",
                    comp_sku, unmet_qty, result.get("error_code"),
                )
                if require_all:
                    if comp_sku in late_skus:
                        # A data do pedido não tem saldo para o item que a
                        # sacola guardava na fornada posterior: um pedido, uma data.
                        raise batch_gate.refusal_error(items, too_late, order_day)
                    if lead_time_earliest is not None and _sku_known_to_catalog(comp_sku):
                        # Sem plano para a data E demanda barrada por lead time:
                        # recusa limpa com a primeira data possível.
                        raise _lead_time_error(
                            order, item, comp_sku, lead_time_earliest
                        )
                    if _sku_known_to_catalog(comp_sku):
                        raise _insufficient_supply_error(
                            item, comp_sku, unmet_qty, result.get("error_code")
                        )
                    if not allow_untracked:
                        raise _unknown_sku_error(item, comp_sku)
                    # SKU fora do catálogo (sessão de integração/smoke): não há
                    # o que reservar — segue como untracked, sem travar o commit.
                    hold_ids.append(untracked_hold_entry(comp_sku))
                    continue
                # Caminho brando (pedido já consumado fora: PDV, iFood). A
                # reserva é 1:1 por quant e desconta as sacolas alheias; o que
                # não cabe INTEIRO numa reserva ainda pode caber em pedaços.
                # Reservar o que existe livre garante a baixa dele no
                # ``fulfill`` — sem isso, 3 pedidos com 2 livres baixavam 0.
                # O alerta fica só para o resto.
                #
                # Venda consumada de hoje (balcão, marketplace pago) vale mais
                # que sacola: se o livre não basta, cedem as reservas de
                # CARRINHO — as mais novas primeiro, só o que falta. Reserva de
                # pedido não cede; o que nem assim couber é venda acima do
                # estoque de verdade e vira o alerta abaixo.
                if cede_cart_holds:
                    parts, ceded = adapter.reserve_ceding_cart_holds(
                        sku=comp_sku,
                        qty=unmet_qty,
                        beneficiary=f"order:{order.ref}",
                        exclude_references=(session_key,) if session_key else (),
                        **order_hold_kwargs,
                    )
                    for entry in ceded:
                        ceded_holds.append({"sku": comp_sku, **entry})
                else:
                    parts = adapter.create_holds_up_to(
                        sku=comp_sku, qty=unmet_qty, **order_hold_kwargs,
                    )
                for part_id, part_qty in parts:
                    hold_ids.append({
                        "sku": comp_sku,
                        "hold_id": part_id,
                        "qty": float(part_qty),
                    })
                    unmet_qty -= part_qty
                if unmet_qty > 0:
                    # O saldo do Stockman vem com 3 casas: "1×", não "1.000×".
                    if unmet_qty == unmet_qty.to_integral_value():
                        unmet_qty = unmet_qty.quantize(Decimal("1"))
                    _alert_hold_gap(
                        order, comp_sku, unmet_qty,
                        "lead_time" if lead_time_earliest is not None else result.get("error_code"),
                    )
                    hold_gaps.append(_hold_gap_entry(comp_sku, unmet_qty, target_date))
                continue

            if comp_sku in late_skus and not _hold_anchored_by(result["hold_id"], order_day):
                # Reserva sem lote (produto que aprova venda sem saldo): não é
                # saldo de verdade na data do pedido. A fornada da sacola segue
                # valendo, e a transação desfaz esta reserva.
                raise batch_gate.refusal_error(items, too_late, order_day)
            hold_ids.append({
                "sku": comp_sku,
                "hold_id": result["hold_id"],
                "qty": float(unmet_qty),
            })

    # Any session holds left over (e.g. items removed before checkout without
    # calling availability.reconcile) — release.
    leftover_ids = sorted({
        hid
        for bucket in (session_holds_by_sku, adoptable_by_sku)
        for pairs in bucket.values()
        for hid, _ in pairs
    })
    if leftover_ids:
        adapter.release_holds(leftover_ids)
    if late_ids:
        # O pedido já tem a reserva dele na data escolhida: a vaga da fornada
        # posterior volta para a fila.
        adapter.release_holds(sorted(late_ids))

    order.data["hold_ids"] = hold_ids
    _write_hold_gaps(order.data, hold_gaps)
    if ceded_holds:
        # Trilha para o operador: de quais sacolas saiu o que esta venda levou.
        order.data["stock_ceded_holds"] = ceded_holds
    order.save(update_fields=["data", "updated_at"])

    logger.info("stock.hold: %d holds for order %s", len(hold_ids), order.ref)


def _hold_across_quants_or_nothing(adapter, sku: str, qty: Decimal, hold_kwargs: dict) -> list[tuple[str, Decimal]]:
    """Reserva ``qty`` repartida entre saldos, ou nada.

    O mesmo corte do ``availability._reserve_across_quants`` (o maior livre de
    cada saldo elegível, via ``create_holds_up_to``), para o gate de commit:
    os pedaços só valem juntos. Se não cobrem ``qty``, são soltos e a lista
    volta vazia; quem chamou recusa como sempre.
    """
    parts = adapter.create_holds_up_to(sku=sku, qty=qty, **hold_kwargs)
    covered = sum((part_qty for _hold_id, part_qty in parts), Decimal("0"))
    if covered >= qty:
        return parts
    if parts:
        adapter.release_holds([hold_id for hold_id, _part_qty in parts])
    return []


#: O pedido do aviso de baixa que falhou quando a prateleira é que está errada: contar (o fato que o fecha).
FULFILL_COUNT_ASK = "Conte esses itens e ajuste no Estoque."

#: O pedido quando o item é feito aqui em lote e saiu de um lote sem registro: a contagem só
#: existe para o que se compra (aba Contagem do Compras), o lote se registra na Produção (#5409).
FULFILL_LOT_ASK = "Registre esse lote na Produção."

#: O pedido quando o item não se compra nem se produz aqui: sem cadastro de compra não há onde contar.
FULFILL_PURCHASE_ASK = 'Ligue "Permitir compra" no Catálogo. Conte esses itens na Contagem do Compras.'

#: A baixa falhou porque o sistema não tinha o lote de onde o item saiu: reserva de demanda, ou saldo menor que a venda.
_LOTLESS_FULFILL_CODES = frozenset({"HOLD_IS_DEMAND", "insufficient_quantity"})


def _fulfill_failed_message(ref: str, failures: list[tuple[str, str]]) -> str:
    """O aviso da baixa que falhou pede, para cada item, o gesto que existe para ele (#5409).

    O que se compra se conta (``FULFILL_COUNT_ASK``); o feito aqui em lote que saiu sem lote
    registrado se registra na Produção (``FULFILL_LOT_ASK``); o que não se compra nem se produz
    aqui ganha o cadastro de compra antes de ser contado (``FULFILL_PURCHASE_ASK``).
    """
    from shopman.shop.services.sku_records import SkuRoles, sku_roles_map

    skus = [sku for sku, _code in failures]
    roles = sku_roles_map(skus)
    production = get_adapter("production")
    batch = production.get_batch_produced_skus(skus) if production else set()
    groups: dict[str, list[str]] = {}
    for sku, code in failures:
        role = roles.get(sku, SkuRoles())
        if not role.purchasable and sku in batch and code in _LOTLESS_FULFILL_CODES:
            ask = f"Esses itens saíram de um lote que não foi registrado. {FULFILL_LOT_ASK}"
        elif not role.purchasable and not role.produced:
            ask = f"O estoque do sistema ficou acima do que há na prateleira. {FULFILL_PURCHASE_ASK}"
        else:
            ask = f"O estoque do sistema ficou acima do que há na prateleira. {FULFILL_COUNT_ASK}"
        groups.setdefault(ask, []).append(sku)
    head = f"A baixa de estoque do pedido {ref} não saiu ({len(skus)} item(ns): {', '.join(skus)})."
    if len(groups) == 1:
        return f"{head} {next(iter(groups))}"
    return " ".join([head, *(f"{', '.join(group)}: {ask}" for ask, group in groups.items())])


def fulfill(order, *, pending_materialization_ok: bool = False) -> None:
    """
    Fulfill (decrement) all holds for the order.

    Uses adapter.fulfill_hold() which transparently handles the
    PENDING → CONFIRMED → FULFILLED state machine.

    ``pending_materialization_ok=True`` (ativação de encomenda): hold de
    DEMANDA ainda sem quant (fornada da data não materializou) não é erro —
    o receiver de ``holds_materialized`` completa a baixa quando o estoque
    existir. Sem a flag, HOLD_IS_DEMAND conta como falha (caminho de venda
    imediata, onde demanda pendente seria drift real).

    SYNC — must complete before notifying client.
    """
    # Pedido de teste de marketplace: a baixa tiraria pão de verdade da
    # prateleira para uma venda que nunca aconteceu. O gate está aqui, e não só
    # na ausência de hold, porque a baixa é o efeito irreversível — se um hold
    # existir por qualquer caminho, ele não vira saída de estoque.
    if is_test_order(order):
        logger.info("stock.fulfill: pedido de teste order=%s — baixa suprimida", order.ref)
        return

    # O insumo do item feito na hora (café, chá, croque) sai no MESMO ponto em
    # que o pedido baixa o próprio SKU, mas por directive: a venda nunca espera
    # nem cai pelo insumo (ADR-040). Antes do ``hold_ids``: o espresso não tem
    # ledger e não reserva, e é dele que mais sai café em grão.
    from shopman.shop.services import made_to_order

    made_to_order.schedule_consumption(order)

    hold_ids = (order.data or {}).get("hold_ids", [])
    if not hold_ids:
        return

    adapter = get_adapter("stock")
    failures: list[tuple[str, str]] = []
    for entry in hold_ids:
        hold_id = entry.get("hold_id")
        if not hold_id:
            continue
        qty = Decimal(str(entry["qty"])) if entry.get("qty") is not None else None
        result = adapter.fulfill_hold(hold_id, qty=qty)
        if not result.get("success"):
            if pending_materialization_ok and result.get("error_code") == "HOLD_IS_DEMAND":
                logger.info(
                    "stock.fulfill: hold %s aguarda materialização (order=%s)",
                    hold_id, order.ref,
                )
                continue
            failures.append((str(entry.get("sku") or hold_id), str(result.get("error_code") or "")))
            logger.warning(
                "stock.fulfill: failed for %s: %s",
                hold_id, result.get("message"),
            )

    # O feito na hora não tem lote a baixar: a reserva de demanda dele (sem saldo) não vira baixa,
    # e os insumos já saíram pela ficha logo acima (ADR-040). Não há prateleira acima do sistema (#5409).
    made_now = made_to_order.made_to_order_recipes(sku for sku, code in failures if code == "HOLD_IS_DEMAND")
    if made_now:
        logger.info("stock.fulfill: feito na hora sem lote order=%s skus=%s", order.ref, sorted(made_now))
        failures = [(sku, code) for sku, code in failures if not (code == "HOLD_IS_DEMAND" and sku in made_now)]
    errors = len(failures)
    failed_skus = [sku for sku, _code in failures]

    if errors:
        # Pedido pago/confirmado sem baixa de estoque é exatamente o drift que
        # o fechamento não enxerga — fail-loud, nunca só log.
        logger.error("stock.fulfill: %d errors for order %s", errors, order.ref)
        from shopman.shop.services import production_promise
        from shopman.shop.services.observability import create_operator_alert

        # A causa já pode estar no pedido: o lote que não cobriu a reserva (rendeu
        # menos, ficou pronto com desconto, foi cancelado) deixou o fato gravado. Aí
        # a prateleira está certa, e a frase diz o que resolver, no pedido (#3229).
        fact = production_promise.fulfill_failure_fact(order, failed_skus)
        if fact:
            message = (
                f"A baixa de estoque do pedido {order.ref} não saiu: {fact} A prateleira está certa. "
                "Resolva no pedido: avise o cliente, remarque ou cancele."
            )
        else:
            message = _fulfill_failed_message(order.ref, failures)
        create_operator_alert(
            type="stock_fulfill_failed",
            severity="critical",
            message=message,
            order_ref=order.ref,
            dedupe_key=f"stock_fulfill_failed:{order.ref}",
        )


def release(order) -> None:
    """
    Release all holds for the order (cancellation path).

    SYNC — immediate release.
    """
    hold_ids = (order.data or {}).get("hold_ids", [])
    if not hold_ids:
        return

    adapter = get_adapter("stock")
    ids = [entry.get("hold_id") for entry in hold_ids if entry.get("hold_id")]
    if ids:
        adapter.release_holds(ids)


def revert_fulfilled(order) -> None:
    """Devolve ao ledger o estoque de holds já FULFILLED (cancelamento tardio).

    PDV baixa estoque no ato da venda; um cancel na janela de arrependimento
    chega DEPOIS do fulfill — ``release`` é no-op e o sistema ficaria abaixo
    do físico. Devolve exatamente as quantidades baixadas via RETURN move.

    SYNC — roda no on_cancelled. IDEMPOTENTE: marca os holds já revertidos em
    ``order.data['reverted_hold_ids']`` para nunca devolver o mesmo estoque
    duas vezes (o RETURN move não muda o status do hold, então sem essa marca
    um on_cancelled re-disparado creditaria o estoque de novo).

    Pedido NÃO RETIRADO (``order.data["no_show"]``, WP-G11): o estoque segue a
    linha. O que é de linha ``restock`` volta ao lote de onde saiu; o que é de
    linha ``loss`` vira perda com motivo, no mesmo saldo
    (``no_show.stock_plan``). Sem o bloco, tudo volta, como sempre.
    """
    hold_ids = (order.data or {}).get("hold_ids", [])
    if not hold_ids:
        return

    from shopman.shop.services import no_show

    plan = no_show.stock_plan(order)
    already = set((order.data or {}).get("reverted_hold_ids") or [])
    adapter = get_adapter("stock")
    reverted: list[str] = []
    for entry in hold_ids:
        hold_id = entry.get("hold_id")
        qty = entry.get("qty")
        if not hold_id or not qty or hold_id in already:
            continue
        back, lost = Decimal(str(qty)), Decimal("0")
        reason = f"Cancelamento pós-baixa do pedido {order.ref}"
        if plan is not None:
            back, lost = plan.get(hold_id, (back, lost))
            reason = f"Pedido não retirado {order.ref}: volta à venda"
        try:
            done = False
            # A perda primeiro: ela é idempotente pelo ledger, e a devolução
            # não. Se a devolução falhar, a nova tentativa não repete a perda.
            if lost > 0:
                done = adapter.waste_fulfilled_hold(
                    hold_id,
                    lost,
                    reason=f"Perda: pedido não retirado ({order.ref})",
                    metadata={"source": no_show.MOVE_SOURCE, "order_ref": order.ref, "sku": entry.get("sku")},
                )
            if back > 0:
                done = adapter.return_fulfilled_hold(
                    hold_id, back, reference=f"cancel:{order.ref}", reason=reason,
                ) or done
            if done:
                reverted.append(hold_id)
        except Exception as exc:
            logger.warning(
                "stock.revert_fulfilled: failed sku=%s order=%s: %s",
                entry.get("sku"), order.ref, exc,
            )

    if reverted:
        data = dict(order.data or {})
        data["reverted_hold_ids"] = list(already | set(reverted))
        order.data = data
        order.save(update_fields=["data", "updated_at"])


def settle_made_to_order_cancellation(order) -> None:
    """Agenda o acerto do insumo do item feito na hora no cancelamento (ADR-040).

    O que a cozinha não começou volta ao estoque; o que ela preparou é perda. O
    acerto roda por directive (``services/made_to_order``) e só existe quando a
    venda agendou baixa de insumo.
    """
    from shopman.shop.services import made_to_order

    made_to_order.schedule_cancellation_settlement(order)


def revert(order) -> None:
    """
    Revert stock for returned items (receive back into inventory).

    SYNC — devolução ao estoque.
    """
    # Pedido de teste de marketplace: ``revert`` não depende de hold — percorre
    # os itens e CREDITA o estoque. Numa devolução de pedido de teste, isso
    # inventaria pão que a casa nunca produziu.
    if is_test_order(order):
        logger.info("stock.revert: pedido de teste order=%s — devolução suprimida", order.ref)
        return

    adapter = get_adapter("stock")
    if not adapter:
        return

    # Pedido + ajustes: devolver a lista ORIGINAL de um pedido que o cliente
    # alterou creditaria pão que nunca saiu (ou deixaria de creditar o que saiu).
    from shopman.shop.services import order_composition

    for item in order_composition.effective_items(order):
        if (item.meta or {}).get("non_production") or (item.meta or {}).get("type") == "delivery_fee":
            continue
        try:
            adapter.receive_return(
                sku=item.sku,
                qty=item.qty,
                reference=f"return:{order.ref}",
            )
        except Exception as exc:
            logger.warning(
                "stock.revert: failed for sku=%s order=%s: %s",
                item.sku, order.ref, exc,
            )


def reconcile_to_items(order, *, items: list[dict], reference: str, require_all: bool = False) -> dict:
    """Traz as reservas e baixas do pedido para a lista de itens que vale AGORA.

    Chamada quando o pedido muda depois de já existir — pelo ``ORDER_PATCHED``
    do iFood, em que o cliente acrescenta, tira ou troca a quantidade de um item
    depois de confirmado, e pela edição da encomenda no balcão
    (``order_edit``). Não é uma segunda reserva nem
    uma reserva do zero: é a DIFERENÇA entre o que está reservado/baixado e o
    que o pedido pede agora.

    A pergunta que decide cada movimento é o estado do hold, não o status do
    pedido (``adapter.hold_state``):

    - **hold ainda ativo** (``pending``/``confirmed``) e sobrando: libera. Não
      existe liberação parcial no Stockman, então liberar 1 de um hold de 3 é
      liberar os 3 e reservar 2 de novo — e é por isso que este caminho tem de
      estar dentro da transação de quem chamou.
    - **hold já baixado** (``fulfilled``) e sobrando: DEVOLVE ao ledger, na
      posição de onde saiu (``return_fulfilled_hold``), que é o mesmo caminho do
      cancelamento tardio do PDV. A entrada em ``hold_ids`` encolhe junto, para
      um cancelamento posterior não devolver o mesmo pão duas vezes.
    - **faltando**: reserva o que falta; se o pedido JÁ teve baixa, a reserva
      nova nasce e é baixada no mesmo passo — senão o pedido sairia com pão que
      o sistema ainda conta como disponível.

    O que não cabe em reserva nenhuma vira ``stock_hold_gap``, o mesmo alerta do
    caminho brando do ``hold``: venda acima do estoque de verdade é fato
    operacional, não erro de programa. ``require_all=True`` é o gate do balcão:
    quem edita a encomenda está com o cliente na linha e pode escolher outra
    coisa, então o que falta levanta a recusa externa de falta de estoque e a
    transação do chamador desfaz tudo — reservas inclusive. O iFood segue no
    caminho brando: lá a alteração já aconteceu do lado do cliente.

    Devolve um resumo ``{released, returned, held, fulfilled, gaps}`` para o
    chamador registrar no pedido. SYNC, e para ser chamada DENTRO de uma
    transação com o pedido travado.
    """
    if is_test_order(order):
        logger.info("stock.reconcile_to_items: pedido de teste order=%s — nada a ajustar", order.ref)
        return {"skipped": "test_order"}

    entries = [dict(entry) for entry in ((order.data or {}).get("hold_ids") or [])]
    if not entries:
        # O pedido ainda não reservou (ou o canal não reserva). Não há o que
        # reconciliar, e o ``hold`` que vier depois já lê a leitura composta.
        logger.info("stock.reconcile_to_items: order=%s sem reservas — nada a ajustar", order.ref)
        return {"skipped": "no_holds"}

    adapter = get_adapter("stock")
    target = _component_quantities(items)
    held: dict[str, Decimal] = {}
    for entry in entries:
        if entry.get("hold_id"):
            held[entry["sku"]] = held.get(entry["sku"], Decimal("0")) + Decimal(str(entry.get("qty") or 0))

    untracked_skus = {entry["sku"] for entry in entries if is_untracked_hold_entry(entry)}
    prior_decisions = {
        d["sku"]: d
        for d in (order.data or {}).get("availability_decision", {}).get("decisions", [])
        if d.get("sku")
    }
    # Um pedido com QUALQUER hold já baixado é um pedido cuja mercadoria já saiu
    # do saldo: o item que entra agora tem de sair junto, ou o sistema conta
    # disponível o que a cozinha vai embalar.
    order_fulfilled = any(
        adapter.hold_state(entry["hold_id"]) == "fulfilled" for entry in entries if entry.get("hold_id")
    )
    commitment_date = get_commitment_date(order)
    hold_kwargs = {
        "reference": f"order:{order.ref}",
        "target_date": commitment_date,
        "channel_ref": getattr(order, "channel_ref", None),
        "ttl_minutes": _order_hold_ttl_minutes(commitment_date),
        "apply_safety_margin": False,
        "priority": _ORDER_HOLD_PRIORITY,
    }

    summary = {"released": [], "returned": [], "held": [], "fulfilled": [], "gaps": []}
    for sku in sorted(set(target) | set(held)):
        delta = target.get(sku, Decimal("0")) - held.get(sku, Decimal("0"))
        if delta == 0:
            continue
        if sku in untracked_skus or (
            sku not in held and _is_untracked(sku, prior_decisions, adapter)
        ):
            # SKU que o Stockman não rastreia: não havia reserva e não há o que
            # reservar. Registrar a linha mantém o inventário de ``hold_ids``
            # honesto sobre o que o pedido carrega.
            if sku not in held and sku not in untracked_skus:
                entries.append(untracked_hold_entry(sku))
            continue
        if delta > 0:
            _reconcile_increase(
                adapter, order, sku, delta, entries, summary,
                hold_kwargs=hold_kwargs, fulfill_now=order_fulfilled, require_all=require_all,
            )
        else:
            _reconcile_decrease(
                adapter, order, sku, -delta, entries, summary,
                hold_kwargs=hold_kwargs, reference=reference,
            )

    data = dict(order.data or {})
    data["hold_ids"] = entries
    # O que a edição ainda não conseguiu reservar substitui o que faltava antes:
    # a reconciliação já tentou de novo tudo o que não estava em ``hold_ids``.
    _write_hold_gaps(data, [
        _hold_gap_entry(gap["sku"], gap["qty"], commitment_date)
        for gap in summary["gaps"]
        if gap.get("reason") != "fulfill_failed"
    ])
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    logger.info("stock.reconcile_to_items: order=%s %s", order.ref, summary)
    return summary


def _component_quantities(items: list[dict]) -> dict[str, Decimal]:
    """Itens do pedido → quantidade por COMPONENTE (combos expandidos)."""
    quantities: dict[str, Decimal] = {}
    for item in items:
        meta = item.get("meta") or {}
        if meta.get("non_production") or meta.get("type") == "delivery_fee":
            continue
        for comp in _expand_if_bundle(item["sku"], Decimal(str(item["qty"]))):
            sku = comp["sku"]
            quantities[sku] = quantities.get(sku, Decimal("0")) + Decimal(str(comp["qty"]))
    return quantities


def _reconcile_increase(
    adapter, order, sku, qty, entries, summary, *, hold_kwargs, fulfill_now, require_all=False,
) -> None:
    """Reserva o que o pedido passou a pedir a mais (e baixa, se o resto já baixou)."""
    if require_all and over_on_demand_limit(sku, qty, hold_kwargs["target_date"]):
        # A mesma recusa do pedido novo: o Stockman aceita o "Na hora" sem teto.
        raise _insufficient_supply_error({"sku": sku}, sku, qty, "")
    parts = _hold_what_is_free(adapter, sku, qty, hold_kwargs)
    rest = qty - sum((part_qty for _hold_id, part_qty in parts), Decimal("0"))
    if rest > 0 and not fulfill_now:
        # O que nenhum saldo cobre, como demanda sem lote. O produto que aprova venda sem
        # saldo (o preparado na hora) o Stockman aceita sozinho; o resto, só pela régua.
        demand = adapter.create_hold(
            sku=sku, qty=rest, allow_demand=_accepts_more_demand(order, sku, rest, hold_kwargs["target_date"]), **hold_kwargs,
        )
        if demand.get("success"):
            parts.append((demand["hold_id"], rest))
    if require_all:
        covered = sum((part_qty for _hold_id, part_qty in parts), Decimal("0"))
        if covered < qty:
            raise _insufficient_supply_error({"sku": sku}, sku, qty, "")
    remaining = qty
    for hold_id, part_qty in parts:
        entries.append({"sku": sku, "hold_id": hold_id, "qty": float(part_qty)})
        summary["held"].append({"sku": sku, "qty": float(part_qty)})
        remaining -= part_qty
        if not fulfill_now:
            continue
        result = adapter.fulfill_hold(hold_id, qty=part_qty)
        if result.get("success"):
            summary["fulfilled"].append({"sku": sku, "qty": float(part_qty)})
        else:
            logger.error(
                "stock.reconcile_to_items: baixa do item acrescentado falhou sku=%s order=%s: %s",
                sku, order.ref, result.get("message"),
            )
            _alert_hold_gap(order, sku, part_qty, result.get("error_code") or "fulfill_failed")
            summary["gaps"].append({"sku": sku, "qty": float(part_qty), "reason": "fulfill_failed"})
    if remaining > 0:
        _add_hold_gap(order, sku, remaining, summary)


def _hold_what_is_free(adapter, sku, qty, hold_kwargs) -> list[tuple[str, Decimal]]:
    """Até ``qty`` do que há para a data do pedido; do lote já produzido (``closed_on``), quando é o caso."""
    if closed_on([sku], hold_kwargs["target_date"]):
        parts = adapter.hold_closed_lot(sku=sku, qty=qty, **hold_kwargs)
        if parts:
            return parts
    return list(adapter.create_holds_up_to(sku=sku, qty=qty, **hold_kwargs))


def _accepts_more_demand(order, sku, qty, day) -> bool:
    """A encomenda pode crescer ``qty`` sem lote na data? A régua é a do pedido novo (``hold``).

    Data com lote planejado: o plano é o teto, e a liberação que o gerente deu à
    encomenda original não se estende ao que se acrescenta depois. Data sem lote:
    até o teto proposto, dentro da antecedência do produto.
    """
    if day is None or day <= timezone.localdate() or not _channel_allows_preorder(order):
        return False
    if day < lead_time_service.earliest_allowed_date(sku, getattr(order, "channel_ref", None)):
        return False
    return not plan_backing_on([sku], day) and not over_proposed_ceiling(sku, qty, day)


def _add_hold_gap(order, sku, qty, summary) -> None:
    from shopman.stockman.protocols.sku import PromiseReasonCode

    _alert_hold_gap(order, sku, qty, "patched_increase")
    summary["gaps"].append({"sku": sku, "qty": float(qty), "reason": PromiseReasonCode.INSUFFICIENT_SUPPLY.value})


def _reconcile_decrease(adapter, order, sku, qty, entries, summary, *, hold_kwargs, reference) -> None:
    """Desfaz o que o pedido deixou de pedir — liberando ou devolvendo."""
    remaining = qty
    # Do mais novo para o mais antigo: a reserva recém-criada é a que menos
    # tempo passou protegendo alguma coisa.
    for entry in reversed([e for e in entries if e.get("sku") == sku and e.get("hold_id")]):
        if remaining <= 0:
            break
        entry_qty = Decimal(str(entry.get("qty") or 0))
        take = min(entry_qty, remaining)
        state = adapter.hold_state(entry["hold_id"])
        if state == "fulfilled":
            returned = adapter.return_fulfilled_hold(
                entry["hold_id"], take,
                reference=reference,
                reason=f"Item retirado do pedido {order.ref} pelo cliente",
            )
            if not returned:
                logger.warning(
                    "stock.reconcile_to_items: devolução recusada hold=%s order=%s",
                    entry["hold_id"], order.ref,
                )
                continue
            summary["returned"].append({"sku": sku, "qty": float(take)})
        elif state in ("pending", "confirmed"):
            keep = entry_qty - take
            if keep > 0 and adapter.shrink_demand_hold(entry["hold_id"], keep):
                entry["qty"] = float(keep)
                summary["released"].append({"sku": sku, "qty": float(take)})
                remaining -= take
                continue
            adapter.release_holds([entry["hold_id"]])
            summary["released"].append({"sku": sku, "qty": float(entry_qty)})
            if keep > 0:
                # Liberação parcial não existe: solta o hold inteiro e reserva
                # de volta o que o pedido continua pedindo.
                parts = _hold_what_is_free(adapter, sku, keep, hold_kwargs)
                for hold_id, part_qty in parts:
                    entries.append({"sku": sku, "hold_id": hold_id, "qty": float(part_qty)})
                    summary["held"].append({"sku": sku, "qty": float(part_qty)})
                    keep -= part_qty
                if keep > 0:
                    _add_hold_gap(order, sku, keep, summary)
        else:
            # ``released`` ou hold que sumiu: a entrada não cobre mais nada.
            logger.info(
                "stock.reconcile_to_items: hold %s do pedido %s já não está ativo (%s)",
                entry["hold_id"], order.ref, state or "inexistente",
            )
        entries.remove(entry)
        if state == "fulfilled" and entry_qty > take:
            entries.append({"sku": sku, "hold_id": entry["hold_id"], "qty": float(entry_qty - take)})
        remaining -= take


# ── helpers ──


def _sku_absent_from_catalog(sku: str) -> bool:
    """True só quando o contrato de catálogo RESPONDE que não conhece o SKU.

    O avesso de :func:`_sku_known_to_catalog` para o caminho brando: lá, a
    dúvida exige a reserva; aqui, a dúvida também (contrato que não responde
    não autoriza pular a reserva, que segue tentando e avisando se falhar).
    """
    from shopman.stockman.adapters.sku_validation import get_sku_validator

    try:
        return get_sku_validator().get_sku_info(sku) is None
    except Exception:
        logger.warning("stock.sku_catalog_lookup_failed sku=%s", sku, exc_info=True)
        return False


def _sku_known_to_catalog(sku: str) -> bool:
    """True quando o SKU existe no contrato de catálogo (offering).

    O gate de commit só pode exigir reserva de algo que o catálogo conhece;
    SKUs sintéticos (smoke de gateway, sessões de integração) não têm o que
    reservar. Fail-closed: se o contrato não responde, exigimos a reserva.
    """
    from shopman.stockman.adapters.sku_validation import get_sku_validator

    try:
        return get_sku_validator().get_sku_info(sku) is not None
    except Exception:
        # ⚠️ Isto devolvia `True`, e `True` aqui significa "o catálogo conhece
        # este SKU" — o call site em `stock.py` faz
        # `if not allow_untracked and not _sku_known_to_catalog(...): raise`,
        # então o ramo de erro PULAVA a recusa. O portão `allow_untracked=False`
        # parava de existir exatamente quando o validador falhava, que é quando
        # ele mais importa. A docstring acima já prometia o contrário desde o
        # primeiro dia; quem estava errado era o código.
        #
        # `False` = "não consigo confirmar que o catálogo conhece", e o call site
        # então EXIGE a reserva (ou alerta o operador, no caminho brando). É a
        # regra da casa: em caminho de dado/dinheiro, a omissão é restritiva.
        logger.warning(
            "stock._sku_known_to_catalog: validador de SKU indisponível para %s — "
            "tratando como DESCONHECIDO (fail-closed).",
            sku,
            exc_info=True,
        )
        return False



def _sellability_reads_for_hold(items, adapter, channel_ref: str | None, *, need_sellability: bool):
    """As leituras do portão de venda que o laço de ``hold`` fazia por linha.

    O ``order_changed`` de criação chama ``secure_stock`` -> ``hold``; cada
    linha refazia a leitura do canal, da vitrine, do bundle e do catálogo
    (cerca de doze consultas por item no Postgres, #2355). Aqui elas saem uma
    vez por pedido, pelas portas em lote que o shop e o Core já expõem. O laço
    continua decidindo item a item, na mesma ordem: o que muda é o custo da
    leitura, não a decisão.

    Devolve ``(components_by_item, leituras)``. ``components_by_item`` tem a
    mesma posição de ``items`` (``None`` no item que o laço pula);
    ``leituras`` tem ``listing``, ``known`` e ``availability`` por SKU. Um mapa
    vazio de ``known``/``availability`` é "não deu para ler em lote": o laço cai
    na leitura por SKU de sempre.
    """
    from shopman.shop.services.availability import _listing_items_for_skus

    def _skipped(item: dict) -> bool:
        meta = item.get("meta") or {}
        return bool(meta.get("non_production") or meta.get("type") == "delivery_fee")

    roots = [item["sku"] for item in items if not _skipped(item)]
    bundles: set[str] | None = None
    if roots:
        try:
            catalog = get_adapter("catalog")
            bulk_bundles = getattr(catalog, "bulk_bundle_skus", None)
            found = bulk_bundles(roots) if bulk_bundles is not None else None
            # Só uma coleção de verdade é confiável: adapter de teste é MagicMock,
            # e um objeto qualquer não pode dizer "nenhum bundle" e pular a
            # expansão que o ``_expand_if_bundle`` faria.
            if isinstance(found, (set, frozenset, list, tuple)):
                bundles = {str(sku) for sku in found}
        except Exception:
            # silêncio-deliberado: a detecção em lote é otimização; sem ela o
            # ``_expand_if_bundle`` por item responde o mesmo.
            logger.debug("stock.hold: bundle lookup degraded; per-SKU path", exc_info=True)
            bundles = None

    components_by_item: list[list[dict] | None] = []
    for item in items:
        if _skipped(item):
            components_by_item.append(None)
            continue
        sku = item["sku"]
        qty = Decimal(str(item["qty"]))
        if bundles is not None and sku not in bundles:
            # Mesmo retorno de ``_expand_if_bundle`` para quem não é bundle,
            # sem a ida ao catálogo por linha.
            components_by_item.append([{"sku": sku, "qty": qty}])
        else:
            components_by_item.append(_expand_if_bundle(sku, qty))

    all_skus = list(dict.fromkeys(
        [*roots, *(str(comp["sku"]) for comps in components_by_item if comps for comp in comps if comp.get("sku"))]
    ))
    if not all_skus:
        return components_by_item, {"listing": {}, "known": {}, "availability": {}}

    listing: dict[str, dict | bool] = {}
    known: dict[str, bool] = {}
    if need_sellability:
        try:
            listing = _listing_items_for_skus(all_skus, channel_ref)
        except Exception:
            # silêncio-deliberado: a leitura em lote é otimização, não
            # pré-requisito; a mesma pergunta por SKU mantém o portão de pé.
            logger.debug("stock.hold: leitura da vitrine em lote falhou; por SKU", exc_info=True)
            from shopman.shop.services.availability import _sku_in_channel_listing

            listing = {sku: _sku_in_channel_listing(sku, channel_ref) for sku in all_skus}
        try:
            from shopman.stockman.adapters.sku_validation import get_sku_validator

            infos = get_sku_validator().get_sku_infos(all_skus)
            known = {sku: infos.get(sku) is not None for sku in all_skus}
        except Exception:
            # ``require_current_sellability`` cai no ``_sku_known_to_catalog`` por
            # SKU, que já é fail-closed.
            logger.warning("stock.hold: leitura do catálogo em lote falhou; por SKU", exc_info=True)

    availability: dict[str, dict] = {}
    bulk_read = getattr(adapter, "get_availability_for_skus", None)
    if all_skus and bulk_read is not None:
        try:
            availability.update(bulk_read(all_skus))
        except Exception:
            # silêncio-deliberado: a leitura em lote é otimização; o laço
            # completa por SKU logo abaixo.
            logger.debug("stock.hold: disponibilidade em lote falhou; por SKU", exc_info=True)
    for sku in all_skus:
        if sku not in availability:
            # Leitura em lote que não respondeu: a mesma chamada por SKU de antes.
            availability[sku] = adapter.get_availability(sku)

    return components_by_item, {"listing": listing, "known": known, "availability": availability}


def require_current_sellability(
    adapter,
    item: dict,
    sku: str,
    qty,
    *,
    channel_ref: str | None,
    listing_item: object = None,
    known: object = None,
    availability_info: object = None,
) -> None:
    # Unknown SKUs retain the channel's explicit allow_untracked policy below.
    # Sem catálogo não há pausa global a perguntar: o curto-circuito evita a
    # leitura de estoque que antes só existia para responder isso.
    if known is None:
        known = _sku_known_to_catalog(sku)
    if known:
        if availability_info is None:
            availability_info = adapter.get_availability(sku)
        if availability_info.get("is_paused") is True:
            raise _insufficient_supply_error(item, sku, qty, "SKU_PAUSED")
    # O ``is_paused`` do Stockman só enxerga a pausa GLOBAL (Product). A pausa
    # POR CANAL mora no ListingItem do canal — a mesma régua de
    # ``availability.decide``. Só a pausa explícita recusa: canal sem listing
    # (PDV) e SKU fora do listing (componente de combo) seguem como estavam.
    if listing_item is None:
        from shopman.shop.services.availability import _sku_in_channel_listing

        listing_item = _sku_in_channel_listing(sku, channel_ref)
    if isinstance(listing_item, dict) and not listing_item.get("is_sellable", True):
        raise _insufficient_supply_error(item, sku, qty, "SKU_PAUSED")


def _insufficient_supply_error(item: dict, comp_sku: str, qty, error_code):
    """ValidationError do gate de commit — o CommitService trata como falha
    conhecida (idempotency key vira failed) e a superfície mapeia para erro
    de checkout amigável (``checkout.map_checkout_error``)."""
    from shopman.orderman.exceptions import ValidationError
    from shopman.stockman.protocols.sku import PromiseReasonCode

    display = item.get("name") or item.get("sku") or comp_sku
    return ValidationError(
        code=PromiseReasonCode.INSUFFICIENT_SUPPLY.value,
        message=(
            f"{display} não está disponível agora, e a reserva não foi concluída. "
            "Ajuste o carrinho e tente novamente, por favor."
        ),
        context={
            "sku": item.get("sku") or comp_sku,
            "component_sku": comp_sku,
            "requested_qty": str(qty),
            "error_code": error_code or "",
        },
    )


def _hold_anchored_by(hold_id: str, day) -> bool:
    """A reserva está presa a um saldo que existe até ``day`` (pronto, ou fornada até o dia)?"""
    from django.db.models import Q
    from shopman.stockman import Hold

    pk = str(hold_id).rpartition(":")[2]
    if not pk.isdigit():
        return False
    return (
        Hold.objects.filter(pk=int(pk), quant__isnull=False)
        .filter(Q(quant__target_date__isnull=True) | Q(quant__target_date__lte=day))
        .exists()
    )


def _session_holds_on_batch(session_key: str, day, *, baked: bool = False) -> set[str]:
    """Reservas da sacola presas à fornada DE ``day`` (ver ``availability``)."""
    from shopman.shop.services import availability

    return availability.session_holds_on_batch(session_key, day, baked=baked)


def _unknown_sku_error(item: dict, comp_sku: str):
    """ValidationError do gate ``allow_untracked=False`` — mesmo dialeto do
    recusa de estoque: o CommitService desfaz a transação (sem pedido,
    sem hold) e a superfície mapeia via ``checkout.map_checkout_error``."""
    from shopman.orderman.exceptions import ValidationError

    display = item.get("name") or item.get("sku") or comp_sku
    return ValidationError(
        code="unknown_sku",
        message=(
            f"{display} não está no nosso catálogo. "
            "Confira o item e tente novamente, por favor."
        ),
        context={
            "sku": item.get("sku") or comp_sku,
            "component_sku": comp_sku,
        },
    )


def _lead_time_error(order, item: dict, comp_sku: str, earliest):
    """ValidationError do gate de lead time — demanda para data mais cedo que a
    antecedência do produto/canal. Mensagem omotenashi com a primeira data
    possível; mesmo dialeto da recusa de estoque."""
    from shopman.orderman.exceptions import ValidationError

    display = item.get("name") or item.get("sku") or comp_sku
    hours = lead_time_service.effective_lead_time_hours(
        comp_sku, getattr(order, "channel_ref", None)
    )
    return ValidationError(
        code="lead_time",
        message=(
            f"{display} precisa de {hours}h de antecedência. "
            f"Primeira data possível: {earliest.strftime('%d/%m')}."
        ),
        context={
            "sku": item.get("sku") or comp_sku,
            "component_sku": comp_sku,
            "lead_time_hours": hours,
            "earliest_allowed_date": earliest.isoformat(),
        },
    )


def _alert_unknown_sku(order, sku: str, item: dict | None = None) -> None:
    """Pedido já commitado (caminho brando) carregou SKU fora do catálogo em
    canal gated — o operador precisa saber que não há reserva possível.

    No iFood a ingestão troca o código do item pelo SKU da casa quando há
    vínculo confirmado (``ifood_item_sku``); chega aqui o item sem vínculo, com
    o ``externalCode`` ou, sem ele, o id do item no cardápio do iFood. O aviso diz QUAL item e qual
    dos casos, porque o conserto é ligar o item do iFood a um produto da casa
    (``backstage.projections.alerts`` leva à revisão de vínculos do canal).
    """
    from shopman.shop.services.ifood_ingest import IFOOD_CHANNEL_REF
    from shopman.shop.services.ifood_item_sku import SOURCE_AMBIGUOUS
    from shopman.shop.services.observability import create_operator_alert

    item = item or {}
    name = str(item.get("name") or "").strip()
    link = (item.get("meta") or {}).get("catalog_link") or {}
    if getattr(order, "channel_ref", "") == IFOOD_CHANNEL_REF and name:
        why = (
            "veio sem código externo"
            if sku == str(link.get("remote_item_id") or "")
            else f"veio com o código {sku}"
        )
        if link.get("source") == SOURCE_AMBIGUOUS:
            message = (
                f'Pedido {order.ref}: o item "{name}" do iFood está ligado a mais de um produto da casa. '
                "Saiu sem reserva de estoque."
            )
        else:
            message = (
                f'Pedido {order.ref}: o item "{name}" do iFood {why} e não tem produto da casa ligado. '
                "Saiu sem reserva de estoque."
            )
    else:
        message = (
            f"Pedido {order.ref} contém SKU fora do catálogo ({sku}) em canal "
            "que não permite item sem reserva. Conferir o pedido."
        )
    create_operator_alert(
        type="stock_unknown_sku",
        severity="warning",
        message=message,
        order_ref=order.ref,
        dedupe_key=f"{UNKNOWN_SKU_ALERT_TYPE}:{order.ref}:{sku}",
    )


#: O tipo do aviso e o marcador do SKU na mensagem (o sufixo de dedupe).
UNKNOWN_SKU_ALERT_TYPE = "stock_unknown_sku"
_UNKNOWN_SKU_MARK = re.compile(r"stock_unknown_sku:[^:\s]+:(\S+)")


def unknown_sku_alert_sku(message: str) -> str:
    """O SKU de um aviso ``stock_unknown_sku``, lido do marcador; ``""`` sem ele."""
    match = _UNKNOWN_SKU_MARK.search(str(message or ""))
    return match.group(1) if match else ""


#: ``Order.data["hold_gaps"]``: o que o pedido pediu e o estoque não conseguiu
#: reservar, por componente (o combo já expandido), com a data da reserva que
#: faltou. Nasce junto do aviso ``stock_hold_gap`` e é reescrito por quem reescreve
#: ``hold_ids``; sem falta, a chave some. É o que a "Promessa em risco" lê do
#: pedido que nunca reservou (``backstage/projections/order_promise``, #2721).
HOLD_GAPS_KEY = "hold_gaps"


def _hold_gap_entry(sku: str, qty, target_date) -> dict:
    return {
        "sku": sku,
        "qty": float(qty),
        "target_date": target_date.isoformat() if target_date is not None else "",
    }


def _write_hold_gaps(data: dict, gaps: list[dict]) -> None:
    if gaps:
        data[HOLD_GAPS_KEY] = gaps
    else:
        data.pop(HOLD_GAPS_KEY, None)


def _alert_hold_gap(order, sku: str, qty, error_code) -> None:
    """Pedido commitado sem reserva para um item — operador precisa saber.

    Venda cobrada sem conexão: a mercadoria já saiu e o preparo saiu na hora da
    cobrança, então quem vai faltar na separação é o PEDIDO REMOTO cuja reserva
    o estoque físico consumido deixou sem lastro. O aviso nomeia esse pedido;
    sem reserva de outro pedido para nomear, o aviso fica na própria venda sem
    prometer uma separação que ela não tem.
    """
    from shopman.shop.services.observability import create_operator_alert
    from shopman.shop.services.order_helpers import is_saved_offline_sale

    if is_saved_offline_sale(order):
        at_risk = _order_holds_at_risk(order, sku, qty)
        if at_risk:
            for ref, part in at_risk:
                create_operator_alert(
                    type="stock_hold_gap",
                    severity="warning",
                    message=(
                        f"Pedido {ref} pode faltar na separação: a venda sem conexão "
                        f"{order.ref} consumiu {_qty_text(part)}× {sku} do estoque reservado."
                    ),
                    order_ref=ref,
                    dedupe_key=f"stock_hold_gap:{ref}:{sku}",
                )
            return
        message = (
            f"Venda {order.ref} ficou SEM reserva de estoque para {_qty_text(qty)}× {sku} "
            f"({error_code or 'sem código'}). O estoque não cobre a venda; confira a prateleira."
        )
    else:
        message = (
            f"Pedido {order.ref} ficou SEM reserva de estoque para {qty}× {sku} "
            f"({error_code or 'sem código'}). O item pode faltar na separação."
        )
    create_operator_alert(
        type="stock_hold_gap",
        severity="warning",
        message=message,
        order_ref=order.ref,
        dedupe_key=f"stock_hold_gap:{order.ref}:{sku}",
    )


def _order_holds_at_risk(order, sku: str, qty) -> list[tuple[str, Decimal]]:
    """Reservas de OUTROS pedidos que o estoque consumido deixou sem lastro.

    A venda sem conexão abate o físico quando sobe. Reserva de pedido não cede
    (só a de carrinho cede): o que a venda não conseguiu reservar é justamente
    o que vai faltar na separação desses pedidos. A fila é a das reservas mais
    antigas primeiro, e cada pedido recebe só a parte que lhe cabe no buraco.
    Reserva de demanda (sem quant) fica de fora: ela nunca teve lastro, e a
    venda não foi quem a prejudicou. As reservas do mesmo pedido somam num
    aviso só, porque a ``dedupe_key`` é por pedido e SKU.
    """
    from shopman.stockman import Hold

    from shopman.shop.services.order_helpers import get_commitment_date

    day = get_commitment_date(order) or timezone.localdate()
    rows = (
        Hold.objects.active()
        .filter(sku=sku, target_date=day, metadata__reference__startswith="order:")
        .exclude(metadata__reference=f"order:{order.ref}")
        .order_by("created_at", "pk")
    )
    remaining = Decimal(str(qty))
    named: dict[str, Decimal] = {}
    for hold in rows:
        if remaining <= 0:
            break
        # Reserva de DEMANDA (quant=None) nunca teve lastro: o buraco dela já
        # existia antes da venda e não foi esta venda que a prejudicou.
        if hold.quant_id is None:
            continue
        reference = str((hold.metadata or {}).get("reference") or "")
        ref = reference.partition(":")[2]
        if not ref:
            continue
        part = min(Decimal(str(hold.quantity)), remaining)
        # Um pedido pode ter mais de uma reserva do mesmo SKU. O aviso é UM por
        # pedido (a dedupe_key), então a quantidade tem de vir somada.
        named[ref] = named.get(ref, Decimal("0")) + part
        remaining -= part
    return list(named.items())


def _expand_if_bundle(sku: str, qty: Decimal) -> list[dict]:
    """Expand bundle into components. Returns single-item list if not a bundle."""
    try:
        catalog = get_adapter("catalog")
        return catalog.expand_bundle(sku, qty)
    except Exception as exc:
        if getattr(exc, "code", "") == "NOT_A_BUNDLE":
            return [{"sku": sku, "qty": qty}]
        logger.exception("stock._expand_if_bundle: unexpected error expanding sku=%s", sku)
        return [{"sku": sku, "qty": qty}]


def _load_session_holds(session_key: str) -> dict[str, list[tuple[str, Decimal]]]:
    """Index active session holds by SKU, preserving (hold_id, qty) pairs.

    Returns {sku: [(hold_id, qty), ...]} for holds tagged with the given
    session_key that are still in PENDING/CONFIRMED state. Order within a
    bucket is FIFO (by Hold.pk).
    """
    adapter = get_adapter("stock")
    holds = adapter.find_holds_by_reference(session_key)
    indexed: dict[str, list[tuple[str, Decimal]]] = {}
    for hold_id, sku, qty in holds:
        indexed.setdefault(sku, []).append((hold_id, qty))
    return indexed


def _adopt_holds_for_qty(
    indexed: dict[str, list[tuple[str, Decimal]]],
    sku: str,
    required_qty: Decimal,
) -> tuple[list[tuple[str, Decimal]], Decimal, list[str]]:
    """Consume session holds for `sku` until `required_qty` is met.

    Returns `(adopted_pairs, unmet_qty, overshoot_ids)`:
    - `adopted_pairs`: holds adopted for this order (may over-cover qty).
    - `unmet_qty`: qty not covered by adopted holds; caller creates a fresh
      hold for exactly this amount.
    - `overshoot_ids`: surplus holds beyond what's needed, to be released.

    When a single hold exceeds the remaining requirement, it is adopted whole
    — the over-reservation is benign and avoids splitting (which would need a
    new Stockman API).  Any *subsequent* holds in the bucket are released.
    """
    bucket = indexed.get(sku, [])
    adopted: list[tuple[str, Decimal]] = []
    remaining = required_qty
    overshoot_ids: list[str] = []

    while bucket and remaining > 0:
        hid, hqty = bucket.pop(0)
        if hqty <= remaining:
            adopted.append((hid, hqty))
            remaining -= hqty
        else:
            # Hold exceeds remaining — adopt it whole (benign over-reservation),
            # mas registrar SÓ a qty do pedido: é ela que o fulfill baixa.
            # Registrar a qty do hold baixaria mais estoque que a venda.
            adopted.append((hid, remaining))
            remaining = Decimal("0")
            # Release any subsequent holds — they're surplus.
            while bucket:
                hid2, _ = bucket.pop(0)
                overshoot_ids.append(hid2)
            break

    unmet = remaining if remaining > 0 else Decimal("0")
    return adopted, unmet, overshoot_ids


# TTL de backstop do hold adotado por um pedido: longo o bastante para o PIX
# mais lento (e a confirmação do operador) NÃO expirar a reserva, mas finito.
# Encomenda conta a partir do dia do compromisso (``_order_hold_backstop``),
# não do commit. Finito porque
# um pedido que trava sem fulfill/release (worker morto, canal manual
# abandonado) não pode reter estoque para sempre. release_expired reclama depois.
_ORDER_HOLD_BACKSTOP_HOURS = 48

# Prioridade de materialização (planning.realize): pedido ENVIADO materializa
# antes de reserva de sacola quando a fornada é menor que a demanda (decisão
# de produto — AVAILABILITY-SALE-PRODUCTION-PLAN §2). Menor = primeiro;
# holds sem priority (sacola) vêm depois, FIFO.
_ORDER_HOLD_PRIORITY = 0


def _order_hold_backstop(target_date=None):
    """Prazo-limite da reserva de um pedido, medido a partir do COMPROMISSO.

    Pedido do dia (ou sem data): ``agora + 48 h``. Encomenda para D+N: o
    relógio começa no início do dia do compromisso, não no commit. Medido do
    commit, a encomenda de sexta feita na segunda perdia a reserva de estoque
    físico na quarta; o ``release_expired`` a soltava, o item voltava à
    vitrine e, no dia, o ``fulfill`` falhava com o pão já vendido a outro.
    """
    from datetime import datetime, time, timedelta

    now = timezone.now()
    start = now
    if target_date is not None and target_date > timezone.localdate():
        start = max(now, timezone.make_aware(datetime.combine(target_date, time.min)))
    return start + timedelta(hours=_ORDER_HOLD_BACKSTOP_HOURS)


def _order_hold_ttl_minutes(target_date=None) -> int:
    """O backstop de :func:`_order_hold_backstop` em minutos, para ``create_hold``."""
    import math

    remaining = _order_hold_backstop(target_date) - timezone.now()
    return math.ceil(remaining.total_seconds() / 60)


def _retag_hold_for_order(hold_id: str, order_ref: str, *, target_date=None) -> bool:
    """Update Hold.metadata.reference from session_key to order ref.

    Devolve ``False`` quando o hold já não está ativo (venceu ou cedeu) — o
    chamador não pode contá-lo como reserva do pedido.

    This is bookkeeping so the hold can be discovered later via
    `release_holds_for_reference("order:<ref>")` if needed.

    Estende o TTL de carrinho para um backstop longo (não ``None``): o dono
    passa a ser o pedido e o ciclo normal termina por fulfill/release; mas se
    o pedido travar sem resolução, o hold ainda expira e devolve o estoque.

    EXCEÇÃO — a fermata (WP-P2E): reserva de fila espera uma fornada que
    ainda não saiu, e o relógio dela só começa na materialização
    (``planning.realize`` preenche o ``expires_at``). Carimbar o backstop
    aqui daria prazo a quem ainda não recebeu nada para confirmar: a fornada
    de depois de amanhã morreria no meio do caminho, calada. O hold
    planejado indefinido segue indefinido; o backstop dele é a própria
    fornada, e quem libera vaga sem fornada é o sweep.
    """
    adapter = get_adapter("stock")
    if not adapter.retag_hold_reference(hold_id, f"order:{order_ref}", priority=_ORDER_HOLD_PRIORITY):
        return False
    if _is_fermata_hold(hold_id):
        return True
    adapter.extend_hold(hold_id, expires_at=_order_hold_backstop(target_date))
    return True


def _is_fermata_hold(hold_id: str) -> bool:
    """O hold é reserva de fila ainda esperando a fornada?

    Marcador durável: ``metadata.planned`` (carimbado em
    ``adapters/stock.create_hold``) mais ``expires_at`` nulo — depois da
    materialização a marca fica e o prazo aparece, e aí ele já não é fermata.

    ⚠️ E o hold tem de apontar para o LOTE que espera. Reserva de demanda
    (``demand_ok``) também nasce indefinida, e isentá-la do backstop a deixaria
    presa para sempre: ela não tem fornada que a resolva.
    """
    try:
        from shopman.stockman.models import Hold

        from shopman.shop.services import waitlist

        hold = Hold.objects.filter(pk=int(hold_id.split(":")[1])).only(
            "expires_at", "metadata", "quant",
        ).first()
    except Exception:
        # A reserva da fila de espera é tratada como comum.
        logger.warning("stock.fermata_hold_lookup_failed hold=%s", hold_id, exc_info=True)
        return False
    if hold is None:
        return False
    return hold.expires_at is None and waitlist.is_waitlist_hold(hold)


def _sale_consummated_outside(order) -> bool:
    """O pedido é venda já consumada fora (``payment.timing == "external"``)?

    O mesmo critério do ``lifecycle.secure_stock`` para não recusar a venda:
    balcão (o pão saiu pela porta) e marketplace (pago lá). Config ausente ou
    ilegível é erro de contrato de runtime; não vira uma segunda política aqui.
    """
    from shopman.shop.config import ChannelConfig

    return ChannelConfig.for_channel(order.channel_ref).payment.timing == "external"


def _channel_allows_preorder(order) -> bool:
    """True quando o canal do pedido aceita encomenda (ChannelConfig.stock.preorder)."""
    from shopman.shop.config import ChannelConfig

    return bool(ChannelConfig.for_channel(order.channel_ref).stock.preorder)


def _channel_allows_untracked(order) -> bool:
    """True quando o canal aceita SKU fora do catálogo sem reserva
    (``ChannelConfig.stock.allow_untracked``)."""
    from shopman.shop.config import ChannelConfig

    return bool(ChannelConfig.for_channel(order.channel_ref).stock.allow_untracked)


def _is_untracked(sku: str, prior_decisions: dict[str, dict], adapter, *, availability_info: object = None) -> bool:
    """Return True if the SKU is not tracked by Stockman (no Quants exist).

    Checks the cached availability decision first; falls back to a direct
    query for channels that skip the availability gate (e.g. POS).
    """
    if sku in prior_decisions:
        return prior_decisions[sku].get("is_tracked") is False
    info = availability_info if availability_info is not None else adapter.get_availability(sku)
    return not info.get("is_paused", False) and info.get("is_tracked") is False
