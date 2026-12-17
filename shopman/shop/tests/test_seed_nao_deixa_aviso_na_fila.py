"""O seed não deixa aviso ao cliente na fila (DEV-2026-1376).

Medido em 17/12/2026 no origin/main: depois do ``seed --flush``, três
``notification.send`` dos pedidos de entrega do cenário (DLV-ACERTADA e DLV-NARUA,
saiu e entregue) ficaram ``queued``. Nasceram dentro de outro handler, sem despacho na
hora, e quem os atende é o directive-worker, fora do processo do seed e sem a
supressão: a mensagem iria pelo ManyChat ou SMS para os telefones do cenário. O
handler de notificação só pula o que o próprio seed despacha. Carga de dados não pede
aviso: o processo do seed (``_external.suppress``) não cria a Directive.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters import _external
from shopman.shop.services import notification

pytestmark = pytest.mark.django_db

TEMPLATES = ["order_confirmed", "order_dispatched", "order_delivered"]


def _order() -> Order:
    return Order.objects.create(ref="SEED-AVISO", channel_ref="web", total_q=1000, data={})


@pytest.mark.parametrize("reason", ["seed", ""])
def test_seed_process_leaves_no_customer_notice_queued(monkeypatch, reason):
    monkeypatch.setattr(_external, "_suppressed_reason", None)
    _external.suppress(reason)
    order = _order()

    for template in TEMPLATES:
        notification.send(order, template)

    assert not Directive.objects.filter(topic=notification.TOPIC, payload__order_ref=order.ref).exists()


def test_outside_the_seed_each_notice_is_queued():
    order = _order()

    for template in TEMPLATES:
        notification.send(order, template)

    queued = Directive.objects.filter(topic=notification.TOPIC, payload__order_ref=order.ref)
    assert sorted(queued.values_list("payload__template", flat=True)) == sorted(TEMPLATES)
