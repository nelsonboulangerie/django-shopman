"""O aviso "pedido atrasado aqui em relação ao iFood" fecha quando o pedido fecha (alpha, 3417, 16/12/2026)."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.management.commands.reconcile_ifood_orders import ALERT_TYPE

pytestmark = pytest.mark.django_db
S = Order.Status


@pytest.fixture(autouse=True)
def isolated_ifood_config():
    with override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}):
        yield


def _order(ref, status):
    old = {"event_id": ref, "observed_at": (timezone.now() - timedelta(days=5)).isoformat()}
    ifood = {"is_test": False, "delivered_by": "IFOOD", "remote_confirmed": old, "remote_dispatched": old}
    data = {"fulfillment_type": "delivery", "payment": {"method": "external", "status": "paid"}, "ifood": ifood}
    order = Order.objects.create(ref=ref, channel_ref="ifood", external_ref=ref, status=status, data=data)
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=5))  # tão velho quanto os fatos
    return order


def _cycle():
    out = StringIO()
    call_command("reconcile_ifood_orders", stdout=out)
    return out.getvalue()


def _open(ref):
    return OperatorAlert.objects.get(type=ALERT_TYPE, order_ref=ref).resolved_at is None


@pytest.mark.parametrize(
    ("status", "closes"), [(S.COMPLETED, True), (S.CANCELLED, True), (S.RETURNED, True), (S.DELIVERED, False)]
)
def test_aviso_fecha_so_quando_o_pedido_fecha_aqui(status, closes):
    order, other = _order("IFOOD-261112-3417", S.ACCEPTED), _order("IFOOD-261205-2013", S.ACCEPTED)
    _cycle()
    assert _open(order.ref) and _open(other.ref)

    Order.objects.filter(pk=order.pk).update(status=status)
    out = _cycle()

    assert _open(order.ref) is not closes
    assert _open(other.ref)
    if closes:
        alert = OperatorAlert.objects.get(type=ALERT_TYPE, order_ref=order.ref)
        assert alert.resolved_by == "sistema: pedido em dia com o iFood"
        assert "1 aviso(s) de pedido que já não está atrasado fechado(s)" in out


def test_pedido_que_o_proprio_ciclo_encerra_sai_com_o_aviso_fechado():
    order = _order("IFOOD-261205-6358", S.PREPARING)
    _cycle()
    data = order.data
    data["ifood"]["remote_concluded"] = {"event_id": "con", "observed_at": timezone.now().isoformat()}
    Order.objects.filter(pk=order.pk).update(data=data)
    _cycle()
    order.refresh_from_db()
    assert order.status == S.COMPLETED
    assert not _open(order.ref)
