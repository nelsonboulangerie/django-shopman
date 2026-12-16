"""A bobina imprime a DANFE da NFC-e emitida em contingência off-line (DEV-2026-1243).

Com a contingência off-line da conta Focus ligada, a SEFAZ fora do ar não segura a venda: a
nota sai com ``tpEmis`` 9, assinada e ainda sem ``protNFe``, e é transmitida depois. A lei
(Ajuste SINIEF 19/16; Manual do DANFE NFC-e v6.0) manda entregar a DANFE na hora, com o aviso
"EMITIDA EM CONTINGÊNCIA / Pendente de autorização", sem protocolo e com a segunda via
marcada "Via do Estabelecimento". Antes a bobina recusava esse XML e mandava ao link da Focus.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.services.receipt_escpos import danfe_nfce
from shopman.shop.services.danfe_xml import DanfeSourceError, parse_authorized_xml
from shopman.shop.tests.danfe_fixtures import KEY, XML
from shopman.shop.tests.fiscal_document_support import note_like_mirror
from shopman.shop.views.fiscal_danfe import build_danfe

_CUT = bytes([0x1D, ord("V"), 1])


def _offline(xml: bytes = XML) -> bytes:
    return xml.replace(b"<tpEmis>1</tpEmis>", b"<tpEmis>9</tpEmis>", 1).replace(
        b"</ide>",
        b"<dhCont>2026-09-12T12:04:00+00:00</dhCont><xJust>SEFAZ sem resposta no momento da venda</xJust></ide>",
        1,
    )


def _bare_nfe(xml: bytes) -> bytes:
    """A NFe assinada sozinha, sem o envelope nfeProc: o que existe antes da transmissão."""
    start, end = xml.index(b"<NFe>"), xml.index(b"</NFe>") + len(b"</NFe>")
    return xml[start:end].replace(b"<NFe>", b'<NFe xmlns="http://www.portalfiscal.inf.br/nfe">', 1)


def _without_protocol(xml: bytes) -> bytes:
    start, end = xml.index(b"<protNFe>"), xml.index(b"</protNFe>") + len(b"</protNFe>")
    return xml[:start] + xml[end:]


@pytest.fixture
def offline_order(db, monkeypatch):
    order = Order.objects.create(
        ref="OFF-1",
        channel_ref="pdv",
        total_q=5_000,
        data={
            "nfce_access_key": KEY,
            "nfce_number": 152,
            "nfce_series": "1",
            "nfce_xml_url": "https://api.focusnfe.com.br/offline.xml",
            "nfce_status": "autorizado",
        },
    )
    note_like_mirror(order, order.data)
    xml = {"content": _bare_nfe(_offline())}
    monkeypatch.setattr(
        "shopman.shop.services.danfe_xml.read_authorized_xml",
        lambda _url, key: parse_authorized_xml(xml["content"], key),
    )
    return xml


@pytest.mark.parametrize("shape", ["nfe_sozinha", "nfeproc_sem_protocolo"])
def test_contingencia_offline_sai_na_bobina_com_o_aviso_e_a_via_do_estabelecimento(offline_order, shape):
    if shape == "nfeproc_sem_protocolo":
        offline_order["content"] = _without_protocol(_offline())

    document = build_danfe("OFF-1")

    assert document.source_problem == ""
    assert document.source_verified
    assert document.contingency and document.pending_authorization
    assert document.protocol == "" and document.authorized_at == ""
    assert document.status == "emitida em contingência, pendente de autorização"
    assert document.total_display == "R$ 50,00"

    raw = danfe_nfce(document)
    paper = raw.decode("cp860")
    # Duas vias, cada uma com o aviso abaixo do cabeçalho e abaixo da identificação da nota.
    assert raw.count(_CUT) == 2
    assert paper.count("EMITIDA EM CONTINGENCIA") == 4
    assert paper.count("Pendente de autorizacao") == 4
    assert paper.count("Via do Estabelecimento") == 1
    assert paper.index("Via do Estabelecimento") > raw.index(_CUT)
    assert "Protocolo" not in paper and "Autorizacao" not in paper
    assert "R$ 50,00" in paper and "Emissao 12/09/2026" in paper


def test_contingencia_ja_autorizada_imprime_o_protocolo_numa_via_so(offline_order):
    offline_order["content"] = _offline()

    document = build_danfe("OFF-1")

    assert document.source_verified and document.contingency
    raw = danfe_nfce(document)
    paper = raw.decode("cp860")
    assert raw.count(_CUT) == 1
    assert "EMITIDA EM CONTINGENCIA" in paper
    assert "Pendente de autorizacao" not in paper and "Via do Estabelecimento" not in paper
    assert "Protocolo 141260000000152" in paper


def test_sem_protocolo_fora_da_contingencia_segue_recusado():
    with pytest.raises(DanfeSourceError):
        parse_authorized_xml(_bare_nfe(XML), KEY)
    with pytest.raises(DanfeSourceError):
        parse_authorized_xml(_without_protocol(XML), KEY)
