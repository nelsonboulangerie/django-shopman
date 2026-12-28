"""PurchaseProjection — read model for the Compras operator app.

Composes Buyman's upstream master data, Stockman's ledger, and Craftsman's
recipes into the contract consumed by ``surfaces/purchase-nuxt``. The domain
packages stay agnostic: this file is a Backstage projection, not Core behavior.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from statistics import median
from typing import Any

from django.apps import apps
from django.db.models import Exists, OuterRef, Q, Sum
from django.utils import timezone
from shopman.utils.formatting import format_clock, format_local

from shopman.shop.adapters.purchase_invoice_nfe import invoice_unit_factors
from shopman.shop.purchase_policy import PurchasePolicy, resolve_purchase_policy
from shopman.shop.services.in_house_stock import COUNT_SOURCE
from shopman.shop.services.receiving_position import is_uncounted
from shopman.shop.services.sku_records import SkuRoles, sku_roles_map

logger = logging.getLogger(__name__)

REQUEST_STATUSES = {"review", "sent"}


@dataclass(frozen=True)
class SkuRolesProjection:
    """Os selos do SKU — derivados, nunca guardados (``sku_records.SkuRoles``)."""

    purchasable: bool
    sellable: bool
    produced: bool
    usedInRecipe: bool


@dataclass(frozen=True)
class SaleSuggestionProjection:
    """O preço que "Permitir revenda" propõe: custo × (1 + markup), para cima até o real.

    Só existe quando o custo é conhecido (``shop/resale_markup.py``). A tela
    pré-preenche e mostra de onde veio; quem decide é o operador.
    """

    priceQ: int
    costQ: int
    markupPct: int
    #: Nome da categoria cujo markup valeu; vazio = padrão da loja.
    markupCategory: str


@dataclass(frozen=True)
class OpensIntoProjection:
    """ "Quando aberto, vira": o insumo aberto, quanto vem numa embalagem e a validade depois de aberta."""

    sku: str
    name: str
    unit: str
    quantity: str
    shelfLifeDays: int | None


@dataclass(frozen=True)
class InternalRequestProjection:
    """Uma solicitação da Produção ainda aberta: o insumo faltou para um lote.

    Quem não opera o Compras não pede ao fornecedor; deixa a solicitação no
    cadastro de compra (`purchase.internal_requests`), e o "Comprar" a mostra.
    """

    workOrderRef: str
    product: str
    quantity: float
    unit: str
    quantityDisplay: str
    requestedByName: str
    requestedAt: str
    #: A frase pronta da tela, na voz da casa: "Diofer pediu às 14h05: falta 300 g para o lote de Brioche."
    line: str


@dataclass(frozen=True)
class MaterialProjection:
    sku: str
    name: str
    unit: str
    shelfLifeDays: int | None
    isActive: bool
    category: str
    stockOnHand: float
    dailyUse: float
    minStock: float
    #: O mínimo foi DECLARADO pelo operador, ou derivado do consumo? Sem essa
    #: distinção a tela mostra um número derivado como se fosse cadastrado.
    minStockDeclared: bool
    recipes: tuple[str, ...]
    leadTimeDays: float
    replenishAtDays: float
    suggestedQty: float
    #: Rendimento efetivo dos consumos de produção na mesma janela de
    #: ``dailyUse``. É ponderado pela quantidade bruta de cada ficha e inclui
    #: demais baixas do ledger como rendimento 1. ``None`` = sem perda medida.
    weightedUsableFactor: float | None
    #: Inverso do rendimento ponderado, só para a tela falar a língua do chef.
    #: Nunca é reaplicado sobre ``suggestedQty``: o ledger já contém a bruta.
    correctionFactor: float | None
    #: Parcela líquida equivalente de ``suggestedQty`` para explicar a conta.
    suggestedNetQty: float | None
    stockIsApproximate: bool
    roles: SkuRolesProjection
    #: Preço de venda do cadastro de venda do mesmo SKU; ``None`` quando não se vende.
    salePriceQ: int | None
    #: Sugestão para "Permitir revenda"; ``None`` sem custo conhecido ou se já se vende.
    saleSuggestion: SaleSuggestionProjection | None
    #: Em que a embalagem se abre na produção; ``None`` quando não se abre.
    opensInto: OpensIntoProjection | None
    #: Conteúdo de uma embalagem em kg, pelo peso líquido declarado — pré-preenche o "Quando aberto, vira".
    netContentKg: str
    #: Validade do lote da última entrega deste insumo (ISO), só enquanto ainda
    #: não venceu; vazio sem entrega com validade. É o atalho "Mesma da última
    #: entrega" do recebimento: fornecedor costuma mandar o mesmo lote seguido.
    lastDeliveryExpiry: str = ""
    #: Códigos de barras (EAN/GTIN) que já chegaram com este insumo e foram
    #: conferidos (``Material.metadata.purchase.eans``): o "Ler EAN" do receber
    #: acha o item da caixa pela câmera.
    eans: tuple[str, ...] = ()
    #: Versão otimista do cadastro. Editar/duplicar recusa rascunho antigo.
    revision: str = ""
    #: Solicitações abertas da Produção (falta de insumo num lote). Enquanto
    #: existem, o insumo entra no "Comprar" com pelo menos o que falta.
    internalRequests: tuple[InternalRequestProjection, ...] = ()


@dataclass(frozen=True)
class SupplierContactProjection:
    """Uma pessoa do fornecedor, do jeito que a tela precisa lê-la."""

    id: str
    name: str
    role: str
    roleLabel: str
    email: str
    phone: str
    isPrimary: bool
    isActive: bool
    notes: str


@dataclass(frozen=True)
class SupplierProjection:
    ref: str
    name: str
    tradeName: str
    displayName: str
    document: str
    #: E-mail e telefone da central, os campos que o cadastro do Compras edita.
    #: contact continua sendo o texto que a ficha mostra.
    email: str
    phone: str
    contact: str
    #: As pessoas cadastradas. Vazio significa que tudo cai na central da empresa.
    contacts: tuple[SupplierContactProjection, ...]
    #: Para quem o pedido de compra sai hoje — o que a tela mostra sem simular envio.
    orderContactName: str
    leadTimeDays: int
    reliabilityPercent: int
    isActive: bool
    lastDeliveryAt: str
    paymentTerm: str
    #: Fornecedor de confiança pode pular a revisão humana do pedido.
    #: False é o padrão seguro, inclusive para cadastros antigos.
    sendDirectly: bool
    #: Versão otimista do cadastro. Editar/duplicar recusa rascunho antigo.
    revision: str = ""
    #: O pedido de compra tem por onde sair (e-mail ou telefone, pela mesma regra
    #: do envio). Sem isto a tela só descobria a falta depois de confirmar o
    #: pedido, num aviso que sumia (beta 05/11, CMP-09).
    canReceiveOrder: bool = True


@dataclass(frozen=True)
class MaterialConversionProjection:
    id: str
    materialSku: str
    supplierRef: str | None
    label: str
    toBaseFactor: float
    kind: str
    isActive: bool


@dataclass(frozen=True)
class CostOriginProjection:
    """De onde veio o preço de custo, e de quando ele é."""

    #: ``invoice`` (nota), ``quote`` (cotação) ou ``typed`` (digitado).
    kind: str
    #: ``YYYY-MM-DD``; só ``YYYY-MM`` quando a nota não trouxe o dia da emissão.
    date: str
    invoiceKey: str
    #: ``False`` quando o custo mudou por outra porta: a origem é de outro preço.
    matchesCost: bool


@dataclass(frozen=True)
class SupplierMaterialCostProjection:
    id: str
    materialSku: str
    supplierRef: str
    conversionId: str | None
    costQ: int
    isPreferred: bool
    updatedAt: str
    #: ``None`` = sem origem registrada. ``updatedAt`` nunca responde por ela.
    origin: CostOriginProjection | None = None


@dataclass(frozen=True)
class ReceiptCostPartProjection:
    """Uma parcela do custo do item na nota, em centavos (desconto é negativo)."""

    kind: str
    amountQ: int


@dataclass(frozen=True)
class ReceiptConversionSuggestionProjection:
    """O fator que a NF permite propor, e de onde ele saiu.

    ``factor`` viaja como **texto** de propósito: ele volta para o servidor no
    gesto de declarar a conversão, e ``MaterialConversion.to_base_factor`` tem
    seis casas. Passar por ``float`` aqui seria perder precisão de um número que
    multiplica estoque e dinheiro.
    """

    label: str
    factor: str
    kind: str
    source: str
    note: str


@dataclass(frozen=True)
class ReceiptFiscalDivergenceProjection:
    """A nota discorda do cadastro fiscal do produto — aviso, nunca correção.

    ``sku`` é o produto contra o qual a nota foi conferida: se o operador troca
    o item da linha, a divergência não é mais dele e a tela para de mostrá-la.
    """

    sku: str
    field: str
    catalogValue: str
    invoiceValue: str
    message: str


@dataclass(frozen=True)
class ReceiptLineProjection:
    id: str
    materialSku: str
    suggestedMaterialSku: str
    suggestionScore: int
    #: De onde veio a sugestão: ``gtin`` (código de barras) ou ``name``.
    suggestionSource: str
    conversionId: str | None
    requiresConversion: bool
    conversionSuggestion: ReceiptConversionSuggestionProjection | None
    purchaseQty: float
    #: O recebedor editou a quantidade? A linha intocada pode ser reconvertida
    #: pela nota quando o insumo escolhido muda de base.
    purchaseQtyEdited: bool
    #: A quantidade da NOTA na unidade da linha; ``None`` quando a linha não
    #: veio de nota. ``purchaseQty`` é o que chegou.
    invoicePurchaseQty: float | None
    costInput: str
    expiryDate: str
    expiryFromInvoice: bool
    invoiceLot: str
    lineNote: str
    #: A emissão da nota desta linha: é a data do preço que o recebimento grava.
    invoiceIssuedAt: str
    invoiceDescription: str
    invoiceQty: float
    invoiceUnit: str
    #: Quanto vale UMA ``invoiceUnit`` em cada unidade que a física alcança; vazio em
    #: embalagem. A tela pergunta a embalagem quando o insumo escolhido não está aqui.
    invoiceUnitFactors: dict[str, str]
    invoiceTaxQty: float
    invoiceTaxUnit: str
    #: O que a nota cobra pelo item: produto, menos desconto, mais frete e impostos.
    invoiceTotal: str
    #: As parcelas de ``invoiceTotal``; vazio quando ele é só o preço do produto.
    invoiceCostParts: tuple[ReceiptCostPartProjection, ...]
    #: A soma dos itens não fecha com o total da nota: a linha pede o ok da pessoa.
    invoiceCostUnreconciled: bool
    #: O frete é de quem recebe e não está na nota.
    invoiceFreightApart: bool
    invoiceProductCode: str
    invoiceEan: str
    invoicePackageEan: str
    invoiceNcm: str
    invoiceCest: str
    #: Grupo ICMS do item na nota: CST (regime normal) ou CSOSN (Simples), e o
    #: valor de ST em centavos. Voltam no confirmar para o servidor reconferir.
    invoiceIcmsCst: str
    invoiceIcmsCsosn: str
    invoiceStValueQ: int
    fiscalDivergences: tuple[ReceiptFiscalDivergenceProjection, ...]
    checked: bool


@dataclass(frozen=True)
class ActiveReceiptProjection:
    mode: str
    supplierRef: str
    invoiceInput: str
    note: str
    lines: tuple[ReceiptLineProjection, ...]
    #: Volumes que a nota declara no transporte (``qVol``); 0 quando não declara.
    invoiceVolumes: int = 0
    #: Volumes já contados desta NF ("Contei N volumes"), em qualquer dispositivo;
    #: ``None`` enquanto ninguém contou (``Supplier.metadata.purchase.receipt_volume_counts``).
    volumesCounted: int | None = None


@dataclass(frozen=True)
class ReceiptHistoryProjection:
    """Uma entrada JÁ registrada — o que responde "essa nota já entrou?".

    ⚠️ A tela não tinha esta lista. O único dado de recebimento era a data da última
    entrada POR FORNECEDOR, que não responde a pergunta que o operador faz de fato:
    três horas depois, na dúvida, ele reescaneava a mesma nota — e o estoque
    dobrava em silêncio.
    """

    sourceRef: str
    mode: str
    supplierRef: str
    supplierName: str
    lines: int
    totalCostQ: int
    operator: str
    receivedAtDisplay: str
    #: "07:40" e se foi hoje: a lista "Entradas de hoje" do começo do Receber (C13).
    receivedAtTime: str = ""
    receivedToday: bool = False


@dataclass(frozen=True)
class PurchaseProjection:
    materials: tuple[MaterialProjection, ...] | PurchaseListProjection
    suppliers: tuple[SupplierProjection, ...] | PurchaseListProjection
    conversions: tuple[MaterialConversionProjection, ...]
    costs: tuple[SupplierMaterialCostProjection, ...]
    purchaseRequestStatuses: dict[str, str]
    activeReceipt: ActiveReceiptProjection
    #: Os últimos recebimentos, do mais novo para o mais velho.
    receiptHistory: tuple[ReceiptHistoryProjection, ...]
    #: Na leitura paginada, TODOS os insumos ativos, fora da página e do filtro.
    #: A página serve à tabela da Base; receber, custear, comprar e o Painel
    #: trabalham sobre a base inteira. Sem isto a farinha (página 2) não podia
    #: ser recebida (beta 05/11, CMP-01). ``None`` quando a lista já é inteira.
    activeMaterials: tuple[MaterialProjection, ...] | None = None
    #: O mesmo para os fornecedores ativos (a página dos fornecedores andava
    #: junto com a dos insumos e sumia na página 2).
    activeSuppliers: tuple[SupplierProjection, ...] | None = None


@dataclass(frozen=True)
class PurchaseListProjection:
    items: tuple[Any, ...]
    total: int
    has_next: bool
    page: int
    page_size: int
    query: str
    order: str


MAX_PURCHASE_PAGE_SIZE = 100


def _page(value: Any, default: int) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        # silêncio-deliberado: página torta na URL vale a primeira
        return default


def build_purchase(
    *,
    active_receipt: dict[str, Any] | None = None,
    paginate: bool = False,
    page: int = 1,
    page_size: int = 30,
    query: str = "",
    order: str = "name",
    material_filters: dict[str, list[str]] | None = None,
    supplier_filters: dict[str, list[str]] | None = None,
) -> PurchaseProjection:
    """Build the full purchase operator projection."""
    Material = apps.get_model("buyman", "Material")
    Supplier = apps.get_model("buyman", "Supplier")
    MaterialConversion = apps.get_model("buyman", "MaterialConversion")
    SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")

    page = _page(page, 1)
    page_size = min(MAX_PURCHASE_PAGE_SIZE, _page(page_size, 30))
    query = query.strip()
    material_filters = material_filters or {}
    supplier_filters = supplier_filters or {}

    material_archived = material_filters.get("archive") == ["archived"]
    material_qs = Material.objects.filter(is_active=not material_archived)
    if query:
        material_qs = material_qs.filter(
            Q(sku__icontains=query)
            | Q(name__icontains=query)
            | Q(metadata__purchase__category__icontains=query)
        )
    if categories := material_filters.get("category"):
        material_qs = material_qs.filter(metadata__purchase__category__in=categories)
    material_orders = {
        "name": ("name", "sku"),
        "-name": ("-name", "sku"),
        "sku": ("sku",),
        "-sku": ("-sku",),
        "status": ("-is_active", "name", "sku"),
        "-status": ("is_active", "name", "sku"),
    }
    material_order = order if order in material_orders else "name"
    material_qs = material_qs.order_by(*material_orders[material_order])

    supplier_archived = supplier_filters.get("archive") == ["archived"]
    supplier_qs = Supplier.objects.filter(is_active=not supplier_archived).prefetch_related("contacts")
    if query:
        supplier_qs = supplier_qs.filter(
            Q(ref__icontains=query) | Q(name__icontains=query) | Q(trade_name__icontains=query)
        )
    contacts = supplier_filters.get("contact", [])
    if contacts and set(contacts) != {"with", "without"}:
        with_contact = contacts == ["with"]
        SupplierContact = apps.get_model("buyman", "SupplierContact")
        # Mesmo critério de SupplierContact.pick(..., SALES), usado na ficha:
        # uma pessoa comercial ou geral ativa. A central é fallback de envio,
        # não uma pessoa comercial; financeiro/qualidade não recebem compras.
        order_contacts = SupplierContact.objects.filter(
            supplier_id=OuterRef("pk"), is_active=True,
            role__in=(SupplierContact.Role.SALES, SupplierContact.Role.GENERAL),
        )
        supplier_qs = supplier_qs.alias(has_order_contact=Exists(order_contacts)).filter(
            has_order_contact=with_contact,
        )
    supplier_orders = {
        "name": ("name", "ref"),
        "-name": ("-name", "ref"),
        "ref": ("ref",),
        "-ref": ("-ref",),
        "status": ("-is_active", "name", "ref"),
        "-status": ("is_active", "name", "ref"),
    }
    supplier_order = order if order in supplier_orders else "name"
    supplier_qs = supplier_qs.order_by(*supplier_orders[supplier_order])

    material_total = material_qs.count()
    supplier_total = supplier_qs.count()
    offset = (page - 1) * page_size
    material_rows = list(material_qs[offset : offset + page_size] if paginate else material_qs)
    supplier_rows = list(supplier_qs[offset : offset + page_size] if paginate else supplier_qs)
    # A base inteira de trabalho: na leitura paginada, todos os ativos entram junto
    # da página (a projeção de cada um é calculada uma vez só).
    active_material_rows: list[Any] = []
    active_supplier_rows: list[Any] = []
    if paginate:
        active_material_rows = list(Material.objects.filter(is_active=True).order_by("name", "sku"))
        active_supplier_rows = list(
            Supplier.objects.filter(is_active=True).prefetch_related("contacts").order_by("name", "ref")
        )
    all_material_rows = _unique_by(active_material_rows + material_rows, "sku")
    all_supplier_rows = _unique_by(active_supplier_rows + supplier_rows, "ref")
    skus = [material.sku for material in all_material_rows]
    supplier_refs = [supplier.ref for supplier in all_supplier_rows]

    policy = _purchase_policy()
    stock_on_hand = _stock_on_hand_map(skus)
    daily_use = _daily_use_map(skus, days=policy["consumption_window_days"])
    usable_factors = _weighted_usable_factor_map(
        skus,
        gross_daily_use=daily_use,
        days=policy["consumption_window_days"],
    )
    recipes = _recipes_map(skus)
    last_delivery = _last_delivery_map(supplier_refs)
    lead_times = _lead_time_map(skus, policy=policy)
    approximate_stock = _approximate_stock_skus(all_material_rows, policy=policy)
    roles = sku_roles_map(skus)
    sale_prices = _sale_price_map(skus)
    material_by_sku = {material.sku: material for material in all_material_rows}
    net_contents = _net_contents_kg([material.sku for material in all_material_rows if material.unit == "un"])
    last_delivery_expiry = _last_delivery_expiry_map(
        [material.sku for material in all_material_rows if material.shelf_life_days is not None]
    )
    sale_suggestions = _sale_suggestions(
        [sku for sku in skus if not (roles.get(sku) and (roles[sku].sellable or roles[sku].produced))]
    )

    supplier_by_ref = {
        supplier.ref: _supplier_projection(supplier, last_delivery.get(supplier.ref, ""))
        for supplier in all_supplier_rows
    }
    projected_by_sku = {
        material.sku: _material_projection(
            material,
            stock_on_hand=stock_on_hand.get(material.sku, Decimal("0")),
            daily_use=daily_use.get(material.sku, Decimal("0")),
            weighted_usable_factor=usable_factors.get(material.sku),
            recipes=recipes.get(material.sku, ()),
            lead_time_days=lead_times.get(material.sku, Decimal(policy["min_lead_time_days"])),
            stock_is_approximate=material.sku in approximate_stock,
            policy=policy,
            roles=roles.get(material.sku, SkuRoles()),
            sale_price_q=sale_prices.get(material.sku),
            sale_suggestion=sale_suggestions.get(material.sku),
            opens_into=_opens_into(material, material_by_sku),
            net_content_kg=net_contents.get(material.sku, ""),
            last_delivery_expiry=last_delivery_expiry.get(material.sku, ""),
        )
        for material in all_material_rows
    }
    suppliers = tuple(supplier_by_ref[supplier.ref] for supplier in supplier_rows)
    materials = tuple(projected_by_sku[material.sku] for material in material_rows)
    conversions = tuple(
        MaterialConversionProjection(
            id=str(row.pk),
            materialSku=row.material.sku,
            supplierRef=row.supplier.ref if row.supplier_id else None,
            label=row.label,
            toBaseFactor=_number(row.to_base_factor),
            kind=row.kind,
            isActive=bool(row.is_active),
        )
        for row in MaterialConversion.objects.select_related("material", "supplier").order_by(
            "material__sku", "supplier__ref", "label",
        )
    )
    costs = tuple(
        SupplierMaterialCostProjection(
            id=str(row.pk),
            materialSku=row.material.sku,
            supplierRef=row.supplier.ref,
            conversionId=str(row.conversion_id) if row.conversion_id else None,
            costQ=int(row.cost_q),
            isPreferred=bool(row.is_preferred),
            updatedAt=row.updated_at.date().isoformat() if row.updated_at else "",
            origin=_cost_origin(row),
        )
        for row in SupplierMaterialCost.objects.select_related("material", "supplier", "conversion").order_by(
            "material__sku", "supplier__name",
        )
    )
    statuses = {
        material.sku: status
        for material in all_material_rows
        if (status := _purchase_request_status(material)) in REQUEST_STATUSES
    }

    return PurchaseProjection(
        materials=(
            PurchaseListProjection(
                items=materials,
                total=material_total,
                has_next=offset + len(materials) < material_total,
                page=page,
                page_size=page_size,
                query=query,
                order=material_order,
            )
            if paginate
            else materials
        ),
        suppliers=(
            PurchaseListProjection(
                items=suppliers,
                total=supplier_total,
                has_next=offset + len(suppliers) < supplier_total,
                page=page,
                page_size=page_size,
                query=query,
                order=supplier_order,
            )
            if paginate
            else suppliers
        ),
        conversions=conversions,
        costs=costs,
        purchaseRequestStatuses=statuses,
        activeReceipt=_active_receipt(active_receipt),
        receiptHistory=_receipt_history(),
        activeMaterials=(
            tuple(projected_by_sku[material.sku] for material in active_material_rows) if paginate else None
        ),
        activeSuppliers=(
            tuple(supplier_by_ref[supplier.ref] for supplier in active_supplier_rows) if paginate else None
        ),
    )


def cost_origins(material: Any) -> dict[str, dict[str, Any]]:
    """A origem do custo por fornecedor (``Material.metadata.purchase.cost_origin``)."""
    raw = dict((material.metadata or {}).get("purchase") or {}).get("cost_origin") or {}
    return {ref: dict(origin) for ref, origin in raw.items() if isinstance(origin, dict)}


def _cost_origin(cost: Any) -> CostOriginProjection | None:
    origin = cost_origins(cost.material).get(cost.supplier.ref)
    if origin is None:
        return None
    return CostOriginProjection(
        kind=str(origin.get("kind") or ""),
        date=str(origin.get("date") or ""),
        invoiceKey=str(origin.get("invoice_key") or ""),
        matchesCost=origin.get("cost_q") == cost.cost_q,
    )


def _unique_by(rows: list[Any], attr: str) -> list[Any]:
    seen: set[str] = set()
    unique = []
    for row in rows:
        key = getattr(row, attr)
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


#: Quantos recebimentos a tela mostra. O suficiente para responder "essa nota já
#: entrou?" no turno, sem virar relatório — o relatório é do B.I.
RECEIPT_HISTORY_LIMIT = 25


def _receipt_history() -> tuple[ReceiptHistoryProjection, ...]:
    """Lê a trava de recibo — que é, por construção, o livro dos recebimentos.

    Nenhum modelo novo: a `IdempotencyKey` do orderman guarda `(scope, key)` com
    unicidade E o corpo da resposta, que é onde `confirm_receipt` escreve o resumo.
    A mesma linha que impede a segunda entrada é a que conta a primeira.
    """
    from shopman.orderman.models import IdempotencyKey

    from shopman.backstage.services.purchase import RECEIPT_IDEMPOTENCY_SCOPE

    linhas = (
        IdempotencyKey.objects.filter(scope=RECEIPT_IDEMPOTENCY_SCOPE, status="done")
        .order_by("-created_at")[:RECEIPT_HISTORY_LIMIT]
    )
    historico = []
    for linha in linhas:
        corpo = linha.response_body or {}
        if not isinstance(corpo, dict):
            continue
        historico.append(
            ReceiptHistoryProjection(
                sourceRef=str(corpo.get("source_ref") or linha.key),
                mode=str(corpo.get("mode") or ""),
                supplierRef=str(corpo.get("supplier_ref") or ""),
                supplierName=str(corpo.get("supplier_name") or ""),
                lines=int(corpo.get("lines") or 0),
                totalCostQ=int(corpo.get("total_cost_q") or 0),
                operator=str(corpo.get("operator") or ""),
                receivedAtDisplay=format_local(linha.created_at, "%d/%m {clock}"),
                receivedAtTime=format_clock(linha.created_at),
                receivedToday=timezone.localtime(linha.created_at).date() == timezone.localdate(),
            )
        )
    return tuple(historico)


def _material_projection(
    material,
    *,
    stock_on_hand: Decimal,
    daily_use: Decimal,
    weighted_usable_factor: Decimal | None,
    recipes: tuple[str, ...],
    lead_time_days: Decimal,
    stock_is_approximate: bool,
    policy: dict[str, int],
    roles: SkuRoles,
    sale_price_q: int | None,
    sale_suggestion: SaleSuggestionProjection | None = None,
    opens_into: OpensIntoProjection | None = None,
    net_content_kg: str = "",
    last_delivery_expiry: str = "",
) -> MaterialProjection:
    meta = _purchase_meta(material)
    replenish_at = lead_time_days + Decimal(policy["review_period_days"]) + Decimal(policy["safety_days"])
    min_stock = _meta_decimal(meta, "min_stock", "minStock", default=None)
    # Declarado pelo operador × derivado do consumo. A tela precisa da diferença:
    # um número derivado exibido como se fosse declarado convida o operador a
    # "confirmá-lo" digitando o mesmo valor — e aí ele CONGELA um número que era
    # para acompanhar o consumo, desligando o insumo da reposição automática.
    min_stock_declared = min_stock is not None
    if min_stock is None:
        min_stock = daily_use * replenish_at if daily_use > 0 else Decimal("0")
    suggested = _suggested_qty(
        stock_on_hand=stock_on_hand,
        daily_use=daily_use,
        min_stock=min_stock,
        replenish_at=replenish_at,
        shelf_life_days=material.shelf_life_days,
    )
    internal_requests = _internal_requests(meta, unit=material.unit)
    # A solicitação da Produção é o piso da reposição até o insumo chegar: o que
    # faltou num lote entra no "Comprar" mesmo acima do mínimo, com pelo menos o que
    # falta, e continua lá com o pedido enviado ("Aguardando entrega"). A linha da
    # solicitação só aparece enquanto ela está aberta.
    requested = _internal_requested_floor(meta, unit=material.unit)
    if requested > suggested:
        suggested = requested.to_integral_value(rounding=ROUND_CEILING)
    if is_uncounted(material):
        suggested = Decimal("0")  # a casa não compra: nem pelo consumo antigo, nem por solicitação anterior à marca
    correction_factor = (
        Decimal("1") / weighted_usable_factor
        if weighted_usable_factor is not None and weighted_usable_factor > 0
        else None
    )
    suggested_net = (
        suggested * weighted_usable_factor
        if weighted_usable_factor is not None and suggested > 0
        else None
    )
    category = _meta_str(meta, "category") or ("Revenda" if roles.sellable else "Insumos")
    return MaterialProjection(
        sku=material.sku,
        name=material.name,
        unit=material.unit,
        shelfLifeDays=material.shelf_life_days,
        isActive=bool(material.is_active),
        category=category,
        stockOnHand=_number(stock_on_hand),
        dailyUse=_number(daily_use),
        minStock=_number(min_stock),
        minStockDeclared=min_stock_declared,
        recipes=recipes,
        leadTimeDays=_number(lead_time_days),
        replenishAtDays=_number(replenish_at),
        suggestedQty=_number(suggested),
        weightedUsableFactor=(
            _number(weighted_usable_factor) if weighted_usable_factor is not None else None
        ),
        correctionFactor=_number(correction_factor) if correction_factor is not None else None,
        suggestedNetQty=_number(suggested_net) if suggested_net is not None else None,
        stockIsApproximate=stock_is_approximate,
        roles=SkuRolesProjection(
            purchasable=roles.purchasable,
            sellable=roles.sellable,
            produced=roles.produced,
            usedInRecipe=roles.used_in_recipe,
        ),
        salePriceQ=sale_price_q,
        saleSuggestion=sale_suggestion,
        opensInto=opens_into,
        netContentKg=net_content_kg,
        lastDeliveryExpiry=last_delivery_expiry,
        eans=tuple(str(code) for code in (meta.get("eans") or ()) if str(code).strip()),
        revision=material.updated_at.isoformat() if material.updated_at else "",
        internalRequests=internal_requests,
    )


def _internal_requested_floor(meta: dict[str, Any], *, unit: str) -> Decimal:
    """Quanto a Produção pediu e ainda não chegou (abertas e já pedidas ao fornecedor)."""
    total = Decimal("0")
    for entry in meta.get("internal_requests") or ():
        if not isinstance(entry, dict) or entry.get("status") not in ("open", "ordered"):
            continue
        if str(entry.get("unit") or unit) != unit:
            continue
        try:
            quantity = Decimal(str(entry.get("quantity") or "0"))
        except (InvalidOperation, ValueError):
            # O pedido interno gravado ficou torto e sai do piso da sugestão.
            logger.warning("purchase.internal_request_unreadable quantity=%r", entry.get("quantity"))
            continue
        if quantity > 0:
            total += quantity
    return total


def _internal_requests(meta: dict[str, Any], *, unit: str) -> tuple[InternalRequestProjection, ...]:
    """As solicitações abertas da Produção, da mais antiga para a mais nova."""
    from django.utils.dateparse import parse_datetime

    from shopman.backstage.projections.production import _preparation_measure

    rows: list[InternalRequestProjection] = []
    today = timezone.localdate()
    for entry in meta.get("internal_requests") or ():
        if not isinstance(entry, dict) or entry.get("status") != "open":
            continue
        try:
            quantity = Decimal(str(entry.get("quantity") or "0"))
        except (InvalidOperation, ValueError):
            # O pedido interno gravado ficou torto e some da lista.
            logger.warning("purchase.internal_request_unreadable quantity=%r", entry.get("quantity"))
            continue
        if quantity <= 0:
            continue
        item_unit = str(entry.get("unit") or unit)
        display = _preparation_measure(quantity, item_unit)
        product = str(entry.get("product") or "").strip()
        name = str(entry.get("requested_by_name") or "").strip() or "A Produção"
        at = parse_datetime(str(entry.get("requested_at") or ""))
        if at is None:
            when = ""
        elif timezone.localtime(at).date() == today:
            when = format_local(at, " às {clock}")
        else:
            when = format_local(at, " em %d/%m às {clock}")
        target = f" para o lote de {product}" if product else ""
        rows.append(
            InternalRequestProjection(
                workOrderRef=str(entry.get("work_order_ref") or ""),
                product=product,
                quantity=_number(quantity),
                unit=item_unit,
                quantityDisplay=display,
                requestedByName=name,
                requestedAt=at.isoformat() if at else "",
                line=f"{name} pediu{when}: falta {display}{target}.",
            )
        )
    rows.sort(key=lambda row: row.requestedAt)
    return tuple(rows)


def _opens_into(material, material_by_sku: dict) -> OpensIntoProjection | None:
    spec = (material.metadata or {}).get("opens_into") if isinstance(material.metadata, dict) else None
    if not isinstance(spec, dict) or not spec.get("sku"):
        return None
    opened = material_by_sku.get(str(spec["sku"]))
    days = spec.get("shelf_life_days")
    return OpensIntoProjection(
        sku=str(spec["sku"]),
        name=opened.name if opened else str(spec["sku"]),
        unit=opened.unit if opened else "",
        quantity=str(spec.get("quantity") or ""),
        shelfLifeDays=days if isinstance(days, int) and not isinstance(days, bool) else None,
    )


def _net_contents_kg(skus: list[str]) -> dict[str, str]:
    """Peso líquido declarado (``Product.unit_weight_g``) em kg, para os SKUs contados por unidade."""
    if not skus:
        return {}
    Product = apps.get_model("offerman", "Product")
    return {
        sku: str((Decimal(grams) / Decimal(1000)).normalize())
        for sku, grams in Product.objects.filter(sku__in=skus, unit_weight_g__gt=0).values_list("sku", "unit_weight_g")
    }


def _sale_suggestions(skus: list[str]) -> dict[str, SaleSuggestionProjection]:
    """Sugestão de preço para cada SKU que ainda não se vende e tem custo."""
    from shopman.shop.resale_markup import (
        RESALE_COLLECTION_REF,
        primary_collections_map,
        resolve_resale_markup,
        suggested_price_q,
        unit_costs_map,
    )

    costs = unit_costs_map(skus)
    if not costs:
        return {}
    markup = resolve_resale_markup()
    collections = primary_collections_map(costs)
    Collection = apps.get_model("offerman", "Collection")
    names = dict(Collection.objects.values_list("ref", "name"))
    suggestions = {}
    for sku, cost_q in costs.items():
        ref = collections.get(sku, (RESALE_COLLECTION_REF, ""))[0]
        pct, source_ref = markup.pct_for(ref)
        suggestions[sku] = SaleSuggestionProjection(
            priceQ=suggested_price_q(cost_q, pct),
            costQ=cost_q,
            markupPct=pct,
            markupCategory=names.get(source_ref, source_ref) if source_ref else "",
        )
    return suggestions


def _sale_price_map(skus: list[str]) -> dict[str, int]:
    """Preço de venda dos SKUs que a casa decidiu vender."""
    Product = apps.get_model("offerman", "Product")
    return dict(
        Product.objects.filter(sku__in=skus, is_sellable=True).values_list("sku", "base_price_q")
    )


def _approximate_stock_skus(material_rows: list[Any], *, policy: dict[str, int]) -> set[str]:
    """Insumos cujo saldo atravessou uma ponte aproximada e ainda carrega o ``≈``.

    O carimbo está no `Move` (``metadata.converted_via.approximate``, gravado no
    recebimento); aqui ele vira a pergunta que a tela faz: *dá para confiar neste
    número como medido?* A R3 da ADR-024 diz que a incerteza acompanha o número
    até a tela — some o ``≈``, some a informação.

    **A janela erra de propósito para o lado seguro.** Saber quando a entrada
    aproximada de fato saiu do estoque exigiria rastrear lote a lote; em vez
    disso vale a validade do insumo (depois dela aquele lote não está mais lá) e,
    quando não há validade, a janela de consumo da política. O resultado é que o
    ``≈`` às vezes fica um pouco mais do que precisava — e isso é o erro certo a
    cometer: marcar de menos esconderia a incerteza, que é o oposto do que a
    regra existe para fazer.
    """
    skus = [material.sku for material in material_rows]
    if not skus:
        return set()
    try:
        Move = apps.get_model("stockman", "Move")
        window = {
            material.sku: material.shelf_life_days or policy["consumption_window_days"]
            for material in material_rows
        }
        oldest = timezone.now() - timedelta(days=max(window.values()))
        rows = Move.objects.filter(
            quant__sku__in=skus,
            delta__gt=0,
            timestamp__gte=oldest,
            metadata__converted_via__approximate=True,
        ).values_list("quant__sku", "timestamp")
        now = timezone.now()
        return {
            sku
            for sku, timestamp in rows
            if (now - timestamp).days <= window.get(sku, policy["consumption_window_days"])
        }
    except Exception:
        # Sem a marca, o estoque aproximado aparece como contado.
        logger.warning("purchase.approximate_stock_failed", exc_info=True)
        return set()


def _suggested_qty(
    *,
    stock_on_hand: Decimal,
    daily_use: Decimal,
    min_stock: Decimal,
    replenish_at: Decimal,
    shelf_life_days: int | None,
) -> Decimal:
    """Quantidade a repor: cobre o ciclo prazo+revisão+segurança, sem passar da validade."""
    target = max(min_stock, daily_use * replenish_at)
    need = target - stock_on_hand
    if need <= 0:
        return Decimal("0")
    if shelf_life_days and daily_use > 0:
        consumable = daily_use * Decimal(shelf_life_days) - stock_on_hand
        if consumable <= 0:
            return Decimal("0")
        need = min(need, consumable)
    return need.to_integral_value(rounding=ROUND_CEILING)


def _supplier_contact_projection(row) -> SupplierContactProjection:
    return SupplierContactProjection(
        id=str(row.pk),
        name=row.name,
        role=row.role,
        roleLabel=str(row.get_role_display()),
        email=row.email,
        phone=row.phone,
        isPrimary=bool(row.is_primary),
        isActive=bool(row.is_active),
        notes=row.notes,
    )


def _supplier_projection(supplier, last_delivery_at: str) -> SupplierProjection:
    meta = _purchase_meta(supplier)
    contact_rows = list(supplier.contacts.all())
    contacts = tuple(_supplier_contact_projection(row) for row in contact_rows)
    # A central continua sendo o que a tela mostra como "contato" quando não há
    # ninguém: é o que o sistema realmente usaria.
    contact = _meta_str(meta, "contact") or supplier.email or supplier.phone
    # Quem receberia o pedido HOJE, pela mesma ordem do envio (comercial, depois
    # geral). Sem isso, a tela só descobre para quem o pedido foi depois de
    # mandá-lo — e o operador não tem como conferir antes.
    SupplierContact = apps.get_model("buyman", "SupplierContact")
    order_contact = SupplierContact.pick(contact_rows, SupplierContact.Role.SALES)
    return SupplierProjection(
        ref=supplier.ref,
        name=supplier.name,
        tradeName=supplier.trade_name,
        displayName=supplier.display_name,
        document=supplier.document,
        email=supplier.email,
        phone=supplier.phone,
        contact=contact,
        contacts=contacts,
        orderContactName=order_contact.name if order_contact else "",
        leadTimeDays=_meta_int(meta, "lead_time_days", "leadTimeDays", default=0),
        reliabilityPercent=_meta_int(meta, "reliability_percent", "reliabilityPercent", default=100),
        isActive=bool(supplier.is_active),
        lastDeliveryAt=_meta_str(meta, "last_delivery_at", "lastDeliveryAt") or last_delivery_at,
        paymentTerm=_meta_str(meta, "payment_term", "paymentTerm") or "A combinar",
        sendDirectly=meta.get("send_directly") is True,
        revision=supplier.updated_at.isoformat() if supplier.updated_at else "",
        canReceiveOrder=_supplier_can_receive_order(supplier),
    )


def _supplier_can_receive_order(supplier) -> bool:
    # A mesma regra que escolhe o canal no envio: a tela não pode prometer um
    # envio que o servidor vai recusar. Import tardio: o service importa esta projeção.
    from shopman.backstage.services.purchase import PurchaseError, _supplier_dispatch_route

    try:
        _supplier_dispatch_route(supplier)
    except PurchaseError:
        # silêncio-deliberado: fornecedor sem rota de envio é a resposta (False); a tela não promete o envio
        return False
    return True


def _active_receipt(active_receipt: dict[str, Any] | None) -> ActiveReceiptProjection:
    # O rascunho nasce SEM fornecedor: quem diz o fornecedor é a NF lida ou o
    # operador. O primeiro da ordem alfabética entrava sozinho e aparecia no
    # cabeçalho de Receber como se alguém o tivesse escolhido (beta 05/11, CMP-06/CMP-10).
    data = dict(active_receipt or {})
    supplier_ref = str(data.get("supplierRef", data.get("supplier_ref", "")) or "")
    return ActiveReceiptProjection(
        mode=str(data.get("mode") or "invoice"),
        supplierRef=supplier_ref,
        invoiceInput=str(data.get("invoiceInput") or data.get("invoice_input") or ""),
        note=str(data.get("note") or ""),
        lines=tuple(_receipt_line_projection(line) for line in data.get("lines") or ()),
        invoiceVolumes=max(int(_decimal(data.get("invoiceVolumes") or 0)), 0),
        volumesCounted=(
            int(data["volumesCounted"]) if str(data.get("volumesCounted") or "").strip().isdigit() else None
        ),
    )


def _receipt_line_projection(line: dict[str, Any]) -> ReceiptLineProjection:
    return ReceiptLineProjection(
        id=str(line.get("id") or ""),
        materialSku=str(line.get("materialSku") or line.get("material_sku") or ""),
        suggestedMaterialSku=str(line.get("suggestedMaterialSku") or line.get("suggested_material_sku") or ""),
        suggestionScore=int(_decimal(line.get("suggestionScore", line.get("suggestion_score", 0)) or 0)),
        suggestionSource=str(line.get("suggestionSource") or ""),
        conversionId=(
            str(line.get("conversionId") or line.get("conversion_id"))
            if line.get("conversionId") or line.get("conversion_id")
            else None
        ),
        requiresConversion=bool(line.get("requiresConversion") or line.get("requires_conversion")),
        conversionSuggestion=_conversion_suggestion_projection(
            line.get("conversionSuggestion") or line.get("conversion_suggestion"),
        ),
        purchaseQty=_number(_decimal(line.get("purchaseQty", line.get("purchase_qty", 0)))),
        purchaseQtyEdited=bool(line.get("purchaseQtyEdited") or line.get("purchase_qty_edited")),
        invoicePurchaseQty=(
            _number(_decimal(line.get("invoicePurchaseQty")))
            if str(line.get("invoicePurchaseQty") or "").strip()
            else None
        ),
        costInput=str(line.get("costInput") or line.get("cost_input") or ""),
        expiryDate=str(line.get("expiryDate") or line.get("expiry_date") or ""),
        expiryFromInvoice=bool(line.get("expiryFromInvoice") or line.get("expiry_from_invoice")),
        invoiceLot=str(line.get("invoiceLot") or line.get("invoice_lot") or ""),
        lineNote=str(line.get("lineNote") or line.get("line_note") or line.get("note") or ""),
        invoiceIssuedAt=str(line.get("invoiceIssuedAt") or ""),
        invoiceDescription=str(line.get("invoiceDescription") or line.get("invoice_description") or ""),
        invoiceQty=_number(_decimal(line.get("invoiceQty", line.get("invoice_qty", 0)))),
        invoiceUnit=str(line.get("invoiceUnit") or line.get("invoice_unit") or ""),
        invoiceUnitFactors=invoice_unit_factors(str(line.get("invoiceUnit") or line.get("invoice_unit") or "")),
        invoiceTaxQty=_number(_decimal(line.get("invoiceTaxQty", line.get("invoice_tax_qty", 0)))),
        invoiceTaxUnit=str(line.get("invoiceTaxUnit") or line.get("invoice_tax_unit") or ""),
        invoiceTotal=str(line.get("invoiceTotal") or line.get("invoice_total") or ""),
        invoiceCostParts=tuple(
            ReceiptCostPartProjection(kind=str(raw["kind"]), amountQ=int(raw["amountQ"]))
            for raw in line.get("invoiceCostParts") or ()
        ),
        invoiceCostUnreconciled=bool(line.get("invoiceCostUnreconciled")),
        invoiceFreightApart=bool(line.get("invoiceFreightApart")),
        invoiceProductCode=str(line.get("invoiceProductCode") or line.get("invoice_product_code") or ""),
        invoiceEan=str(line.get("invoiceEan") or line.get("invoice_ean") or ""),
        invoicePackageEan=str(line.get("invoicePackageEan") or line.get("invoice_package_ean") or ""),
        invoiceNcm=str(line.get("invoiceNcm") or line.get("invoice_ncm") or ""),
        invoiceCest=str(line.get("invoiceCest") or line.get("invoice_cest") or ""),
        invoiceIcmsCst=str(line.get("invoiceIcmsCst") or ""),
        invoiceIcmsCsosn=str(line.get("invoiceIcmsCsosn") or ""),
        invoiceStValueQ=int(_decimal(line.get("invoiceStValueQ") or 0)),
        fiscalDivergences=tuple(
            ReceiptFiscalDivergenceProjection(
                sku=str(raw.get("sku") or ""),
                field=str(raw.get("field") or ""),
                catalogValue=str(raw.get("catalogValue") or ""),
                invoiceValue=str(raw.get("invoiceValue") or ""),
                message=str(raw.get("message") or ""),
            )
            for raw in line.get("fiscalDivergences") or ()
            if isinstance(raw, dict) and raw.get("message")
        ),
        checked=bool(line.get("checked")),
    )


def _conversion_suggestion_projection(raw: Any) -> ReceiptConversionSuggestionProjection | None:
    if not isinstance(raw, dict):
        return None
    factor = _decimal(raw.get("factor"))
    label = str(raw.get("label") or "").strip()
    if not label or factor <= 0:
        return None
    return ReceiptConversionSuggestionProjection(
        label=label,
        factor=str(factor),
        kind=str(raw.get("kind") or "conventional"),
        source=str(raw.get("source") or ""),
        note=str(raw.get("note") or ""),
    )


def _stock_on_hand_map(skus: list[str]) -> dict[str, Decimal]:
    if not skus:
        return {}
    try:
        from shopman.stockman import stock

        return stock.available_many(skus)
    except Exception:
        # Sem o estoque, tudo aparece zerado e a sugestão pede comprar tudo.
        logger.warning("purchase.stock_availability_failed", exc_info=True)
        return {sku: Decimal("0") for sku in skus}


def _purchase_policy() -> dict[str, int]:
    """Política de reposição: Shop.defaults['purchase'] (Admin) sobre os defaults
    tipados (``PurchasePolicy``, shopman/shop/purchase_policy.py)."""
    try:
        return resolve_purchase_policy().to_dict()
    except Exception:
        # A política de reposição que a loja configurou deixa de valer.
        logger.warning("purchase.policy_load_failed", exc_info=True)
        return PurchasePolicy().to_dict()


def _lead_time_map(skus: list[str], *, policy: dict[str, int]) -> dict[str, Decimal]:
    """Prazo de entrega por insumo: mediana do histórico real (pedido enviado →
    primeira entrada `buy`); sem histórico, o prazo cadastrado no fornecedor
    preferencial; sem ambos, o mínimo da política."""
    floor = Decimal(policy["min_lead_time_days"])
    result = dict.fromkeys(skus, floor)
    if not skus:
        return result
    try:
        SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")
        for cost in SupplierMaterialCost.objects.filter(
            material__sku__in=skus, is_preferred=True,
        ).select_related("material", "supplier"):
            declared = _meta_decimal(_purchase_meta(cost.supplier), "lead_time_days", "leadTimeDays", default=None)
            if declared and declared > 0:
                result[cost.material.sku] = max(declared, floor)
    except Exception:
        # A sugestão de compra cai no prazo mínimo da política e pode pedir tarde.
        logger.warning("purchase.lead_time_declared_failed", exc_info=True)
    try:
        from shopman.shop.directives import NOTIFICATION_SEND

        Directive = apps.get_model("orderman", "Directive")
        Move = apps.get_model("stockman", "Move")
        since = timezone.now() - timedelta(days=policy["lead_time_history_days"])
        requests: dict[str, list[Any]] = {}
        rows = Directive.objects.filter(
            topic=NOTIFICATION_SEND, created_at__gte=since, payload__event="purchase_request",
        ).values_list("payload", "created_at")
        for payload, created_at in rows:
            sku = str(((payload or {}).get("context") or {}).get("material_sku") or "")
            if sku in result:
                requests.setdefault(sku, []).append(created_at)
        if requests:
            buys: dict[str, list[Any]] = {}
            buy_rows = Move.objects.filter(
                quant__sku__in=list(requests), delta__gt=0, kind="buy", timestamp__gte=since,
            ).values_list("quant__sku", "timestamp")
            for sku, timestamp in buy_rows:
                buys.setdefault(sku, []).append(timestamp)
            cap = policy["lead_time_max_days"]
            for sku, sent_times in requests.items():
                samples: list[float] = []
                deliveries = sorted(buys.get(sku, ()))
                for sent in sorted(sent_times):
                    arrival = next((ts for ts in deliveries if ts >= sent), None)
                    if arrival is None:
                        continue
                    days = (arrival - sent).total_seconds() / 86400
                    if 0 < days <= cap:
                        samples.append(days)
                if samples:
                    result[sku] = max(Decimal(str(round(median(samples), 1))), floor)
    except Exception:
        # A sugestão de compra cai no prazo mínimo da política e pode pedir tarde.
        logger.warning("purchase.lead_time_history_failed", exc_info=True)
    return result


def _daily_use_map(skus: list[str], *, days: int = 14) -> dict[str, Decimal]:
    if not skus:
        return {}
    try:
        Move = apps.get_model("stockman", "Move")
        since = timezone.now() - timedelta(days=days)
        rows = (
            Move.objects.filter(quant__sku__in=skus, delta__lt=0, timestamp__gte=since)
            .exclude(kind=Move.Kind.TRANSFER)  # mudar de lugar não é usar
            # A falta contada do insumo feito aqui não é uso. Por ``pk``: excluir pelo JSON
            # deixaria de fora todo movimento sem a chave.
            .exclude(
                pk__in=Move.objects.filter(
                    quant__sku__in=skus, timestamp__gte=since, metadata__source=COUNT_SOURCE
                ).values("pk")
            )
            .values("quant__sku")
            .annotate(total=Sum("delta"))
        )
        divisor = Decimal(days)
        return {
            row["quant__sku"]: abs(Decimal(row["total"] or 0)) / divisor
            for row in rows
        }
    except Exception:
        # Sem o consumo diário, a sugestão de compra não sabe quanto se usa.
        logger.warning("purchase.daily_use_failed", exc_info=True)
        return {}


def _weighted_usable_factor_map(
    skus: list[str],
    *,
    gross_daily_use: dict[str, Decimal],
    days: int = 14,
) -> dict[str, Decimal]:
    """Rendimento ponderado da parcela que a produção consumiu.

    ``dailyUse`` já vem das baixas brutas do ledger. Multiplicá-lo pelo fator de
    correção faria a perda entrar duas vezes. A função lê, na mesma janela, o
    carimbo congelado de cada ``WorkOrderItem.CONSUMPTION`` e reconstrói a
    parcela líquida apenas para explicar a sugestão na tela::

        rendimento = soma(líquida) / soma(bruta)
        FC = 1 / rendimento

    Somar antes de dividir pondera fichas diferentes pelo consumo real. Baixas
    não cobertas por uma ficha são conservadoramente tratadas com rendimento 1;
    elas continuam na sugestão bruta, mas não ganham uma perda inventada.
    """
    if not skus or days <= 0:
        return {}
    try:
        WorkOrderItem = apps.get_model("craftsman", "WorkOrderItem")
        since = timezone.now() - timedelta(days=days)
        consumed: dict[str, list[Decimal]] = {}
        rows = WorkOrderItem.objects.filter(
            item_ref__in=skus,
            kind="consumption",
            work_order__status="finished",
            recorded_at__gte=since,
        ).values_list("item_ref", "quantity", "meta")
        for sku, quantity, meta in rows:
            gross = _positive_finite_decimal(quantity)
            if gross is None:
                continue
            factor = _usable_factor_from_consumption(gross, meta)
            totals = consumed.setdefault(sku, [Decimal("0"), Decimal("0")])
            totals[0] += gross
            totals[1] += gross * factor

        result: dict[str, Decimal] = {}
        window_days = Decimal(days)
        for sku, (production_gross, production_net) in consumed.items():
            ledger_gross = gross_daily_use.get(sku, Decimal("0")) * window_days
            if ledger_gross <= 0 or production_gross <= 0:
                continue
            production_factor = production_net / production_gross
            if production_factor >= 1:
                continue
            matched_gross = min(production_gross, ledger_gross)
            other_gross = ledger_gross - matched_gross
            effective_factor = (
                matched_gross * production_factor + other_gross
            ) / ledger_gross
            if Decimal("0") < effective_factor < Decimal("1"):
                result[sku] = effective_factor
        return result
    except Exception:
        # Sem o fator de aproveitamento, a sugestão conta o insumo como inteiro.
        logger.warning("purchase.weighted_usable_factor_failed", exc_info=True)
        return {}


def _usable_factor_from_consumption(gross: Decimal, meta: Any) -> Decimal:
    """Lê o snapshot da linha sem transformar dado inválido em perda."""
    metadata = meta if isinstance(meta, dict) else {}
    net = _positive_finite_decimal(metadata.get("net_quantity"))
    if net is not None and net <= gross:
        return net / gross
    factor = _positive_finite_decimal(metadata.get("usable_factor"))
    if factor is not None and factor <= 1:
        return factor
    return Decimal("1")


def _positive_finite_decimal(raw: Any) -> Decimal | None:
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        # silêncio-deliberado: ausente ou torto não é positivo; quem chama usa o fator padrão
        return None
    return value if value.is_finite() and value > 0 else None


def _recipes_map(skus: list[str]) -> dict[str, tuple[str, ...]]:
    if not skus:
        return {}
    try:
        RecipeItem = apps.get_model("craftsman", "RecipeItem")
        rows = (
            RecipeItem.objects.filter(input_sku__in=skus, recipe__is_active=True)
            .select_related("recipe")
            .order_by("input_sku", "recipe__name", "recipe__ref")
        )
        result: dict[str, list[str]] = {}
        seen: dict[str, set[str]] = {}
        for row in rows:
            label = row.recipe.name or row.recipe.ref
            bucket = result.setdefault(row.input_sku, [])
            if label not in seen.setdefault(row.input_sku, set()):
                bucket.append(label)
                seen[row.input_sku].add(label)
        return {sku: tuple(names) for sku, names in result.items()}
    except Exception:
        # Sem as fichas, o insumo aparece sem as receitas que o usam.
        logger.warning("purchase.recipes_failed", exc_info=True)
        return {}


def _last_delivery_expiry_map(skus: list[str]) -> dict[str, str]:
    """Validade do lote da ÚLTIMA entrega de cada perecível, se ainda não venceu.

    Lote de entrega é o que o recebimento cria com o fornecedor preenchido
    (``services/purchase.py::_write_receipt``); o lote do dia que a reposição
    de balcão ganha não tem fornecedor e não conta. Vencida, a data não serve de
    atalho para nada: a entrega de hoje não pode trazer um lote já vencido.
    """
    if not skus:
        return {}
    try:
        Batch = apps.get_model("stockman", "Batch")
        today = timezone.localdate()
        result: dict[str, str] = {}
        rows = (
            Batch.objects.filter(sku__in=skus, expiry_date__isnull=False)
            .exclude(supplier="")
            .order_by("sku", "-created_at")
            .values_list("sku", "expiry_date")
        )
        for sku, expiry in rows:
            if sku in result:
                continue
            result[sku] = expiry.isoformat() if expiry >= today else ""
        return {sku: value for sku, value in result.items() if value}
    except Exception:
        # Sem a validade da última entrega, a tela não avisa o lote perto de vencer.
        logger.warning("purchase.last_delivery_expiry_failed", exc_info=True)
        return {}


def _last_delivery_map(supplier_refs: list[str]) -> dict[str, str]:
    if not supplier_refs:
        return {}
    try:
        Move = apps.get_model("stockman", "Move")
        result: dict[str, str] = {}
        for move in (
            Move.objects.filter(delta__gt=0, kind="buy")
            .only("timestamp", "metadata")
            .order_by("-timestamp")[:500]
        ):
            ref = str((move.metadata or {}).get("purchase_supplier_ref") or "")
            if ref in supplier_refs and ref not in result:
                result[ref] = timezone.localtime(move.timestamp).date().isoformat()
            if len(result) == len(supplier_refs):
                break
        return result
    except Exception:
        # Sem a última entrega, o fornecedor aparece como nunca entregue.
        logger.warning("purchase.last_delivery_failed", exc_info=True)
        return {}


def _purchase_request_status(material) -> str:
    meta = _purchase_meta(material)
    return _meta_str(meta, "request_status", "requestStatus")


def _purchase_meta(obj) -> dict[str, Any]:
    metadata = dict(getattr(obj, "metadata", None) or {})
    nested = metadata.get("purchase")
    if isinstance(nested, dict):
        return {**metadata, **nested}
    return metadata


def _meta_str(meta: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = meta.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _meta_int(meta: dict[str, Any], *keys: str, default: int = 0) -> int:
    raw = _meta_str(meta, *keys)
    if not raw:
        return default
    try:
        return int(Decimal(raw.replace(",", ".")))
    except (InvalidOperation, ValueError):
        # O número do cadastro do fornecedor deixa de valer: vale o padrão.
        logger.warning("purchase.supplier_meta_unreadable keys=%s", keys)
        return default


def _meta_decimal(meta: dict[str, Any], *keys: str, default: Decimal | None = Decimal("0")) -> Decimal | None:
    for key in keys:
        if key in meta and meta.get(key) not in (None, ""):
            return _decimal(meta.get(key))
    return default


def _decimal(raw: Any) -> Decimal:
    try:
        return Decimal(str(raw).replace(",", "."))
    except InvalidOperation:
        return Decimal("0")


def _number(value: Decimal | int | float) -> float:
    decimal = value if isinstance(value, Decimal) else Decimal(str(value))
    normalized = decimal.quantize(Decimal("0.001"))
    return float(normalized)
