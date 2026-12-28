"""A conta do aviso "custa mais do que se cobra": a casa inteira, revenda e produção."""

from __future__ import annotations

from decimal import Decimal

import pytest
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product, ProductComponent

from shopman.shop.services.cost_above_price import check_cost_against_price

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def real_cost_backend():
    from shopman.offerman.conf import reset_cost_backend

    reset_cost_backend()
    yield
    reset_cost_backend()


def _comprado(sku: str, *, custo_q: int | None, unit: str = "un") -> None:
    material = Material.objects.create(sku=sku, name=sku.title(), unit=unit)
    if custo_q is not None:
        fornecedor, _ = Supplier.objects.get_or_create(ref="forn", defaults={"name": "Fornecedor"})
        SupplierMaterialCost.objects.create(material=material, supplier=fornecedor, cost_q=custo_q, is_preferred=True)


def _a_venda(sku: str, preco_q: int, **extra) -> Product:
    return Product.objects.create(sku=sku, name=sku.title(), unit="un", base_price_q=preco_q, **extra)


def test_revenda_ao_preco_da_caixa_e_ficha_cara_aparecem_a_maior_perda_primeiro():
    _comprado("GELEIA", custo_q=24000)
    _a_venda("GELEIA", 4200)
    _comprado("MANTEIGA", custo_q=6000, unit="g")
    _a_venda("BRIOCHE", 500)
    ficha = Recipe.objects.create(ref="brioche", name="Brioche", output_sku="BRIOCHE", batch_size=Decimal("1"))
    RecipeItem.objects.create(recipe=ficha, input_sku="MANTEIGA", quantity=Decimal("100"), unit="g")

    conta = check_cost_against_price()

    assert [(i.sku, i.cost_q, i.price_q, i.loss_q) for i in conta.above] == [
        ("GELEIA", 24000, 4200, 19800),
        ("BRIOCHE", 600, 500, 100),
    ]
    assert conta.unknown == ()


def test_custo_igual_ou_menor_nao_avisa_e_sem_custo_e_dito_a_parte():
    _comprado("SUCO", custo_q=1600)
    _a_venda("SUCO", 1600)
    _comprado("AGUA", custo_q=None)
    _a_venda("AGUA", 500)

    conta = check_cost_against_price()

    assert conta.above == ()
    assert conta.unknown == ("AGUA",)


def test_fora_da_venda_e_combo_nao_entram():
    _comprado("PARADO", custo_q=900)
    _a_venda("PARADO", 100, is_sellable=False)
    _comprado("CAFE", custo_q=100)
    cafe = _a_venda("CAFE", 800)
    combo = _a_venda("COMBO", 700)
    ProductComponent.objects.create(parent=combo, component=cafe, qty=Decimal("1"))

    conta = check_cost_against_price()

    assert (conta.above, conta.unknown) == ((), ())


def test_da_para_conferir_so_os_itens_de_uma_entrada():
    for sku in ("GELEIA", "MEL"):
        _comprado(sku, custo_q=9000)
        _a_venda(sku, 4200)

    assert [item.sku for item in check_cost_against_price(["MEL"]).above] == ["MEL"]
