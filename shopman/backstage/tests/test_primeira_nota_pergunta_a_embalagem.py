"""Na primeira nota de um insumo, "10 UN" não vira 10 g em silêncio.

A leitura da nota acontece antes de alguém dizer que insumo é aquele. "UN" é unidade
conhecida, então a linha saía sem pedir embalagem; a pessoa escolhia o fermento, contado
em g, e 10 pacotes de 500 g entravam como 10 g, a R$ 6.000,00 o quilo.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from shopman.buyman.models import Material, MaterialConversion, Supplier, SupplierMaterialCost
from shopman.stockman.models import Move, Position
from shopman.stockman.models.enums import PositionKind

from shopman.backstage.projections.purchase import _receipt_line_projection
from shopman.backstage.services import purchase as purchase_service

CHAVE = "41260812345678000190550010000012341000123459"


@pytest.fixture
def casa(db):
    Position.objects.get_or_create(
        ref="estoque", defaults={"name": "Estoque", "kind": PositionKind.PHYSICAL, "is_default": True}
    )
    return {
        "fornecedor": Supplier.objects.create(ref="mauri", name="Mauri", document="12.345.678/0001-90"),
        "fermento": Material.objects.create(sku="FERMENTO-FRESCO", name="Fermento fresco", unit="g"),
        "operador": User.objects.create_user("compras-primeira", password="pw", is_staff=True),
    }


def _linha(**extra) -> dict:
    """Como a tela manda: a leitura disse "não precisa de embalagem" antes de haver insumo."""
    return {
        "id": "nfe-1",
        "materialSku": "FERMENTO-FRESCO",
        "conversionId": None,
        "requiresConversion": False,
        "purchaseQty": 10,
        "purchaseQtyEdited": False,
        "invoicePurchaseQty": 10,
        "invoiceQty": 10,
        "invoiceUnit": "UN",
        "costInput": "60,00",
        "invoiceTotal": "60,00",
        "checked": True,
        **extra,
    }


def _recebe(casa, linha: dict) -> purchase_service.PurchaseError | None:
    """Confirma a entrada; devolve a recusa, ou ``None`` quando entrou."""
    payload = {
        "mode": "invoice",
        "supplierRef": casa["fornecedor"].ref,
        "invoiceAccessKey": CHAVE,
        "note": "",
        "lines": [linha],
    }
    try:
        purchase_service.confirm_receipt(payload, user=casa["operador"])
    except purchase_service.PurchaseError as recusa:
        return recusa
    return None


@pytest.mark.django_db
@pytest.mark.parametrize("unidade", ["UN", "UND", "L", "CX"])
def test_unidade_que_nao_vira_grama_pergunta_a_embalagem(casa, unidade):
    erro = _recebe(casa, _linha(invoiceUnit=unidade))

    assert not Move.objects.exists()
    assert not SupplierMaterialCost.objects.exists()
    assert (erro.code, erro.field) == ("conversion_required", "lines.0.conversionId")
    assert str(erro) == (
        f"A nota conta Fermento fresco em {unidade}, e o estoque conta em g. "
        f"Diga quanto vale 1 {unidade} antes de confirmar."
    )


@pytest.mark.django_db
def test_com_a_embalagem_dita_entram_os_5000_g_e_o_custo_certo(casa):
    pacote = MaterialConversion.objects.create(
        material=casa["fermento"], supplier=casa["fornecedor"], label="pacote 500 g", to_base_factor=Decimal("500")
    )

    assert _recebe(casa, _linha(conversionId=str(pacote.pk))) is None

    assert Move.objects.get().delta == Decimal("5000")
    assert SupplierMaterialCost.objects.get().cost_per_base_unit * 1000 == Decimal("1200")  # R$ 12,00 o kg


@pytest.mark.django_db
def test_marca_velha_da_leitura_nao_trava_a_nota_que_ja_fala_a_unidade_do_item(casa):
    """Sugerido um insumo em kg, a pessoa escolheu um contado em un: não há o que perguntar."""
    Material.objects.create(sku="FERMENTO-SACHE", name="Fermento sachê", unit="un")

    assert _recebe(casa, _linha(materialSku="FERMENTO-SACHE", requiresConversion=True)) is None

    assert Move.objects.get().delta == Decimal("10")


@pytest.mark.django_db
def test_troca_de_insumo_leva_a_quantidade_da_nota_e_nao_a_do_insumo_anterior(casa):
    """5 KG lidos como 5000 g; o insumo certo é contado em un e a peça tem 500 g."""
    queijo = Material.objects.create(sku="QUEIJO-PECA", name="Queijo em peça", unit="un")
    quilo = MaterialConversion.objects.create(
        material=queijo, supplier=casa["fornecedor"], label="quilo com 2 peças", to_base_factor=Decimal("2")
    )

    linha = _linha(
        materialSku=queijo.sku, conversionId=str(quilo.pk), invoiceUnit="KG", invoiceQty=5,
        purchaseQty=5000, invoicePurchaseQty=5000,
    )
    assert _recebe(casa, linha) is None

    assert Move.objects.get().delta == Decimal("10")


def test_a_linha_diz_a_tela_o_que_a_fisica_alcanca():
    fatores = {
        unidade: getattr(_receipt_line_projection({"id": "l1", "invoiceUnit": unidade}), "invoiceUnitFactors", None)
        for unidade in ("KG", "UND", "CX", "")
    }

    assert fatores == {
        "KG": {"mg": "1000000", "g": "1000", "kg": "1"},
        "UND": {"un": "1", "dz": fatores["UND"]["dz"] if fatores["UND"] else None},
        "CX": {},
        "": {},
    }
