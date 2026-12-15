"""Aviso de lote que o resolvedor fecharia nem nasce (#5175).

Medido no alpha em 14/12/2026: o heartbeat ``production.late_check`` criava a cada
15 minutos ``production_late`` e ``production_forgotten`` para os 64 lotes do seed;
uns 5 minutos depois ``resolve_alerts_ended_by_fact`` os fechava como "lote do
seed"; o dedupe do criador só olha aviso aberto, então a batida seguinte os criava
de novo. Cerca de 6 mil avisos por dia, cada um com dois eventos SSE para o Gestor.

A regra é uma só (``alert_resolution.work_order_alert_end``): quem cria pergunta a
ela antes, e o lote real atrasado segue avisando.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.orderman.models import Directive

from shopman.backstage.models import OperatorAlert
from shopman.shop.directives import PRODUCTION_LATE_CHECK
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.handlers.production_alerts import ProductionLateCheckHandler

pytestmark = pytest.mark.django_db

PRODUCTION_TYPES = ("production_late", "production_forgotten", "production_unfinished")


@pytest.fixture
def recipe(db):
    return Recipe.objects.create(
        ref="pao-frances", name="Pão Francês", output_sku="PAO-FRANCES", batch_size=1,
        meta={"max_started_minutes": 60},
    )


def _lot(recipe, *, status, days_ago=0, started_hours_ago=None, source_ref="", meta=None):
    today = timezone.localdate()
    started_at = timezone.now() - timedelta(hours=started_hours_ago) if started_hours_ago else None
    return WorkOrder.objects.create(
        recipe=recipe, output_sku=recipe.output_sku, quantity=10, status=status,
        target_date=today - timedelta(days=days_ago), started_at=started_at,
        source_ref=source_ref, meta=meta or {},
    )


def _heartbeat() -> None:
    directive = Directive.objects.create(topic=PRODUCTION_LATE_CHECK, status="running", payload={})
    ProductionLateCheckHandler().handle(message=directive, ctx={})
    Directive.objects.filter(topic=PRODUCTION_LATE_CHECK).delete()


def _alerts(refs):
    return OperatorAlert.objects.filter(type__in=PRODUCTION_TYPES, order_ref__in=refs)


def test_heartbeat_twice_creates_no_seed_alert_and_real_late_lot_still_alerts(recipe):
    seed_refs = [
        _lot(recipe, status=WorkOrder.Status.PLANNED, days_ago=3,
             source_ref="seed:production:history-1:2026-09-24:pao-frances").ref,
        _lot(recipe, status=WorkOrder.Status.STARTED, days_ago=3, started_hours_ago=80,
             source_ref="seed:production:history-1:2026-09-24:pao-frances-2").ref,
        _lot(recipe, status=WorkOrder.Status.STARTED, started_hours_ago=2,
             meta={"seed": True, "scope": "qa-stuck"}).ref,
    ]
    real_late = _lot(recipe, status=WorkOrder.Status.STARTED, started_hours_ago=2)
    real_forgotten = _lot(recipe, status=WorkOrder.Status.PLANNED, days_ago=1)
    real_unfinished = _lot(recipe, status=WorkOrder.Status.STARTED, days_ago=1, started_hours_ago=0.5)

    _heartbeat()
    resolve_alerts_ended_by_fact()
    _heartbeat()

    assert list(_alerts(seed_refs).values_list("type", "order_ref", "resolved_by")) == []
    real_refs = [real_late.ref, real_forgotten.ref, real_unfinished.ref]
    assert set(_alerts(real_refs).values_list("type", "order_ref", "resolved_at")) == {
        ("production_late", real_late.ref, None),
        ("production_forgotten", real_forgotten.ref, None),
        ("production_unfinished", real_unfinished.ref, None),
    }
