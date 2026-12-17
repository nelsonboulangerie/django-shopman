"""O seed não pede NFC-e (DEV-2026-1374).

Medido em 17/12/2026 no origin/main: ``seed --flush`` com o emissor fiscal
configurado (o alpha roda com a Focus NFe) deixou ``fiscal.emit_nfce`` na fila para
dois pedidos de cenário (DLV-ACERTADA e DLV-NARUA). Quem a atende é o
directive-worker, fora do processo do seed: a nota de uma venda que não existiu iria
ao emissor de verdade. Carga de dados não é venda: o processo do seed
(``_external.suppress``) não pede nota.
"""

from __future__ import annotations

import pytest
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters import _external
from shopman.shop.directives import FISCAL_EMIT_NFCE
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.services import fiscal
from shopman.shop.tests import _no_show as world

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]

_FISCAL_ON = override_settings(
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_mock",
        "card": "shopman.shop.adapters.payment_mock",
        "cash": None,
        "external": None,
    },
    SHOPMAN_FISCAL_ADAPTER="shopman.backstage.tests.test_pos_counter_handoff_integration.StubFiscalBackend",
    SHOPMAN_FISCAL_EMISSION_RESOLVER="shopman.shop.fiscal_resolvers.eletronic_payment",
)


@pytest.fixture
def paid_order(monkeypatch):
    with _FISCAL_ON:
        fiscal_pool.reset()
        world.make_shop()
        world.product("BOLO", price_q=3000)
        world.lot("BOLO")
        world.produced("BOLO")
        moment = world.at(15)
        monkeypatch.setattr(timezone, "now", lambda: moment)
        order = world.ready_order("SEED-NFCE", [("BOLO", 1, 3000)], held=False, ready_at=world.at(14))
        world.pay(order, "pix")
        order.refresh_from_db()
        yield order
    fiscal_pool.reset()


def _emissions(order: Order):
    return Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref)


def test_seed_process_asks_no_nfce(paid_order, monkeypatch):
    monkeypatch.setattr(_external, "_suppressed_reason", "seed")

    fiscal.emit(paid_order)

    assert not _emissions(paid_order).exists()


def test_outside_the_seed_the_same_order_asks_its_nfce(paid_order):
    fiscal.emit(paid_order)

    assert _emissions(paid_order).count() == 1
