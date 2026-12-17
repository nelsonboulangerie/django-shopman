"""Aviso de etapa que não chegou ao cliente fecha com o pedido entregue ou desfeito (#5402, DEV-2026-1355).

O aviso do próprio fim ("Pedido cancelado") continua de gente.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact
from shopman.shop.handlers.notification import NotificationSendHandler
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def shop(db):
    return Shop.objects.create(name="Loja")


def _failed_notice(ref, status, template):
    Order.objects.create(ref=ref, channel_ref="pdv", status=status, total_q=1000)
    NotificationSendHandler()._escalate(ref, template, None, no_receipt=True)
    return OperatorAlert.objects.get(type="notification_failed", order_ref=ref)


def _closed_by(alert):
    alert.refresh_from_db()
    return alert.resolved_by if alert.resolved_at else None


def test_stage_notice_alert_of_a_finished_order_closes():
    confirmed = _failed_notice("PDV-ETAPA-C1", "completed", "order_accepted")
    legacy = OperatorAlert.objects.create(
        type="notification_failed", severity="error", order_ref="PDV-ETAPA-X1",
        message="O aviso 'order_accepted' do pedido PDV-ETAPA-X1 foi aceito pelo provedor, mas nenhum "
        "canal devolveu comprovante de entrega. Confirme com o cliente que ele recebeu.",
    )
    Order.objects.create(ref="PDV-ETAPA-X1", channel_ref="pdv", status="cancelled", total_q=1000)
    assert resolve_alerts_ended_by_fact() == 2
    assert _closed_by(confirmed) == "sistema: pedido já entregue"
    assert _closed_by(legacy) == "sistema: pedido já desfeito"


def test_notice_of_the_end_and_notice_of_a_live_order_stay_open():
    cancelled_notice = _failed_notice("PDV-ETAPA-X2", "cancelled", "order_cancelled")
    live = _failed_notice("PDV-ETAPA-P1", "preparing", "order_accepted")
    assert resolve_alerts_ended_by_fact() == 0
    assert _closed_by(cancelled_notice) is None, "o cliente pode não saber que o pedido foi cancelado"
    assert _closed_by(live) is None
