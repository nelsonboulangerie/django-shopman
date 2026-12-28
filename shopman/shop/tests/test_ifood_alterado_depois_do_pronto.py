"""O pedido Pronto que ganhou um item deixa de estar Pronto (DEV-2026-1930).

O cliente do iFood acrescentava um café depois do Pronto: a Cozinha recebia o ticket, o
Gestor seguia dizendo Pronto, e despachar fechava o ticket como feito. A sacola saía sem o
café que o cliente pagou.
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order

from shopman.backstage.models import KDSTicket
from shopman.shop.services import kds
from shopman.shop.tests.test_ifood_order_patched_reconciliation import (
    CAFE,
    PAO,
    _ingest,
    _line,
    _patch_event,
    _process,
    _world,
)

pytestmark = pytest.mark.django_db

PAES = _line(PAO, "Pão francês", 2)
CAFES = _line(CAFE, "Café coado", 1)


@pytest.fixture
def order(db):
    """A Cozinha deu Pronto em tudo, e o pedido está Pronto."""
    _world()
    Product.objects.create(sku="AGUA", name="Água", base_price_q=500, is_published=True, is_sellable=True)
    order = _ingest()
    if not KDSTicket.objects.filter(session_key=order.session_key).exists():
        kds.fire_lines(session_key=order.session_key, lines=kds.order_lines(order))
    KDSTicket.objects.filter(session_key=order.session_key).update(status="done", completed_at=timezone.now())
    Order.objects.filter(pk=order.pk).update(status=Order.Status.READY)
    order.refresh_from_db()
    return order


def _open_items() -> list[tuple]:
    tickets = KDSTicket.objects.filter(status__in=["pending", "in_progress"])
    return [(item["sku"], item["qty"]) for ticket in tickets for item in ticket.items]


def test_o_item_novo_devolve_o_pedido_ao_preparo(order):
    _process(_patch_event(change_type="ADD_ITEMS"), final_items=[PAES, CAFES, _line("AGUA", "Água", 1)])

    order.refresh_from_db()
    assert _open_items() == [("AGUA", 1)]
    assert order.status == Order.Status.PREPARING, "o pedido seguia Pronto com item por fazer"


def test_o_pronto_do_item_novo_deixa_o_pedido_pronto_de_novo(order, django_capture_on_commit_callbacks):
    _process(_patch_event(change_type="ADD_ITEMS"), final_items=[PAES, CAFES, _line("AGUA", "Água", 1)])

    ticket = KDSTicket.objects.get(status="pending")
    with django_capture_on_commit_callbacks(execute=True):
        assert kds.complete_ticket(ticket, actor="rafael")

    order.refresh_from_db()
    assert order.status == Order.Status.READY


def test_tirar_um_item_nao_tira_o_pedido_do_pronto(order):
    _process(_patch_event(change_type="DELETE_ITEMS"), final_items=[PAES])

    order.refresh_from_db()
    assert _open_items() == []
    assert order.status == Order.Status.READY
