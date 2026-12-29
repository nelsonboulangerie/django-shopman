"""A massa velha sai de onde veio (DEV-2026-1846, #5932).

Registrar a sobra como massa velha é mudar a massa de nome, não criar massa. O que entrou
em ``MASSA-VELHA-<sku>`` sai uma vez, nesta ordem:

1. do que o próprio lote da massa deixou de render: já saiu dos insumos e nunca entrou como massa;
2. da massa registrada, pela régua do consumo;
3. dos insumos da ficha dela, no que faltar (``production_needs.dough_needs``).

Com um lote da massa ainda aberto nada sai: a massa dele não existe no estoque. Quando ele
fecha ou é cancelado, :func:`settle_waiting` acerta o que esperava.
O pão que mistura tudo na própria ficha não tem massa a tirar: os insumos saem com o lote.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

#: ``Move.metadata["source"]`` do que saiu para virar massa velha.
SOURCE = "old_dough_origin"
#: ``Batch.metadata`` da massa velha: de onde ela saiu. Com a chave, não sai de novo.
ORIGIN_KEY = "origin"
#: ``Batch.metadata`` da massa velha: a massa cujo lote aberto ela espera para sair.
WAITS_KEY = "origin_waits_for"


def settle(work_order, *, user=None) -> None:
    """Tira da origem as massas velhas deste lote que ainda não saíram de lugar nenhum."""
    from shopman.craftsman.models import WorkOrder

    with transaction.atomic():
        lots = list(_old_dough(source_work_order_ref=work_order.ref).select_for_update().order_by("pk"))
        waiting = [lot for lot in lots if ORIGIN_KEY not in lot.metadata]
        if not waiting:
            return
        sku, unit = _dough_of(work_order)
        if sku and _is_open(sku, work_order):
            for lot in waiting:
                _mark(lot, WAITS_KEY, sku)
            return
        lost_g = Decimal(0)
        if sku == work_order.output_sku and work_order.status == WorkOrder.Status.FINISHED:
            already = sum((Decimal(lot.metadata[ORIGIN_KEY]["not_yielded_g"]) for lot in lots if lot not in waiting), Decimal(0))
            started = work_order.started_qty or work_order.quantity
            lost_g = max(_convert(started - work_order.finished, unit, "g") - already, Decimal(0))
        for lot in waiting:
            amount_g = Decimal(str(lot.metadata["quantity_g"]))
            not_yielded = min(amount_g, lost_g)
            lost_g -= not_yielded
            if sku and amount_g > not_yielded:
                _take(work_order, lot, sku, _convert(amount_g - not_yielded, "g", unit), unit, user=user)
            _mark(lot, ORIGIN_KEY, {"sku": sku, "not_yielded_g": str(not_yielded)})


def settle_waiting(dough_sku: str) -> None:
    """Um lote de ``dough_sku`` fechou ou foi cancelado: acerta a massa velha que o esperava."""
    from shopman.craftsman.models import WorkOrder

    waiting = _old_dough(**{WAITS_KEY: dough_sku}).exclude(metadata__has_key=ORIGIN_KEY)
    refs = set(waiting.values_list("metadata__source_work_order_ref", flat=True))
    for work_order in WorkOrder.objects.filter(ref__in=refs).select_related("recipe").order_by("pk"):
        settle(work_order)


def _old_dough(**metadata):
    from shopman.stockman.models import Batch

    return Batch.objects.filter(metadata__resource_kind="old_dough", **{f"metadata__{key}": value for key, value in metadata.items()})


def _mark(lot, key: str, value) -> None:
    lot.metadata = {**lot.metadata, key: value}
    lot.save(update_fields=["metadata"])


def _is_open(dough_sku: str, work_order) -> bool:
    """Há lote desta massa por fechar, até hoje ou o próprio?"""
    from shopman.craftsman.models import WorkOrder

    return (
        WorkOrder.objects.filter(output_sku=dough_sku, status__in=(WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED))
        .filter(Q(target_date__lte=timezone.localdate()) | Q(pk=work_order.pk))
        .exists()
    )


def _take(work_order, lot, sku: str, quantity: Decimal, unit: str, *, user) -> None:
    from shopman.shop.handlers.production_alerts import create_stock_shortfall_alert
    from shopman.shop.services.package_opening import open_for_work_order
    from shopman.shop.services.production_needs import dough_needs, take

    needs = dough_needs(sku, quantity, unit)
    open_for_work_order(work_order, needs, user=user)
    short = []
    for need in needs:
        missing = take(
            need, reason=f"Virou massa velha: {lot.ref}", user=user,
            metadata={"source": SOURCE, "batch_ref": lot.ref, "work_order_ref": work_order.ref},
        )
        if missing:
            short.append({"sku": need.sku, "needed": need.quantity, "issued": need.quantity - missing, "short": missing})
    if short:
        create_stock_shortfall_alert(work_order_ref=work_order.ref, output_sku=lot.sku, shortfalls=short)


def _dough_of(work_order) -> tuple[str, str]:
    """``(sku, unidade)`` da massa do lote: ele mesmo, se é de massa; senão o preparo que mais pesa na ficha dele."""
    from shopman.shop.services.production_needs import preparos_of
    from shopman.shop.services.receiving_position import in_house_material_skus

    own = work_order.output_sku
    unit = work_order.recipe._declared_output_unit()
    if _is_mass(unit) and own in in_house_material_skus([own]):
        return own, unit
    weighed = [(_convert(gross, unit, "g"), sku, unit) for sku, unit, gross in preparos_of(work_order) if _is_mass(unit)]
    return max(weighed)[1:] if weighed else ("", "")


def _is_mass(unit: str) -> bool:
    from shopman.utils import units

    return units.dimension(unit) == units.MASS


def _convert(quantity, unit: str, to: str) -> Decimal:
    from shopman.utils import units

    return units.convert(Decimal(str(quantity)), unit, to)
