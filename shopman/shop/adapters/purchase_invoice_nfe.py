"""NF-e reader for the Compras receipt flow.

This module is an orchestrator adapter: it translates a real NF-e XML into the
Backstage purchase receipt draft. Buyman/Stockman/Craftsman stay agnostic.
"""

from __future__ import annotations

import base64
import logging
import re
import unicodedata
import zlib
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring as defused_fromstring
from django.apps import apps
from django.conf import settings
from django.db.models import Q
from shopman.utils import units

logger = logging.getLogger(__name__)

INVOICE_PRODUCT_MAP_KEYS = ("invoice_product_map", "nfe_product_map", "invoiceProducts", "nfeProducts")
# Fuzzy nunca preenche materialSku: vira sugestão visível que o operador aceita
# ou troca na tela. Por isso é seguro nascer ligado.
DEFAULT_FUZZY_MATCH_MIN_SCORE = 87
MATERIAL_CODE_KEYS = ("invoice_codes", "nfe_codes", "supplier_codes", "barcodes", "gtins", "invoice_names")
BASE_UNIT_ALIASES = {
    "KG": "kg",
    "KGM": "kg",
    "QUILO": "kg",
    "QUILOGRAMA": "kg",
    "G": "g",
    "GR": "g",
    "GRAMA": "g",
    "L": "l",
    "LT": "l",
    "LTR": "l",
    "LITRO": "l",
    "ML": "ml",
    "MILILITRO": "ml",
    "UN": "un",
    "UND": "un",
    "UNID": "un",
    "UNIDADE": "un",
}
PURCHASE_UNIT_WORDS = {
    "SC": "saco",
    "SACO": "saco",
    "CX": "caixa",
    "CAIXA": "caixa",
    "FD": "fardo",
    "FARDO": "fardo",
    "PCT": "pacote",
    "PACOTE": "pacote",
    "CT": "cartela",
    "CARTELA": "cartela",
    "PC": "peca",
    "PECA": "peca",
}


class PurchaseInvoiceConfigError(RuntimeError):
    """Raised when the configured NF-e reader cannot reach SEFAZ safely."""


class PurchaseInvoiceUnavailable(RuntimeError):
    """Raised when SEFAZ returned no full NF-e XML for the access key."""


@dataclass(frozen=True)
class NFeItem:
    """Um item da NF-e — e ele tem **dois** eixos, por obrigação legal.

    O par **comercial** (``uCom``/``qCom``/``vUnCom``) é como o fornecedor
    vendeu: "10 UN". O par **tributável** (``uTrib``/``qTrib``/``vUnTrib``) é a
    unidade fiscal de referência do mesmo item: "5 KG". Ler um número de um par
    e a unidade do outro é o erro que esta classe existe para tornar impossível
    — cada eixo vem inteiro, ou não vem (ver :func:`_item_from_det`).

    É também daqui que sai o fator convencionado de graça: ``qTrib ÷ qCom``
    (ADR-024, §Evidência 4). Ler o que o emissor declarou não é heurística —
    a R4 proíbe **inventar** fator, não proíbe ler a nota.
    """

    number: str
    product_code: str
    ean: str
    name: str
    unit: str
    quantity: Decimal
    unit_value: Decimal
    tax_unit: str
    tax_quantity: Decimal
    tax_unit_value: Decimal
    total_value: Decimal
    ncm: str
    cfop: str
    expiry_date: str
    lot: str
    #: O OUTRO GTIN da nota, quando ``cEAN`` e ``cEANTrib`` divergem — em geral
    #: o da caixa. ``ean`` fica com o da unidade (ver :func:`_unit_gtin`).
    package_ean: str = ""
    cest: str = ""
    #: O grupo ICMS do item (``imposto/ICMS/ICMSxx``): o CST de quem está no
    #: regime normal, ou o CSOSN de quem está no Simples — um dos dois. E o
    #: valor de ST em centavos (``vICMSST`` cobrado agora, ou ``vICMSSTRet``
    #: retido antes). É o que diz se o item chegou com substituição tributária
    #: (ver ``shop/services/invoice_fiscal_check.py``).
    icms_cst: str = ""
    icms_csosn: str = ""
    st_value_q: int = 0
    #: O que compõe o custo do item, em centavos e com sinal (CPC 16, item 11): o
    #: produto primeiro, depois só o que a nota cobra ou desconta (#5974).
    cost_parts: tuple[tuple[str, int], ...] = ()
    #: ``vItem``: o total do item que a nota declara, com todos os tributos.
    declared_total_q: int = 0
    #: A nota destaca IBS, CBS ou IS neste item.
    has_consumption_taxes: bool = False

    @property
    def cost_q(self) -> int:
        return sum(amount_q for _kind, amount_q in self.cost_parts)


@dataclass(frozen=True)
class ConversionSuggestion:
    """Conversão que a nota permite propor — proposta, nunca gravada.

    Mesma língua da sugestão de insumo (PR #354): a máquina mostra o que
    encontrou e de onde tirou; quem decide é o operador, e a linha continua
    bloqueada até ele decidir.
    """

    label: str
    factor: Decimal
    kind: str
    source: str
    note: str


#: De onde a sugestão de conversão saiu — a nota declara, ou a descrição conta.
CONVERSION_FROM_TAX_PAIR = "invoice-tax-pair"
CONVERSION_FROM_DESCRIPTION = "product-description"

#: Gramatura embutida na descrição ("FERM BIOL FRESCO MAURI 500G"). É sinal
#: SECUNDÁRIO: texto livre do emissor, não declaração fiscal. Só vira sugestão
#: quando o par tributável não resolve, e mesmo assim o operador confirma.
_PACKAGE_SIZE_RE = re.compile(
    r"(?<![\w,.])(\d{1,5}(?:[.,]\d{1,3})?)\s*(KG|MG|ML|LT|G|L)(?![A-Z0-9])",
    re.IGNORECASE,
)

#: Qualquer valor de IBS, CBS ou IS destacado no item, seja qual for o grupo (regular,
#: monofásico, do Simples): o leiaute ainda muda, e o que se perde aqui sai do custo.
_CONSUMPTION_TAX_TAG_RE = re.compile(r"(?:^|\})v(?:Tot)?(?:IBS|CBS|IS)")


def read_invoice(*, access_key: str, qr_payload: str) -> dict[str, Any]:
    """Read a scanned NF-e/NFC-e key into a purchase receipt draft."""
    key = _normalize_access_key(access_key)
    config = _get_config()
    xml = _local_xml_for_key(key, config) or _download_nfe_xml(key, config)
    return parse_nfe_xml_to_purchase_draft(xml, access_key=key)


