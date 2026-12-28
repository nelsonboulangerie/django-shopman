"""Contar zero na abertura diz que o item tem controle de estoque (DEV-2026-1872)."""

from decimal import Decimal as D

import pytest
from django.contrib.auth import get_user_model
from shopman.buyman.models import Material
from shopman.offerman.models import Product
from shopman.stockman.models import Move, Position, PositionKind, Quant

from shopman.backstage.services.purchase_count import submit_count
from shopman.shop.models import Channel, Shop
from shopman.shop.services import availability

pytestmark = pytest.mark.django_db
SKU = "TONICA-ROSE"


@pytest.fixture
def tonica():
    """A revenda que a casa nunca comprou: cadastro de compra e de venda, saldo nenhum."""
    Shop.objects.create(name="Nelson", brand_name="Nelson")
    Channel.objects.create(ref="pdv", name="PDV", is_active=True)
    Position.objects.create(ref="deposito", name="Depósito", kind=PositionKind.PHYSICAL, is_default=True)
    Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    Material.objects.create(sku=SKU, name="Tônica rosé", unit="un")
    return Product.objects.create(sku=SKU, name="Tônica rosé", unit="un", base_price_q=1200, is_published=True, is_sellable=True)


def _contar(qty, reason="Contagem de abertura"):
    user = get_user_model().objects.get_or_create(username="marina")[0]
    return submit_count({"counts": [{"materialSku": SKU, "countedQty": qty, "reason": reason}]}, user=user)


def _vende(qty):
    return availability.check(SKU, D(qty), channel_ref="pdv")["ok"]


def test_item_contado_em_zero_para_de_vender_sem_limite(tonica):
    assert _vende("40"), "sem saldo na vida, o sistema não tem limite para o item"

    _projection, message, *_rest = _contar("0", reason="")

    assert not _vende("1"), "contado em zero, não há o que vender"
    assert "sem divergência" in message
    assert not Move.objects.filter(quant__sku=SKU).exists(), "zero contado contra zero não é movimento"


def test_item_contado_vende_ate_o_contado(tonica):
    _contar("6")

    assert _vende("6")
    assert not _vende("7")
    assert sum(quant.quantity for quant in Quant.objects.filter(sku=SKU)) == D("6")


def test_repetir_a_contagem_nao_muda_o_saldo(tonica):
    _contar("6")
    _contar("6")

    assert sum(quant.quantity for quant in Quant.objects.filter(sku=SKU)) == D("6")
