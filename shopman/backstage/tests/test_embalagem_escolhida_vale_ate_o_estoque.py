"""A embalagem que a pessoa escolheu no recebimento vale até o estoque e o custo.

O fornecedor escreve "1 UN" para um pote e para uma caixa de 12. A tela mostrava "entra
12 un" e o servidor gravava 1, com o preço da caixa inteira no lugar do preço do pote. O
contrário também: quem aprendeu "caixa com 12" numa nota em CX não pode multiplicar a
nota seguinte, que já veio em unidades.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from shopman.buyman.models import Material, MaterialConversion, Supplier, SupplierMaterialCost
from shopman.stockman.models import Position, Quant
from shopman.stockman.models.enums import PositionKind

from shopman.backstage.services import purchase as purchase_service
from shopman.shop.adapters.purchase_invoice_nfe import parse_nfe_xml_to_purchase_draft

CNPJ = "12345678000190"


def _chave(numero: int) -> str:
    corpo = f"412608{CNPJ}55001{numero:09d}1000{numero:04d}5"
    resto = sum(int(digito) * (2 + i % 8) for i, digito in enumerate(reversed(corpo))) % 11
    return f"{corpo}{0 if resto < 2 else 11 - resto}"


def _xml(numero: int, *, unidade: str, quantidade: str, total: str) -> str:
    return f"""<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><NFe>
      <infNFe Id="NFe{_chave(numero)}" versao="4.00">
        <ide><mod>55</mod><nNF>{numero}</nNF><dhEmi>2026-12-20T09:00:00-03:00</dhEmi></ide>
        <emit><CNPJ>{CNPJ}</CNPJ><xNome>Casa da Geleia</xNome></emit>
        <det nItem="1"><prod><cProd>GF284</cProd><cEAN>SEM GTIN</cEAN><xProd>GELEIA FIGO</xProd>
          <NCM>20079910</NCM><CFOP>5102</CFOP><uCom>{unidade}</uCom><qCom>{quantidade}</qCom>
          <vProd>{total}</vProd></prod></det>
        <total><ICMSTot><vNF>{total}</vNF></ICMSTot></total>
      </infNFe></NFe></nfeProc>"""


@pytest.fixture
def casa(db):
    Position.objects.get_or_create(
        ref="estoque", defaults={"name": "Estoque", "kind": PositionKind.PHYSICAL, "is_default": True}
    )
    fornecedor = Supplier.objects.create(ref="casa-geleia", name="Casa da Geleia", document=CNPJ)
    geleia = Material.objects.create(
        sku="GELEIA-FIGO-284",
        name="Geleia de figo",
        unit="un",
        metadata={"purchase": {"invoice_codes": ["GF284"]}},
    )
    caixa = MaterialConversion.objects.create(
        material=geleia, supplier=fornecedor, label="caixa com 12", to_base_factor=Decimal("12")
    )
    return {
        "fornecedor": fornecedor,
        "caixa": caixa,
        "operador": User.objects.create_user("compras-embalagem", password="pw", is_staff=True),
    }


def _le(numero: int, **nota) -> dict:
    return parse_nfe_xml_to_purchase_draft(_xml(numero, **nota), access_key=_chave(numero))["lines"][0]


def _recebe(casa, numero: int, linha: dict) -> None:
    purchase_service.confirm_receipt(
        {
            "mode": "invoice",
            "supplierRef": casa["fornecedor"].ref,
            "invoiceAccessKey": _chave(numero),
            "note": "",
            "lines": [{**linha, "checked": True}],
        },
        user=casa["operador"],
    )


def _saldo() -> Decimal:
    return sum((quant.quantity for quant in Quant.objects.filter(sku="GELEIA-FIGO-284")), Decimal("0"))


@pytest.mark.django_db
@pytest.mark.parametrize("unidade", ["UN", "UND", "Unid"])
def test_a_caixa_escolhida_numa_nota_em_unidade_entra_com_doze_potes(casa, unidade):
    linha = _le(1, unidade=unidade, quantidade="1.0000", total="240.00")
    assert linha["conversionId"] is None

    _recebe(casa, 1, {**linha, "conversionId": str(casa["caixa"].pk)})

    assert _saldo() == Decimal("12")
    custo = SupplierMaterialCost.objects.get(material__sku="GELEIA-FIGO-284", supplier=casa["fornecedor"])
    assert custo.cost_per_base_unit == Decimal("2000")  # R$ 20,00 o pote, não R$ 240,00


@pytest.mark.django_db
@pytest.mark.parametrize("unidade", ["UN", "UND"])
def test_a_caixa_dita_uma_vez_vale_na_nota_seguinte_do_mesmo_codigo(casa, unidade):
    primeira = _le(1, unidade=unidade, quantidade="1.0000", total="240.00")
    _recebe(casa, 1, {**primeira, "conversionId": str(casa["caixa"].pk)})

    segunda = _le(2, unidade=unidade, quantidade="2.0000", total="480.00")

    assert segunda["conversionId"] == str(casa["caixa"].pk)
    _recebe(casa, 2, segunda)
    assert _saldo() == Decimal("36")


@pytest.mark.django_db
@pytest.mark.parametrize("unidade", ["UN", "UND"])
def test_a_caixa_aprendida_em_cx_nao_multiplica_a_nota_em_unidades(casa, unidade):
    primeira = _le(1, unidade="CX", quantidade="1.0000", total="240.00")
    _recebe(casa, 1, {**primeira, "conversionId": str(casa["caixa"].pk)})
    assert _saldo() == Decimal("12")

    segunda = _le(2, unidade=unidade, quantidade="12.0000", total="240.00")
    assert segunda["conversionId"] is None

    _recebe(casa, 2, segunda)
    assert _saldo() == Decimal("24")


@pytest.mark.django_db
def test_unidade_sem_embalagem_continua_sendo_a_unidade(casa):
    _recebe(casa, 1, _le(1, unidade="UN", quantidade="3.0000", total="60.00"))

    assert _saldo() == Decimal("3")