def parse_nfe_xml_to_purchase_draft(xml: str | bytes, *, access_key: str = "") -> dict[str, Any]:
    """Parse an NF-e XML string into the Backstage purchase draft contract."""
    root = _xml_root(xml)
    inf = _find_desc(root, "infNFe")
    if inf is None:
        raise ValueError("XML de NF-e sem infNFe.")

    xml_key = _xml_access_key(root, inf)
    key = _normalize_access_key(access_key or xml_key) if (access_key or xml_key) else ""
    if key and xml_key and key != xml_key:
        raise ValueError("A chave informada nao pertence ao XML da NF-e.")

    ide = _find_child(inf, "ide")
    issuer = _find_child(inf, "emit")
    issuer_document = _digits(_first_text(issuer, "CNPJ", "CPF"))
    issuer_name = _text(issuer, "xNome") or "Fornecedor da NF"
    supplier = _supplier_by_document(issuer_document)
    number = _text(ide, "nNF")
    series = _text(ide, "serie")
    issued_at = (_text(ide, "dhEmi") or _text(ide, "dEmi"))[:10]
    total_value = _decimal(_text(_find_desc(inf, "ICMSTot"), "vNF"))
    volumes = _declared_volumes(inf)

    items = [_item_from_det(det, index=index) for index, det in enumerate(_find_children(inf, "det"), start=1)]
    items, reconciled = _reconcile_with_invoice_total(
        items,
        total_q=_cents(total_value),
        total_with_taxes_q=_cents(_decimal(_text(_find_desc(inf, "total"), "vNFTot"))),
        issued_year=int(issued_at[:4]) if issued_at[:4].isdigit() else 0,
    )
    # ``modFrete`` 1: quem recebe contratou o frete, que vem em outro documento.
    freight_apart = _text(_find_child(inf, "transp"), "modFrete") == "1" and not any(
        kind == "freight" for item in items for kind, _amount_q in item.cost_parts
    )
    lines = [
        {
            **_receipt_line_from_item(item, index=index, supplier=supplier),
            "invoiceIssuedAt": issued_at,
            # Nota que fecha e não tem frete à parte não carrega aviso nenhum.
            **({} if reconciled else {"invoiceCostUnreconciled": True}),
            **({"invoiceFreightApart": True} if freight_apart else {}),
        }
        for index, item in enumerate(items, start=1)
        if item.name or item.product_code
    ]

    note_parts = [f"NF {number or key[-9:]}" if (number or key) else "NF"]
    if series:
        note_parts[0] = f"{note_parts[0]}/{series}"
    note_parts.append(issuer_name)
    if issued_at:
        note_parts.append(issued_at)
    if total_value > 0:
        note_parts.append(f"total {_money_text(total_value)}")
    if supplier is None:
        note_parts.append("fornecedor nao cadastrado")

    return {
        "supplierRef": supplier.ref if supplier else "",
        "note": " - ".join(note_parts),
        "lines": lines,
        # Quantos volumes (caixas, sacos, fardos) a nota declara no transporte.
        # É o número que o recebedor confere contando na doca; 0 quando a
        # nota não informou, e aí a tela soma as embalagens das linhas.
        "invoiceVolumes": volumes,
        "issuer": {
            "document": issuer_document,
            "name": issuer_name,
            "tradeName": _text(issuer, "xFant"),
            "phone": _text(_find_child(issuer, "enderEmit"), "fone"),
        },
    }


def _reconcile_with_invoice_total(
    items: list[NFeItem], *, total_q: int, total_with_taxes_q: int, issued_year: int
) -> tuple[list[NFeItem], bool]:
    """Os itens e se a soma dos custos deles fecha com o total da nota.

    Não há rateio: a SEFAZ recusa a nota em que o frete, o seguro ou o desconto
    total não é a soma dos itens. O que não fecha é valor que esta leitura não
    conhece, e quem recebe confere (nunca passa calado).

    De 2027 em diante IBS, CBS e IS somam por fora, no ``vNFTot``; em 2025 e 2026
    não somam (NT 2025.002, W60-10, e NT 2026.008, VB01-10). O total declarado do
    item (``vItem``) traz esses tributos, e a diferença vira uma parcela própria. O
    ``vNF`` não os soma em ano nenhum (W16-10), e fecha com os itens sem eles.
    """
    cost_q = sum(item.cost_q for item in items)
    declared_q = sum(item.declared_total_q for item in items)
    reconciled = cost_q > 0 and cost_q == total_q
    taxed = (
        any(item.has_consumption_taxes for item in items)
        or total_with_taxes_q not in (0, total_q)
        or declared_q not in (0, cost_q)
    )
    if 0 < issued_year < 2027 or not taxed:
        return items, reconciled
    extras = [item.declared_total_q - item.cost_q for item in items]
    if not reconciled or total_with_taxes_q != declared_q or min(extras) < 0:
        return items, False
    return [
        replace(item, cost_parts=(*item.cost_parts, ("taxes", extra_q))) if extra_q else item
        for item, extra_q in zip(items, extras, strict=True)
    ], True


def _declared_volumes(inf: ET.Element) -> int:
    """Soma de ``transp/vol/qVol``: os volumes que a nota diz ter despachado."""
    total = 0
    for vol in _find_children(_find_child(inf, "transp"), "vol"):
        quantity = _decimal(_text(vol, "qVol"))
        if quantity > 0 and quantity == quantity.to_integral():
            total += int(quantity)
    return total


def _download_nfe_xml(access_key: str, config: dict[str, Any]) -> str:
    recipient_document = _recipient_document(config)
    certificate_source = _certificate_source(config)
    if not recipient_document:
        raise PurchaseInvoiceConfigError("SHOPMAN_PURCHASE_NFE sem CNPJ/CPF do destinatario.")
    if certificate_source is None:
        raise PurchaseInvoiceConfigError("SHOPMAN_PURCHASE_NFE sem certificado A1/PFX do destinatario.")

    try:
        from erpbrasil.assinatura.certificado import Certificado
        from erpbrasil.edoc.mde import MDe, TransmissaoMDE
    except ImportError as exc:  # pragma: no cover - exercised in deploy/runtime readiness.
        raise PurchaseInvoiceConfigError("Instale erpbrasil.edoc para consultar Distribuicao DF-e.") from exc

    certificate = Certificado(certificate_source, str(config.get("certificate_password") or ""))
    mde = MDe(
        TransmissaoMDE(certificate),
        uf=int(str(config.get("uf") or access_key[:2] or "41")),
        ambiente=_erpbrasil_environment(config),
        mod=_document_model(access_key),
        # O schema distDFeInt do Ambiente Nacional aceita somente versao 1.01;
        # o default herdado de NFe ("4.00") faz a SEFAZ rejeitar com cStat 239.
        versao="1.01",
    )
    response = mde.consultar_distribuicao(recipient_document, chave=access_key)
    xml = _extract_proc_nfe_xml(response, access_key=access_key)
    if xml:
        return xml

    if _truthy(config.get("auto_manifest_ciencia")):
        logger.info("purchase_nfe.auto_manifest_ciencia access_key_suffix=%s", access_key[-8:])
        mde.ciencia_da_operacao(access_key, recipient_document)
        response = mde.consultar_distribuicao(recipient_document, chave=access_key)
        xml = _extract_proc_nfe_xml(response, access_key=access_key)
        if xml:
            return xml

    status = _response_status(response)
    raise PurchaseInvoiceUnavailable(
        f"Distribuicao DF-e nao retornou XML completo para a NF {access_key[-8:]}{status}."
    )


def _extract_proc_nfe_xml(response: Any, *, access_key: str = "") -> str | None:
    """Extract and gunzip the full nfeProc XML from an erpbrasil DF-e response."""
    if isinstance(response, bytes | str):
        text = _decode_text(response)
        if _looks_like_full_nfe_xml(text, access_key=access_key):
            return text
        return None

    resposta = getattr(response, "resposta", response)
    lote = getattr(resposta, "loteDistDFeInt", None)
    doc_zips = _as_list(getattr(lote, "docZip", None))
    full_xmls: list[str] = []
    for doc_zip in doc_zips:
        xml = _decode_doc_zip(doc_zip)
        if not xml:
            continue
        if _looks_like_full_nfe_xml(xml, access_key=access_key):
            full_xmls.append(xml)
    if not full_xmls:
        return None
    if access_key:
        for xml in full_xmls:
            if access_key in xml:
                return xml
    return full_xmls[0]


