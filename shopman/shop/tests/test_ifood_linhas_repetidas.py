"""O mesmo item em duas linhas do pedido do iFood entra inteiro (DEV-2026-1272).

O ``items[].id`` do pedido do iFood é o id do item no CARDÁPIO deles (é por ele
que o vínculo de catálogo casa o produto da casa); a linha do pedido tem o seu
próprio ``uniqueId``. Até aqui a linha local usava o id do cardápio como
``line_id``: o cliente que pede o mesmo item duas vezes (com observação ou
complemento diferente) gerava duas linhas com o mesmo ``line_id``, o Core recusa
(``UNIQUE(order, line_id)``), a ingestão inteira desfaz, o PLACED volta a cada
poll e o iFood cancela o pedido em 8 minutos.

O pedido de teste é o fixture real (``fixtures/ifood_order_real.json``) com o
primeiro item repetido, como o iFood manda: mesmo ``id`` e ``externalCode``,
``uniqueId`` próprio.
"""

from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order

from shopman.shop.models import CatalogBinding, CatalogSnapshot, Channel
from shopman.shop.services import ifood_events, ifood_orders

pytestmark = pytest.mark.django_db

_FIXTURE = Path(__file__).parent / "fixtures" / "ifood_order_real.json"


def _real_order() -> dict:
    return json.loads(_FIXTURE.read_text())


def _with_repeated_first_item(order: dict, *, unique_id: str | None, observations: str = "Sem cebola") -> dict:
    order = copy.deepcopy(order)
    repeated = copy.deepcopy(order["items"][0])
    repeated["index"] = len(order["items"]) + 1
    repeated["quantity"] = 2
    repeated["totalPrice"] = 10.0
    repeated["observations"] = observations
    if unique_id is None:
        repeated.pop("uniqueId", None)
    else:
        repeated["uniqueId"] = unique_id
    order["items"].append(repeated)
    return order


def _place(order: dict) -> dict:
    Channel.objects.get_or_create(ref="ifood", defaults={"name": "iFood", "is_active": True})
    events = [{"id": f"evt-{order['id']}", "fullCode": "PLACED", "orderId": order["id"]}]
    with patch("shopman.shop.services.ifood_orders.fetch_order", return_value=order):
        with patch("shopman.shop.services.ifood_events.acknowledge", return_value=True):
            return ifood_events.process_events(events)


def _lines(order_code: str) -> list:
    order = Order.objects.get(channel_ref="ifood", external_ref=order_code)
    return list(order.items.order_by("pk"))


def test_mesmo_item_em_duas_linhas_entra_com_as_duas():
    order = _with_repeated_first_item(_real_order(), unique_id="b3c0e0de-0000-4000-8000-000000000001")

    summary = _place(order)

    assert summary["ingested"] == 1, summary
    lines = _lines(order["id"])
    assert len(lines) == 3
    first, _combo, repeated = lines
    assert first.sku == repeated.sku == "4994"
    assert first.qty == Decimal("1") and repeated.qty == Decimal("2")
    assert first.line_total_q == 500 and repeated.line_total_q == 1000
    assert repeated.meta["observations"] == "Sem cebola"
    assert len({line.line_id for line in lines}) == 3


def test_linha_repetida_sem_unique_id_ou_com_o_mesmo_unique_id_tambem_entra():
    """O iFood pode omitir o ``uniqueId`` ou repeti-lo: a linha local continua única."""
    sem_unique = _with_repeated_first_item(_real_order(), unique_id=None)
    for item in sem_unique["items"]:
        item.pop("uniqueId", None)
    repetido = _with_repeated_first_item(_real_order(), unique_id=_real_order()["items"][0]["uniqueId"])
    repetido["id"] = "outro-pedido-uuid"

    for order in (sem_unique, repetido):
        summary = _place(order)

        assert summary["ingested"] == 1, summary
        lines = _lines(order["id"])
        assert len(lines) == 3
        assert len({line.line_id for line in lines}) == 3
        assert sum(line.qty for line in lines) == Decimal("4")


def test_line_id_e_estavel_entre_leituras_do_mesmo_pedido():
    """O ORDER_PATCHED relê o pedido inteiro e casa linha por ``line_id``: a mesma
    leitura tem de dar os mesmos ids, senão a linha vendida vira linha nova."""
    order = _with_repeated_first_item(_real_order(), unique_id=None)

    primeira = [item["line_id"] for item in ifood_orders.map_order(order)["items"]]
    segunda = [item["line_id"] for item in ifood_orders.map_order(copy.deepcopy(order))["items"]]

    assert primeira == segunda


def test_as_duas_linhas_casam_o_produto_da_casa_pelo_id_do_cardapio():
    """O vínculo de catálogo continua casando pelo id do item no cardápio do iFood."""
    channel, _ = Channel.objects.get_or_create(ref="ifood", defaults={"name": "iFood", "is_active": True})
    order = _with_repeated_first_item(_real_order(), unique_id="b3c0e0de-0000-4000-8000-000000000002")
    item_id = order["items"][0]["id"]
    product = Product.objects.create(sku="PAO-CASA", name="Pão da casa", unit="un", base_price_q=500)
    actor, _ = get_user_model().objects.get_or_create(username="revisor")
    snapshot = CatalogSnapshot.objects.create(
        channel=channel, provider="ifood", account_ref=order["merchant"]["id"], catalog_ref="cat",
        context="DEFAULT", captured_at=timezone.now(), imported_by=actor,
        sha256="0" * 64, raw_json="{}", source="test", item_count=1,
    )
    CatalogBinding.objects.create(
        channel=channel, product=product, provider="ifood", account_ref=order["merchant"]["id"],
        catalog_ref="cat-pao", context="DEFAULT", resource_id=item_id,
        external_product_ref="remote-product", category_ref="remote-category",
        snapshot=snapshot, confirmed_by=actor,
    )

    summary = _place(order)

    assert summary["ingested"] == 1, summary
    first, _combo, repeated = _lines(order["id"])
    assert first.sku == repeated.sku == "PAO-CASA"
    assert first.meta["catalog_link"]["remote_item_id"] == item_id
    assert repeated.meta["catalog_link"]["remote_item_id"] == item_id
