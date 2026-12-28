"""Faltou uma caixa: o preço das que chegaram é o da nota.

A nota cobra 4 caixas por R$ 880,00 e chegam 3. O valor que a tela mostra continua sendo
o da nota, e dividi-lo pelo que chegou punha a falta no preço das outras: a caixa de
R$ 220,00 ia para o custo do insumo a R$ 293,33.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from shopman.buyman.models import Material, MaterialConversion, Supplier, SupplierMaterialCost
from shopman.stockman.models import Move, Position
from shopman.stockman.models.enums import PositionKind

from shopman.backstage.services import purchase as purchase_service

CHAVE = "41260812345678000190550010000012341000123459"


@pytest.fixture
def casa(db):
    Position.objects.get_or_create(
        ref="estoque", defaults={"name": "Estoque", "kind": PositionKind.PHYSICAL, "is_default": True}
    )
    fornecedor = Supplier.objects.create(ref="laticinio", name="Laticínio", document="12.345.678/0001-90")
    manteiga = Material.objects.create(sku="MANTEIGA", name="Manteiga", unit="g")
    return {
        "fornecedor": fornecedor,
        "manteiga": manteiga,
        "caixa": MaterialConversion.objects.create(
            material=manteiga, supplier=fornecedor, label="caixa 5 kg", to_base_factor=Decimal("5000")
        ),
        "operador": User.objects.create_user("compras-falta", password="pw", is_staff=True),
    }


def _recebe(casa, *, chegaram: int, valor: str) -> purchase_service.PurchaseError | None:
    linha = {
        "id": "l1",
        "materialSku": "MANTEIGA",
        "conversionId": str(casa["caixa"].pk),
        "purchaseQty": chegaram,
        "purchaseQtyEdited": True,
        "invoicePurchaseQty": 4,
        "invoiceQty": 4,
        "invoiceUnit": "CX",
        "costInput": valor,
        "invoiceTotal": "880,00",
        "lineNote": "Faltou",
        "checked": True,
    }
    payload = {
        "mode": "invoice", "supplierRef": casa["fornecedor"].ref, "invoiceAccessKey": CHAVE, "note": "", "lines": [linha],
    }
    try:
        purchase_service.confirm_receipt(payload, user=casa["operador"])
    except purchase_service.PurchaseError as recusa:
        return recusa
    return None


@pytest.mark.django_db
@pytest.mark.parametrize("valor", ["880,00", "660,00"])
def test_o_custo_da_caixa_e_o_da_nota_com_ou_sem_o_valor_corrigido(casa, valor):
    assert _recebe(casa, chegaram=3, valor=valor) is None

    entrada = Move.objects.get()
    assert entrada.delta == Decimal("15000")
    assert entrada.metadata["purchase_unit_cost_q"] == 22000
    assert SupplierMaterialCost.objects.get().cost_q == 22000


@pytest.mark.django_db
def test_mesmo_preco_por_caixa_nao_pergunta_se_o_custo_mudou(casa):
    SupplierMaterialCost.objects.create(
        material=casa["manteiga"], supplier=casa["fornecedor"], conversion=casa["caixa"], cost_q=22000, is_preferred=True
    )

    assert _recebe(casa, chegaram=3, valor="880,00") is None
    assert SupplierMaterialCost.objects.get().cost_q == 22000