def _receipt_line_from_item(item: NFeItem, *, index: int, supplier: Any | None) -> dict[str, Any]:
    material, mapping = _material_for_item(item, supplier=supplier)
    # Sem cadastro casado, o código de barras vem antes do nome: o GTIN da nota
    # é o mesmo impresso no pote que a casa já vende (``social.gtin`` do
    # produto), e o cadastro de compra do MESMO SKU é o item certo. Continua
    # sendo SUGESTÃO — o operador confirma, e o recebimento aprende o de-para.
    gtin_match = None if material else _material_by_catalog_gtin(item.ean)
    suggestion = None if material else ((gtin_match, 100) if gtin_match else _material_suggestion(item.name))
    conversion = _conversion_for_item(item, material=material, supplier=supplier, mapping=mapping)
    quantity = _line_quantity(item, material=material, conversion=conversion)
    # A conversão é calculada contra o insumo SUGERIDO quando não há um
    # resolvido. Sem isso, aceitar a sugestão de insumo deixava a linha sem
    # conversão sugerida — o operador confirmava "é farinha" e caía num
    # "cadastre a conversão" que a nota já sabia responder (4 SC = 100 KG).
    # Propor contra o sugerido é seguro porque as duas coisas continuam sendo
    # propostas: quem aceita as duas é a mesma pessoa, no mesmo gesto.
    conversion_suggestion = _conversion_suggestion(
        item,
        material=material or (suggestion[0] if suggestion else None),
        conversion=conversion,
    )
    requires_conversion = _requires_conversion(item, material=material, conversion=conversion)
    cost = _money_text(Decimal(item.cost_q) / 100)
    return {
        "id": f"nfe-{item.number or index}",
        "materialSku": material.sku if material else "",
        "suggestedMaterialSku": suggestion[0].sku if suggestion else "",
        "suggestionScore": suggestion[1] if suggestion else 0,
        "suggestionSource": ("gtin" if gtin_match else "name") if suggestion else "",
        "conversionId": str(conversion.pk) if conversion else None,
        "requiresConversion": requires_conversion,
        "conversionSuggestion": _conversion_suggestion_data(conversion_suggestion),
        "purchaseQty": _decimal_text(quantity),
        # A linha nasce com a quantidade da nota. Quando o recebedor edita, a
        # tela marca; a troca de insumo só reconverte a que ficou intocada.
        "purchaseQtyEdited": False,
        # A quantidade da NOTA na unidade da linha. `purchaseQty` é o que
        # chegou (o recebedor sobrescreve); este fica parado, e é a diferença
        # entre os dois que o recebimento por exceção cobra com motivo.
        "invoicePurchaseQty": _decimal_text(quantity),
        "costInput": cost,
        "expiryDate": item.expiry_date,
        # Validade que veio da NOTA não é a mesma coisa que validade digitada:
        # a tela diz de onde ela saiu, para ninguém a reconferir à toa nem
        # confiar demais numa que o operador chutou.
        "expiryFromInvoice": bool(item.expiry_date),
        "invoiceLot": item.lot,
        # `lineNote` é a OCORRÊNCIA do operador (avaria, falta, ressalva), e por
        # isso nasce vazia. O que a nota diz vai nos campos `invoice*`: eram a
        # mesma caixa, e o operador tinha de apagar a descrição da NF para
        # escrever a dele — além de a descrição só aparecer dentro de um
        # textarea rotulado "Ocorrência", que é o último lugar onde alguém
        # procura saber que item é aquele.
        "lineNote": "",
        "invoiceDescription": item.name,
        "invoiceQty": _decimal_text(item.quantity),
        "invoiceUnit": item.unit,
        # O eixo tributável só vira texto na tela quando ele DIZ algo diferente
        # do comercial. "4 SC · 4 SC tributável" é ruído; "4 SC · 100 KG" é a
        # informação que explica a conversão. Nota sem par tributável não mostra
        # eixo nenhum — melhor calar do que exibir um zero que parece dado.
        "invoiceTaxQty": _decimal_text(item.tax_quantity) if _tax_axis_adds_info(item) else "",
        "invoiceTaxUnit": item.tax_unit if _tax_axis_adds_info(item) else "",
        # O que a nota cobra por este item, com frete, impostos e desconto. As
        # parcelas só viajam quando há o que explicar além do preço do produto.
        "invoiceTotal": cost,
        **(
            {"invoiceCostParts": [{"kind": kind, "amountQ": amount_q} for kind, amount_q in item.cost_parts]}
            if len(item.cost_parts) > 1
            else {}
        ),
        "invoiceProductCode": item.product_code,
        # GTIN da unidade; o da caixa, quando a nota traz os dois, vem ao lado.
        # Com NCM e CEST, são a PRIMEIRA fonte da sugestão de catálogo que o
        # recebimento de revenda grava no produto (product_enrichment).
        "invoiceEan": item.ean,
        "invoicePackageEan": item.package_ean,
        "invoiceNcm": item.ncm,
        "invoiceCest": item.cest,
        "invoiceIcmsCst": item.icms_cst,
        "invoiceIcmsCsosn": item.icms_csosn,
        "invoiceStValueQ": item.st_value_q,
        # A nota confere o cadastro fiscal do produto que a linha abastece
        # (resolvido ou sugerido — cada divergência leva o SKU, e a tela só a
        # mostra enquanto a linha aponta para ele). Aviso, nunca correção.
        "fiscalDivergences": _fiscal_divergences(
            item, sku=material.sku if material else (suggestion[0].sku if suggestion else "")
        ),
        "checked": False,
    }


def _fiscal_divergences(item: NFeItem, *, sku: str) -> list[dict[str, str]]:
    """O que a nota diz de NCM/CEST/ST contra o cadastro fiscal do produto vendável.

    Só o produto de VENDA tem cadastro fiscal: insumo que não se revende não
    tem o que conferir e devolve lista vazia.
    """
    if not sku:
        return []
    from shopman.shop.services.invoice_fiscal_check import check_invoice_fiscal

    product = apps.get_model("offerman", "Product").objects.filter(sku=sku).only("metadata").first()
    if product is None:
        return []
    return [
        {"sku": sku, **divergence.as_dict()}
        for divergence in check_invoice_fiscal(
            metadata=product.metadata,
            ncm=item.ncm,
            cest=item.cest,
            icms_cst=item.icms_cst,
            icms_csosn=item.icms_csosn,
            st_value_q=item.st_value_q,
        )
    ]


def _line_quantity(item: NFeItem, *, material: Any | None, conversion: Any | None) -> Decimal:
    """A quantidade da linha, na unidade em que a linha vai ser lida.

    Três casos, e é a diferença entre eles que a linha antiga apagava:

    - **conversão declarada** ("saco 25 kg"): a quantidade segue sendo a
      comercial (2 sacos). É a conversão que multiplica, no recebimento;
    - **unidade da nota alcança a base por física** (nota em ``G``, insumo em
      ``kg``): converte aqui mesmo. Isso é conversão do tipo 1 da ADR-024 —
      definicional, fechada em código, sem autor e sem tabela. Exigir uma
      ``MaterialConversion`` para kg↔g seria pedir que alguém declarasse física;
    - **nem uma nem outra** ("10 UN" de um insumo pesado em ``kg``): a
      quantidade fica como veio, **na unidade comercial**, e a linha trava até
      alguém declarar o fator (R4). O que não acontece mais é o número comercial
      ser lido como se já estivesse na base.
    """
    if conversion is not None or material is None:
        return item.quantity
    converted = _to_base(item.quantity, item.unit, material)
    return converted if converted is not None else item.quantity


