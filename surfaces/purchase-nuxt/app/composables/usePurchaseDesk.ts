import { usePurchaseGridFields } from "~/composables/usePurchaseGridFields";
import type {
  PurchaseContactUpsertPayload,
  PurchaseConversionUpsertPayload,
  PurchaseFormMode,
  PurchaseMaterialDuplicatePayload,
  PurchaseMaterialPatchPayload,
  PurchaseMaterialUpsertPayload,
  PurchaseOpeningPayload,
  PurchaseSupplierDuplicatePayload,
  PurchaseSupplierPatchPayload,
  PurchaseSupplierUpsertPayload,
  PurchaseView,
  PurchaseBaseView,
  PurchaseRequestStatus,
  PurchaseActionResponse,
  PurchaseKeptDefault,
  PurchaseProjection,
  PurchaseList,
  PurchaseResponse,
  ConversionKind,
  CostOriginDraft,
  CountItem,
  Material,
  MaterialConversion,
  ReceiptLine,
  ReceiptLinePreview,
  ReceiptMode,
  ReceiptHistoryEntry,
  ReceiptCostQuestion,
  ReceiptOutcome,
  Supplier,
  SupplierMaterialCost,
} from "~/types/purchase";
import { PURCHASE_API_ENDPOINTS, usePurchaseApi } from "~/composables/usePurchaseApi";
import {
  RECEIPT_DRAFT_STORAGE_KEY,
  materialBySku,
  purchaseWorkSet,
  supplierByRef,
  receiptDraftFromStore,
  receiptDraftToStore,
} from "~/presentation/purchaseWorkSet";
import type { ActiveFilters } from "../../../operator-kit/app/types/filters";
import {
  costBatchLineErrors as buildCostBatchLineErrors,
  costBatchPayload as buildCostBatchPayload,
  costOriginReady,
  costPerReadingUnitQ,
  countConfirmPayload,
  countRows,
  countSummary,
  enrichMaterial,
  formatMoney,
  invoiceProbe,
  isApproximateCost,
  parseMoneyInput,
  purchaseSuggestionLabel,
  quotePreview as buildQuotePreview,
  receiptConferenceTally,
  receiptDefaultConversionId,
  receiptExceptionView as buildReceiptExceptionView,
  receiptFirstBlocker as receiptFirstReceiptBlocker,
  receiptIsBlank as receiptIsBlankDraft,
  receiptLineForMaterial,
  receiptLinePreview,
  receiptLineRows,
  receiptPendingItems,
  receiptVolumesStep as buildReceiptVolumesStep,
  reorderBlockers as buildReorderBlockers,
  reorderRows as buildReorderRows,
  supplierCostRows,
  receiptCostQuestionsFrom,
  receiptPreferredCostChanges as buildReceiptPreferredCostChanges,
  receiptPriceCheck as buildReceiptPriceCheck,
} from "~/presentation/purchase";
import { formatDateClock } from "../../../operator-kit/app/presentation/clock";

function copy<T>(items: T[]): T[] {
  return items.map((item) => ({ ...item }));
}

/** O que muda o preço de um item: mexer nisso desfaz a resposta sobre o custo preferencial. */
const PRICE_FIELDS: ReadonlyArray<keyof ReceiptLine> = ["costInput", "purchaseQty", "conversionId", "materialSku"];

function receiptLineCopy(lines: ReceiptLine[]): ReceiptLine[] {
  return lines.map((line) => ({
    ...line,
    conversionId: line.conversionId ?? null,
    suggestedMaterialSku: line.suggestedMaterialSku ?? "",
    suggestionScore: Number(line.suggestionScore) || 0,
    costInput: line.costInput ?? "",
    expiryDate: line.expiryDate ?? "",
    lineNote: line.lineNote ?? "",
    invoiceProductCode: line.invoiceProductCode ?? "",
    invoiceEan: line.invoiceEan ?? "",
    invoicePackageEan: line.invoicePackageEan ?? "",
    invoiceNcm: line.invoiceNcm ?? "",
    invoiceCest: line.invoiceCest ?? "",
    checked: Boolean(line.checked),
    purchaseQty: Number(line.purchaseQty) || 0,
    purchaseQtyEdited: line.purchaseQtyEdited ?? true,
  }));
}

function todayStamp(): string {
  return formatDateClock(new Date(), { day: "2-digit", month: "2-digit", year: "numeric" });
}

function centsInput(cents: number): string {
  return (cents / 100).toFixed(2).replace(".", ",");
}

function newMutationKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export function usePurchaseDesk() {
  const route = useRoute();
  const view = useState<PurchaseView>("purchase-view", () => "panel");
  const baseView = useState<PurchaseBaseView>("purchase-base-view", () => "materials");
  const query = useState("purchase-query", () => "");
  // O recorte de Base · Insumos (o painel de filtros): mora no estado da sessão, não na
  // URL, porque abrir o insumo ao lado troca a rota e o recorte precisa ficar.
  const materialFilters = useState<ActiveFilters>("purchase-material-filters", () => ({}));
  // O recorte de Base · Fornecedores: Situação e "tem contato comercial?".
  const supplierFilters = useState<ActiveFilters>("purchase-supplier-filters", () => ({}));
  const selectedMaterialSku = useState("purchase-selected-material", () => "");
  const selectedSupplierRef = useState("purchase-selected-supplier", () => "");
  const noteMaterialSku = useState("purchase-note-material", () => "");
  const noteSupplierRef = useState("purchase-note-supplier", () => "");
  const noteConversionId = useState("purchase-note-conversion", () => "");
  const noteCostInput = useState("purchase-note-cost", () => "");
  const noteOrigin = useState<CostOriginDraft>("purchase-note-origin", () => ({ kind: "", date: "" }));
  const receiptMode = useState<ReceiptMode>("purchase-receipt-mode", () => "invoice");
  const invoiceInput = useState("purchase-invoice-input", () => "");
  const receiptSupplierRef = useState("purchase-receipt-supplier", () => "");
  const receiptNote = useState("purchase-receipt-note", () => "");
  const receiptLines = useState<ReceiptLine[]>("purchase-receipt-lines", () => []);
  // Os volumes que a nota declara (0 quando não declara) e o ATO FÍSICO do
  // recebedor: quantos ele contou na doca. `null` = ainda não contou.
  const receiptInvoiceVolumes = useState("purchase-receipt-invoice-volumes", () => 0);
  const receiptVolumesCounted = useState<number | null>("purchase-receipt-volumes-counted", () => null);
  // Confirmar zera o rascunho, e um rascunho zerado nao sabe dizer o que acabou
  // de entrar. O resultado guarda o resumo capturado ANTES da limpeza — e o que
  // o aviso de sucesso mostra.
  const receiptOutcome = useState<ReceiptOutcome | null>("purchase-receipt-outcome", () => null);
  const receiptCostQuestions = useState<ReceiptCostQuestion[]>("purchase-receipt-cost-questions", () => []);
  // As entradas já registradas ("essa nota já entrou?" e as "Entradas de hoje").
  const receiptHistory = useState<ReceiptHistoryEntry[]>("purchase-receipt-history", () => []);
  const receiptHydrated = useState("purchase-receipt-hydrated", () => false);
  const purchaseRequestStatuses = useState<Record<string, PurchaseRequestStatus>>(
    "purchase-request-statuses",
    () => ({}),
  );

  // A base nasce VAZIA e só o servidor a preenche.
  //
  // Estas quatro listas já nasceram com um catálogo de demonstração dentro
  // (farinha, manteiga, ovos, leite, alecrim...), e como a busca é client-side
  // (`server: false`) esse catálogo era o que a primeira pintura mostrava — em
  // número grande, sem nenhuma marca de que era exemplo. O painel anunciava
  // "Comprar 8 · R$ 4.293,97" com insumos que a padaria não tinha, e quando a
  // resposta real chegava o mesmo painel virava 0. Nada mudara nos dados: o
  // primeiro número nunca fora real. Dado inventado não é estado de partida.
  const materials = useState<Material[]>("purchase-materials", () => []);
  const suppliers = useState<Supplier[]>("purchase-suppliers", () => []);
  const materialList = useState<PurchaseList<Material>>("purchase-material-list", () => ({
    items: [], total: 0, has_next: false, page: 1, page_size: 30, query: "", order: "name",
  }));
  const supplierList = useState<PurchaseList<Supplier>>("purchase-supplier-list", () => ({
    items: [], total: 0, has_next: false, page: 1, page_size: 30, query: "", order: "name",
  }));
  const conversions = useState<MaterialConversion[]>("purchase-conversions", () => []);
  const costs = useState<SupplierMaterialCost[]>("purchase-costs", () => []);
  // Contagem: a posição vem CRUA do ledger (endpoint próprio, restrito ao
  // gestor/dono) — o stockOnHand do board desconta hold e lote vencido e não
  // bateria com o ajuste lançado.
  const countItems = useState<CountItem[]>("purchase-count-items", () => []);
  const countInputs = useState<Record<string, string>>("purchase-count-inputs", () => ({}));
  const countReasons = useState<Record<string, string>>("purchase-count-reasons", () => ({}));
  const countLoaded = useState("purchase-count-loaded", () => false);
  const countForbidden = useState("purchase-count-forbidden", () => false);
  const countConfirmedAt = useState<string | null>("purchase-count-confirmed-at", () => null);
  // O que a última contagem deixou em lote vencido. Fica até a próxima: a saída passa por
  // Receber e por contar de novo, e um aviso passageiro sumiria antes disso.
  const countExpiredNotice = useState<{ id: string; text: string; toReceive: boolean } | null>("purchase-count-expired-notice", () => null);
  // De qual saldo a falta da última contagem saiu. Fica até a próxima, para conferir na prateleira.
  const countTaken = useState<string[]>("purchase-count-taken", () => []);
  // Lançamento em lote: uma tabela de preços do MESMO fornecedor. É o gesto que
  // tira 54 insumos do estado "sem custo preferencial" — e portanto fora de
  // qualquer pedido — sem passar pelo Django Admin.
  const batchSupplierRef = useState("purchase-batch-supplier", () => "");
  // Uma origem para a tabela inteira: ela é um documento só, com uma data só.
  const batchOrigin = useState<CostOriginDraft>("purchase-batch-origin", () => ({ kind: "", date: "" }));
  const batchInputs = useState<Record<string, string>>("purchase-batch-inputs", () => ({}));
  const batchConversionIds = useState<Record<string, string>>("purchase-batch-conversions", () => ({}));
  const batchOnlyMissing = useState("purchase-batch-only-missing", () => true);
  const batchQuery = useState("purchase-batch-query", () => "");
  const batchLineErrors = useState<Record<string, string>>("purchase-batch-line-errors", () => ({}));
  const batchKeptDefault = useState<PurchaseKeptDefault[]>("purchase-batch-kept-default", () => []);
  // Estoque mínimo declarado: sem consumo medido o alvo de reposição é zero e o
  // insumo nunca vira sugestão. Declarar o mínimo é o que o destrava.
  const minStockInputs = useState<Record<string, string>>("purchase-min-stock-inputs", () => ({}));
  const minStockLineErrors = useState<Record<string, string>>("purchase-min-stock-errors", () => ({}));
  const costGrid = usePurchaseGridFields(batchInputs, "cost");
  const minimumGrid = usePurchaseGridFields(minStockInputs, "minimum");
  const costGridErrors = computed(() => costGrid.errorsFor(batchRows.value));
  const minimumGridErrors = computed(() => minimumGrid.errorsFor(filteredMaterials.value));
  const canUndoCost = costGrid.canUndo;
  const canUndoMinimum = minimumGrid.canUndo;
  const undoCost = () => { costGrid.undo(); batchLineErrors.value = {}; };
  const undoMinimum = () => { minimumGrid.undo(); minStockLineErrors.value = {}; };
  const pasteCost = (event: ClipboardEvent, sku: string) => { costGrid.paste(event, sku, batchRows.value); batchLineErrors.value = {}; };
  const pasteMinimum = (event: ClipboardEvent, sku: string) => { minimumGrid.paste(event, sku, filteredMaterials.value); minStockLineErrors.value = {}; };
  const countPending = ref(false);
  const api = usePurchaseApi();
  const confirm = useConfirm();
  const actionPending = ref(false);
  const actionError = ref("");
  const { flagIfStationLocked } = useStationLock();
  const projectionQuery = computed(() => ({
    q: query.value.trim() || undefined,
    page: Number(route.query.page) > 0 ? Number(route.query.page) : 1,
    page_size: 30,
    order: typeof route.query.order === "string" ? route.query.order : "name",
    material_archive: materialFilters.value.archive,
    category: materialFilters.value.category,
    tone: materialFilters.value.tone,
    supplier_archive: supplierFilters.value.archive,
    contact: supplierFilters.value.contact,
  }));
  const { data, pending, error, refresh } = useFetch<PurchaseResponse>(PURCHASE_API_ENDPOINTS.projection, {
    key: "purchase-projection",
    server: false,
    query: projectionQuery,
    onResponseError: operatorSessionOnError,
  });
  const backendReady = computed(() => Boolean(data.value?.purchase));
  const backendErrorStatus = computed(() => (error.value ? httpError(error.value).status : 0));
  const readonlyFallback = computed(() => !backendReady.value && !pending.value);
  const backendBlockTitle = computed(() => {
    if (backendErrorStatus.value === 403) return "Operador sem acesso a Compras";
    if (backendErrorStatus.value === 401) return "Sessão expirada";
    return "Não foi possível carregar as compras";
  });
  const backendBlockMessage = computed(() => {
    if (backendErrorStatus.value === 403) {
      return "Entre com um operador habilitado para compras e recebimento, ou destrave a estação com PIN/crachá de gestor.";
    }
    if (backendErrorStatus.value === 401) {
      return "Entre novamente para carregar dados reais e registrar ações.";
    }
    return "Insumos, fornecedores e custos não carregaram.";
  });

  // A ordem já vem da consulta paginada. Reordenar esta página no navegador
  // faria a mesma coluna significar coisas diferentes entre páginas.
  // `enrichedMaterials` é a base de trabalho inteira (todos os ativos);
  // `filteredMaterials` é a página da tabela da Base. Ver `purchaseWorkSet`.
  const enrichedMaterials = computed(() =>
    materials.value.map((material) => enrichMaterial(material, costs.value, conversions.value)),
  );

  const filteredMaterials = computed(() =>
    materialList.value.items.map((material) => enrichMaterial(material, costs.value, conversions.value)),
  );

  /** O insumo pelo SKU, na base de trabalho ou na página (arquivado aberto pela tabela). */
  function findMaterial(sku: string) {
    return materialBySku(sku, enrichedMaterials.value, filteredMaterials.value);
  }

  /** O fornecedor pelo ref, na base de trabalho ou na página (arquivado aberto pela tabela). */
  function findSupplier(ref: string) {
    return supplierByRef(ref, suppliers.value, supplierList.value.items);
  }

  const selectedMaterial = computed(() =>
    findMaterial(selectedMaterialSku.value) ??
    enrichedMaterials.value[0] ??
    null,
  );

  const selectedSupplier = computed(() =>
    suppliers.value.find((supplier) => supplier.ref === selectedSupplierRef.value) ?? suppliers.value[0] ?? null,
  );

  const selectedCostRows = computed(() =>
    selectedMaterial.value ?
      supplierCostRows(selectedMaterial.value, costs.value, suppliers.value, conversions.value)
    : [],
  );

  const noteMaterial = computed(() => materials.value.find((material) => material.sku === noteMaterialSku.value));
  const noteSupplier = computed(() => suppliers.value.find((supplier) => supplier.ref === noteSupplierRef.value));
  const availableNoteConversions = computed(() =>
    conversions.value.filter(
      (conversion) =>
        conversion.isActive &&
        conversion.materialSku === noteMaterialSku.value &&
        (!conversion.supplierRef || conversion.supplierRef === noteSupplierRef.value),
    ),
  );
  const selectedNoteConversion = computed(
    () => availableNoteConversions.value.find((conversion) => conversion.id === noteConversionId.value) ?? null,
  );
  const notePreview = computed(() =>
    buildQuotePreview(noteCostInput.value, noteMaterial.value, selectedNoteConversion.value),
  );

  const receiptSupplier = computed(() =>
    suppliers.value.find((supplier) => supplier.ref === receiptSupplierRef.value) ?? null,
  );
  const invoiceStatus = computed(() => invoiceProbe(invoiceInput.value));
  const receiptLinePreviews = computed(() =>
    receiptLines.value
      .map((line) => receiptLinePreview(line, receiptMode.value, materials.value, conversions.value))
      .filter((preview): preview is ReceiptLinePreview => Boolean(preview)),
  );
  // A lista da entrada: uma linha por item, com o estado dela. É por ela que o
  // operador enxerga a nota inteira sem rolar dez formulários abertos.
  // Recebimento por exceção: o que bate com a nota entra pela contagem de
  // volumes, sem o ok da linha; o que não bate pede o seu.
  const receiptException = computed(() =>
    buildReceiptExceptionView(
      receiptLinePreviews.value,
      receiptMode.value,
      receiptInvoiceVolumes.value,
      receiptVolumesCounted.value,
    ),
  );
  const receiptMatchedIds = computed<ReadonlySet<string>>(() =>
    receiptException.value.available ? new Set(receiptException.value.matched.map((preview) => preview.line.id)) : new Set(),
  );
  const receiptVolumesStep = computed(() => buildReceiptVolumesStep(receiptException.value));
  const receiptRows = computed(() => receiptLineRows(receiptLinePreviews.value, receiptMatchedIds.value));
  const receiptLineWarnings = computed(() => receiptLinePreviews.value.flatMap((preview) => preview.warnings));
  const receiptBlockers = computed(() => receiptLineWarnings.value.filter((warning) => warning.tone === "block"));
  const receiptWatchWarnings = computed(() => receiptLineWarnings.value.filter((warning) => warning.tone === "watch"));
  // Um rascunho que ainda nao comecou nao tem pendencia — tem convite. Sem
  // isto, confirmar a entrada devolvia o rascunho zerado do servidor e a tela
  // acusava "Ler QR, codigo de barras ou chave da NF" em vermelho logo ACIMA do
  // "Entrada confirmada" em verde. O operador acertou tudo e levou uma bronca.
  const receiptIsBlank = computed(() =>
    receiptIsBlankDraft(receiptLines.value, invoiceInput.value, receiptNote.value),
  );

  // O painel listava as pendências ACHATADAS — dez pílulas "Definir insumo"
  // iguais, sem dizer de qual item, e a lista ficava inútil justamente quando
  // era mais necessária (nota grande). Uma linha por item, com nome e gesto.
  const receiptPendingLines = computed(() => receiptPendingItems(receiptLinePreviews.value, receiptMatchedIds.value));
  const receiptDocumentBlockers = computed(() =>
    receiptIsBlank.value ? []
    : receiptMode.value === "invoice" && !invoiceStatus.value.valid ? ["Ler QR, código de barras ou chave da NF"]
    : [],
  );
  const receiptSupplierBlockers = computed(() =>
    receiptIsBlank.value || receiptSupplierRef.value ? [] : ["Definir fornecedor"],
  );
  // Conta ITENS travados, não avisos: uma linha que precisa de insumo E de validade é
  // um item para resolver, não dois bloqueios. O mesmo número no resumo da conferência,
  // no selo de Receber (barra lateral e barra inferior) e no Painel.
  const receiptTotalPending = computed(() =>
    receiptIsBlank.value ? 0 : (
      receiptPendingLines.value.length +
      receiptDocumentBlockers.value.length +
      receiptSupplierBlockers.value.length +
      (receiptVolumesStep.value ? 1 : 0)
    ),
  );
  // O gesto que o botao `Confirmar entrada` responde quando ainda nao da.
  const receiptFirstBlocker = computed(() =>
    receiptFirstReceiptBlocker(
      receiptDocumentBlockers.value,
      receiptSupplierBlockers.value,
      receiptPendingLines.value,
      receiptLinePreviews.value.length > 0,
      receiptVolumesStep.value,
    ),
  );
  // Pronto = entra se confirmar agora: assinado (ok da linha, ou batendo com a
  // nota com os volumes contados) e sem bloqueio, validade inclusa.
  const receiptConference = computed(() =>
    receiptConferenceTally(receiptLinePreviews.value, receiptMatchedIds.value, receiptException.value.countOk),
  );
  const receiptTotalCostQ = computed(() =>
    receiptLinePreviews.value.reduce((total, preview) => total + preview.totalCostQ, 0),
  );
  const receiptHasRejectionReason = computed(
    () => Boolean(receiptNote.value.trim()) || receiptLines.value.some((line) => Boolean(line.lineNote.trim())),
  );
  // O preço desta entrada difere do custo preferencial: confirmar pergunta antes
  // se o custo muda (CMP-06). Não é pendência do item: a pergunta vem no gesto.
  const receiptPreferredCostChanges = computed(() =>
    buildReceiptPreferredCostChanges(receiptLinePreviews.value, costs.value, receiptSupplierRef.value, conversions.value),
  );
  // O preço medido contra o mesmo custo: é o fato que a conferência por exceção
  // pode dizer sem inventar ("Preço igual ao custo preferencial em 11 de 12 itens").
  const receiptPriceCheck = computed(() =>
    buildReceiptPriceCheck(receiptLinePreviews.value, costs.value, receiptSupplierRef.value, conversions.value),
  );
  const receiptReady = computed(
    () =>
      receiptLinePreviews.value.length > 0 &&
      receiptDocumentBlockers.value.length === 0 &&
      receiptSupplierBlockers.value.length === 0 &&
      receiptBlockers.value.length === 0 &&
      receiptVolumesStep.value === "" &&
      receiptConference.value.ready === receiptLinePreviews.value.length,
  );

  watch([noteMaterialSku, noteSupplierRef], () => {
    const first = availableNoteConversions.value[0];
    noteConversionId.value = first?.id ?? "";
  });

  const metrics = computed(() => {
    const missingPreferred = enrichedMaterials.value.filter((material) => !material.preferredCost).length;
    const urgentMaterials = enrichedMaterials.value.filter((material) => material.tone === "urgent").length;
    const approximatePreferred = enrichedMaterials.value.filter(
      (material) => material.preferredCost && isApproximateCost(material.preferredCost, conversions.value),
    ).length;
    const activeSuppliers = suppliers.value.filter((supplier) => supplier.isActive).length;
    return {
      activeMaterials: enrichedMaterials.value.filter((material) => material.isActive).length,
      urgentMaterials,
      missingPreferred,
      approximatePreferred,
      activeSuppliers,
    };
  });

  const integrityQueue = computed(() =>
    enrichedMaterials.value
      .flatMap((material) =>
        material.issues.map((issue) => ({
          material,
          issue,
        })),
      )
      .sort((a, b) => {
        const toneOrder = { urgent: 0, watch: 1, ok: 2 };
        return toneOrder[a.issue.tone] - toneOrder[b.issue.tone] || a.material.sku.localeCompare(b.material.sku);
      }),
  );

  // A fila de compra vem inteira de `presentation/` e é a resposta do SERVIDOR
  // (`Material.suggestedQty`). Ver `reorderRows` lá: painel e tela Comprar
  // faziam duas contas diferentes para a mesma pergunta, e discordavam em voz
  // alta.
  const reorderRows = computed(() =>
    buildReorderRows(materials.value, suppliers.value, costs.value, conversions.value),
  );

  // Por que a fila está vazia. Só faz sentido depois que o servidor respondeu —
  // antes disso o vazio é "ainda não chegou", não "não há".
  const reorderBlockers = computed(() =>
    backendReady.value ? buildReorderBlockers(materials.value, costs.value) : [],
  );

  // As linhas da tabela de preços. O filtro nasce em "só os que faltam" porque
  // é essa a tarefa: fechar o buraco dos insumos sem custo preferencial.
  const batchRows = computed(() => {
    const term = batchQuery.value.trim().toLowerCase();
    return enrichedMaterials.value.filter((material) => {
      if (!material.isActive) return false;
      if (batchOnlyMissing.value && material.preferredCost) return false;
      if (!term) return true;
      return (
        material.name.toLowerCase().includes(term) ||
        material.sku.toLowerCase().includes(term) ||
        material.category.toLowerCase().includes(term)
      );
    });
  });

  // Conta as MESMAS linhas que o payload manda — as visíveis. Um botão que diz
  // "Salvar 10" e manda 3 é pior que um botão sem número.
  const batchFilledCount = computed(
    () => batchRows.value.filter((row) => Boolean((batchInputs.value[row.sku] ?? "").trim())).length,
  );

  // Trocar de fornecedor invalida a unidade de compra escolhida: a conversão é
  // do par (insumo, fornecedor). Sem limpar, o `<select>` fica em branco — a
  // opção sumiu da lista — enquanto o id antigo continua no estado e viaja no
  // payload, e o servidor recusa o lote inteiro com "conversão pertence a outro
  // fornecedor" numa linha que na tela diz "Unidade-base".
  watch(batchSupplierRef, (_ref, previous) => {
    batchConversionIds.value = {};
    // Outra tabela, outra origem. Escolher o primeiro fornecedor não apaga a já preenchida.
    if (previous) batchOrigin.value = { kind: "", date: "" };
    batchLineErrors.value = {};
  });

  const batchReady = computed(() => Boolean(batchSupplierRef.value) && batchFilledCount.value > 0 && costOriginReady(batchOrigin.value));

  function batchConversionsFor(materialSku: string) {
    return conversions.value.filter(
      (conversion) =>
        conversion.isActive &&
        conversion.materialSku === materialSku &&
        (!conversion.supplierRef || conversion.supplierRef === batchSupplierRef.value),
    );
  }

  function setBatchInput(materialSku: string, value: string) {
    costGrid.set(materialSku, value);
    // Editar a linha apaga o erro dela: o aviso descreve o que foi enviado, e o
    // que está na tela já não é isso.
    if (batchLineErrors.value[materialSku]) {
      batchLineErrors.value = Object.fromEntries(
        Object.entries(batchLineErrors.value).filter(([sku]) => sku !== materialSku),
      );
    }
  }

  function setBatchConversion(materialSku: string, conversionId: string) {
    batchConversionIds.value = { ...batchConversionIds.value, [materialSku]: conversionId };
  }

  // Só as linhas visíveis, pelo mesmo motivo do lote de custos: a busca e o
  // filtro "Atenção" escondem linhas já digitadas, e o erro de uma linha
  // escondida não teria onde aparecer.
  const minStockRows = computed(() =>
    filteredMaterials.value.filter((material) => Boolean((minStockInputs.value[material.sku] ?? "").trim())),
  );

  const minStockFilledCount = computed(() => minStockRows.value.length);

  function setMinStockInput(materialSku: string, value: string) {
    minimumGrid.set(materialSku, value);
    if (minStockLineErrors.value[materialSku]) {
      minStockLineErrors.value = Object.fromEntries(
        Object.entries(minStockLineErrors.value).filter(([sku]) => sku !== materialSku),
      );
    }
  }

  function clearMinStock() {
    minimumGrid.clear();
    minStockLineErrors.value = {};
  }

  /** Declara os mínimos digitados. Mesmo contrato do lote de custos. */
  async function saveMinStock() {
    if (!minStockFilledCount.value || Object.keys(minimumGridErrors.value).length) return;
    if (!requireBackend("salvar os mínimos")) return;
    if (actionPending.value) return;

    actionPending.value = true;
    actionError.value = "";
    minStockLineErrors.value = {};
    try {
      const minimums = minStockRows.value.map((material) => ({
        materialSku: material.sku,
        minStock: (minStockInputs.value[material.sku] ?? "").trim(),
      }));
      const response = await api.setMinStock({ minimums });
      if (response.purchase) applyProjection(response.purchase);
      if (response.message) useSonner.success(response.message);
      minimumGrid.clear(minimums.map((row) => row.materialSku));
      await refresh();
    } catch (err) {
      minStockLineErrors.value = buildCostBatchLineErrors(httpError(err).data);
      const message = httpErrorMessage(err, "Não foi possível salvar os mínimos.");
      actionError.value = message;
      useSonner.error(message);
    } finally {
      actionPending.value = false;
    }
  }

  /**
   * "Permitir revenda": um gesto, que pede só o preço ao ligar.
   *
   * Devolve `true` quando o servidor aceitou, para a tela fechar o campo de
   * preço; a recusa (sem preço, "é produzido aqui") vira a mensagem do toast.
   */
  async function setSale(materialSku: string, enabled: boolean, priceInput = ""): Promise<boolean> {
    if (!requireBackend(enabled ? "colocar à venda" : "tirar da venda")) return false;
    if (actionPending.value) return false;

    actionPending.value = true;
    actionError.value = "";
    try {
      const response = await api.setSale(materialSku, enabled ? { enabled, priceInput } : { enabled });
      if (response.purchase) applyProjection(response.purchase);
      if (response.message) useSonner.success(response.message);
      return true;
    } catch (err) {
      const message = httpErrorMessage(err, enabled ? "Não foi possível colocar à venda." : "Não foi possível tirar da venda.");
      actionError.value = message;
      useSonner.error(message);
      return false;
    } finally {
      actionPending.value = false;
    }
  }

  /**
   * "Quando aberto, vira": diz em que insumo a embalagem se abre. A produção abre
   * sozinha no fechamento da fornada — aqui só se declara o que vem dentro.
   */
  async function setOpening(materialSku: string, payload: PurchaseOpeningPayload): Promise<boolean> {
    if (!requireBackend("salvar o que a embalagem vira")) return false;
    if (actionPending.value) return false;

    actionPending.value = true;
    actionError.value = "";
    try {
      const response = await api.setOpening(materialSku, payload);
      if (response.purchase) applyProjection(response.purchase);
      if (response.message) useSonner.success(response.message);
      return true;
    } catch (err) {
      const message = httpErrorMessage(err, "Não foi possível salvar o que a embalagem vira.");
      actionError.value = message;
      useSonner.error(message);
      return false;
    } finally {
      actionPending.value = false;
    }
  }

  function clearCostBatch() {
    costGrid.clear();
    batchConversionIds.value = {};
    batchLineErrors.value = {};
  }

  /**
   * Lança a tabela inteira num POST.
   *
   * O lote é tudo-ou-nada no servidor, então a recusa precisa dizer QUAL linha
   * errou — senão o operador recebe "corrija as linhas" olhando para quarenta
   * campos preenchidos. Os erros voltam em `error.lines` e vão para o campo.
   */
  async function saveCostBatch() {
    if (!batchReady.value || Object.keys(costGridErrors.value).length) return;
    if (!requireBackend("salvar os custos")) return;
    if (actionPending.value) return;

    actionPending.value = true;
    actionError.value = "";
    batchLineErrors.value = {};
    batchKeptDefault.value = [];
    try {
      const payload = buildCostBatchPayload(
        batchSupplierRef.value,
        batchInputs.value,
        batchConversionIds.value,
        batchRows.value.map((row) => row.sku),
        batchOrigin.value,
      );
      const response = await api.upsertCostBatch(payload);
      if (response.purchase) applyProjection(response.purchase);
      batchKeptDefault.value = response.keptDefault ?? [];
      if (response.message) useSonner.success(response.message);
      const saved = new Set(payload.costs.map((row) => row.materialSku));
      costGrid.clear([...saved]);
      batchConversionIds.value = Object.fromEntries(Object.entries(batchConversionIds.value).filter(([sku]) => !saved.has(sku)));
      await refresh();
    } catch (err) {
      batchLineErrors.value = buildCostBatchLineErrors(httpError(err).data);
      const message = httpErrorMessage(err, "Não foi possível salvar os custos.");
      actionError.value = message;
      useSonner.error(message);
    } finally {
      actionPending.value = false;
    }
  }

  const supplierSummaries = computed(() =>
    supplierList.value.items.map((supplier) => {
      const supplierCosts = costs.value.filter((cost) => cost.supplierRef === supplier.ref);
      const preferredCount = supplierCosts.filter((cost) => cost.isPreferred).length;
      const materialsCovered = new Set(supplierCosts.map((cost) => cost.materialSku)).size;
      return {
        supplier,
        materialsCovered,
        preferredCount,
        approximateCount: supplierCosts.filter((cost) => isApproximateCost(cost, conversions.value)).length,
      };
    }),
  );

  const projection = computed<PurchaseProjection>(() => ({
    materials: materials.value,
    suppliers: suppliers.value,
    conversions: conversions.value,
    costs: costs.value,
    purchaseRequestStatuses: purchaseRequestStatuses.value,
    activeReceipt: {
      mode: receiptMode.value,
      supplierRef: receiptSupplierRef.value,
      invoiceInput: invoiceInput.value,
      note: receiptNote.value,
      lines: receiptLines.value,
      invoiceVolumes: receiptInvoiceVolumes.value,
    },
  }));

  function normalizeSelections() {
    const firstMaterialSku = materials.value[0]?.sku ?? "";
    const firstSupplierRef = suppliers.value[0]?.ref ?? "";
    if (!findMaterial(selectedMaterialSku.value)) {
      selectedMaterialSku.value = firstMaterialSku;
    }
    if (!materials.value.some((material) => material.sku === noteMaterialSku.value)) {
      noteMaterialSku.value = firstMaterialSku;
    }
    if (!suppliers.value.some((supplier) => supplier.ref === selectedSupplierRef.value)) {
      selectedSupplierRef.value = firstSupplierRef;
    }
    if (!suppliers.value.some((supplier) => supplier.ref === noteSupplierRef.value)) {
      noteSupplierRef.value = firstSupplierRef;
    }
    // Fornecedor ou item que sumiu da base volta a "Definir", nunca vira o
    // primeiro da lista em silêncio.
    if (receiptSupplierRef.value && !suppliers.value.some((supplier) => supplier.ref === receiptSupplierRef.value)) {
      receiptSupplierRef.value = "";
    }
    if (
      noteConversionId.value &&
      !conversions.value.some(
        (conversion) =>
          conversion.id === noteConversionId.value &&
          conversion.materialSku === noteMaterialSku.value &&
          (!conversion.supplierRef || conversion.supplierRef === noteSupplierRef.value),
      )
    ) {
      noteConversionId.value =
        conversions.value.find(
          (conversion) =>
            conversion.isActive &&
            conversion.materialSku === noteMaterialSku.value &&
            (!conversion.supplierRef || conversion.supplierRef === noteSupplierRef.value),
        )?.id ?? "";
    }
    receiptLines.value = receiptLines.value.map((line) => {
      const materialSku = !line.materialSku || materials.value.some((material) => material.sku === line.materialSku) ?
        line.materialSku
      : "";
      const conversionAllowed =
        line.conversionId &&
        conversions.value.some(
          (conversion) =>
            conversion.id === line.conversionId &&
            conversion.isActive &&
            conversion.materialSku === materialSku &&
            (!conversion.supplierRef || conversion.supplierRef === receiptSupplierRef.value),
        );
      return {
        ...line,
        materialSku,
        conversionId:
          conversionAllowed ? line.conversionId : receiptDefaultConversionId(line, receiptConversionsFor(materialSku)),
      };
    });
  }

  // O rascunho do recibo é estado do cliente: o GET base devolve um
  // activeReceipt default (o servidor não persiste rascunho), então só o
  // primeiro carregamento e as ações que falam do recibo (scan/confirmar/
  // recusar) podem sobrescrevê-lo — senão qualquer refresh apaga as linhas
  // que o operador acabou de receber ou digitar.
  function applyProjection(next: PurchaseProjection, options: { receipt?: boolean; restoreDraft?: boolean } = {}) {
    const workSet = purchaseWorkSet(next);
    materialList.value = { ...workSet.materialPage, items: copy(workSet.materialPage.items) };
    supplierList.value = { ...workSet.supplierPage, items: copy(workSet.supplierPage.items) };
    materials.value = copy(workSet.materials);
    suppliers.value = copy(workSet.suppliers);
    conversions.value = copy(next.conversions);
    costs.value = copy(next.costs);
    purchaseRequestStatuses.value = { ...next.purchaseRequestStatuses };
    receiptHistory.value = copy(next.receiptHistory ?? []);
    if (options.receipt) {
      receiptMode.value = next.activeReceipt.mode;
      receiptSupplierRef.value = next.activeReceipt.supplierRef || "";
      invoiceInput.value = next.activeReceipt.invoiceInput || "";
      receiptNote.value = next.activeReceipt.note || "";
      receiptLines.value = receiptLineCopy(next.activeReceipt.lines ?? []);
      receiptInvoiceVolumes.value = Number(next.activeReceipt.invoiceVolumes) || 0;
      // A contagem de volumes mora no servidor (C23): a mesma NF aberta em outro
      // dispositivo já chega contada.
      receiptVolumesCounted.value = next.activeReceipt.volumesCounted ?? null;
      receiptOutcome.value = null;
      // Primeira carga sem rascunho no servidor: volta o que ficou neste
      // dispositivo antes da recarga, da queda ou do login (CMP-04).
      if (options.restoreDraft && receiptIsBlankDraft(receiptLines.value, invoiceInput.value, receiptNote.value)) {
        restoreReceiptDraft();
      }
      receiptHydrated.value = true;
    }
    normalizeSelections();
  }

  function restoreReceiptDraft() {
    if (!import.meta.client) return;
    let raw: string | null;
    try {
      raw = window.localStorage.getItem(RECEIPT_DRAFT_STORAGE_KEY);
    } catch {  // silêncio-deliberado: armazenamento bloqueado, não há rascunho a restaurar
      return;
    }
    const draft = receiptDraftFromStore(raw, Date.now());
    if (!draft) return;
    receiptMode.value = draft.mode;
    receiptSupplierRef.value = draft.supplierRef;
    invoiceInput.value = draft.invoiceInput;
    receiptNote.value = draft.note;
    receiptLines.value = receiptLineCopy(draft.lines);
    receiptInvoiceVolumes.value = draft.invoiceVolumes;
  }

  if (import.meta.client) {
    watch(
      [receiptMode, receiptSupplierRef, invoiceInput, receiptNote, receiptLines, receiptInvoiceVolumes, receiptHydrated],
      () => {
        // Antes da primeira carga o estado ainda é o vazio inicial: gravar
        // agora apagaria o rascunho que a carga vai restaurar.
        if (!receiptHydrated.value) return;
        const stored = receiptDraftToStore(
          {
            mode: receiptMode.value,
            supplierRef: receiptSupplierRef.value,
            invoiceInput: invoiceInput.value,
            note: receiptNote.value,
            lines: receiptLines.value,
            invoiceVolumes: receiptInvoiceVolumes.value,
          },
          Date.now(),
        );
        try {
          if (stored) window.localStorage.setItem(RECEIPT_DRAFT_STORAGE_KEY, stored);
          else window.localStorage.removeItem(RECEIPT_DRAFT_STORAGE_KEY);
        } catch {  // silêncio-deliberado: armazenamento cheio ou bloqueado, o rascunho segue só na memória
        }
      },
      { deep: true },
    );
  }

  watch(
    () => data.value?.purchase,
    (next) => {
      if (next) applyProjection(next, { receipt: !receiptHydrated.value, restoreDraft: !receiptHydrated.value });
    },
    { immediate: true },
  );

  watch(error, (value) => {
    if (value) flagIfStationLocked(value);
  }, { immediate: true });

  function requireBackend(action: string): boolean {
    if (backendReady.value) return true;
    const message =
      backendErrorStatus.value === 403 ?
        "Este operador não tem permissão para Compras."
      : backendErrorStatus.value === 401 ?
        "Sua sessão expirou. Entre novamente para continuar."
      : `As compras não carregaram. Toque em Atualizar e tente ${action} de novo.`;
    actionError.value = message;
    useSonner.error(message);
    return false;
  }

  // Devolve a resposta em vez de um booleano porque uma das ações precisa de um
  // dado dela: declarar conversão volta com o `conversionId` que a linha travada
  // vai selecionar. `null` continua sendo o "não deu" dos usos que só testam.
  async function runBackendAction(
    request: () => Promise<PurchaseActionResponse>,
    options: {
      receipt?: boolean;
      quiet?: boolean;
      onDefinitiveFailure?: () => void;
      /** A tela tem resposta propria para esta recusa: sem aviso de falha. */
      answers?: (err: unknown) => boolean;
    } = {},
  ): Promise<PurchaseActionResponse | null> {
    if (actionPending.value) return null;
    actionPending.value = true;
    actionError.value = "";
    try {
      const response = await request();
      if (response.outcome && response.outcome !== "applied") {
        throw new Error(response.detail || "O resultado ainda não foi confirmado. Tente novamente.");
      }
      if (response.purchase) applyProjection(response.purchase, options);
      // `quiet`: a própria tela já anuncia o que aconteceu, e em tamanho maior
      // que um toast. Repetir "Entrada confirmada no estoque" duas vezes na
      // mesma dobra não é reforço, é ruído.
      if (response.message && !options.quiet) useSonner.success(response.message);
      await refresh();
      return response;
    } catch (err) {
      if (options.answers?.(err)) return null;
      const status = httpError(err).status;
      if (status >= 400 && status < 500 && ![401, 403, 409].includes(status)) {
        options.onDefinitiveFailure?.();
      }
      const message = httpErrorMessage(err, "Falha na ação. Tente de novo.");
      actionError.value = message;
      useSonner.error(message);
      await refresh();
      return null;
    } finally {
      actionPending.value = false;
    }
  }

  function selectMaterial(sku: string) {
    selectedMaterialSku.value = sku;
    noteMaterialSku.value = sku;
    baseView.value = "materials";
  }

  function selectSupplier(ref: string) {
    selectedSupplierRef.value = ref;
    noteSupplierRef.value = ref;
    baseView.value = "suppliers";
  }

  function receiptConversionsFor(materialSku: string): MaterialConversion[] {
    return conversions.value
      .filter(
        (conversion) =>
          conversion.isActive &&
          conversion.materialSku === materialSku &&
          (!conversion.supplierRef || conversion.supplierRef === receiptSupplierRef.value),
      )
      .sort((a, b) => {
        const aScore = a.supplierRef === receiptSupplierRef.value ? 0 : 1;
        const bScore = b.supplierRef === receiptSupplierRef.value ? 0 : 1;
        return aScore - bScore || a.label.localeCompare(b.label);
      });
  }

  function setReceiptMode(mode: ReceiptMode) {
    receiptMode.value = mode;
    receiptOutcome.value = null;
    // Fornecedor e referência nascem vazios: quem diz é a NF ou o operador, nunca
    // o primeiro da ordem alfabética nem uma frase que afirma uma conferência
    // que ninguém fez (CMP-06, CMP-15).
    receiptSupplierRef.value = "";
    receiptNote.value = "";
    receiptLines.value = [];
    receiptInvoiceVolumes.value = 0;
    receiptVolumesCounted.value = null;
  }

  /** O ato físico: "Contei N volumes". `null` desfaz a contagem. Vai ao servidor
   *  (C23): quem abrir a mesma NF em outro dispositivo não conta de novo. */
  function setReceiptVolumesCounted(counted: number | null) {
    receiptOutcome.value = null;
    receiptVolumesCounted.value = counted !== null && Number.isFinite(counted) && counted > 0 ? Math.round(counted) : null;
    const accessKey = invoiceStatus.value.accessKey;
    if (!accessKey || !backendReady.value) return;
    void api
      .saveReceiptVolumes({ invoiceAccessKey: accessKey, counted: receiptVolumesCounted.value })
      .catch((err) => {
        useSonner.error(httpErrorMessage(err, "A contagem ficou só neste dispositivo. Tente de novo."));
      });
  }

  function updateReceiptLine(lineId: string, patch: Partial<ReceiptLine>) {
    receiptOutcome.value = null;
    // A resposta sobre o custo preferencial vale para o preço que ela viu: mudou
    // preço, quantidade, embalagem ou item, a pergunta volta.
    const repriced = PRICE_FIELDS.some((field) => field in patch) && !("preferredCost" in patch);
    // Quantidade digitada à mão não é reconvertida pela nota na troca de insumo.
    const edited = "purchaseQty" in patch && !("purchaseQtyEdited" in patch) ? { purchaseQtyEdited: true } : {};
    receiptLines.value = receiptLines.value.map((line) =>
      line.id === lineId ?
        { ...line, ...patch, ...(repriced ? { preferredCost: "" as const, costConfirmed: false } : {}), ...edited }
      : line,
    );
  }

  /** "Está certo": a resposta vale para todos os itens que a pergunta mostrou. */
  function confirmReceiptCosts() {
    const asked = new Set(receiptCostQuestions.value.map((question) => question.lineId));
    receiptLines.value = receiptLines.value.map((line) => (asked.has(line.id) ? { ...line, costConfirmed: true } : line));
    receiptCostQuestions.value = [];
  }

  /** Responde a pergunta do custo preferencial de um item (CMP-06). */
  function setReceiptPreferredCost(lineId: string, decision: "update" | "keep") {
    updateReceiptLine(lineId, { preferredCost: decision });
  }

  function setReceiptSupplier(ref: string) {
    receiptSupplierRef.value = ref;
    receiptOutcome.value = null;
    // Outro fornecedor, outro custo preferencial: a resposta anterior não vale.
    receiptLines.value = receiptLines.value.map((current) => {
      const line: ReceiptLine = { ...current, preferredCost: "" };
      const currentConversion =
        line.conversionId ? conversions.value.find((conversion) => conversion.id === line.conversionId) : null;
      const currentIsAllowed =
        currentConversion &&
        currentConversion.isActive &&
        currentConversion.materialSku === line.materialSku &&
        (!currentConversion.supplierRef || currentConversion.supplierRef === ref);
      return currentIsAllowed ? line : {
        ...line,
        conversionId: receiptDefaultConversionId(line, receiptConversionsFor(line.materialSku)),
      };
    });
  }

  function setReceiptLineMaterial(lineId: string, materialSku: string) {
    const line = receiptLines.value.find((item) => item.id === lineId);
    if (!line) return;
    // "Precisa de embalagem?" se responde de novo a cada insumo, e a nota em peso não
    // ganha a embalagem padrão por cima (#2348).
    const unit = materials.value.find((item) => item.sku === materialSku)?.unit;
    updateReceiptLine(lineId, receiptLineForMaterial(line, materialSku, unit, receiptConversionsFor(materialSku)));
  }

  function acceptReceiptLineSuggestion(lineId: string) {
    const line = receiptLines.value.find((item) => item.id === lineId);
    if (!line?.suggestedMaterialSku) return;
    setReceiptLineMaterial(lineId, line.suggestedMaterialSku);
  }

  /**
   * Declara a conversão e já a coloca na linha que estava travada.
   *
   * Um clique quando vem da sugestão da NF; o mesmo caminho quando o operador
   * digita a embalagem que a nota não soube contar. A conversão nasce no
   * servidor (com autor), volta na projection, e a linha passa a apontar para
   * ela — a entrada segue sem ninguém sair da tela para o Admin.
   */
  async function declareReceiptLineConversion(
    lineId: string,
    input: { label: string; factor: string; kind: ConversionKind },
  ): Promise<boolean> {
    const line = receiptLines.value.find((item) => item.id === lineId);
    if (!line?.materialSku) return false;
    if (!requireBackend("cadastrar a conversão")) return false;
    const response = await runBackendAction(() =>
      api.declareConversion({
        materialSku: line.materialSku,
        supplierRef: receiptSupplierRef.value,
        label: input.label.trim(),
        factor: input.factor,
        kind: input.kind,
      }),
    );
    if (!response?.conversionId) return false;
    updateReceiptLine(lineId, { conversionId: response.conversionId });
    return true;
  }

  /**
   * Aceitar o par que a NF declara, deixando o servidor derivar o fator.
   *
   * É o caminho da nota real: o item chega como "MANTEIGA S/SAL CX 5 KG
   * PRESIDENT TEU", não casa com insumo nenhum, e por isso o scan não pôde
   * calcular a conversão — sem insumo não há unidade-base para converter PARA.
   * Escolhido o insumo, "7 CX = 35 KG" volta ao servidor e vira "1 caixa 5 kg".
   */
  async function acceptReceiptLineInvoiceAxes(lineId: string): Promise<boolean> {
    const line = receiptLines.value.find((item) => item.id === lineId);
    if (!line?.materialSku) return false;
    if (!requireBackend("cadastrar a conversão")) return false;
    const response = await runBackendAction(() =>
      api.declareConversion({
        materialSku: line.materialSku,
        supplierRef: receiptSupplierRef.value,
        invoiceQty: line.invoiceQty,
        invoiceUnit: line.invoiceUnit,
        invoiceTaxQty: line.invoiceTaxQty,
        invoiceTaxUnit: line.invoiceTaxUnit,
        invoiceDescription: line.invoiceDescription,
      }),
    );
    if (!response?.conversionId) return false;
    updateReceiptLine(lineId, { conversionId: response.conversionId });
    return true;
  }

  /** Aceitar a conversão que a NF propôs, sem redigitar nada. */
  async function acceptReceiptLineConversion(lineId: string): Promise<boolean> {
    const suggestion = receiptLines.value.find((item) => item.id === lineId)?.conversionSuggestion;
    if (!suggestion) return false;
    return declareReceiptLineConversion(lineId, {
      label: suggestion.label,
      factor: suggestion.factor,
      kind: suggestion.kind,
    });
  }

  function addReceiptLine() {
    // O item nasce vazio, com "Definir insumo" pendente: o primeiro da lista
    // entrava sozinho e passava por escolha de alguém (CMP-06).
    const materialSku = "";
    const conversionId = null;
    receiptOutcome.value = null;
    receiptLines.value = receiptLines.value.concat({
      id: `receipt-${Date.now()}`,
      materialSku,
      conversionId,
      purchaseQty: 1,
      purchaseQtyEdited: false,
      costInput: "",
      expiryDate: "",
      lineNote: "",
      checked: false,
    });
  }

  function removeReceiptLine(lineId: string) {
    receiptOutcome.value = null;
    receiptLines.value = receiptLines.value.filter((line) => line.id !== lineId);
  }

  async function readInvoice() {
    if (!requireBackend("traduzir a NF")) return;
    if (!invoiceInput.value.trim()) {
      actionError.value = "Escaneie QR, código de barras ou cole a chave da NF.";
      useSonner.error(actionError.value);
      return;
    }
    await runBackendAction(() => api.scanInvoice({ qrPayload: invoiceInput.value }), { receipt: true });
  }

  /**
   * O que a entrada foi, fotografado ANTES de o rascunho zerar.
   *
   * A resposta do servidor devolve o recibo em branco (o rascunho nao e
   * persistido), entao ler `receiptLinePreviews` depois de confirmar so acha
   * lista vazia. Quem quiser mostrar "7 itens, R$ 1.480,00" tem de guardar
   * antes.
   */
  function receiptSnapshot(kind: ReceiptOutcome["kind"]): ReceiptOutcome {
    return {
      kind,
      at: todayStamp(),
      mode: receiptMode.value,
      lineCount: receiptLinePreviews.value.length,
      totalCostQ: receiptTotalCostQ.value,
      supplierName: receiptSupplier.value?.name ?? "",
    };
  }

  async function confirmReceipt(): Promise<boolean> {
    if (!receiptReady.value) return false;
    if (!requireBackend("confirmar a entrada no estoque")) return false;
    const snapshot = receiptSnapshot("confirmed");
    const ok = await runBackendAction(
      () =>
        api.confirmReceipt({
          mode: receiptMode.value,
          supplierRef: receiptSupplierRef.value,
          invoiceAccessKey: invoiceStatus.value.accessKey,
          note: receiptNote.value,
          lines: receiptLines.value,
          invoiceVolumes: receiptInvoiceVolumes.value,
          ...(receiptVolumesCounted.value !== null ? { volumes: { counted: receiptVolumesCounted.value } } : {}),
        }),
      {
        receipt: true,
        quiet: true,
        answers: (err) => {
          receiptCostQuestions.value = receiptCostQuestionsFrom(err);
          return receiptCostQuestions.value.length > 0;
        },
      },
    );
    if (ok) receiptOutcome.value = snapshot;
    return Boolean(ok);
  }

  async function rejectReceipt(): Promise<boolean> {
    if (!requireBackend("registrar a devolução")) return false;
    if (!receiptHasRejectionReason.value) {
      actionError.value = "Descreva o motivo da recusa/devolução antes de registrar.";
      useSonner.error(actionError.value);
      return false;
    }
    const snapshot = receiptSnapshot("rejected");
    const ok = await runBackendAction(
      () =>
        api.rejectReceipt({
          mode: receiptMode.value,
          supplierRef: receiptSupplierRef.value,
          invoiceAccessKey: invoiceStatus.value.accessKey,
          note: receiptNote.value,
          lines: receiptLines.value,
        }),
      { receipt: true, quiet: true },
    );
    if (ok) receiptOutcome.value = snapshot;
    return Boolean(ok);
  }

  /**
   * "Devolver só este item" (recusa parcial, v4 c): devolve UMA linha ao
   * fornecedor com o motivo e tira a linha do rascunho; a entrada segue com as
   * outras. O estoque não muda (é devolução, não entrada).
   */
  async function rejectReceiptLine(lineId: string): Promise<boolean> {
    if (!requireBackend("devolver o item")) return false;
    const line = receiptLines.value.find((item) => item.id === lineId);
    if (!line) return false;
    const reason = (line.lineNote || "").trim();
    if (!reason) {
      actionError.value = "Escolha o motivo da diferença antes de devolver o item.";
      useSonner.error(actionError.value);
      return false;
    }
    const response = await runBackendAction(
      () =>
        api.rejectReceipt({
          mode: receiptMode.value,
          supplierRef: receiptSupplierRef.value,
          invoiceAccessKey: invoiceStatus.value.accessKey,
          note: reason,
          lines: [line],
          partial: true,
        }),
      { receipt: false },
    );
    if (!response) return false;
    receiptLines.value = receiptLines.value.filter((item) => item.id !== lineId);
    return true;
  }

  /** Fecha o aviso de sucesso — o proximo recebimento comeca da tela limpa. */
  function dismissReceiptOutcome() {
    receiptOutcome.value = null;
  }

  // ── Contagem de insumos (auditoria de estoque, gestor/dono) ──────────────

  const countBoardItems = computed<CountItem[]>(() => {
    if (countLoaded.value) return countItems.value;
    // Modo demonstração (sem backend): a lista dos insumos serve de amostra,
    // mas nada se lança — confirmar exige backend.
    if (readonlyFallback.value) {
      return materials.value.map((material) => ({
        sku: material.sku,
        name: material.name,
        unit: material.unit,
        category: material.category,
        isActive: material.isActive,
        systemQty: material.stockOnHand,
      }));
    }
    return [];
  });

  const countBoardRows = computed(() => countRows(countBoardItems.value, countInputs.value, countReasons.value));

  const countFilteredRows = computed(() => {
    const term = query.value.trim().toLowerCase();
    if (!term) return countBoardRows.value;
    return countBoardRows.value.filter(
      (row) =>
        row.item.name.toLowerCase().includes(term) ||
        row.item.sku.toLowerCase().includes(term) ||
        row.item.category.toLowerCase().includes(term),
    );
  });

  const countDivergentRows = computed(() => countBoardRows.value.filter((row) => row.divergent));
  const countTotals = computed(() => countSummary(countBoardRows.value));
  const countReady = computed(() => backendReady.value && !countForbidden.value && countTotals.value.ready);

  async function loadCount() {
    if (countPending.value) return;
    countPending.value = true;
    try {
      const response = await api.fetchCount();
      countItems.value = response.count.items.map((item) => ({ ...item }));
      countLoaded.value = true;
      countForbidden.value = false;
    } catch (err) {
      countForbidden.value = httpError(err).status === 403;
    } finally {
      countPending.value = false;
    }
  }

  watch(
    [view, backendReady],
    ([currentView, ready]) => {
      if (currentView === "count" && ready && !countLoaded.value) {
        void loadCount();
      }
    },
    { immediate: true },
  );

  function setCountInput(sku: string, value: string) {
    countConfirmedAt.value = null;
    countInputs.value = { ...countInputs.value, [sku]: value };
  }

  function setCountReason(sku: string, value: string) {
    countReasons.value = { ...countReasons.value, [sku]: value };
  }

  function resetCount() {
    countInputs.value = {};
    countReasons.value = {};
  }

  async function confirmCount(): Promise<boolean> {
    if (!countReady.value || actionPending.value) return false;
    if (!requireBackend("lançar os ajustes da contagem")) return false;
    actionPending.value = true;
    actionError.value = "";
    try {
      const response = await api.confirmCount(countConfirmPayload(countBoardRows.value));
      if (response.count) {
        countItems.value = response.count.items.map((item) => ({ ...item }));
        countLoaded.value = true;
      }
      const message = response.message ?? "";
      countExpiredNotice.value =
        response.hasExpired && message
          ? { id: `count-expired-${Date.now()}`, text: message, toReceive: Boolean(response.expiredToReceive) }
          : null;
      countTaken.value = response.taken ?? [];
      if (message && !countExpiredNotice.value) useSonner.success(message);
      resetCount();
      countConfirmedAt.value = todayStamp();
      // O board também muda de figura: o estoque disponível acompanha o ajuste.
      await refresh();
      return true;
    } catch (err) {
      const message = httpErrorMessage(err, "Falha na ação. Tente de novo.");
      actionError.value = message;
      useSonner.error(message);
      return false;
    } finally {
      actionPending.value = false;
    }
  }

  function purchaseRequestStatus(sku: string): PurchaseRequestStatus {
    return purchaseRequestStatuses.value[sku] ?? "review";
  }

  async function sendPurchaseRequest(sku: string) {
    const status = purchaseRequestStatus(sku);
    if (status === "sent") return;
    if (!requireBackend("enviar o pedido ao fornecedor")) return;
    const row = reorderRows.value.find((item) => item.material.sku === sku);
    const supplier = row?.supplier ?? null;
    if (!row || !supplier) return;

    let reviewed = false;
    if (!supplier.sendDirectly) {
      const estimated = row.estimatedCostQ == null ? "sem custo estimado" : formatMoney(row.estimatedCostQ);
      reviewed = await confirm({
        title: `Revisar pedido de ${row.material.name}?`,
        description:
          `${supplier.displayName}: ${purchaseSuggestionLabel(row.material, row.suggestedQty)}, ` +
          `${estimated}. Confirme para enviar ao fornecedor agora.`,
        confirmLabel: "Enviar ao fornecedor",
        cancelLabel: "Continuar revisando",
      });
      if (!reviewed) return;
    }
    await runBackendAction(() => api.sendRequest({ materialSku: sku, reviewed }));
  }

  // O recebimento do insumo já fecha o pedido sozinho. Cancelar é para o pedido
  // que não vai chegar: libera o insumo para pedir de novo, sem avisar o fornecedor.
  async function cancelPurchaseRequest(sku: string, materialName: string) {
    if (purchaseRequestStatus(sku) !== "sent") return;
    if (!requireBackend("cancelar o pedido")) return;
    const confirmed = await confirm({
      title: `Cancelar o pedido de ${materialName}?`,
      description:
        "O fornecedor não é avisado por aqui: combine com ele. O insumo volta a poder ser pedido.",
      confirmLabel: "Cancelar pedido",
      cancelLabel: "Manter pedido",
    });
    if (!confirmed) return;
    await runBackendAction(() => api.cancelRequest({ materialSku: sku }));
  }

  async function setPreferredCost(costId: string) {
    const target = costs.value.find((cost) => cost.id === costId);
    if (!target) return;
    if (!requireBackend("definir o custo padrão")) return;
    await runBackendAction(() =>
      api.upsertCost({
        materialSku: target.materialSku,
        supplierRef: target.supplierRef,
        conversionId: target.conversionId,
        costInput: centsInput(target.costQ),
        makePreferred: true,
      }),
    );
  }

  async function saveQuote(makePreferred = false) {
    const costQ = parseMoneyInput(noteCostInput.value);
    if (!noteMaterial.value || !noteSupplier.value || costQ <= 0 || !costOriginReady(noteOrigin.value)) return;
    if (!requireBackend("salvar o custo")) return;
    const ok = await runBackendAction(() =>
      api.upsertCost({
        materialSku: noteMaterialSku.value,
        supplierRef: noteSupplierRef.value,
        conversionId: noteConversionId.value || null,
        costInput: noteCostInput.value,
        makePreferred,
        origin: noteOrigin.value,
      }),
    );
    if (ok) {
      selectedMaterialSku.value = noteMaterialSku.value;
      selectedSupplierRef.value = noteSupplierRef.value;
    }
  }

  // ── Cadastro da Base (criar, editar e duplicar) ──────────────────────────
  // O painel é dono do formulário; aqui mora o fetch e o que a projeção faz
  // depois. O estado do painel é da sessão, como o resto do Compras.
  const materialForm = useState<{ open: boolean; mode: PurchaseFormMode; sku: string; mutationKey: string }>(
    "purchase-material-form",
    () => ({ open: false, mode: "create", sku: "", mutationKey: newMutationKey() }),
  );
  const supplierForm = useState<{ open: boolean; mode: PurchaseFormMode; ref: string; mutationKey: string }>(
    "purchase-supplier-form",
    () => ({ open: false, mode: "create", ref: "", mutationKey: newMutationKey() }),
  );

  // Na base de trabalho E na página: editar um arquivado (aberto pelo filtro
  // "Arquivados") precisa do cadastro dele, que não está entre os ativos.
  const materialFormSource = computed(() =>
    materialBySku(materialForm.value.sku, materials.value, materialList.value.items),
  );
  const supplierFormSource = computed(() => findSupplier(supplierForm.value.ref));
  const materialCategories = computed(() =>
    [...new Set(enrichedMaterials.value.map((material) => material.category).filter(Boolean))].sort((a, b) =>
      a.localeCompare(b, "pt-BR"),
    ),
  );
  const materialFormConversions = computed(() =>
    conversions.value.filter((row) => row.materialSku === materialForm.value.sku),
  );
  const materialFormCosts = computed(() => costs.value.filter((row) => row.materialSku === materialForm.value.sku));

  function openMaterialCreate() {
    materialForm.value = { open: true, mode: "create", sku: "", mutationKey: newMutationKey() };
  }
  function openMaterialEdit(sku: string) {
    materialForm.value = { open: true, mode: "edit", sku, mutationKey: newMutationKey() };
  }
  function openMaterialDuplicate(sku: string) {
    materialForm.value = { open: true, mode: "duplicate", sku, mutationKey: newMutationKey() };
  }
  function closeMaterialForm() {
    materialForm.value = { ...materialForm.value, open: false };
  }
  function openSupplierCreate() {
    supplierForm.value = { open: true, mode: "create", ref: "", mutationKey: newMutationKey() };
  }
  function openSupplierEdit(ref: string) {
    supplierForm.value = { open: true, mode: "edit", ref, mutationKey: newMutationKey() };
  }
  function openSupplierDuplicate(ref: string) {
    supplierForm.value = { open: true, mode: "duplicate", ref, mutationKey: newMutationKey() };
  }
  function closeSupplierForm() {
    supplierForm.value = { ...supplierForm.value, open: false };
  }

  async function saveMaterial(payload: Record<string, unknown>): Promise<string | null> {
    const mode = materialForm.value.mode;
    const sku = materialForm.value.sku;
    const mutationKey = materialForm.value.mutationKey;
    const response = await runBackendAction(
      () => {
        if (mode === "create") return api.createMaterial(payload as unknown as PurchaseMaterialUpsertPayload, mutationKey);
        if (mode === "duplicate") return api.duplicateMaterial(sku, payload as unknown as PurchaseMaterialDuplicatePayload, mutationKey);
        return api.updateMaterial(sku, payload as unknown as PurchaseMaterialPatchPayload);
      },
      {
        onDefinitiveFailure: () => {
          materialForm.value = { ...materialForm.value, mutationKey: newMutationKey() };
        },
      },
    );
    if (!response) return null;
    const savedSku = mode === "edit" ? sku : response.resource?.ref || String((payload as { sku?: string }).sku ?? sku);
    selectedMaterialSku.value = savedSku;
    closeMaterialForm();
    return savedSku;
  }

  async function saveSupplier(payload: Record<string, unknown>): Promise<string | null> {
    const mode = supplierForm.value.mode;
    const ref = supplierForm.value.ref;
    const mutationKey = supplierForm.value.mutationKey;
    const response = await runBackendAction(
      () => {
        if (mode === "create") return api.createSupplier(payload as unknown as PurchaseSupplierUpsertPayload, mutationKey);
        if (mode === "duplicate") return api.duplicateSupplier(ref, payload as unknown as PurchaseSupplierDuplicatePayload, mutationKey);
        return api.updateSupplier(ref, payload as unknown as PurchaseSupplierPatchPayload);
      },
      {
        onDefinitiveFailure: () => {
          supplierForm.value = { ...supplierForm.value, mutationKey: newMutationKey() };
        },
      },
    );
    if (!response) return null;
    const savedRef = mode === "edit" ? ref : response.resource?.ref || String((payload as { ref?: string }).ref ?? "").trim();
    if (savedRef) selectedSupplierRef.value = savedRef;
    closeSupplierForm();
    return savedRef;
  }

  async function saveMaterialConversion(payload: PurchaseConversionUpsertPayload & { conversionId: string | null }) {
    const materialSku = materialForm.value.sku || selectedMaterialSku.value;
    if (!materialSku) return false;
    const response = await runBackendAction(() =>
      payload.conversionId
        ? api.updateConversion(payload.conversionId, {
            label: payload.label,
            factor: payload.factor,
            kind: payload.kind,
            supplierRef: payload.supplierRef,
            isActive: payload.isActive,
          })
        : api.declareConversion({
            materialSku,
            supplierRef: payload.supplierRef ?? "",
            label: payload.label,
            factor: payload.factor,
            kind: payload.kind,
          }),
    );
    return Boolean(response);
  }

  async function saveMaterialCost(payload: {
    supplierRef: string;
    conversionId: string | null;
    costInput: string;
    makePreferred: boolean;
    origin?: CostOriginDraft;
  }) {
    const materialSku = materialForm.value.sku || selectedMaterialSku.value;
    if (!materialSku) return false;
    const response = await runBackendAction(() => api.upsertCost({ materialSku, ...payload }));
    return Boolean(response);
  }

  async function saveSupplierContact(payload: PurchaseContactUpsertPayload & { contactId: string | null }) {
    const ref = supplierForm.value.ref || selectedSupplierRef.value;
    const body: PurchaseContactUpsertPayload = {
      name: payload.name,
      role: payload.role,
      email: payload.email,
      phone: payload.phone,
      notes: payload.notes,
      isPrimary: payload.isPrimary,
      isActive: payload.isActive,
    };
    const response = await runBackendAction(
      () =>
        payload.contactId
          ? api.updateContact(payload.contactId, body)
          : ref
            ? api.createSupplierContact(ref, body, supplierForm.value.mutationKey)
            : Promise.reject(new Error("Sem fornecedor para o contato.")),
      {
        onDefinitiveFailure: () => {
          supplierForm.value = { ...supplierForm.value, mutationKey: newMutationKey() };
        },
      },
    );
    if (response && !payload.contactId) {
      supplierForm.value = { ...supplierForm.value, mutationKey: newMutationKey() };
    }
    return Boolean(response);
  }

  return {
    view,
    baseView,
    query,
    materialFilters,
    supplierFilters,
    selectedMaterialSku,
    selectedSupplierRef,
    noteMaterialSku,
    noteSupplierRef,
    noteConversionId,
    noteCostInput,
    noteOrigin,
    materials,
    suppliers,
    materialList,
    supplierList,
    conversions,
    costs,
    enrichedMaterials,
    filteredMaterials,
    findMaterial,
    findSupplier,
    selectedMaterial,
    selectedSupplier,
    selectedCostRows,
    noteMaterial,
    noteSupplier,
    availableNoteConversions,
    selectedNoteConversion,
    notePreview,
    metrics,
    integrityQueue,
    reorderRows,
    reorderBlockers,
    costGridErrors,
    minimumGridErrors,
    canUndoCost,
    canUndoMinimum,
    undoCost,
    undoMinimum,
    pasteCost,
    pasteMinimum,
    batchSupplierRef,
    batchOrigin,
    batchInputs,
    batchConversionIds,
    batchOnlyMissing,
    batchQuery,
    batchLineErrors,
    batchKeptDefault,
    batchRows,
    batchFilledCount,
    batchReady,
    batchConversionsFor,
    setBatchInput,
    setBatchConversion,
    clearCostBatch,
    saveCostBatch,
    minStockInputs,
    minStockLineErrors,
    minStockFilledCount,
    setMinStockInput,
    setSale,
    setOpening,
    clearMinStock,
    saveMinStock,
    supplierSummaries,
    projection,
    receiptMode,
    invoiceInput,
    receiptSupplierRef,
    receiptNote,
    receiptLines,
    receiptOutcome,
    receiptIsBlank,
    receiptFirstBlocker,
    dismissReceiptOutcome,
    receiptSupplier,
    invoiceStatus,
    receiptLinePreviews,
    receiptRows,
    receiptException,
    receiptMatchedIds,
    receiptVolumesStep,
    receiptVolumesCounted,
    receiptInvoiceVolumes,
    setReceiptVolumesCounted,
    receiptBlockers,
    receiptWatchWarnings,
    receiptPendingLines,
    receiptTotalPending,
    receiptDocumentBlockers,
    receiptSupplierBlockers,
    receiptConference,
    receiptTotalCostQ,
    receiptHasRejectionReason,
    receiptReady,
    receiptPreferredCostChanges,
    receiptPriceCheck,
    setReceiptPreferredCost,
    receiptCostQuestions,
    confirmReceiptCosts,
    purchaseRequestStatuses,
    pending,
    error,
    refresh,
    backendReady,
    backendErrorStatus,
    readonlyFallback,
    backendBlockTitle,
    backendBlockMessage,
    actionPending,
    actionError,
    selectMaterial,
    selectSupplier,
    receiptConversionsFor,
    setReceiptMode,
    setReceiptSupplier,
    setReceiptLineMaterial,
    acceptReceiptLineSuggestion,
    acceptReceiptLineConversion,
    acceptReceiptLineInvoiceAxes,
    declareReceiptLineConversion,
    updateReceiptLine,
    addReceiptLine,
    removeReceiptLine,
    readInvoice,
    confirmReceipt,
    rejectReceipt,
    rejectReceiptLine,
    receiptHistory,
    countBoardRows,
    countFilteredRows,
    countDivergentRows,
    countTotals,
    countReady,
    countPending,
    countLoaded,
    countForbidden,
    countConfirmedAt,
    countExpiredNotice,
    countTaken,
    loadCount,
    setCountInput,
    setCountReason,
    resetCount,
    confirmCount,
    purchaseRequestStatus,
    sendPurchaseRequest,
    cancelPurchaseRequest,
    setPreferredCost,
    saveQuote,
    costPerReadingUnitQ,
    materialForm,
    supplierForm,
    materialFormSource,
    supplierFormSource,
    materialCategories,
    materialFormConversions,
    materialFormCosts,
    openMaterialCreate,
    openMaterialEdit,
    openMaterialDuplicate,
    closeMaterialForm,
    openSupplierCreate,
    openSupplierEdit,
    openSupplierDuplicate,
    closeSupplierForm,
    saveMaterial,
    saveSupplier,
    saveMaterialConversion,
    saveMaterialCost,
    saveSupplierContact,
  };
}
