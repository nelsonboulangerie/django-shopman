"""Custo congelado da fornada (ADR-023 §3): grava no ``finish``, nunca depois.

Escuta o ``production_changed`` (``action="finished"``), o anúncio que o
Craftsman já faz depois de commitar o ledger da ordem, e grava
``WorkOrder.meta["cost_snapshot"]`` com o custo de cada insumo consumido
naquele instante (:func:`shopman.shop.adapters.cost.work_order_cost_snapshot`).
Anunciar sem esperar retorno é sinal (ADR-001): o Craftsman não sabe que custo
existe, e o Buyman não sabe que houve fornada.

**Congela uma vez.** Com a chave presente, nada se reescreve: nem um segundo
``finished`` (correção de qualidade, replay), nem uma mudança de preço no Compras.
O precedente é o ``Batch.nonconformity_percent`` (ADR-017).

**Não-crítico, mas não calado.** Blindado como o resto da cauda do sinal (a
fornada já está commitada e não pode virar 500 por causa do custo); a falha vai
ao log com traceback. Lacuna de custo não é falha: fica escrita no próprio
snapshot (``gaps``, ``total_q = None``) e no log em WARNING.
"""

from __future__ import annotations

import logging
import re

from django.db import transaction

from shopman.shop.handlers._resilient import resilient_receiver

logger = logging.getLogger(__name__)


def connect() -> None:
    from shopman.craftsman.signals import production_changed

    production_changed.connect(
        on_production_changed,
        dispatch_uid="shopman.shop.handlers.production_cost.on_production_changed",
        weak=False,
    )


@resilient_receiver
def on_production_changed(sender, product_ref, date, action=None, work_order=None, **kwargs):
    if action != "finished" or work_order is None:
        return
    freeze_work_order_cost(work_order)


def freeze_work_order_cost(work_order) -> dict | None:
    """Grava o custo congelado da ordem, se ainda não houver. Devolve o snapshot novo."""
    from shopman.craftsman.models import WorkOrder

    from shopman.shop.adapters.cost import SNAPSHOT_KEY, work_order_cost_snapshot

    with transaction.atomic():
        locked = WorkOrder.objects.select_for_update().get(pk=work_order.pk)
        if locked.status != WorkOrder.Status.FINISHED:
            return None
        meta = dict(locked.meta or {})
        if SNAPSHOT_KEY in meta:
            return None
        snapshot = work_order_cost_snapshot(locked)
        meta[SNAPSHOT_KEY] = snapshot
        WorkOrder.objects.filter(pk=locked.pk).update(meta=meta)
    work_order.meta = meta
    if snapshot["gaps"]:
        logger.warning(
            "production_cost.frozen_with_gaps wo=%s gaps=%s",
            locked.ref,
            "; ".join(snapshot["gaps"]),
        )
        tell_cost_gaps(work_order)
    return snapshot


#: O aviso de que há insumo sem custo (#2360): um só, com tudo que falta.
COST_GAP_ALERT_TYPE = "production_cost_gap"
_ALERT_KEYS = re.compile(r"Dedupe: production_cost_gap:(?P<keys>[^\n]*):fim")
_ALERT_NAMES = 5
#: O começo do aviso de antes, que era um por lote. A varredura o junta ao único.
_OLD_ALERT_LOT = re.compile(r"^A fornada (?P<ref>\S+) de ")
#: A lacuna que não é de insumo: o lote que fechou sem consumo nenhum.
_LOT_KEY = "lote:"


def tell_cost_gaps(work_order=None) -> None:
    """Um aviso aberto com cada insumo que deixa lote fechar sem custo. Nunca levanta.

    A identidade é o insumo, não o lote: lote novo com a mesma falta não repete o aviso, e
    falta nova o devolve à tela de quem já o viu. O congelado do lote não se corrige depois;
    o que se acerta é o próximo. Público financeiro (só o dono), sem valor na frase.
    Quem ganha custo sai da lista, e sem mais ninguém o aviso se fecha.
    """
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    try:
        with transaction.atomic():
            rows = alert_adapter.open_rows(COST_GAP_ALERT_TYPE)
            told = [_told_keys(text) for _pk, _ref, text in rows]
            pending = _still_missing(set().union(*told)) if told else {}
            if work_order is not None:
                pending |= _lot_gaps(work_order)
            if not pending:
                for pk, _ref, _text in rows:
                    alert_adapter.resolve_pk(pk, actor="sistema: não falta mais nada para custear")
                return
            message = _cost_gap_message(pending)
            marker = f"{COST_GAP_ALERT_TYPE}:{','.join(sorted(pending))}:fim"
            if not rows:
                create_operator_alert(type=COST_GAP_ALERT_TYPE, severity="warning", message=message, dedupe_key=marker)
                return
            text = f"{message}\n\nDedupe: {marker}"
            if rows[0][2] != text:
                known = {key for key in told[0] if _says(rows[0][2], key)}
                alert_adapter.revise(rows[0][0], message=text, reopen=bool(pending.keys() - known))
            for pk, _ref, _text in rows[1:]:
                alert_adapter.resolve_pk(pk, actor="sistema: reunido no aviso único de custo")
    except Exception:
        logger.exception("production_cost.gap_alert_failed")


