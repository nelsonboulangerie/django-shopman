"""Todo preço de custo diz de onde veio e de quando é (#5972).

O recebimento com nota preenche sozinho, com a data e a chave dela. Quem lança à mão
declara o tipo e a data. A origem é por fornecedor, e a antiga fica no histórico.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost

from shopman.backstage.projections.purchase import build_purchase
from shopman.backstage.services import purchase as purchase_service
from shopman.backstage.services.purchase import PurchaseError

pytestmark = pytest.mark.django_db

#: Emissão em 08/2026 (``chave[2:6]``), CNPJ 12345678000190.
CHAVE = "41260812345678000190550010000012341000123459"
OUTRA_CHAVE = "41260912345678000190550010000012351000123450"
COTACAO = {"kind": "quote", "date": "2026-10-10"}


@pytest.fixture
def farinha(db):
    Supplier.objects.create(ref="moinho", name="Moinho", document="12.345.678/0001-90")
    Supplier.objects.create(ref="atacado", name="Atacado")
    return Material.objects.create(sku="FAR-T65", name="Farinha T65", unit="kg")


def _origem(fornecedor="moinho"):
    """A origem que a tela de custos mostra para o par (farinha, fornecedor); vazia sem origem."""
    [custo] = [asdict(custo) for custo in build_purchase().costs if custo.supplierRef == fornecedor]
    return custo.get("origin") or {}


def _receber(*, chave=CHAVE, valor="360,00", emissao="2026-08-25", modo="invoice", **linha):
    operador, _ = User.objects.get_or_create(username="doca", defaults={"is_staff": True})
    purchase_service.confirm_receipt(
        {
            "mode": modo,
            "supplierRef": "moinho",
            "invoiceAccessKey": chave if modo == "invoice" else "",
            "note": "entrega",
            "lines": [
                {
                    "id": "l1", "materialSku": "FAR-T65", "purchaseQty": 20, "costInput": valor, "checked": True, "costConfirmed": True,
                    "invoiceIssuedAt": emissao, "invoiceEan": "7891000315507", **linha,
                }
            ],
        },
        user=operador,
    )


def _lancar(valor="18,00", fornecedor="moinho", **payload):
    purchase_service.upsert_cost(
        {"materialSku": "FAR-T65", "supplierRef": fornecedor, "costInput": valor, **payload}
    )


def _campo_recusado(lancar) -> str:
    try:
        lancar()
    except PurchaseError as recusa:
        return recusa.field
    return "salvou"


def test_receber_com_nota_grava_a_data_e_a_chave_sem_ninguem_digitar(farinha):
    _receber()

    assert _origem() == {"kind": "invoice", "date": "2026-08-25", "invoiceKey": CHAVE, "matchesCost": True}
    # O código de barras que a mesma entrada ensinou mora ao lado, e não se perde.
    farinha.refresh_from_db()
    assert farinha.metadata["purchase"]["eans"] == ["7891000315507"]


@pytest.mark.parametrize("emissao", ["", "2025-01-02"])
def test_emissao_ausente_ou_de_outra_nota_fica_so_com_o_mes_da_chave(farinha, emissao):
    _receber(emissao=emissao)
    assert _origem().get("date") == "2026-08"


def test_receber_sem_nota_diz_que_foi_digitado_hoje(farinha):
    _receber(modo="manual")
    assert (_origem().get("kind"), _origem().get("date")) == ("typed", timezone.localdate().isoformat())


def test_manter_o_preco_nao_troca_a_origem_e_atualizar_troca(farinha):
    _lancar(origin=COTACAO, makePreferred=True)

    _receber(preferredCost="keep", valor="400,00")
    assert (_origem().get("kind"), _origem().get("date")) == ("quote", "2026-10-10")

    _receber(chave=OUTRA_CHAVE, emissao="2026-09-03", preferredCost="update", valor="400,00")
    assert (_origem().get("date"), _origem().get("invoiceKey"), _origem().get("matchesCost")) == ("2026-09-03", OUTRA_CHAVE, True)


@pytest.mark.parametrize(
    ("origem", "campo"),
    [
        ({}, "origin.kind"),
        ({"kind": "palpite", "date": "2026-10-10"}, "origin.kind"),
        ({"kind": "quote"}, "origin.date"),
        ({"kind": "quote", "date": "2026-13-40"}, "origin.date"),
        ({"kind": "quote", "date": "futura"}, "origin.date"),
    ],
)
def test_lancar_a_mao_sem_tipo_e_data_nao_salva(farinha, origem, campo):
    if origem.get("date") == "futura":
        origem = {**origem, "date": (timezone.localdate() + timedelta(days=1)).isoformat()}
    lote = {"supplierRef": "moinho", "costs": [{"materialSku": "FAR-T65", "costInput": "18,00"}], "origin": origem}

    assert _campo_recusado(lambda: _lancar(origin=origem)) == campo
    assert _campo_recusado(lambda: purchase_service.upsert_costs(lote)) == campo
    assert not SupplierMaterialCost.objects.exists()


def test_cada_fornecedor_do_mesmo_insumo_guarda_a_sua_origem(farinha):
    _lancar(origin=COTACAO)
    purchase_service.upsert_costs(
        {
            "supplierRef": "atacado",
            "costs": [{"materialSku": "FAR-T65", "costInput": "19,00"}],
            "origin": {"kind": "typed", "date": "2026-11-02"},
        }
    )

    assert (_origem("moinho").get("kind"), _origem("moinho").get("date")) == ("quote", "2026-10-10")
    assert (_origem("atacado").get("kind"), _origem("atacado").get("date")) == ("typed", "2026-11-02")


def test_reenviar_o_mesmo_preco_para_virar_padrao_nao_pede_nem_troca_a_origem(farinha):
    _lancar(origin=COTACAO)
    _lancar(makePreferred=True)

    assert SupplierMaterialCost.objects.get().is_preferred
    assert _origem().get("date") == "2026-10-10"


def test_custo_que_ja_existia_aparece_sem_origem(farinha):
    SupplierMaterialCost.objects.create(material=farinha, supplier=Supplier.objects.get(ref="moinho"), cost_q=1800)
    assert _origem() == {}


def test_preco_mudado_por_outra_porta_diz_que_a_origem_e_de_outro(farinha):
    _lancar(origin=COTACAO)
    custo = SupplierMaterialCost.objects.get()
    custo.cost_q = 2100
    custo.save()

    assert _origem().get("matchesCost") is False


def test_a_origem_no_formato_antigo_nunca_vira_nota(farinha):
    antiga = {"cost_q": 1800, "date": "2025-09-05", "source": "cotação por telefone", "supplier": "moinho"}
    farinha.metadata = {"purchase": {"cost_origin": antiga}}
    farinha.save()
    SupplierMaterialCost.objects.create(material=farinha, supplier=Supplier.objects.get(ref="moinho"), cost_q=1800)

    assert _origem() == {}
    _lancar(fornecedor="atacado", origin=COTACAO)
    assert (_origem("moinho"), _origem("atacado").get("kind")) == ({}, "quote")


def test_trocar_o_preco_deixa_o_valor_e_a_origem_anteriores_no_historico(farinha):
    _lancar("18,00", origin=COTACAO)
    _receber(valor="400,00")

    historico = SupplierMaterialCost.history.order_by("history_id").values_list("cost_q", "history_change_reason")
    assert list(historico) == [(1800, "Cotação de 10/10/2026"), (2000, f"Nota de 25/08/2026, chave {CHAVE}")]
