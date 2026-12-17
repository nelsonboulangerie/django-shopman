"""O aviso "pedido atrasado aqui em relação ao iFood" fecha quando o pedido fecha.

Medido no alpha em 16/12/2026: o aviso do IFOOD-261112-3417 seguia aberto no
Gestor desde 19/11, com o pedido concluído no mesmo dia. O aviso pede "Encerre o
pedido aqui"; encerrado, ele perde o objeto. O do pedido que segue aberto fica.
"""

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


@pytest.fixture(autouse=True)
def isolated_ifood_config():
    with override_settings(SHOPMAN_IFOOD={"merchant_id": "test-store"}):
        yield


def _order(ref, status):
    seen = (timezone.now() - timedelta(days=5)).isoformat()
    return Order.objects.create(
        ref=ref,
        channel_ref="ifood",
        external_ref=ref,
        status=status,
        data={
            "fulfillment_type": "delivery",
            "payment": {"method": "external", "status": "paid"},
            "ifood": {
                "is_test": False,
                "delivered_by": "IFOOD",
                "remote_confirmed": {"event_id": f"cfm-{ref}", "observed_at": seen},
                "remote_dispatched": {"event_id": f"dsp-{ref}", "observed_at": seen},
            },
        },
    )


def _alert(order_ref):
    return OperatorAlert.objects.get(type=ALERT_TYPE, order_ref=order_ref)


@pytest.mark.parametrize("final", [Order.Status.COMPLETED, Order.Status.CANCELLED, Order.Status.RETURNED])
def test_aviso_fecha_quando_o_pedido_fecha_aqui(final):
    order = _order("IFOOD-261112-3417", Order.Status.ACCEPTED)
    call_command("reconcile_ifood_orders", stdout=StringIO())
    assert _alert(order.ref).resolved_at is None

    Order.objects.filter(pk=order.pk).update(status=final)
    out = StringIO()
    call_command("reconcile_ifood_orders", stdout=out)

    alert = _alert(order.ref)
    assert alert.resolved_at is not None
    assert alert.resolved_by == "sistema: pedido encerrado aqui"
    assert "1 aviso(s) de pedido já encerrado aqui fechado(s)" in out.getvalue()


def test_aviso_do_pedido_ainda_aberto_continua():
    _order("IFOOD-261205-2013", Order.Status.ACCEPTED)
    closed = _order("IFOOD-261112-3417", Order.Status.ACCEPTED)
    call_command("reconcile_ifood_orders", stdout=StringIO())
    Order.objects.filter(pk=closed.pk).update(status=Order.Status.COMPLETED)

    call_command("reconcile_ifood_orders", stdout=StringIO())

    assert _alert("IFOOD-261205-2013").resolved_at is None
    assert _alert("IFOOD-261112-3417").resolved_at is not None
    assert OperatorAlert.objects.filter(type=ALERT_TYPE, order_ref="IFOOD-261205-2013").count() == 1


def test_entregue_nao_e_encerrado_e_o_aviso_continua():
    order = _order("IFOOD-261211-4067", Order.Status.ACCEPTED)
    call_command("reconcile_ifood_orders", stdout=StringIO())
    Order.objects.filter(pk=order.pk).update(status=Order.Status.DELIVERED)

    call_command("reconcile_ifood_orders", stdout=StringIO())

    assert _alert(order.ref).resolved_at is None


def test_pedido_que_o_proprio_ciclo_encerra_sai_com_o_aviso_fechado():
    order = _order("IFOOD-261205-6358", Order.Status.PREPARING)
    call_command("reconcile_ifood_orders", stdout=StringIO())
    assert _alert(order.ref).resolved_at is None

    # O CON chega agora: o ciclo leva o pedido a concluído e fecha o aviso junto.
    data = dict(order.data)
    data["ifood"] = {
        **data["ifood"],
        "remote_concluded": {"event_id": "con", "observed_at": timezone.now().isoformat()},
    }
    Order.objects.filter(pk=order.pk).update(data=data)
    call_command("reconcile_ifood_orders", stdout=StringIO())

    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    assert _alert(order.ref).resolved_at is not None
