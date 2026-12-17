"""Aviso de encomenda acima do plano fecha quando o pedido é desfeito ou entregue (DEV-2026-1353).

O aviso diz à Produção "Planeje mais N para a data ou combine outra data com o
cliente". Ele só fechava quando um plano novo cobria a demanda (``demand_anchor``).
A encomenda NB-261203-S79 foi cancelada no alpha em 04/12/2026 e o aviso ficou aberto,
pedindo produção para um pedido que não existe mais; a issue #4025 da ponte de
incidentes, que fecha depois de 24 h verdes, ficou aberta junto. Pedido desfeito ou
entregue encerra o aviso, na hora e retroativamente, como o ``stock_hold_gap``.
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


def _over_plan(ref):
    create_operator_alert(
        type=DEMAND_OVER_PLAN_ALERT, severity="warning", order_ref=ref,
        message=f"Encomenda {ref}: 1 Croque para 04/12, e o plano da data cobre 0.",
        dedupe_key=f"Croque {ref}",
    )
    return OperatorAlert.objects.get(type=DEMAND_OVER_PLAN_ALERT, order_ref=ref)


def _closed_by(alert):
    alert.refresh_from_db()
    return alert.resolved_by if alert.resolved_at else None


def test_cancelled_order_ends_the_over_plan_alert_when_it_changes(django_capture_on_commit_callbacks):
    order = Order.objects.create(ref="WEB-ENC-C1", channel_ref="web", status="cancelled", total_q=1000)
    alert = _over_plan(order.ref)
    with django_capture_on_commit_callbacks(execute=True):
        on_order_changed(None, order=order, event_type="status_changed", actor="cliente")
    assert _closed_by(alert) == "order-status:cliente"


def test_over_plan_alert_of_a_finished_order_closes_and_of_a_live_order_stays():
    Order.objects.create(ref="WEB-ENC-C2", channel_ref="web", status="cancelled", total_q=1000)
    Order.objects.create(ref="WEB-ENC-D1", channel_ref="web", status="completed", total_q=1000)
    Order.objects.create(ref="WEB-ENC-P1", channel_ref="web", status="confirmed", total_q=1000)
    cancelled = _over_plan("WEB-ENC-C2")
    delivered = _over_plan("WEB-ENC-D1")
    live = _over_plan("WEB-ENC-P1")

    assert resolve_alerts_ended_by_fact() == 2
    assert _closed_by(cancelled) == "sistema: pedido já desfeito"
    assert _closed_by(delivered) == "sistema: pedido já entregue"
    assert _closed_by(live) is None, "a encomenda segue de pé: a Produção ainda precisa planejar"
