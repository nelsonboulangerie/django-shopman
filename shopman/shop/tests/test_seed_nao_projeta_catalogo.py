"""O seed não pede projeção do catálogo (DEV-2026-1373).

Medido em 17/12/2026 no origin/main: ``seed --flush`` com os canais de catálogo
configurados (Google Merchant, Meta e iFood, como o alpha liga o Google com
``GOOGLE_MERCHANT_PROJECTION=1``) enfileirou 1032 ``catalog.project_sku``. Os que o
despacho inline não atendeu ficaram na fila (916) ou falhados para nova tentativa
(116): o directive-worker os levaria depois, fora do processo do seed, e o catálogo do
cenário iria para a conta de verdade. Carga de dados não é gesto: o processo do seed
(``_external.suppress``) não pede projeção nenhuma.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from shopman.orderman.models import Directive

from shopman.shop.adapters import _external
from shopman.shop.directives import CATALOG_PROJECT_SKU
from shopman.shop.handlers import catalog_projection
from shopman.shop.models import CatalogSyncState, Shop

pytestmark = pytest.mark.django_db

CHANNELS = ["google-shopping", "meta-catalog", "ifood"]


@pytest.fixture
def channels_configured():
    Shop.objects.create(name="Loja")
    with patch.object(catalog_projection, "_projection_listing_refs", return_value=CHANNELS):
        yield


def _every_request_path(sku: str) -> None:
    """Os caminhos por onde o catálogo pede projeção: produto, preço, pausa e o pedido direto."""
    catalog_projection.on_product_created(sender=None, instance=None, sku=sku)
    catalog_projection.on_product_updated(sender=None, instance=None, sku=sku)
    for ref in CHANNELS:
        catalog_projection.on_price_changed(
            sender=None, instance=None, listing_ref=ref, sku=sku, old_price_q=500, new_price_q=600
        )
        catalog_projection.on_availability_changed(sender=None, instance=None, listing_ref=ref, sku=sku)
        catalog_projection.enqueue_project(sku, ref, trigger="stock_changed")
    catalog_projection.enqueue_display_skus("google-shopping", [sku])


def test_seed_process_asks_no_catalog_projection(channels_configured, monkeypatch):
    monkeypatch.setattr(_external, "_suppressed_reason", "seed")

    _every_request_path("PAO")

    assert not Directive.objects.filter(topic=CATALOG_PROJECT_SKU).exists()
    assert not CatalogSyncState.objects.filter(sku="PAO", status="pending").exists()


def test_outside_the_seed_the_same_paths_still_project(channels_configured):
    _every_request_path("PAO")

    queued = set(
        Directive.objects.filter(topic=CATALOG_PROJECT_SKU).values_list("payload__listing_ref", flat=True)
    )
    assert queued == set(CHANNELS)
