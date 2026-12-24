"""Saldo menor que 1 do que se vende por unidade é esgotado; por peso, é saldo (#5857).

O croque tira 0,2 do pão: com 0,8 na vitrine, o PDV e a loja mostravam o pão como
disponível, e a venda de 1 era recusada.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.stockman import stock
from shopman.stockman.models import Position

from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db

PAO = "PAO"


@pytest.fixture(autouse=True)
def casa(db):
    Shop.objects.create(name="Loja", brand_name="Loja")
    for ref in ("pdv", "web"):
        Channel.objects.update_or_create(
            ref=ref, defaults={"name": ref, "is_active": True, "config": {"stock": {"safety_margin": 0}}},
        )
        Listing.objects.create(ref=ref, name=ref, is_active=True)
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)


def _produto(unit: str, *, sku: str = PAO, policy: str = "planned_ok") -> Product:
    product = Product.objects.create(
        sku=sku, name=sku, unit=unit, base_price_q=2000, availability_policy=policy, is_published=True, is_sellable=True,
    )
    for listing in Listing.objects.all():
        ListingItem.objects.create(listing=listing, product=product, price_q=2000)
    return product


def _entra(qty: str, *, day=None) -> None:
    stock.receive(
        quantity=Decimal(qty), sku=PAO, position=Position.objects.get(ref="vitrine"), target_date=day, reason="teste",
    )


def _pdv(sku: str = PAO) -> tuple[bool, int | None]:
    """``(esgotado, restam)``, o que a grade do PDV mostra."""
    from shopman.backstage.projections.pos import _grid_stock

    sold_out, left = _grid_stock([sku])
    return sku in sold_out, left.get(sku)


def _loja(sku: str = PAO):
    """O cartão do cardápio."""
    from shopman.storefront.presentation.catalog import build_catalog_items_for_skus

    [item] = build_catalog_items_for_skus([sku], channel_ref="web")
    return item


def test_por_unidade_com_menos_de_um_aparece_esgotado_nas_duas_telas():
    _produto("un")
    _entra("0.8")
    assert _pdv() == (True, None)
    item = _loja()
    assert (item.availability.value, item.can_add_to_cart) == ("unavailable", False)


def test_por_peso_com_menos_de_um_segue_a_venda_nas_duas_telas():
    _produto("kg")
    _entra("0.5")
    assert _pdv()[0] is False
    assert _loja().can_add_to_cart is True


def test_por_unidade_com_um_inteiro_ou_mais_segue_a_venda():
    _produto("un")
    _entra("1.8")
    assert _pdv() == (False, 1)
    assert _loja().can_add_to_cart is True


def test_sem_teto_de_estoque_segue_a_venda():
    _produto("un", policy="demand_ok")
    _entra("0.8")
    assert _pdv()[0] is False
    assert _loja().can_add_to_cart is True


def test_com_fornada_de_hoje_o_pao_volta_a_venda():
    _produto("un")
    _entra("0.8")
    _entra("10", day=timezone.localdate())
    assert _pdv() == (False, 10)


def test_kit_que_leva_meia_peca_ainda_se_monta():
    pao = _produto("un")
    kit = _produto("un", sku="KIT")
    ProductComponent.objects.create(parent=kit, component=pao, qty=Decimal("0.5"))
    _entra("0.8")
    assert _loja("KIT").can_add_to_cart is True
    assert _pdv("KIT")[0] is False


def test_o_reservado_da_propria_sacola_conta():
    """Quem pôs o último pão na sacola não vê o cartão virar esgotado."""
    from shopman.shop.projections import catalog_context

    _produto("un")
    _entra("0.8")
    raw = catalog_context.availability_for_skus([PAO], channel_ref="web")[PAO]
    own = catalog_context.availability_with_own_hold(raw, 1)
    assert catalog_context.basic_availability(own, is_sellable=True, low_stock_threshold=0).can_add_to_cart is True
    assert catalog_context.basic_availability(raw, is_sellable=True, low_stock_threshold=0).can_add_to_cart is False


def test_a_loja_oferece_a_fornada_de_amanha_e_nao_o_pao_comecado():
    from shopman.shop.projections import catalog_context

    _produto("un")
    raw = {"sku": PAO, "is_tracked": True, "is_planned": True, "availability_policy": "planned_ok",
           "available": Decimal("0.8"), "ready_physical": Decimal("0.8"), "total_promisable": Decimal("10")}
    got = catalog_context.basic_availability(raw, is_sellable=True, low_stock_threshold=0)
    assert (got.status, got.available_qty) == ("planned_ok", 10)


def _poe_na_sacola(client, qty: int):
    return client.put(f"/api/v1/cart/skus/{PAO}/", data={"qty": qty}, content_type="application/json")


def test_a_recusa_da_sacola_nao_oferece_fracao(client):
    _produto("un")
    _entra("0.8")
    body = _poe_na_sacola(client, 1).json()
    assert body["detail"] == "Não está disponível agora."
    assert "set_available_qty" not in [action["ref"] for action in body["actions"]]


def test_a_recusa_da_sacola_oferece_as_inteiras(client):
    _produto("un")
    _entra("1.8")
    body = _poe_na_sacola(client, 3).json()
    assert body["detail"] == "Estoque disponível agora: 1 unidade disponível."


@pytest.mark.parametrize(("unit", "aceita"), [("un", False), ("kg", True)])
def test_so_o_vendido_por_peso_reserva_fracao(unit, aceita):
    from shopman.shop.services import availability

    _produto(unit)
    _entra("0.8")
    assert availability.reserve(PAO, Decimal("0.8"), session_key="s", channel_ref="web")["ok"] is aceita
