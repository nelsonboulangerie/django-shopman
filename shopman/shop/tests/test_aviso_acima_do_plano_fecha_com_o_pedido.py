"""Aviso de encomenda acima do plano fecha com o pedido desfeito ou entregue (#5398, DEV-2026-1353).

A NB-261203-S79 foi cancelada no alpha em 04/12/2026 e o aviso "Planeje mais N" ficou
aberto, prendendo a #4025 da ponte de incidentes. Fecha na hora e retroativamente.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.alert_resolution import on_order_changed, resolve_alerts_ended_by_fact
from shopman.shop.models import Shop
from shopman.shop.services.observability import create_operator_alert
from shopman.shop.services.stock import DEMAND_OVER_PLAN_ALERT

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def shop(db):
    return Shop.objects.create(name="Loja")


def _over_plan(ref, status):
    order = Order.objects.create(ref=ref, channel_ref="web", status=status, total_q=1000)
    create_operator_alert(type=DEMAND_OVER_PLAN_ALERT, severity="warning", order_ref=ref,
                          message=f"Encomenda {ref}: planeje mais 1 para 04/12.", dedupe_key=f"Croque {ref}")
    return order, OperatorAlert.objects.get(type=DEMAND_OVER_PLAN_ALERT, order_ref=ref)


def _closed_by(alert):
    alert.refresh_from_db()
    return alert.resolved_by if alert.resolved_at else None


def test_cancelled_order_ends_the_over_plan_alert_when_it_changes(django_capture_on_commit_callbacks):
    order, alert = _over_plan("WEB-ENC-C1", "cancelled")
    with django_capture_on_commit_callbacks(execute=True):
        on_order_changed(None, order=order, event_type="status_changed", actor="cliente")
    assert _closed_by(alert) == "order-status:cliente"


def test_over_plan_alert_of_a_finished_order_closes_and_of_a_live_order_stays():
    _, cancelled = _over_plan("WEB-ENC-C2", "cancelled")
    _, delivered = _over_plan("WEB-ENC-D1", "completed")
    _, live = _over_plan("WEB-ENC-P1", "confirmed")
    assert resolve_alerts_ended_by_fact() == 2
    assert _closed_by(cancelled) == "sistema: pedido já desfeito"
    assert _closed_by(delivered) == "sistema: pedido já entregue"
    assert _closed_by(live) is None, "a encomenda segue de pé: a Produção ainda precisa planejar"
