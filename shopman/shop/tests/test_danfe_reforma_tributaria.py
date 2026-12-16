"""A bobina imprime a NFC-e com os totais da Reforma Tributária (DEV-2026-1242).

O leiaute 4.00 da NF-e/NFC-e ganhou, pela NT 2025.002 (RTC), os grupos opcionais de
totais ``vProdLiqTot``, ``ISTot``, ``IBSCBSTot`` (com ``gIBS``, ``gCBS`` e ``gTribSN``) e
``vNFTot``, e o grupo ``IBSCBS`` no imposto de cada item. Nota autorizada com eles é nota
válida: a DANFE sai na bobina com os valores do XML, em vez de recusar e mandar o
operador ao link da Focus.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.services.receipt_escpos import danfe_nfce
from shopman.shop.services.danfe_xml import parse_authorized_xml
from shopman.shop.tests.danfe_fixtures import KEY, XML
from shopman.shop.tests.fiscal_document_support import note_like_mirror
from shopman.shop.views.fiscal_danfe import build_danfe

# Item com o grupo IBSCBS e o vItem, como a NT 2025.002 descreve (valores de 2026: IBS 0,1%, CBS 0,9%).
_ITEM_RTC = (
    b"<imposto><IBSCBS><CST>000</CST><cClassTrib>000001</cClassTrib><gIBSCBS><vBC>36.00</vBC>"
    b"<gIBSUF><pIBSUF>0.1000</pIBSUF><vIBSUF>0.04</vIBSUF></gIBSUF>"
    b"<gIBSMun><pIBSMun>0.0000</pIBSMun><vIBSMun>0.00</vIBSMun></gIBSMun><vIBS>0.04</vIBS>"
    b"<gCBS><pCBS>0.9000</pCBS><vCBS>0.32</vCBS></gCBS></gIBSCBS></IBSCBS></imposto><vItem>36.00</vItem></det>"
)
_TOTAIS_RTC = (
    b"<ISTot><vIS>0.00</vIS></ISTot>"
    b"<IBSCBSTot><vBCIBSCBS>45.00</vBCIBSCBS>"
    b"<gIBS><gIBSUF><vDif>0.00</vDif><vDevTrib>0.00</vDevTrib><vIBSUF>0.05</vIBSUF></gIBSUF>"
    b"<gIBSMun><vDif>0.00</vDif><vDevTrib>0.00</vDevTrib><vIBSMun>0.00</vIBSMun></gIBSMun>"
    b"<vIBS>0.05</vIBS><vCredPres>0.00</vCredPres><vCredPresCondSus>0.00</vCredPresCondSus></gIBS>"
    b"<gCBS><vDif>0.00</vDif><vDevTrib>0.00</vDevTrib><vCBS>0.41</vCBS>"
    b"<vCredPres>0.00</vCredPres><vCredPresCondSus>0.00</vCredPresCondSus></gCBS></IBSCBSTot>"
)


def _xml_rtc(*, vnftot: bytes = b"50.00") -> bytes:
    xml = XML.replace(b"</prod></det>", b"</prod>" + _ITEM_RTC, 1)
    xml = xml.replace(b"<total><ICMSTot>", b"<total><vProdLiqTot>45.00</vProdLiqTot><ICMSTot>", 1)
    return xml.replace(b"</ICMSTot></total>", b"</ICMSTot>" + _TOTAIS_RTC + b"<vNFTot>" + vnftot + b"</vNFTot></total>", 1)


@pytest.fixture
def rtc_order(db, monkeypatch):
    order = Order.objects.create(
        ref="RTC-1",
        channel_ref="pdv",
        total_q=5_000,
        data={
            "nfce_access_key": KEY,
            "nfce_number": 152,
            "nfce_series": "1",
            "nfce_protocol": "141260000000152",
            "nfce_xml_url": "https://api.focusnfe.com.br/rtc.xml",
            "nfce_status": "autorizado",
        },
    )
    note_like_mirror(order, order.data)
    xml = {"content": _xml_rtc()}
    monkeypatch.setattr(
        "shopman.shop.services.danfe_xml.read_authorized_xml",
        lambda _url, key: parse_authorized_xml(xml["content"], key),
    )
    return xml


def test_nota_com_totais_da_reforma_sai_na_bobina_com_ibs_e_cbs(rtc_order):
    document = build_danfe("RTC-1")

    assert document.source_problem == ""
    assert document.source_verified
    assert ("Valor do IBS", "R$ 0,05") in document.totals
    assert ("Valor da CBS", "R$ 0,41") in document.totals
    assert document.total_display == "R$ 50,00"
    # Zero não vira linha, e o vNFTot igual ao vNF não se repete.
    assert not any("Imposto Seletivo" in label or "Total com" in label for label, _ in document.totals)

    paper = danfe_nfce(document).decode("cp860")
    for printed in ("Valor do IBS", "R$ 0,05", "Valor da CBS", "R$ 0,41", "TOTAL R$ 50,00", "141260000000152"):
        assert printed in paper


def test_total_com_tributos_por_fora_aparece_quando_difere_do_vnf(rtc_order):
    rtc_order["content"] = _xml_rtc(vnftot=b"50.46")

    document = build_danfe("RTC-1")

    assert document.source_verified
    assert ("Total com IBS, CBS e IS", "R$ 50,46") in document.totals
    assert document.total_display == "R$ 50,00"
    assert "Total com IBS, CBS e IS" in danfe_nfce(document).decode("cp860")


def test_simples_nacional_imprime_a_composicao_do_ibs_e_da_cbs(rtc_order):
    simples = b"<gTribSN><vIBSSN>0.05</vIBSSN><vCBSSN>0.41</vCBSSN></gTribSN></IBSCBSTot>"
    rtc_order["content"] = _xml_rtc().replace(b"</IBSCBSTot>", simples, 1)

    document = build_danfe("RTC-1")

    assert document.source_verified
    assert ("IBS do Simples Nacional", "R$ 0,05") in document.totals
    assert ("CBS do Simples Nacional", "R$ 0,41") in document.totals