def _conversion_suggestion(
    item: NFeItem,
    *,
    material: Any | None,
    conversion: Any | None,
) -> ConversionSuggestion | None:
    """O fator que a nota permite propor — ou ``None``, e aí vale a R4.

    Sem insumo não há base para converter, então não há o que propor: a linha já
    está bloqueada esperando o insumo. Com conversão declarada, a sugestão só
    aparece quando a nota **discorda** dela — é o alerta de ordem de grandeza que
    a ADR-024 pede, e não vira ruído quando os dois concordam.
    """
    if material is None:
        return None
    if _to_base(item.quantity, item.unit, material) is not None:
        # A física já resolve (ver `_line_quantity`): não há embalagem no meio.
        return None

    suggestion = _suggestion_from_tax_pair(item, material=material) or _suggestion_from_description(
        item, material=material,
    )
    if suggestion is None:
        return None
    if conversion is not None and _same_factor(Decimal(conversion.to_base_factor), suggestion.factor):
        return None
    return suggestion


def conversion_from_invoice_axes(
    *,
    material: Any,
    quantity: Decimal,
    unit: str,
    tax_quantity: Decimal,
    tax_unit: str,
    name: str = "",
) -> ConversionSuggestion | None:
    """A conversão que os dois eixos de um item permitem propor, dado o insumo.

    Existe como função pública porque o insumo nem sempre é conhecido no
    momento do scan: numa nota real o item chega como "MANTEIGA S/SAL CX 5 KG
    PRESIDENT TEU" e não casa com "Manteiga francesa" do cadastro. O operador
    escolhe o insumo DEPOIS — e é só aí que "7 CX = 35 KG" pode virar "1 caixa
    = 5 kg", porque só aí existe uma unidade-base para converter PARA.

    Quem chama é o recebimento (``declare_conversion``), não o front: a física
    mora num lugar só (:mod:`shopman.utils.units`), e uma cópia no navegador
    seria a segunda tabela de conversão que a ADR-024 existe para impedir.
    """
    item = NFeItem(
        number="", product_code="", ean="", name=name,
        unit=unit, quantity=quantity, unit_value=Decimal("0"),
        tax_unit=tax_unit, tax_quantity=tax_quantity, tax_unit_value=Decimal("0"),
        total_value=Decimal("0"), ncm="", cfop="", expiry_date="", lot="",
    )
    return _suggestion_from_tax_pair(item, material=material) or _suggestion_from_description(
        item, material=material,
    )


def _suggestion_from_tax_pair(item: NFeItem, *, material: Any) -> ConversionSuggestion | None:
    """``fator = qTrib ÷ qCom``, com o par tributável levado à unidade-base."""
    if item.quantity <= 0 or item.tax_quantity <= 0 or not item.tax_unit:
        return None
    tax_in_base = _to_base(item.tax_quantity, item.tax_unit, material)
    if tax_in_base is None or tax_in_base <= 0:
        return None
    factor = tax_in_base / item.quantity
    if factor <= 0:
        return None
    package = _package_size_text(item, material=material, factor=factor)
    note = f"A NF diz {_pt_number(item.quantity)} {item.unit} = {_pt_number(item.tax_quantity)} {item.tax_unit}"
    if item.tax_unit_value > 0:
        note = f"{note} ({_money_text(item.tax_unit_value)} por {item.tax_unit})"
    return ConversionSuggestion(
        label=_conversion_label(item, factor=factor, material=material, package=package),
        factor=factor,
        kind="conventional",
        source=CONVERSION_FROM_TAX_PAIR,
        note=f"{note}, então 1 {item.unit} = {_pt_number(factor)} {material.unit}.",
    )


def _suggestion_from_description(item: NFeItem, *, material: Any) -> ConversionSuggestion | None:
    """A gramatura de dentro do ``xProd`` — sinal secundário, e assumido como tal.

    "FERM BIOL FRESCO MAURI 500G" carrega o tamanho da embalagem no nome. É texto
    livre do emissor, não declaração fiscal, por isso só entra quando o par
    tributável não resolveu — e entra do mesmo jeito que tudo nesta frente entra:
    como proposta visível que o operador confirma.
    """
    size = _package_size(item.name)
    if size is None:
        return None
    quantity, unit = size
    factor = _to_base(quantity, unit, material)
    if factor is None or factor <= 0:
        return None
    package = f"{_pt_number(quantity)} {unit.lower()}"
    return ConversionSuggestion(
        label=_conversion_label(item, factor=factor, material=material, package=package),
        factor=factor,
        kind="conventional",
        source=CONVERSION_FROM_DESCRIPTION,
        note=(
            f"A descrição da NF diz {package}, então 1 {item.unit or 'embalagem'} = "
            f"{_pt_number(factor)} {material.unit}."
        ),
    )


def _package_size(name: str) -> tuple[Decimal, str] | None:
    """Última gramatura da descrição — a embalagem costuma fechar o nome."""
    matches = _PACKAGE_SIZE_RE.findall(str(name or ""))
    if not matches:
        return None
    raw_quantity, raw_unit = matches[-1]
    quantity = _decimal(raw_quantity)
    if quantity <= 0:
        return None
    return quantity, raw_unit.upper()


def _package_size_text(item: NFeItem, *, material: Any, factor: Decimal) -> str:
    """"500 g" em vez de "0,5 kg" — mas só quando a descrição CONFIRMA o fator."""
    size = _package_size(item.name)
    if size is None:
        return ""
    quantity, unit = size
    in_base = _to_base(quantity, unit, material)
    if in_base is None or not _same_factor(in_base, factor):
        return ""
    return f"{_pt_number(quantity)} {unit.lower()}"


def _conversion_label(item: NFeItem, *, factor: Decimal, material: Any, package: str) -> str:
    """Rótulo no vocabulário da nota: "saco 25 kg", "cx 12 un", "un 500 g".

    É proposta de nome, e o operador edita antes de salvar — por isso o palpite
    fica no vocabulário do emissor em vez de inventar substantivo.
    """
    word = _purchase_unit_word(item.unit) or _normalize_text(item.unit)
    size = package or f"{_pt_number(factor)} {material.unit}"
    label = f"{word} {size}".strip()[:60]
    # Primeira letra maiúscula: o rótulo é um nome que aparece sozinho na tela
    # ("Caixa 5 kg"), não um pedaço de frase. `capitalize()` não serve porque
    # rebaixaria o resto — "Caixa 5 KG" viraria "Caixa 5 kg" por acidente aqui,
    # mas "PCT 500G" perderia a grafia que o operador reconhece.
    return label[:1].upper() + label[1:]


def _conversion_suggestion_data(suggestion: ConversionSuggestion | None) -> dict[str, Any] | None:
    if suggestion is None:
        return None
    return {
        "label": suggestion.label,
        "factor": _decimal_text(suggestion.factor),
        "kind": suggestion.kind,
        "source": suggestion.source,
        "note": suggestion.note,
    }


def _to_base(quantity: Decimal, unit: str, material: Any) -> Decimal | None:
    """A quantidade na unidade-base do insumo, quando a física alcança — senão ``None``.

    Recusar é a resposta certa: entre massa e contagem não existe caminho
    definicional, e inventar um é exatamente o que a R4 proíbe.
    """
    canonical = _canonical_unit(unit)
    base = str(getattr(material, "unit", "") or "")
    if not canonical or not base:
        return None
    try:
        return units.convert(quantity, canonical, base)
    except units.UnitError:  # silêncio-deliberado: sem conversão é ``None``, que o chamador trata como unidade divergente
        return None


def _same_factor(first: Decimal, second: Decimal) -> bool:
    """Mesmo fator a menos de arredondamento de casas — 0,5 e 0,500000 são um só."""
    if first <= 0 or second <= 0:
        return False
    return abs(first - second) <= max(first, second) * Decimal("0.001")


