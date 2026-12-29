"""O que já foi feito não volta à Cozinha quando a quantidade muda (DEV-2026-1915).

Dois pães no Pronto, o café por fazer, e o cliente pede mais um pão: a Cozinha recebia um
ticket de 3 e refazia tudo. Quem pedia um a menos fazia sair um ticket novo com o resto.
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.offerman.models import Collection, CollectionItem, Product
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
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


@pytest.fixture
def order(db):
    """Dois pães no Pronto numa estação, um café por fazer na outra."""
    _world()
    KDSInstance.objects.all().delete()
    order = _ingest()
    KDSTicket.objects.all().delete()
    Order.objects.filter(pk=order.pk).update(status=Order.Status.PREPARING)
    order.refresh_from_db()
    for ref, sku in (("paes", PAO), ("cafes", CAFE)):
        station = KDSInstance.objects.create(ref=ref, name=ref, type="picking")
        collection = Collection.objects.create(ref=ref, name=ref)
        CollectionItem.objects.create(collection=collection, product=Product.objects.get(sku=sku), is_primary=True)
        station.collections.add(collection)
    kds.fire_lines(session_key=order.session_key, lines=kds.order_lines(order))
    KDSTicket.objects.filter(kds_instance__ref="paes").update(status="done", completed_at=timezone.now())
    assert _tickets() == [("paes", "done", 2), ("cafes", "pending", 1)]
    return order


def _tickets(ref: str = "") -> list[tuple]:
    rows = KDSTicket.objects.order_by("pk").select_related("kds_instance")
    return [
        (t.kds_instance.ref, t.status, item["qty"]) for t in rows for item in t.items if not ref or t.kds_instance.ref == ref
    ]


def _paes(quantity: int, event_id: str = "evt-1") -> None:
    _process(
        _patch_event(event_id=event_id),
        final_items=[_line(PAO, "Pão francês", quantity), _line(CAFE, "Café coado", 1)],
    )


def test_mais_um_depois_do_pronto_manda_fazer_so_um(order):
    _paes(3)

    assert _tickets("paes") == [("paes", "done", 2), ("paes", "pending", 1)]
    assert _tickets("cafes") == [("cafes", "pending", 1)]


def test_um_a_menos_depois_do_pronto_nao_manda_fazer_nada(order):
    _paes(1)

    assert _tickets("paes") == [("paes", "done", 1), ("paes", "cancelled", 1)]


def test_desistir_do_que_pediu_a_mais_tira_o_que_ainda_nao_foi_feito(order):
    _paes(4)
    _paes(3, event_id="evt-2")
    assert _tickets("paes") == [("paes", "done", 2), ("paes", "pending", 1), ("paes", "cancelled", 1)]

    _paes(2, event_id="evt-3")

    assert [row for row in _tickets("paes") if row[1] != "cancelled"] == [("paes", "done", 2)]


def test_sem_pronto_a_linha_volta_com_a_quantidade_nova(order):
    KDSTicket.objects.filter(kds_instance__ref="paes").update(status="pending", completed_at=None)

    _paes(3)

    assert _tickets("paes") == [("paes", "cancelled", 2), ("paes", "pending", 3)]
