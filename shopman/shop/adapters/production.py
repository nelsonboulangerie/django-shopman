"""
Internal production adapter — delegates to Craftsman (Core).

Core: WorkOrder, WorkOrderEvent, Recipe
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class CanonicalProductionCommands:
    """Host bridge for cross-aggregate production mutations.

    Craftsman resolves this adapter by dotted setting, keeping the package
    standalone while the installed application still has exactly one writer.
    """

    def plan(self, **kwargs):
        from shopman.backstage.services.production import apply_planned

        return apply_planned(**kwargs)

    def void(self, work_order_id: int, **kwargs):
        from shopman.backstage.services.production import apply_void

        return apply_void(work_order_id, **kwargs)


def get_work_order(ref: str) -> dict | None:
    """Retorna {"ref", "quantity", "output_sku", "finished", "recipe_name"} ou None."""
    try:
        from shopman.craftsman.models import WorkOrder

        wo = WorkOrder.objects.select_related("recipe").get(ref=ref)
        return {
            "ref": wo.ref,
            "quantity": wo.quantity,
            "output_sku": wo.output_sku,
            "finished": wo.finished,
            "recipe_name": wo.recipe.name if wo.recipe else "",
        }
    except Exception:
        # A ordem de produção existe e não se lê: quem pergunta a trata como ausente.
        logger.warning("production.get_work_order_failed ref=%s", ref, exc_info=True)
        return None


def count_adjusted_events(work_order_ref: str) -> int:
    """Conta eventos ADJUSTED de uma work order."""
    from shopman.craftsman.models import WorkOrderEvent

    return WorkOrderEvent.objects.filter(
        work_order__ref=work_order_ref,
        kind=WorkOrderEvent.Kind.ADJUSTED,
    ).count()


def get_made_to_order_skus(skus: list[str]) -> set[str]:
    """Os SKUs cuja ficha vigente é "Na hora" (``Recipe.production_mode``).

    Em lote e revenda (sem ficha vigente) ficam de fora.
    """
    from shopman.craftsman.models import ProductionMode
    from shopman.craftsman.services import production_modes_for_output_skus

    return {
        sku for sku, mode in production_modes_for_output_skus(skus).items() if mode == ProductionMode.MADE_TO_ORDER
    }


def get_batch_produced_skus(skus: list[str]) -> set[str]:
    """Os SKUs cuja ficha vigente é "Em lote" (``Recipe.production_mode``).

    Na hora e revenda (sem ficha vigente) ficam de fora.
    """
    from shopman.craftsman.models import ProductionMode
    from shopman.craftsman.services import production_modes_for_output_skus

    return {sku for sku, mode in production_modes_for_output_skus(skus).items() if mode == ProductionMode.BATCH}


def get_finished_work_orders(skus: list[str], cutoff_date) -> list[tuple]:
    """Retorna [(output_sku, finished_at)] de WorkOrders concluídas no período."""
    from shopman.craftsman.models import WorkOrder

    return list(
        WorkOrder.objects.filter(
            output_sku__in=skus,
            status=WorkOrder.Status.FINISHED,
            finished_at__isnull=False,
            finished_at__date__gte=cutoff_date,
        ).values_list("output_sku", "finished_at")
    )


def get_open_work_orders_for_day(skus: list[str], day) -> list[tuple]:
    """[(output_sku, started_at)] dos lotes ABERTOS daquele dia (planejado ou em produção).

    ``started_at`` é ``None`` no lote só planejado. É o lote que a vitrine
    espera: enquanto ele não fecha, a loja não diz "agora" (#5074).
    """
    from shopman.craftsman.models import WorkOrder

    return list(
        WorkOrder.objects.filter(
            output_sku__in=skus,
            status__in=(WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED),
            target_date=day,
        ).values_list("output_sku", "started_at")
    )


def get_finished_durations(skus: list[str], cutoff_date) -> list[tuple]:
    """[(output_sku, started_at, finished_at)] dos lotes fechados no período, com início real."""
    from shopman.craftsman.models import WorkOrder

    return list(
        WorkOrder.objects.filter(
            output_sku__in=skus,
            status=WorkOrder.Status.FINISHED,
            started_at__isnull=False,
            finished_at__isnull=False,
            finished_at__date__gte=cutoff_date,
        ).values_list("output_sku", "started_at", "finished_at")
    )


def lock_work_orders_for_day(skus: list[str], day) -> None:
    """Trava os lotes destes SKUs no dia, em qualquer estado, até o fim da transação."""
    from shopman.craftsman.models import WorkOrder

    list(WorkOrder.objects.select_for_update().filter(output_sku__in=skus, target_date=day).order_by("pk").values_list("pk"))


def get_finished_work_orders_for_day(skus: list[str], day) -> list[tuple]:
    """[(output_sku, finished_at)] das fornadas FECHADAS daquele dia.

    É a fonte viva da prontidão: o lote que já saiu hoje é fato, não a
    declaração do cadastro nem a mediana dos últimos 30 dias. A data é a do
    lote (``target_date``), a mesma que a Produção e a reserva usam; um lote
    que termina depois da meia-noite continua sendo o lote do dia dele.
    """
    from shopman.craftsman.models import WorkOrder

    return list(
        WorkOrder.objects.filter(
            output_sku__in=skus,
            status=WorkOrder.Status.FINISHED,
            target_date=day,
            finished_at__isnull=False,
        ).values_list("output_sku", "finished_at")
    )
