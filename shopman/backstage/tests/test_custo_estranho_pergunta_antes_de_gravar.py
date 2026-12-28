"""Antes de gravar um custo que parece errado, a entrada pergunta (decisão do dono, 28/12/2026).

Dois casos, e só eles: o item sai mais caro do que é vendido, e a primeira compra sem nota
de cada insumo. A pessoa pode seguir: "está certo" grava, e fica escrito que ela disse.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from shopman.buyman.models import Material, MaterialConversion, Supplier, SupplierMaterialCost
from shopman.offerman.models import Product
from shopman.stockman.models import Move, Position
from shopman.stockman.models.enums import PositionKind

from shopman.backstage.services import purchase as purchase_service

CHAVE = "41260812345678000190550010000012341000123459"

pytestmark = pytest.mark.django_db


@pytest.fixture
def casa(db):
    Position.objects.get_or_create(
        ref="estoque", defaults={"name": "Estoque", "kind": PositionKind.PHYSICAL, "is_default": True}
    )
    fornecedor = Supplier.objects.create(ref="casa-geleia", name="Casa da Geleia", document="12345678000190")
    geleia = Material.objects.create(sku="GELEIA", name="Geleia de figo", unit="un")
    Product.objects.create(sku="GELEIA", name="Geleia de figo", unit="un", base_price_q=4200, is_sellable=True)
    Material.objects.create(sku="FERMENTO", name="Fermento", unit="g")
    return {
        "caixa": MaterialConversion.objects.create(
            material=geleia, supplier=fornecedor, label="caixa com 12", to_base_factor=Decimal("12")
        ),
        "operador": User.objects.create_superuser("compras-custo", password="pw"),
    }


def _linha(sku: str, qtd, valor: str, **extra) -> dict:
    return {"id": sku, "materialSku": sku, "purchaseQty": qtd, "costInput": valor, "checked": True, **extra}


def _payload(linhas: list[dict], *, modo: str = "manual", note: str = "entrega") -> dict:
    return {
        "mode": modo,
        "supplierRef": "casa-geleia",
        "invoiceAccessKey": CHAVE if modo == "invoice" else "",
        "note": note,
        "lines": linhas,
    }


def _perguntas(casa, *linhas: dict, **payload) -> list[tuple[str, str]]:
    """Confirma a entrada; devolve as perguntas, ou nada quando ela entrou."""
    try:
        purchase_service.confirm_receipt(_payload(list(linhas), **payload), user=casa["operador"])
    except purchase_service.PurchaseError as recusa:
        return [(linha["lineId"], linha["message"]) for linha in recusa.lines or []]
    return []


def test_item_que_sai_mais_caro_do_que_e_vendido_pergunta_e_nao_grava(casa):
    perguntas = _perguntas(casa, _linha("GELEIA", 1, "240,00"), modo="invoice")

    assert perguntas == [
        (
            "GELEIA",
            "Cada unidade sai a R$ 240,00 e é vendida a R$ 42,00. "
            "A nota pode estar contando uma caixa como uma unidade.",
        )
    ]
    assert not Move.objects.exists()
    assert not SupplierMaterialCost.objects.exists()


def test_dita_a_embalagem_o_custo_cabe_no_preco_e_nao_ha_pergunta(casa):
    antes = _perguntas(casa, _linha("GELEIA", 1, "240,00"), modo="invoice")
    depois = _perguntas(casa, _linha("GELEIA", 1, "240,00", conversionId=str(casa["caixa"].pk)), modo="invoice")

    assert (len(antes), len(depois)) == (1, 0)
    assert Move.objects.get().delta == Decimal("12")


def test_primeira_compra_sem_nota_pergunta_uma_vez_por_insumo(casa):
    perguntas = _perguntas(casa, _linha("FERMENTO", 25, "120,00"))

    assert perguntas == [("FERMENTO", "Entram 25 g de Fermento, a R$ 4.800,00 o quilo. Está certo?")]
    assert not Move.objects.exists()

    assert _perguntas(casa, _linha("FERMENTO", 25000, "120,00", costConfirmed=True)) == []
    assert _perguntas(casa, _linha("FERMENTO", 24000, "120,00", preferredCost="keep"), note="outra") == []
    assert Move.objects.count() == 2


def test_esta_certo_grava_e_fica_escrito(casa):
    linhas = [_linha("GELEIA", 1, "240,00", costConfirmed=True), _linha("FERMENTO", 25, "120,00", costConfirmed=True)]

    assert _perguntas(casa, *linhas) == []

    escrito = {m.metadata["purchase_material_sku"]: m.metadata.get("purchase_cost_confirmed") for m in Move.objects.all()}
    assert escrito == {"GELEIA": "above_price", "FERMENTO": "first_manual"}


def test_as_perguntas_da_entrada_chegam_juntas_na_resposta_da_api(casa, client):
    client.force_login(casa["operador"])

    resposta = client.post(
        reverse("api-backstage-purchase-confirm-receipt"),
        data=_payload([_linha("GELEIA", 1, "240,00"), _linha("FERMENTO", 25, "")]),
        content_type="application/json",
    )

    assert resposta.status_code == 400
    erro = resposta.json()["error"]
    assert erro["code"] == "cost_confirmation_required"
    assert [(linha["lineId"], linha["kind"]) for linha in erro["lines"]] == [
        ("GELEIA", "above_price"),
        ("FERMENTO", "first_manual"),
    ]
    assert erro["lines"][1]["message"] == "Entram 25 g de Fermento. Está certo?"


def test_com_nota_e_custo_dentro_do_preco_nao_pergunta(casa):
    igual_ao_preco = _linha("GELEIA", 1, "42,00")
    insumo_com_nota = _linha("FERMENTO", 25, "120,00")

    assert _perguntas(casa, igual_ao_preco, insumo_com_nota, modo="invoice") == []
    assert all("purchase_cost_confirmed" not in m.metadata for m in Move.objects.all())
    assert Move.objects.count() == 2