def _item_from_det(det: ET.Element, *, index: int) -> NFeItem:
    """Lê os DOIS eixos do item — cada um inteiro, ou nenhum.

    O ``or`` que existia aqui (``uCom or uTrib``, ``qCom or qTrib``) escolhia
    campo a campo, e por isso conseguia devolver a unidade de um par com a
    quantidade do outro. Era esse o defeito que trouxe "10 UNIDADES de fermento"
    como "10 kg": o número comercial colado na unidade-base do insumo, sem fator
    nenhum no meio. Cada par degrada como bloco.
    """
    prod = _find_child(det, "prod")
    expiry, lot = _shortest_lot(prod)

    tax_unit = _text(prod, "uTrib")
    tax_quantity = _decimal(_text(prod, "qTrib"))
    tax_unit_value = _decimal(_text(prod, "vUnTrib"))

    unit = _text(prod, "uCom")
    quantity = _decimal(_text(prod, "qCom"))
    unit_value = _decimal(_text(prod, "vUnCom"))
    if not unit or quantity <= 0:
        unit, quantity, unit_value = tax_unit, tax_quantity, tax_unit_value

    unit_ean, package_ean = _unit_gtin(
        commercial=_valid_gtin(_text(prod, "cEAN")) or _valid_gtin(_text(prod, "cBarra")),
        taxable=_valid_gtin(_text(prod, "cEANTrib")),
        unit=unit,
        tax_unit=tax_unit,
    )

    icms_cst, icms_csosn, st_value_q = _icms_of_item(det)
    total_value = _decimal(_text(prod, "vProd"))
    taxes = _find_child(det, "imposto")

    return NFeItem(
        number=str(det.attrib.get("nItem") or index),
        product_code=_text(prod, "cProd"),
        ean=unit_ean,
        package_ean=package_ean,
        name=_text(prod, "xProd"),
        unit=unit,
        quantity=quantity,
        unit_value=unit_value,
        tax_unit=tax_unit,
        tax_quantity=tax_quantity,
        tax_unit_value=tax_unit_value,
        total_value=total_value,
        ncm=_text(prod, "NCM"),
        cest=_digits(_text(prod, "CEST")),
        cfop=_text(prod, "CFOP"),
        expiry_date=expiry,
        lot=lot,
        icms_cst=icms_cst,
        icms_csosn=icms_csosn,
        st_value_q=st_value_q,
        cost_parts=_cost_parts_of_item(det, product=total_value if total_value > 0 else quantity * unit_value),
        declared_total_q=_cents(_decimal(_text(det, "vItem"))),
        has_consumption_taxes=any(
            _CONSUMPTION_TAX_TAG_RE.search(node.tag) and _decimal(node.text) > 0
            for group in (_find_child(taxes, "IBSCBS"), _find_child(taxes, "IS"))
            if group is not None
            for node in group.iter()
        ),
    )


def _cost_parts_of_item(det: ET.Element, *, product: Decimal) -> tuple[tuple[str, int], ...]:
    """As parcelas do custo de aquisição do item, em centavos, com sinal.

    A casa é do Simples: ST e IPI não voltam como crédito (LC 123, art. 23), então
    fazem parte do custo. O ICMS próprio já está dentro do preço. A ST **retida
    antes** (``vICMSSTRet``, ``vFCPSTRet``) também está, e o total da nota não a
    soma: por isso ``st_value_q``, que junta as duas para a conferência fiscal, não
    serve aqui.
    """
    prod = _find_child(det, "prod")
    taxes = _find_child(det, "imposto")
    icms = _find_child(taxes, "ICMS")
    icms_group = next(iter(icms), None) if icms is not None else None
    relief = _text(icms_group, "vICMSDeson") if _text(icms_group, "indDeduzDeson") == "1" else ""
    parts = (
        ("discount", -_cents(_decimal(_text(prod, "vDesc")))),
        ("tax_relief", -_cents(_decimal(relief))),
        ("freight", _cents(_decimal(_text(prod, "vFrete")))),
        ("insurance", _cents(_decimal(_text(prod, "vSeg")))),
        ("other", _cents(_decimal(_text(prod, "vOutro")))),
        ("ipi", _cents(_decimal(_text(_find_desc(taxes, "IPITrib"), "vIPI")))),
        ("st", _cents(_decimal(_text(icms_group, "vICMSST")))),
        ("fcp_st", _cents(_decimal(_text(icms_group, "vFCPST")))),
    )
    return (("product", _cents(product)), *((kind, amount_q) for kind, amount_q in parts if amount_q))