def _says(message: str, key: str) -> bool:
    """O texto cita o insumo ou o lote da chave? O aviso de antes só citava o primeiro da massa."""
    name = key.removeprefix(_LOT_KEY) if key.startswith(_LOT_KEY) else key.rpartition("@")[0]
    return re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", message) is not None


def _told_keys(message: str) -> set[str]:
    """O que o aviso já cobre. No de antes, por lote, é o que falta hoje para custear aquele lote."""
    from shopman.craftsman.models import WorkOrder

    from shopman.shop.handlers.alert_resolution import work_order_alert_end

    found = _ALERT_KEYS.search(message)
    if found:
        return set(found.group("keys").split(","))
    old = _OLD_ALERT_LOT.match(message)
    work_order = WorkOrder.objects.filter(ref=old.group("ref")).first() if old else None
    if work_order is None or work_order_alert_end(COST_GAP_ALERT_TYPE, work_order):
        return set()
    return set(_lot_gaps(work_order))


def _lot_gaps(work_order) -> dict[str, str]:
    """``{chave: motivo}`` do que falta para custear o lote: a linha que ficou sem custo, aberta até o insumo.

    O motivo é vazio quando falta só o preço; no lote que não baixou nada, é o próprio lote.
    """
    from shopman.shop.adapters.cost import SNAPSHOT_KEY, cost_gaps

    snapshot = (work_order.meta or {}).get(SNAPSHOT_KEY) or {}
    lines = [line for line in snapshot.get("lines") or [] if line.get("gap")]
    if snapshot.get("gaps") and not lines:
        return {f"{_LOT_KEY}{work_order.ref}": work_order.ref}
    pending: dict[str, str] = {}
    for line in lines:
        for (sku, unit), reason in cost_gaps(str(line["sku"]), str(line.get("unit") or "")).items():
            pending[f"{sku}@{unit}"] = reason
    return pending


def _still_missing(keys: set[str]) -> dict[str, str]:
    """Das chaves já avisadas, as que seguem sem custo, com o motivo de hoje."""
    from shopman.buyman.models import Material
    from shopman.craftsman.models import RecipeItem

    from shopman.shop.adapters.cost import cost_gaps

    pending: dict[str, str] = {}
    for key in keys:
        if key.startswith(_LOT_KEY):
            ref = key.removeprefix(_LOT_KEY)
            if not _consumption_since(ref):
                pending[key] = ref
            continue
        sku, _, unit = key.rpartition("@")
        for (gap_sku, gap_unit), reason in cost_gaps(sku, unit).items():
            # O código que ninguém mais cadastra nem usa (rename, exclusão) não tem o que acertar.
            if (
                Material.objects.filter(sku=gap_sku).exists()
                or RecipeItem.objects.filter(input_sku=gap_sku, recipe__is_active=True).exists()
            ):
                pending[f"{gap_sku}@{gap_unit}"] = reason
    return pending


def _consumption_since(ref: str) -> bool:
    """O lote não existe mais, ou outro do mesmo produto já fechou depois dele com consumo."""
    from shopman.craftsman.models import WorkOrder, WorkOrderItem

    lot = WorkOrder.objects.filter(ref=ref).only("output_sku", "finished_at").first()
    return lot is None or WorkOrderItem.objects.filter(
        kind=WorkOrderItem.Kind.CONSUMPTION,
        work_order__output_sku=lot.output_sku,
        work_order__finished_at__gt=lot.finished_at,
    ).exists()


def _some(items: list[str], separator: str = ", ") -> str:
    """Até cinco, e quantos são os outros."""
    more = f" e mais {len(items) - _ALERT_NAMES}" if len(items) > _ALERT_NAMES else ""
    return separator.join(items[:_ALERT_NAMES]) + more


def _cost_gap_message(pending: dict[str, str]) -> str:
    """O que falta e onde se acerta: o preço, o que não é preço e o lote que não baixou nada."""
    from shopman.buyman.models import Material

    lots = sorted(reason for key, reason in pending.items() if key.startswith(_LOT_KEY))
    reasons = sorted(reason.rstrip(".") for key, reason in pending.items() if reason and not key.startswith(_LOT_KEY))
    skus = {key.rpartition("@")[0] for key, reason in pending.items() if not reason}
    names = list(Material.objects.filter(sku__in=skus).order_by("name").values_list("name", flat=True))
    parts = []
    if names:
        head = "1 insumo" if len(names) == 1 else f"{len(names)} insumos"
        which = "esse insumo" if len(names) == 1 else "um deles"
        parts.append(
            f"{head} sem custo no Compras: {_some(names)}. O lote que usa {which} fecha sem custo. "
            "A lista completa está em Lançar custos, no Compras."
        )
    if reasons:
        parts.append(
            f"O custo não fecha por outro motivo: {_some(reasons, '; ')}. "
            "Acerte o insumo no Compras ou a ficha na Produção."
        )
    if lots:
        head = "1 lote fechou" if len(lots) == 1 else f"{len(lots)} lotes fecharam"
        parts.append(f"{head} sem baixar nenhum insumo: {_some(lots)}. Confira a ficha na Produção.")
    parts.append("O aviso fecha sozinho quando tudo estiver acertado.")
    return " ".join(parts)
