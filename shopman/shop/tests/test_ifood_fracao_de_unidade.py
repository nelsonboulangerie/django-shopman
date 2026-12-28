"""Pedido pago no iFood com fração de item por unidade entra e avisa quem prepara."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from shopman.offerman.models import Product

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import ifood_ingest

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def channel():
    Channel.objects.create(ref="ifood", name="iFood", is_active=True)


def _payload(*, code: str, sku: str, name: str, qty) -> dict:
    return {
        "order_code": code,
        "items": [{"sku": sku, "name": name, "qty": qty, "unit_price_q": 500}],
    }


def _ingest(payload: dict):
    with patch.object(ifood_ingest.order_changed, "send"):
        return ifood_ingest.ingest(payload)


def test_fracao_de_item_por_unidade_entra_e_avisa():
    Product.objects.create(sku="CROISSANT", name="Croissant", unit="un", base_price_q=500)

    order = _ingest(_payload(code="fraction-unit", sku="CROISSANT", name="Croissant", qty=0.5))

    assert order.items.get().qty == Decimal("0.5")
    alerts = list(OperatorAlert.objects.filter(type="ifood_unit_fraction"))
    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.order_ref == order.ref
    assert order.ref in alert.message
    assert "Croissant" in alert.message
    assert "0,5" in alert.message


def test_varios_itens_em_fracao_saem_num_aviso_so():
    for sku, name in (("CROISSANT", "Croissant"), ("PAO", "Pão")):
        Product.objects.create(sku=sku, name=name, unit="un", base_price_q=500)

    _ingest({"order_code": "two-fractions", "items": [
        {"sku": "CROISSANT", "name": "Croissant", "qty": 0.5, "unit_price_q": 500},
        {"sku": "PAO", "name": "Pão", "qty": "1.25", "unit_price_q": 500},
    ]})

    alerts = list(OperatorAlert.objects.filter(type="ifood_unit_fraction"))
    assert len(alerts) == 1
    assert "0,5 de Croissant e 1,25 de Pão, que se vendem por unidade" in alerts[0].message


def test_fracao_de_item_vendido_por_peso_nao_avisa():
    Product.objects.create(sku="QUEIJO", name="Queijo", unit="kg", base_price_q=500)

    order = _ingest(_payload(code="fraction-weight", sku="QUEIJO", name="Queijo", qty=0.5))

    assert order.items.get().qty == Decimal("0.5")
    assert not OperatorAlert.objects.filter(type="ifood_unit_fraction").exists()


def test_quantidade_inteira_recebida_com_decimal_nao_avisa():
    Product.objects.create(sku="PAO", name="Pão", unit="un", base_price_q=500)

    _ingest(_payload(code="whole-unit", sku="PAO", name="Pão", qty=2.0))

    assert not OperatorAlert.objects.filter(type="ifood_unit_fraction").exists()


def test_repetir_aviso_do_mesmo_pedido_nao_duplica():
    Product.objects.create(sku="CROISSANT", name="Croissant", unit="un", base_price_q=500)
    payload = _payload(code="same-order", sku="CROISSANT", name="Croissant", qty=0.5)
    order = _ingest(payload)

    warn = getattr(ifood_ingest, "_warn_unit_fractions", None)
    assert warn is not None
    warn(
        order, ifood_ingest.normalize_items(payload["items"], channel_ref="ifood")
    )

    assert OperatorAlert.objects.filter(type="ifood_unit_fraction", order_ref=order.ref).count() == 1
