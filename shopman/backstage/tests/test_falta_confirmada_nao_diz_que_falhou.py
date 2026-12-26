"""A fornada que fecha com a falta confirmada não ganha aviso de que falhou (DEV-2026-1361).

No alpha, todo dia desde 09/12, a fornada diária da TRADI fecha com a falta de
massa confirmada e, logo depois de fechar, ganha um ``production_stock_short``
de severidade erro: "Produção WO-... falhou por estoque insuficiente". A fornada
não falhou, e a varredura o fecha 5 minutos depois como "lote já fechado"
(136062, 139814 e 139829 nas últimas 72 h). O que fica do gesto é o evento
``SHORTAGE_OVERRIDDEN`` (quem confirmou, por quê, a falta exata) e, quando a baixa
saiu menor que a ficha, o aviso de sub-baixa que pede a contagem.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrder, WorkOrderEvent
from shopman.stockman.models import Position, PositionKind

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import production
from shopman.backstage.services.production import ProductionStockShortError

pytestmark = pytest.mark.django_db

SKU = "PAO-FALTA-CONFIRMADA"
FLOUR = "INS-FARINHA-FALTA-CONFIRMADA"


@pytest.fixture
def recipe(db):
    Position.objects.get_or_create(
        ref="vitrine",
        defaults={"name": "Vitrine", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    recipe = Recipe.objects.create(ref="rc-falta-confirmada", name="Pão", output_sku=SKU, batch_size=Decimal("1"))
    RecipeItem.objects.create(recipe=recipe, input_sku=FLOUR, quantity=Decimal("0.5"), unit="kg")
    return recipe


def _quick_finish(recipe, **extra):
    return production.apply_quick_finish(
        recipe_id=recipe.pk,
        quantity=Decimal("10"),
        position_id=None,
        actor="production:op",
        idempotency_key="falta-confirmada",
        **extra,
    )


def test_fornada_com_falta_confirmada_fecha_sem_aviso_de_que_falhou(recipe):
    with pytest.raises(ProductionStockShortError) as blocked:
        _quick_finish(recipe)
    # A recusa desfaz o lote avulso (#5947): não fica aviso sobre um lote que não existe.
    assert not OperatorAlert.objects.filter(type="production_stock_short").exists()
    _, ref, _ = _quick_finish(
        recipe,
        force=True,
        override_reason="Falta confirmada pelo responsável",
        approved_shortage=production.production_shortage_snapshot(blocked.value),
    )

    work_order = WorkOrder.objects.get(ref=ref)
    assert work_order.status == WorkOrder.Status.FINISHED
    assert list(
        OperatorAlert.objects.filter(type="production_stock_short", resolved_at__isnull=True).values_list(
            "message", flat=True
        )
    ) == []
    override = WorkOrderEvent.objects.get(work_order=work_order, kind=WorkOrderEvent.Kind.SHORTAGE_OVERRIDDEN)
    assert override.actor == "production:op"
    assert override.payload["reason"] == "Falta confirmada pelo responsável"
    assert [item["sku"] for item in override.payload["impact"]["missing"]] == [FLOUR]


def test_lote_comum_barrado_segue_avisando(recipe):
    """O lote que já existia continua aberto depois da recusa, e o aviso fala dele."""
    lote = craft.plan(recipe, 10, date=timezone.localdate())
    craft.start(lote, quantity=10, actor="production:op")
    lote.refresh_from_db()
    with pytest.raises(ProductionStockShortError):
        production.apply_finish(
            work_order_id=lote.pk, quantity=10, actor="production:op", expected_rev=lote.rev, idempotency_key="comum"
        )
    assert OperatorAlert.objects.get(type="production_stock_short").order_ref == lote.ref