def _icms_of_item(det: ET.Element) -> tuple[str, str, int]:
    """CST (ou CSOSN) e valor de ST do grupo ICMS do item, em centavos.

    O grupo vem com o nome da situação (``ICMS60``, ``ICMSSN500``, ``ICMSST``…)
    e há um só por item. ``CST``/``CSOSN``/``vICMSST``/``vICMSSTRet`` são nomes
    do leiaute da SEFAZ e param aqui: para dentro viram ``icms_cst``,
    ``icms_csosn`` e ``st_value_q``. ``vBCSTRet`` é BASE, não imposto — não
    entra no valor.
    """
    icms = _find_child(_find_child(det, "imposto"), "ICMS")
    group = next(iter(icms), None) if icms is not None else None
    if group is None:
        return "", "", 0
    cst = _digits(_text(group, "CST"))
    csosn = _digits(_text(group, "CSOSN"))
    st_value = max(_decimal(_text(group, "vICMSST")), _decimal(_text(group, "vICMSSTRet")))
    st_value_q = int((st_value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) if st_value > 0 else 0
    return cst, csosn, st_value_q


def _unit_gtin(*, commercial: str, taxable: str, unit: str, tax_unit: str) -> tuple[str, str]:
    """``(GTIN da unidade, o outro GTIN)`` — qual dos dois vai para a prateleira.

    ``cEAN`` é o GTIN da unidade COMERCIAL (como o fornecedor vendeu: muitas
    vezes a caixa); ``cEANTrib`` o da unidade TRIBUTÁVEL. Quando divergem e a
    tributável é contável (UN) e a comercial não é (CX, FD, PCT…), o tributável
    é o da unidade que a casa revende — o pote, não a caixa de 12. Fora desse
    caso não há como decidir pela nota: fica o comercial, como sempre foi, e o
    outro segue ao lado para quem confere a embalagem decidir.
    """
    if not taxable or taxable == commercial:
        return commercial, ""
    if not commercial:
        return taxable, ""
    if _canonical_unit(tax_unit) == "un" and _canonical_unit(unit) != "un":
        return taxable, commercial
    return commercial, taxable


def _shortest_lot(prod: ET.Element | None) -> tuple[str, str]:
    """O lote que a nota informa, e a validade dele — o que vence antes.

    O grupo ``rastro`` é **opcional** na NF-e (obrigatório só para algumas
    categorias), então boa parte das notas de insumo chega sem ele e a validade
    segue sendo digitada na conferência. Quando vem, pode vir repetido: um item
    carrega vários lotes, cada um com sua ``dVal`` e seu ``nLote``.

    Vale o que **vence antes**, e não o primeiro do XML: quem manda no lote que
    entra é a validade mais curta, e a ordem em que o emissor resolveu escrever
    não é informação. Data e número saem do MESMO grupo — o lote "L2408A" com a
    validade de outro lote seria rastreabilidade falsa, pior que nenhuma.
    """
    lots = [
        (text, _text(rastro, "nLote").strip())
        for rastro in _find_children(prod, "rastro")
        if (text := _date_text(_text(rastro, "dVal")))
    ]
    if lots:
        return min(lots, key=lambda pair: pair[0])
    # Sem validade declarada, um lote sozinho ainda vale pela rastreabilidade.
    for rastro in _find_children(prod, "rastro"):
        if lot := _text(rastro, "nLote").strip():
            return "", lot
    return "", ""


def _material_for_item(item: NFeItem, *, supplier: Any | None) -> tuple[Any | None, Any | None]:
    mapping = _supplier_mapping_entry(item, supplier=supplier)
    mapped_sku = _mapping_material_sku(mapping)
    if mapped_sku:
        material = _material_by_sku(mapped_sku)
        if material:
            return material, mapping

    metadata_match = _material_by_metadata(item, supplier=supplier)
    if metadata_match:
        return metadata_match, mapping

    exact_name = _material_by_exact_name(item.name)
    if exact_name:
        return exact_name, mapping

    return None, mapping


def _conversion_for_item(
    item: NFeItem,
    *,
    material: Any | None,
    supplier: Any | None,
    mapping: Any | None,
) -> Any | None:
    if material is None:
        return None

    mapped = _mapped_conversion(mapping, material=material, supplier=supplier)
    if _to_base(item.quantity, item.unit, material) is not None:
        # A nota já fala uma unidade que a física leva à base (a própria base, ou
        # kg↔g / l↔ml). Não há embalagem para converter, nem a aprendida quando o
        # fornecedor faturava em "CX": "12 UN" seriam 144. A exceção é o "UN" que
        # a pessoa já disse, neste código, que é uma embalagem.
        return mapped if isinstance(mapping, dict) and mapping.get("unitIsPackage") is True else None
    if mapped:
        return mapped
    text_match = _conversion_by_text(item, material=material, supplier=supplier)
    if text_match:
        return text_match
    existing = _single_existing_conversion_cost(material=material, supplier=supplier)
    if existing:
        return existing
    return None


def _mapped_conversion(mapping: Any | None, *, material: Any, supplier: Any | None) -> Any | None:
    if not isinstance(mapping, dict):
        return None
    conversion_id = _first_mapping_value(mapping, "conversionId", "conversion_id", "conversion", "conversionPk")
    if conversion_id:
        conversion = _conversion_queryset(material=material, supplier=supplier).filter(pk=conversion_id).first()
        if conversion:
            return conversion
    label = _first_mapping_value(mapping, "conversionLabel", "conversion_label", "unitLabel", "unit_label")
    if label:
        normalized = _normalize_text(label)
        for conversion in _conversion_queryset(material=material, supplier=supplier):
            if _normalize_text(conversion.label) == normalized:
                return conversion
    return None


def _conversion_by_text(item: NFeItem, *, material: Any, supplier: Any | None) -> Any | None:
    haystack = _normalize_text(" ".join(part for part in (item.name, item.unit) if part))
    unit_word = _purchase_unit_word(item.unit)
    for conversion in _conversion_queryset(material=material, supplier=supplier):
        label = _normalize_text(conversion.label)
        factor_tokens = _factor_tokens(conversion, material.unit)
        if label and label in haystack:
            return conversion
        if factor_tokens and any(token in haystack for token in factor_tokens):
            if not unit_word or unit_word in label:
                return conversion
        if unit_word and unit_word in label and item.quantity == Decimal("1"):
            return conversion
    return None


def _single_existing_conversion_cost(*, material: Any, supplier: Any | None) -> Any | None:
    if supplier is None:
        return None
    SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")
    costs = list(
        SupplierMaterialCost.objects.filter(material=material, supplier=supplier, conversion__isnull=False)
        .select_related("conversion")
        .order_by("-is_preferred", "-updated_at")[:2]
    )
    return costs[0].conversion if len(costs) == 1 else None


def _conversion_queryset(*, material: Any, supplier: Any | None):
    MaterialConversion = apps.get_model("buyman", "MaterialConversion")
    query = MaterialConversion.objects.filter(material=material, is_active=True)
    if supplier is None:
        return query.filter(supplier__isnull=True)
    return query.filter(Q(supplier=supplier) | Q(supplier__isnull=True)).order_by("-supplier_id", "label")


def _requires_conversion(item: NFeItem, *, material: Any | None, conversion: Any | None) -> bool:
    if conversion is not None:
        return False
    if material is None:
        return bool(item.unit and _canonical_unit(item.unit) is None)
    # Alcançar a base pela física basta (`_line_quantity` já converteu). O que
    # trava é o vocabulário de embalagem sem fator declarado.
    return _to_base(item.quantity, item.unit, material) is None


def _tax_axis_adds_info(item: NFeItem) -> bool:
    """O eixo tributável tem algo a dizer que o comercial já não disse?"""
    if item.tax_quantity <= 0 or not item.tax_unit:
        return False
    same = _normalize_key(item.unit) == _normalize_key(item.tax_unit) and item.quantity == item.tax_quantity
    return not same


def _supplier_mapping_entry(item: NFeItem, *, supplier: Any | None) -> Any | None:
    if supplier is None:
        return None
    mapping = _supplier_invoice_product_map(supplier)
    if not mapping:
        return None
    normalized_mapping = {_normalize_key(key): value for key, value in mapping.items()}
    for candidate in _item_lookup_keys(item):
        if candidate in mapping:
            return mapping[candidate]
        normalized = _normalize_key(candidate)
        if normalized in normalized_mapping:
            return normalized_mapping[normalized]
    return None


def _supplier_invoice_product_map(supplier: Any) -> dict[str, Any]:
    for meta in _metadata_scopes(supplier):
        for key in INVOICE_PRODUCT_MAP_KEYS:
            value = meta.get(key)
            if isinstance(value, dict):
                return value
    return {}


def _mapping_material_sku(mapping: Any | None) -> str:
    if isinstance(mapping, str | int):
        return str(mapping).strip()
    if not isinstance(mapping, dict):
        return ""
    return str(_first_mapping_value(mapping, "materialSku", "material_sku", "sku", "material") or "").strip()


def _material_by_catalog_gtin(gtin: str) -> Any | None:
    """O cadastro de compra do SKU cujo GTIN é o da nota, se houver um só.

    Procura no produto do catálogo (``metadata.social.gtin``) e no próprio
    cadastro de compra (``metadata.gtin``). Dois SKUs com o mesmo GTIN é
    cadastro ambíguo: não sugere nenhum, em vez de sugerir o errado.
    """
    code = str(gtin or "").strip()
    if not code.isdigit():
        return None
    Product = apps.get_model("offerman", "Product")
    Material = apps.get_model("buyman", "Material")
    skus = set(Product.objects.filter(metadata__social__gtin=code).values_list("sku", flat=True))
    skus |= set(Material.objects.filter(metadata__gtin=code).values_list("sku", flat=True))
    matches = list(Material.objects.filter(sku__in=skus, is_active=True)[:2])
    return matches[0] if len(matches) == 1 else None


def _material_by_sku(sku: str) -> Any | None:
    Material = apps.get_model("buyman", "Material")
    return Material.objects.filter(sku=str(sku).strip(), is_active=True).first()


def _material_by_exact_name(name: str) -> Any | None:
    normalized = _normalize_text(name)
    if not normalized:
        return None
    Material = apps.get_model("buyman", "Material")
    for material in Material.objects.filter(is_active=True).only("sku", "name"):
        if _normalize_text(material.name) == normalized:
            return material
    return None


def _material_by_metadata(item: NFeItem, *, supplier: Any | None) -> Any | None:
    candidates = {_normalize_key(candidate) for candidate in _item_lookup_keys(item)}
    Material = apps.get_model("buyman", "Material")
    for material in Material.objects.filter(is_active=True):
        for token in _material_invoice_tokens(material, supplier=supplier):
            if _normalize_key(token) in candidates:
                return material
    return None


def _material_suggestion(name: str) -> tuple[Any, int] | None:
    """Fuzzy match the NF item name into a visible suggestion, never a fill.

    O nome de item de NF real é "nome do insumo + marca + embalagem"
    ("AZEITE DE OLIVA EXTRA VIRGEM ANDORINHA VD 500ML"). O WRatio penaliza a
    diferença de comprimento e TETA em 85,5 exatamente nesse caso — abaixo do
    limiar. Por isso a pontuação principal é cobertura de tokens: se todo token
    significativo do insumo aparece na descrição da NF (exato, ou por prefixo
    para abreviação de distribuidor: FERM~fermento, BIOL~biologico), vale 100.
    O WRatio fica de reforço para nomes de vários tokens; nome de UM token só
    ("Sal") nunca pontua por WRatio, senão SALGADINHO sugeriria Sal.
    """
    min_score = _fuzzy_match_min_score()
    normalized = _normalize_text(name)
    if min_score <= 0 or not normalized:
        return None
    from rapidfuzz import fuzz

    item_tokens = set(normalized.split())
    best: tuple[float, int, Any] | None = None
    Material = apps.get_model("buyman", "Material")
    for material in Material.objects.filter(is_active=True).only("sku", "name"):
        material_name = _normalize_text(material.name)
        tokens = [token for token in material_name.split() if len(token) > 2 or token.isdigit()]
        if not tokens:
            continue
        covered = sum(1 for token in tokens if _token_in_item(token, item_tokens))
        if covered == len(tokens):
            score = 100.0
        elif len(tokens) == 1:
            continue
        else:
            score = float(fuzz.WRatio(normalized, material_name))
        if score < min_score:
            continue
        # Empate em 100 (ex.: "Azeite" e "Azeite extra virgem"): vence quem
        # cobre mais tokens — a evidência mais específica.
        if best is None or (score, covered) > (best[0], best[1]):
            best = (score, covered, material)
    if best is None:
        return None
    score, _, material = best
    rounded = int(round(score))
    logger.info("purchase_nfe.fuzzy_material_suggestion score=%s material=%s", rounded, material.sku)
    return material, rounded


def _token_in_item(token: str, item_tokens: set[str]) -> bool:
    if token in item_tokens:
        return True
    if len(token) < 4:
        return False
    return any(
        len(item_token) >= 4 and (item_token.startswith(token) or token.startswith(item_token))
        for item_token in item_tokens
    )


def _material_invoice_tokens(material: Any, *, supplier: Any | None) -> list[str]:
    tokens: list[str] = []
    for meta in _metadata_scopes(material):
        for key in MATERIAL_CODE_KEYS:
            tokens.extend(_metadata_tokens(meta.get(key), supplier=supplier))
    return tokens


def _metadata_tokens(value: Any, *, supplier: Any | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str | int | float):
        text = str(value).strip()
        return [text] if text else []
    if isinstance(value, list | tuple | set):
        tokens: list[str] = []
        for item in value:
            tokens.extend(_metadata_tokens(item, supplier=supplier))
        return tokens
    if isinstance(value, dict):
        supplier_keys = _supplier_keys(supplier)
        if supplier_keys & {str(key) for key in value}:
            tokens: list[str] = []
            for key in supplier_keys:
                tokens.extend(_metadata_tokens(value.get(key), supplier=supplier))
            return tokens
        return [
            token
            for item in list(value.keys()) + list(value.values())
            for token in _metadata_tokens(item, supplier=supplier)
        ]
    return []


def _supplier_by_document(document: str) -> Any | None:
    if not document:
        return None
    Supplier = apps.get_model("buyman", "Supplier")
    for supplier in Supplier.objects.filter(is_active=True).only("ref", "document"):
        if _digits(supplier.document) == document:
            return supplier
    return None


def _local_xml_for_key(access_key: str, config: dict[str, Any]) -> str | None:
    xml_dir = str(config.get("xml_dir") or "").strip()
    if not xml_dir:
        return None
    root = Path(xml_dir)
    if not root.exists() or not root.is_dir():
        logger.warning("purchase_nfe.xml_dir_unavailable path=%s", root)
        return None
    for candidate in (
        root / f"{access_key}.xml",
        root / f"NFe{access_key}.xml",
        root / f"procNFe-{access_key}.xml",
        root / f"{access_key}-procNFe.xml",
    ):
        if candidate.exists():
            return candidate.read_text(encoding="utf-8")
    for candidate in sorted(root.glob("*.xml")):
        try:
            text = candidate.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = candidate.read_text(encoding="latin-1")
        if access_key in text:
            return text
    return None


def _get_config() -> dict[str, Any]:
    return dict(getattr(settings, "SHOPMAN_PURCHASE_NFE", {}) or {})


def _recipient_document(config: dict[str, Any]) -> str:
    configured = _digits(config.get("recipient_document"))
    if configured:
        return configured
    focus = dict(getattr(settings, "SHOPMAN_FOCUS_NFE", {}) or {})
    focus_document = _digits(focus.get("cnpj_emitente"))
    if focus_document:
        return focus_document
    try:
        Shop = apps.get_model("shop", "Shop")
        shop = Shop.load()
    except Exception:
        logger.debug("purchase_nfe.shop_document_lookup_failed", exc_info=True)
        shop = None
    return _digits(getattr(shop, "document", ""))


def _certificate_source(config: dict[str, Any]) -> str | bytes | None:
    path = str(config.get("certificate_path") or "").strip()
    if path:
        return path
    encoded = str(config.get("certificate_pfx_base64") or "").strip()
    if encoded:
        return encoded.encode("ascii")
    return None


def _erpbrasil_environment(config: dict[str, Any]) -> str:
    value = str(config.get("environment") or "").strip().lower()
    if value in {"producao", "produção", "production", "prod", "1"}:
        return "1"
    return "2"


def _document_model(access_key: str) -> str:
    model = access_key[20:22]
    return model if model in {"55", "65"} else "55"


def _response_status(response: Any) -> str:
    resposta = getattr(response, "resposta", response)
    code = str(getattr(resposta, "cStat", "") or "").strip()
    reason = str(getattr(resposta, "xMotivo", "") or "").strip()
    if code or reason:
        return f" ({code} {reason})".rstrip()
    return ""


# O docZip vem do provedor fiscal, mas continua entrada externa: sem teto, um
# gzip malicioso de poucos KB infla para GB e derruba o worker na descompressão.
# 20MB cobre qualquer NF-e real com folga enorme.
MAX_DOC_XML_BYTES = 20 * 1024 * 1024


def _decode_doc_zip(doc_zip: Any) -> str:
    raw = getattr(doc_zip, "valueOf_", None)
    if raw is None:
        raw = getattr(doc_zip, "value", None)
    if raw is None:
        raw = str(doc_zip or "")
    try:
        payload = base64.b64decode(re.sub(r"\s+", "", _decode_text(raw)))
        # O `docZip` da SEFAZ nem sempre vem comprimido: alguns retornos trazem o
        # XML direto em base64. Por isso a descompressão é tentativa, não
        # exigência — e por isso a falha dela precisa distinguir dois casos que
        # eram o mesmo `pass`. Sem os magic bytes do gzip, o payload JÁ é o XML e
        # não houve falha nenhuma. COM eles, o conteúdo está corrompido: o XML
        # sai ilegível, a entrada fiscal não fecha, e isso tem de aparecer.
        gzipped = payload[:2] == b"\x1f\x8b"
        try:
            # wbits=31 = gzip; decompressobj com max_length aplica o teto SEM
            # materializar o payload inflado inteiro (gzip.decompress não tem
            # limite e alocaria tudo antes de qualquer checagem).
            inflater = zlib.decompressobj(31)
            inflated = inflater.decompress(payload, MAX_DOC_XML_BYTES + 1)
            if len(inflated) > MAX_DOC_XML_BYTES:
                logger.warning("purchase_nfe.doczip_too_large")
                return ""
            payload = inflated
        except zlib.error:
            if gzipped:
                logger.warning("purchase_nfe.doczip_inflate_failed", exc_info=True)
                return ""
        return payload.decode("utf-8", errors="replace")
    except Exception:
        logger.warning("purchase_nfe.doczip_decode_failed", exc_info=True)
        return ""


def _looks_like_full_nfe_xml(xml: str, *, access_key: str = "") -> bool:
    if access_key and access_key not in xml:
        return False
    return bool(re.search(r"<(?:\w+:)?nfeProc[\s>]|<(?:\w+:)?NFe[\s>]", xml))


def _xml_root(xml: str | bytes) -> ET.Element:
    try:
        # defusedxml: recusa DTD/entidades (XXE, billion laughs) em vez de
        # depender do comportamento do expat do runtime. Os ataques chegam como
        # DefusedXmlException (subclasse de ValueError).
        return defused_fromstring(xml)
    except (ET.ParseError, ValueError) as exc:
        raise ValueError("XML de NF-e invalido.") from exc


def _xml_access_key(root: ET.Element, inf: ET.Element) -> str:
    for value in (inf.attrib.get("Id", ""), _text(_find_desc(root, "chNFe"), None)):
        match = re.search(r"\d{44}", value or "")
        if match:
            return match.group(0)
    return ""


def _find_desc(node: ET.Element | None, tag: str) -> ET.Element | None:
    if node is None:
        return None
    found = node.find(f".//{{*}}{tag}")
    if found is not None:
        return found
    return node.find(f".//{tag}")


def _find_child(node: ET.Element | None, tag: str) -> ET.Element | None:
    if node is None:
        return None
    found = node.find(f"{{*}}{tag}")
    if found is not None:
        return found
    return node.find(tag)


def _find_children(node: ET.Element | None, tag: str) -> list[ET.Element]:
    if node is None:
        return []
    children = list(node.findall(f"{{*}}{tag}"))
    if children:
        return children
    return list(node.findall(tag))


def _text(node: ET.Element | None, tag: str | None) -> str:
    target = node if tag is None else _find_child(node, tag)
    return str(target.text or "").strip() if target is not None else ""


def _first_text(node: ET.Element | None, *tags: str) -> str:
    for tag in tags:
        value = _text(node, tag)
        if value:
            return value
    return ""


def _date_text(value: str) -> str:
    value = str(value or "").strip()
    return value[:10] if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", value) else ""


def _normalize_access_key(value: str) -> str:
    key = _digits(value)
    if not _valid_access_key(key):
        raise ValueError("Chave de acesso NF-e invalida.")
    return key


def _valid_access_key(key: str) -> bool:
    if not re.fullmatch(r"\d{44}", key):
        return False
    weights = []
    weight = 2
    for _ in range(43):
        weights.append(weight)
        weight = 2 if weight == 9 else weight + 1
    total = sum(int(digit) * weight for digit, weight in zip(reversed(key[:43]), weights, strict=True))
    remainder = total % 11
    check_digit = 0 if remainder in (0, 1) else 11 - remainder
    return check_digit == int(key[-1])


def _valid_gtin(value: str) -> str:
    """O GTIN, se for um: 8/12/13/14 dígitos com dígito verificador GS1.

    "SEM GTIN", zeros e código interno do fornecedor que caiu no campo errado
    voltam vazios. O validador é o mesmo do cadastro (``social.schema``): um
    GTIN que o Admin recusaria não pode entrar pela nota.
    """
    from shopman.offerman import gtin_is_valid

    digits = _digits(value)
    return digits if digits and gtin_is_valid(digits) else ""


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _decimal(value: Any) -> Decimal:
    text = str(value or "").strip().replace(",", ".")
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except InvalidOperation:
        return Decimal("0")


def _decimal_text(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral():
        return str(int(normalized))
    return format(normalized, "f").rstrip("0").rstrip(".")


def _pt_number(value: Decimal) -> str:
    """Numero como se escreve na tela em pt-BR: 0,5 e nao 0.5."""
    return _decimal_text(value).replace(".", ",")


def _cents(value: Decimal) -> int:
    return int(value.quantize(Decimal("0.01")) * 100)


def _money_text(value: Decimal) -> str:
    if value <= 0:
        return ""
    return f"{value.quantize(Decimal('0.01')):.2f}".replace(".", ",")


def _normalize_key(value: Any) -> str:
    return _normalize_text(value).replace(" ", "")


def _normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _canonical_unit(value: str) -> str | None:
    return BASE_UNIT_ALIASES.get(_normalize_key(value).upper())


def canonical_invoice_unit(value: str) -> str:
    """A unidade da nota na grafia da casa ("UND" vira "un"); a que não conhece volta como veio."""
    return _canonical_unit(value) or str(value or "").strip()


def invoice_unit_factors(value: str) -> dict[str, str]:
    """Quanto vale UMA unidade da nota em cada unidade que a física alcança ("KG" → g, kg, mg).

    Vazio para embalagem ("CX"): aí não há física, há cadastro. É o que deixa a tela
    trocar o insumo da linha sem ter uma segunda tabela de conversão (ADR-024).
    """
    source = canonical_invoice_unit(value)
    return {
        target: _decimal_text(units.convert(Decimal(1), source, target))
        for target in units.known_units()
        if units.same_dimension(source, target)
    }


def _purchase_unit_word(value: str) -> str:
    return PURCHASE_UNIT_WORDS.get(_normalize_key(value).upper(), "")


def _factor_tokens(conversion: Any, unit: str) -> set[str]:
    factor = _decimal_text(Decimal(conversion.to_base_factor))
    return {_normalize_text(f"{factor} {unit}"), _normalize_text(f"{factor}{unit}")}


def _item_lookup_keys(item: NFeItem) -> list[str]:
    return [value for value in (item.product_code, item.ean, item.package_ean, item.name) if value]


def _metadata_scopes(obj: Any) -> list[dict[str, Any]]:
    metadata = getattr(obj, "metadata", None)
    if not isinstance(metadata, dict):
        return []
    nested = metadata.get("purchase")
    if isinstance(nested, dict):
        return [nested, metadata]
    return [metadata]


def _supplier_keys(supplier: Any | None) -> set[str]:
    if supplier is None:
        return {"default", "*"}
    return {
        str(getattr(supplier, "ref", "") or ""),
        _digits(getattr(supplier, "document", "")),
        "default",
        "*",
    }


def _first_mapping_value(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _fuzzy_match_min_score() -> int:
    config = _get_config()
    if "fuzzy_match_min_score" not in config:
        return DEFAULT_FUZZY_MATCH_MIN_SCORE
    try:
        return int(config.get("fuzzy_match_min_score") or 0)
    except (TypeError, ValueError):
        # O piso configurado não se lê e vale zero: a nota de compra perde a sugestão de insumo.
        logger.warning("purchase_invoice.fuzzy_min_score_unreadable raw=%r", config.get("fuzzy_match_min_score"))
        return 0


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list | tuple):
        return list(value)
    return [value]


def _decode_text(value: bytes | str | Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value or "")


def _truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "sim", "on"}
