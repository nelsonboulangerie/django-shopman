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
        _alert_cost_gap(locked, snapshot["gaps"])
    return snapshot


#: O aviso da fornada que fechou sem custo (#2360), um por fornada.
COST_GAP_ALERT_TYPE = "production_cost_gap"

#: O lote no começo da frase do aviso (ele não tem ``order_ref``: o botão é do Compras).
COST_GAP_LOT = re.compile(r"^A fornada (?P<ref>\S+) de ")


def _alert_cost_gap(work_order, gaps: list[str]) -> None:
    """Avisa quem cuida do custo que a fornada fechou sem ele, com o motivo (#2360).

    O congelado grava uma vez só: a lacuna desta fornada não se corrige depois, só a
    das próximas. Por isso o aviso: o log em WARNING ninguém lê, e a lacuna ficava
    só no ``cost_snapshot``. Público financeiro (só o dono), sem valor nenhum na
    frase; o botão leva ao Compras, onde mora o custo preferencial.
    """
    from shopman.shop.services.observability import create_operator_alert

    recipe = getattr(getattr(work_order, "recipe", None), "name", "") or work_order.output_sku
    create_operator_alert(
        type=COST_GAP_ALERT_TYPE,
        severity="warning",
        message=(
            f"A fornada {work_order.ref} de {recipe} fechou sem custo. {' '.join(gaps)} "
            "Acerte o custo no Compras: o aviso fecha sozinho quando ele entrar."
        ),
        dedupe_key=f"{COST_GAP_ALERT_TYPE}:{work_order.ref}",
        # Um aviso por fornada já é garantido: o congelado grava uma vez só (a chave
        # do snapshot trava o segundo ``finish``), então a frase não leva carimbo.
        stamp_dedupe=False,
    )
