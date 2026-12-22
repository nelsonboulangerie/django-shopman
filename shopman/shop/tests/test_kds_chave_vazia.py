"""Chave de sessão vazia não é origem de cozinha de ninguém (#5716).

``fire_lines`` já recusa a chave vazia: ela casaria com todo pedido e todo ticket
sem chave. O fechamento dos tickets no despacho e a trava da origem seguiam
procurando por ela, e pegavam o pedido mais novo sem chave, de outra venda: no
PostgreSQL isso cruzava com o despacho concorrente que segurava aquele pedido
e esperava a mesma maquininha (deadlock). A corrida real mora em
``shopman/backstage/tests/test_delivery_devices.py``, no gate PostgreSQL.
"""
import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.shop.services import kds

pytestmark = pytest.mark.django_db


def _keyless(ref):
    return Order.objects.create(ref=ref, channel_ref="balcao", status="ready", total_q=1000)


def test_lock_source_of_empty_key_is_nobody():
    _keyless("SEM-CHAVE-A")
    _keyless("SEM-CHAVE-B")

    assert kds._lock_source_for_session("") is None


def test_closing_a_keyless_order_leaves_other_sales_tickets_open():
    own = _keyless("SEM-CHAVE-PROPRIO")
    station = KDSInstance.objects.create(ref="prep-chave-vazia", name="Preparo", type="prep")
    foreign = KDSTicket.objects.create(
        session_key="", kds_instance=station, items=[{"sku": "LANCHE", "name": "Lanche", "qty": 1}], status="pending"
    )

    assert kds.close_open_tickets(own, actor="lab") == 0

    foreign.refresh_from_db()
    assert foreign.status == "pending"
