"""O custo do insumo é o que a nota cobra por ele, e não só o preço do produto (#5974).

Produto, menos desconto, mais frete, seguro, outras despesas, IPI, ST e FCP-ST do
item. A ST retida antes já está no preço e nunca soma. A soma que não fecha com o
total da nota pede o ok da pessoa.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from shopman.buyman.models import Material, MaterialConversion, Supplier, SupplierMaterialCost
from shopman.stockman.models import Move

from shopman.backstage.projections.purchase import build_purchase
from shopman.backstage.services import purchase as purchase_service
from shopman.backstage.services.purchase import PurchaseError
from shopman.shop.adapters.purchase_invoice_nfe import parse_nfe_xml_to_purchase_draft

CHAVE = "41260812345678000190550010000012341000123459"
EXTRAS = (
    "<vFrete>20.00</vFrete><vSeg>1.00</vSeg><vDesc>10.00</vDesc><vOutro>5.00</vOutro>"
)
ST_E_IPI = (
    "<ICMS><ICMS10><CST>10</CST><vICMSST>40.00</vICMSST><vFCPST>4.00</vFCPST></ICMS10></ICMS>"
    "<IPI><IPITrib><CST>50</CST><vIPI>18.00</vIPI></IPITrib></IPI>"
)
ST_RETIDA = "<ICMS><ICMSSN500><CSOSN>500</CSOSN><vICMSSTRet>40.00</vICMSSTRet><vFCPSTRet>4.00</vFCPSTRet></ICMSSN500></ICMS>"
IBS_E_CBS = "<IBSCBS><gIBSCBS><vIBS>0.36</vIBS><gCBS><vCBS>3.24</vCBS></gCBS></gIBSCBS></IBSCBS>"


def _nota(*, total, extras="", impostos="", ano="2026", frete="0", total_com_tributos="", item=""):
    """Um item: 2 sacos por R$ 360,00, com o que o cenário somar a ele."""
    return f"""<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe{CHAVE}">
    <ide><nNF>1234</nNF><dhEmi>{ano}-08-25T09:00:00-03:00</dhEmi></ide>
    <emit><CNPJ>12345678000190</CNPJ><xNome>Moinho</xNome></emit>
    <det nItem="1"><prod><cProd>FAR-25</cProd><xProd>FARINHA 25KG</xProd><uCom>SC</uCom><qCom>2</qCom>
      <vUnCom>180.00</vUnCom><vProd>360.00</vProd>{extras}</prod><imposto>{impostos}</imposto>{item}</det>
    <total><ICMSTot><vNF>{total}</vNF></ICMSTot>{total_com_tributos}</total>
    <transp><modFrete>{frete}</modFrete><vol><qVol>2</qVol></vol></transp>
    </infNFe></NFe></nfeProc>"""


@pytest.fixture
def farinha(db):
    fornecedor = Supplier.objects.create(
        ref="moinho",
        name="Moinho",
        document="12.345.678/0001-90",
        metadata={
            "purchase": {"invoice_product_map": {"FAR-25": {"materialSku": "FAR-T65", "conversionLabel": "saco 25 kg"}}}
        },
    )
    material = Material.objects.create(sku="FAR-T65", name="Farinha T65", unit="kg")
    MaterialConversion.objects.create(
        material=material, supplier=fornecedor, label="saco 25 kg", to_base_factor=Decimal("25")
    )
    return material


def _ler(xml: str) -> dict:
    """A linha como a tela a recebe: da nota, pela projection."""
    rascunho = parse_nfe_xml_to_purchase_draft(xml, access_key=CHAVE)
    [linha] = build_purchase(active_receipt={"mode": "invoice", **rascunho}).activeReceipt.lines
    return json.loads(json.dumps(asdict(linha)))


def _confirmar(linha: dict):
    """Confirma pela contagem de volumes, sem o ok da linha."""
    purchase_service.confirm_receipt(
        {
            "mode": "invoice",
            "supplierRef": "moinho",
            "invoiceAccessKey": CHAVE,
            "invoiceVolumes": 2,
            "volumes": {"counted": 2},
            "lines": [linha],
        },
        user=User.objects.create_user("doca", password="pw", is_staff=True),
    )
    return SupplierMaterialCost.objects.get(material__sku="FAR-T65").cost_q, Move.objects.get(kind="buy").metadata


def test_nota_completa_grava_o_custo_com_tudo_o_que_ela_cobra(farinha):
    linha = _ler(_nota(total="438.00", extras=EXTRAS, impostos=ST_E_IPI))

    assert linha["costInput"] == linha["invoiceTotal"] == "438,00"
    custo_do_saco, movimento = _confirmar(linha)
    assert custo_do_saco == 21900
    assert movimento["purchase_total_cost_q"] == 43800
    assert movimento["purchase_cost_parts"] == {
        "product": 36000, "discount": -1000, "freight": 2000, "insurance": 100,
        "other": 500, "ipi": 1800, "st": 4000, "fcp_st": 400,
    }


def test_st_retida_antes_nunca_soma(farinha):
    linha = _ler(_nota(total="360.00", impostos=ST_RETIDA))

    assert linha["costInput"] == "360,00"
    assert not linha.get("invoiceCostUnreconciled")
    assert _confirmar(linha)[0] == 18000


def test_nota_so_com_o_produto_segue_igual(farinha):
    linha = _ler(_nota(total="360.00"))

    assert linha["costInput"] == linha["invoiceTotal"] == "360,00"
    assert not linha.get("invoiceCostParts")
    assert not linha.get("invoiceFreightApart")
    custo_do_saco, movimento = _confirmar(linha)
    assert custo_do_saco == 18000
    assert "purchase_cost_parts" not in movimento


def test_soma_que_nao_fecha_com_o_total_pede_o_ok_da_pessoa(farinha):
    linha = _ler(_nota(total="371.50"))

    assert linha.get("invoiceCostUnreconciled") is True
    with pytest.raises(PurchaseError) as recusa:
        _confirmar(linha)
    assert recusa.value.code == "receipt_line_unchecked"
    assert not Move.objects.filter(kind="buy").exists()

    User.objects.all().delete()
    assert _confirmar({**linha, "checked": True})[0] == 18000


def test_valor_corrigido_a_mao_nao_leva_as_parcelas_da_nota(farinha):
    linha = _ler(_nota(total="438.00", extras=EXTRAS, impostos=ST_E_IPI))

    custo_do_saco, movimento = _confirmar({**linha, "costInput": "400,00", "checked": True})
    assert custo_do_saco == 20000
    assert "purchase_cost_parts" not in movimento


def test_desconto_de_icms_desonerado_so_quando_a_nota_diz_que_deduz(farinha):
    grupo = "<ICMS><ICMS40><CST>40</CST><vICMSDeson>12.00</vICMSDeson>{}</ICMS40></ICMS>"

    deduz = _ler(_nota(total="348.00", impostos=grupo.format("<indDeduzDeson>1</indDeduzDeson>")))
    assert (deduz["costInput"], deduz.get("invoiceCostUnreconciled")) == ("348,00", False)
    informa = _ler(_nota(total="360.00", impostos=grupo.format("")))
    assert (informa["costInput"], informa.get("invoiceCostUnreconciled")) == ("360,00", False)


@pytest.mark.parametrize(
    ("frete", "extras", "total", "avisa"),
    [("1", "", "360.00", True), ("0", "", "360.00", False), ("1", "<vFrete>20.00</vFrete>", "380.00", False)],
)
def test_frete_contratado_por_quem_recebe_e_dito_quando_nao_esta_na_nota(farinha, frete, extras, total, avisa):
    assert _ler(_nota(total=total, extras=extras, frete=frete)).get("invoiceFreightApart", False) is avisa


class TestTributosPorFora:
    """IBS, CBS e IS: NT 2025.002 (W60-10) e NT 2026.008 (VB01-10)."""

    def test_em_2026_o_destaque_nao_soma(self, farinha):
        linha = _ler(_nota(total="360.00", impostos=IBS_E_CBS, total_com_tributos="<vNFTot>363.60</vNFTot>"))
        assert (linha["costInput"], linha.get("invoiceCostUnreconciled")) == ("360,00", False)

    def test_em_2027_o_total_declarado_do_item_e_a_referencia(self, farinha):
        linha = _ler(
            _nota(
                total="360.00", impostos=IBS_E_CBS, ano="2027",
                item="<vItem>363.60</vItem>", total_com_tributos="<vNFTot>363.60</vNFTot>",
            )
        )
        assert (linha["costInput"], linha.get("invoiceCostUnreconciled")) == ("363,60", False)
        assert [(p["kind"], p["amountQ"]) for p in linha["invoiceCostParts"]] == [("product", 36000), ("taxes", 360)]

    def test_em_2027_sem_o_total_do_item_a_pessoa_confere(self, farinha):
        linha = _ler(_nota(total="360.00", impostos=IBS_E_CBS, ano="2027"))
        assert linha.get("invoiceCostUnreconciled") is True

    @pytest.mark.parametrize(
        "destaque",
        [
            "<IBSCBS><gIBSCBSMono><vTotIBSMonoItem>0.36</vTotIBSMonoItem></gIBSCBSMono></IBSCBS>",
            "<IBSCBS><gTribSN><gCBSSN><vCBSSN>3.60</vCBSSN></gCBSSN></gTribSN></IBSCBS>",
            "<IS><vIS>3.60</vIS></IS>",
            "",
        ],
    )
    def test_em_2027_o_tributo_entra_seja_qual_for_o_grupo_da_nota(self, farinha, destaque):
        declarado = {"item": "<vItem>363.60</vItem>", "total_com_tributos": "<vNFTot>363.60</vNFTot>"}
        linha = _ler(_nota(total="360.00", impostos=destaque, ano="2027", **declarado))
        assert (linha["costInput"], linha.get("invoiceCostUnreconciled")) == ("363,60", False)

        if destaque:
            sem_total = _ler(_nota(total="360.00", impostos=destaque, ano="2027"))
            assert sem_total.get("invoiceCostUnreconciled") is True

    def test_em_2027_o_total_sem_tributos_tambem_tem_de_fechar(self, farinha):
        linha = _ler(
            _nota(
                total="999.00", impostos=IBS_E_CBS, ano="2027",
                item="<vItem>363.60</vItem>", total_com_tributos="<vNFTot>363.60</vNFTot>",
            )
        )
        assert linha.get("invoiceCostUnreconciled") is True

    def test_nota_de_2027_sem_tributo_destacado_segue_igual(self, farinha):
        linha = _ler(_nota(total="360.00", ano="2027"))
        assert (linha["costInput"], linha.get("invoiceCostUnreconciled")) == ("360,00", False)
