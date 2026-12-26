"""A água do filtro e o levain líquido não faltam e custam zero, por marca no cadastro (DEV-2026-1672).

A casa, os números e os gestos são os de ``test_massa_sai_pela_ficha`` (DEV-2026-1667).
"""

from __future__ import annotations

from decimal import Decimal as D
from importlib import import_module
from importlib.util import find_spec

import pytest
from django.apps import apps
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.stockman.models import Move, Quant

from shopman.backstage.services import production
from shopman.backstage.tests.test_massa_sai_pela_ficha import (
    AGUA,
    CUSTO_DO_LOTE,
    PAO,
    PELA_FICHA,
    _abrir,
    _fazer,
    _planejar,
    _saiu,
    _saldos,
    casa,  # noqa: F401
)

pytestmark = pytest.mark.django_db


def _sem_saldo_nem_custo(sku):
    SupplierMaterialCost.objects.filter(material__sku=sku).delete()
    Quant.objects.get(sku=sku).moves.create(delta=D(-10000), reason="t", kind=Move.Kind.ADJUST)


def test_agua_marcada_nao_falta_nao_sai_e_custa_zero(casa):  # noqa: F811
    _sem_saldo_nem_custo(AGUA)
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": True})
    antes = _saldos()

    pao = _fazer(casa, PAO, 10)

    assert _saiu(antes) == {sku: qtd for sku, qtd in PELA_FICHA.items() if sku != AGUA}
    assert pao.meta["cost_snapshot"]["gaps"] == []
    assert pao.meta["cost_snapshot"]["total_q"] == CUSTO_DO_LOTE - 100, "os 100 g de água custam zero"


def test_sem_a_marca_a_falta_de_agua_continua_pedindo_pin(casa):  # noqa: F811
    _sem_saldo_nem_custo(AGUA)
    Material.objects.filter(sku=AGUA).update(metadata={"uncounted": False})
    with pytest.raises(production.ProductionStockShortError) as falta:
        _abrir(_planejar(casa, PAO, 10), 10)
    assert [(m.sku, m.shortage) for m in falta.value.missing] == [(AGUA, D(100))]


def test_a_migracao_marca_os_dois_e_respeita_o_que_a_casa_compra(casa):  # noqa: F811
    Material.objects.bulk_create(
        Material(sku=sku, name=sku, unit="g", metadata={"diet": "vegan"}) for sku in ("AGUA-FILTRADA", "LEVAIN-LIQUIDO")
    )
    SupplierMaterialCost.objects.create(
        material=Material.objects.get(sku="LEVAIN-LIQUIDO"), supplier=Supplier.objects.first(), cost_q=500
    )
    nome = "shopman.shop.migrations.0160_agua_e_levain_liquido_nao_se_contam"
    assert find_spec(nome), "o dado da loja ainda não tem a marca"
    migracao = import_module(nome)
    for _vez in range(2):
        migracao.forwards(apps, None)
    marcas = dict(Material.objects.values_list("sku", "metadata"))
    assert marcas["AGUA-FILTRADA"] == {"diet": "vegan", "uncounted": True}
    assert marcas["LEVAIN-LIQUIDO"] == {"diet": "vegan"}, "tem custo no Compras: fica como está"
    assert marcas[AGUA] == {}
