export const PURCHASE_VIEWS = ["panel", "buy", "receive", "base", "count"] as const;
export const PURCHASE_BASE_VIEWS = ["materials", "suppliers", "costs"] as const;

export type PurchaseView = (typeof PURCHASE_VIEWS)[number];
export type PurchaseBaseView = (typeof PURCHASE_BASE_VIEWS)[number];
// `sent` = pedido em aberto, aguardando entrega. Fecha no recebimento do insumo
// ou no cancelamento, e o insumo volta a `review`.
export type PurchaseRequestStatus = "review" | "sent";
export type MaterialUnit = "kg" | "g" | "l" | "ml" | "un";
export type ConversionKind = "conventional" | "approximate";
export type MaterialTone = "ok" | "watch" | "urgent";
export type ReceiptMode = "invoice" | "manual";
export type ReceiptWarningTone = "ok" | "watch" | "block";
// De onde a NF tirou o fator. `invoice-tax-pair` e o par tributavel do proprio
// item (declaracao fiscal); `product-description` e a gramatura embutida no
// nome, sinal secundario. A tela diz qual foi — a procedencia e parte da
// informacao, nao enfeite.
export type ConversionSuggestionSource = "invoice-tax-pair" | "product-description";

export interface Material {
  sku: string;
  name: string;
  unit: MaterialUnit;
  shelfLifeDays: number | null;
  isActive: boolean;
  category: string;
  stockOnHand: number;
  dailyUse: number;
  minStock: number;
  /**
   * O mínimo foi DECLARADO pelo operador, ou derivado do consumo?
   *
   * Sem a distinção a tela exibe um número derivado como se fosse cadastrado, e
   * o operador que "confirma" o valor digitando o mesmo número CONGELA um
   * mínimo que era para acompanhar o consumo.
   */
  minStockDeclared?: boolean;
  recipes: string[];
  leadTimeDays?: number;
  replenishAtDays?: number;
  suggestedQty?: number;
  /** Rendimento ponderado pelo consumo bruto de cada ficha; ausente sem perda medida. */
  weightedUsableFactor?: number | null;
  /** Inverso do rendimento para explicar a conta; não multiplica `suggestedQty`. */
  correctionFactor?: number | null;
  /** Parcela líquida equivalente da sugestão bruta. */
  suggestedNetQty?: number | null;
  // O saldo atravessou uma ponte aproximada e carrega o "≈" ate a tela
  // (ADR-024, R3). Vem do carimbo `converted_via.approximate` no Move.
  stockIsApproximate?: boolean;
  /** Selos do SKU, derivados no servidor — nunca guardados à parte. */
  roles?: SkuRoles;
  /** Preço de venda do mesmo SKU; `null` quando a casa não o vende. */
  salePriceQ?: number | null;
  /** O preço que "Permitir revenda" propõe; ausente sem custo conhecido. */
  saleSuggestion?: SaleSuggestion | null;
  /** "Quando aberto, vira": em que insumo a embalagem se abre na produção. */
  opensInto?: OpensInto | null;
  /** Conteúdo de uma embalagem em kg, pelo peso líquido declarado ("0.2"); vazio sem declaração. */
  netContentKg?: string;
  /**
   * Validade do lote da última entrega deste insumo ("2026-10-12"), só enquanto
   * não venceu. É o atalho "Mesma da última entrega" do recebimento.
   */
  lastDeliveryExpiry?: string;
  /** Códigos de barras conferidos deste insumo: o "Ler EAN" acha o item da caixa. */
  eans?: string[];
  revision?: string;
  /**
   * Solicitações abertas da Produção: o insumo faltou num lote e quem não opera
   * o Compras deixou o pedido aqui. Fecham quando o pedido sai ao fornecedor.
   */
  internalRequests?: InternalRequest[];
}

export interface InternalRequest {
  workOrderRef: string;
  product: string;
  quantity: number;
  unit: string;
  quantityDisplay: string;
  requestedByName: string;
  requestedAt: string;
  /** A frase pronta: "Diofer pediu às 14h05: falta 300 g para o lote de Brioche." */
  line: string;
}

export interface OpensInto {
  sku: string;
  name: string;
  unit: string;
  quantity: string;
  shelfLifeDays: number | null;
}

export interface PurchaseOpeningPayload {
  enabled: boolean;
  openedSku?: string;
  createOpened?: boolean;
  openedUnit?: string;
  quantity?: string;
  shelfLifeDays?: string;
}

/** custo × (1 + markup), para cima até o real inteiro — ver `shop/resale_markup.py`. */
export interface SaleSuggestion {
  priceQ: number;
  costQ: number;
  markupPct: number;
  /** Categoria cujo markup valeu; vazio = padrão da loja. */
  markupCategory: string;
}

/**
 * O que o SKU é: Comprável · Vendável · Produzido · Usado em receita.
 *
 * Um item comprado pode ser insumo E revenda — os dois cadastros têm o mesmo
 * SKU e o mesmo estoque. Vender é decisão explícita ("Permitir revenda").
 */
export interface SkuRoles {
  purchasable: boolean;
  sellable: boolean;
  produced: boolean;
  usedInRecipe: boolean;
}

export interface PurchaseSalePayload {
  enabled: boolean;
  priceInput?: string;
}

export interface SupplierContact {
  id: string;
  name: string;
  role: "sales" | "finance" | "quality" | "general";
  roleLabel: string;
  email: string;
  phone: string;
  isPrimary: boolean;
  isActive: boolean;
  notes: string;
}

export interface Supplier {
  ref: string;
  // A razao social — nome de contrato e de nota fiscal.
  name: string;
  tradeName: string;
  // Como a casa chama este fornecedor: fantasia, senao a razao social.
  displayName: string;
  document: string;
  // E-mail e telefone da central: os campos que o cadastro do Compras edita.
  email: string;
  phone: string;
  // O texto que a ficha mostra como central (e-mail ou telefone).
  contact: string;
  contacts: SupplierContact[];
  // Quem receberia o pedido de compra HOJE. Vazio = cai na central.
  orderContactName: string;
  leadTimeDays: number;
  reliabilityPercent: number;
  isActive: boolean;
  lastDeliveryAt: string;
  paymentTerm: string;
  /** Fornecedor de confiança pode pular a revisão humana do pedido. */
  sendDirectly: boolean;
  revision?: string;
  /** O pedido tem por onde sair (e-mail ou telefone). Ausente = sim. */
  canReceiveOrder?: boolean;
}

export interface MaterialConversion {
  id: string;
  materialSku: string;
  supplierRef: string | null;
  label: string;
  toBaseFactor: number;
  kind: ConversionKind;
  isActive: boolean;
}

export type CostOriginKind = "invoice" | "quote" | "typed";

/** De onde veio o preço de custo, e de quando ele é (#5972). */
export interface CostOrigin {
  kind: CostOriginKind;
  /** ISO; só ano e mês quando a nota não disse o dia. */
  date: string;
  invoiceKey?: string;
  /** Falso quando o custo mudou por outra porta: a origem é de outro preço. */
  matchesCost: boolean;
}

/** O que a pessoa declara ao lançar um custo à mão; vazio até ela escolher. */
export interface CostOriginDraft {
  kind: CostOriginKind | "";
  date: string;
}

export interface SupplierMaterialCost {
  id: string;
  materialSku: string;
  supplierRef: string;
  conversionId: string | null;
  costQ: number;
  isPreferred: boolean;
  updatedAt: string;
  origin?: CostOrigin | null;
}

/** Um item cuja entrada trocaria o custo preferencial do insumo (CMP-06). */
/** Um item que o servidor manda confirmar antes de gravar o custo. */
export interface ReceiptCostQuestion {
  lineId: string;
  name: string;
  /** Sai mais caro do que e vendido, ou e a primeira compra sem nota do insumo. */
  kind: "above_price" | "first_manual";
  message: string;
}

export interface ReceiptPreferredCostChange {
  lineId: string;
  materialName: string;
  /** A unidade de compra do custo preferencial: os dois valores falam nela. */
  unitLabel: string;
  currentQ: number;
  incomingQ: number;
  decision: "update" | "keep" | "";
}

/** O preço da entrada conferido contra o custo preferencial do fornecedor. */
export interface ReceiptPriceCheck {
  /** Itens que têm custo preferencial deste fornecedor para comparar. */
  compared: number;
  /** Desses, quantos chegaram pelo mesmo preço. */
  same: number;
}

export interface ReceiptHistoryEntry {
  sourceRef: string;
  mode: string;
  supplierRef: string;
  supplierName: string;
  lines: number;
  totalCostQ: number;
  operator: string;
  receivedAtDisplay: string;
  receivedAtTime?: string;
  receivedToday?: boolean;
}

export interface PurchaseProjection {
  materials: Material[] | PurchaseList<Material>;
  suppliers: Supplier[] | PurchaseList<Supplier>;
  conversions: MaterialConversion[];
  costs: SupplierMaterialCost[];
  purchaseRequestStatuses: Record<string, PurchaseRequestStatus>;
  activeReceipt: {
    mode: ReceiptMode;
    supplierRef: string;
    invoiceInput: string;
    note: string;
    lines: ReceiptLine[];
    /** Volumes que a nota declara no transporte; 0 quando não declara. */
    invoiceVolumes?: number;
    /** Volumes já contados desta NF, em qualquer dispositivo; `null` sem contagem. */
    volumesCounted?: number | null;
  };
  /** Entradas já registradas, a mais recente primeiro ("essa nota já entrou?"). */
  receiptHistory?: ReceiptHistoryEntry[];
  /** Na leitura paginada: TODOS os insumos ativos (a base de trabalho, fora da página). */
  activeMaterials?: Material[] | null;
  /** Na leitura paginada: TODOS os fornecedores ativos. */
  activeSuppliers?: Supplier[] | null;
}

export interface PurchaseList<T> {
  items: T[];
  total: number;
  has_next: boolean;
  page: number;
  page_size: number;
  query: string;
  order: string;
}

export interface PurchaseResponse {
  purchase: PurchaseProjection;
}

export interface MaterialIssue {
  key:
    | "missing-preferred"
    | "low-stock"
    | "approximate-cost"
    | "approximate-stock"
    | "inactive-material"
    | "no-conversion";
  label: string;
  tone: MaterialTone;
}

export interface EnrichedMaterial extends Material {
  coverageDays: number;
  preferredCost: SupplierMaterialCost | null;
  /** Custo preferencial na unidade de leitura (R$/kg do insumo em g). */
  preferredReadingCostQ: number | null;
  supplierCount: number;
  conversionCount: number;
  tone: MaterialTone;
  issues: MaterialIssue[];
}

/**
 * Uma linha da fila de compra: o insumo, de quem comprar e quanto.
 *
 * `suggestedQty` é a resposta do SERVIDOR (`Material.suggestedQty`), não uma
 * conta refeita na tela — ver `reorderRows` em `presentation/purchase.ts`.
 */
export interface ReorderRow {
  material: EnrichedMaterial;
  supplier: Supplier | null;
  suggestedQty: number;
  estimatedCostQ: number | null;
}

/**
 * Por que a fila de compra está vazia — e o que fazer a respeito.
 *
 * "Nada a comprar" e "não dá para calcular o que comprar" parecem iguais na
 * tela e são opostos. Cada motivo carrega o número exato e o gesto que o
 * resolve; sem o gesto, a explicação vira desculpa.
 */
export interface ReorderBlocker {
  key: "no-materials" | "no-consumption" | "no-preferred-cost" | "stocked";
  headline: string;
  detail: string;
  count: number;
  action: { label: string; baseView: PurchaseBaseView } | null;
}

export interface SupplierCostRow {
  cost: SupplierMaterialCost;
  supplier: Supplier;
  conversion: MaterialConversion | null;
  pricedUnitLabel: string;
  readingCostQ: number;
  approximate: boolean;
  deltaQ: number;
  deltaPercent: number;
}

export interface QuotePreview {
  costQ: number;
  /** A unidade que o valor digitado paga: a embalagem, ou o kg/l/un sem embalagem. */
  pricedUnitLabel: string;
  readingUnitLabel: string;
  /** Custo na unidade de leitura (R$/kg do insumo em g), arredondado só aqui. */
  readingCostQ: number;
  approximate: boolean;
}

export interface ReceiptConversionSuggestion {
  label: string;
  // Texto, e nao numero: o fator volta ao servidor no gesto de declarar, e o
  // campo tem seis casas decimais. Passar por `number` perderia precisao de um
  // valor que multiplica estoque e dinheiro.
  factor: string;
  kind: ConversionKind;
  source: ConversionSuggestionSource;
  note: string;
}

export interface ReceiptLine {
  id: string;
  materialSku: string;
  suggestedMaterialSku?: string;
  suggestionScore?: number;
  // "gtin": o código de barras da nota casou com o item; "name": parecença do nome.
  suggestionSource?: "gtin" | "name" | "";
  conversionId: string | null;
  requiresConversion?: boolean;
  conversionSuggestion?: ReceiptConversionSuggestion | null;
  purchaseQty: number;
  // O recebedor editou a quantidade. A linha intocada pode ser reconvertida
  // pela nota quando o insumo escolhido muda de base (#2348).
  purchaseQtyEdited?: boolean;
  // A quantidade da NOTA na unidade da linha. `purchaseQty` e o que chegou; a
  // diferenca entre os dois e o que o recebimento por excecao cobra com motivo.
  invoicePurchaseQty?: number | null;
  costInput: string;
  expiryDate: string;
  // A validade veio do grupo `rastro` da NF-e, nao da mao do operador.
  expiryFromInvoice?: boolean;
  // Numero do lote do FORNECEDOR (`nLote`). E ele que um recall chama.
  invoiceLot?: string;
  // A OCORRENCIA do operador (avaria, falta, ressalva). Nasce vazia: o que a
  // nota diz mora nos campos `invoice*` abaixo.
  lineNote: string;
  // A emissao da nota desta linha: vira a data do preco no custo.
  invoiceIssuedAt?: string;
  /**
   * O que o operador decidiu quando o preço desta entrada difere do custo
   * preferencial do insumo neste fornecedor: "update" troca, "keep" mantém.
   * Sem diferença, fica vazio. Sem resposta, o servidor recusa a entrada.
   */
  preferredCost?: "update" | "keep" | "";
  // A pessoa respondeu que o custo esta certo. Vale para a conta que a pergunta mostrou:
  // mudou preco, quantidade, embalagem ou item, a pergunta volta.
  costConfirmed?: boolean;
  invoiceDescription?: string;
  invoiceQty?: number;
  invoiceUnit?: string;
  // Quanto vale UMA unidade da nota em cada unidade que a fisica alcanca (vem do
  // servidor). Vazio em embalagem ("CX"): ai quem diz e o cadastro.
  invoiceUnitFactors?: Record<string, string>;
  invoiceTaxQty?: number;
  invoiceTaxUnit?: string;
  // O que a nota cobra pelo item: produto, menos desconto, mais frete e impostos.
  invoiceTotal?: string;
  // As parcelas dele; vazio quando e so o preco do produto.
  invoiceCostParts?: ReceiptCostPart[];
  // A soma dos itens nao fecha com o total da nota: a linha pede o ok.
  invoiceCostUnreconciled?: boolean;
  // O frete e de quem recebe e nao esta na nota.
  invoiceFreightApart?: boolean;
  invoiceProductCode?: string;
  // GTIN da unidade (o que vai para a prateleira); o da caixa, quando a NF-e
  // traz os dois, em invoicePackageEan. Com NCM e CEST, alimentam a sugestao
  // de catalogo do produto de revenda no recebimento.
  invoiceEan?: string;
  invoicePackageEan?: string;
  /** O EAN que o recebedor leu na embalagem ("Ler EAN"); vira EAN do cadastro ao confirmar. */
  scannedEan?: string;
  invoiceNcm?: string;
  invoiceCest?: string;
  // Grupo ICMS do item na nota (CST ou CSOSN) e o valor de ST em centavos.
  // Voltam no confirmar: o servidor reconfere a nota contra o cadastro fiscal.
  invoiceIcmsCst?: string;
  invoiceIcmsCsosn?: string;
  invoiceStValueQ?: number;
  // A nota discorda do cadastro fiscal do produto (NCM, CEST, ICMS-ST). Aviso,
  // nunca correcao: o cadastro so muda quando alguem aceita no Admin.
  fiscalDivergences?: ReceiptFiscalDivergence[];
  checked: boolean;
}

/** Uma parcela do custo do item, em centavos (desconto e negativo). */
export interface ReceiptCostPart {
  kind: string;
  amountQ: number;
}

export interface ReceiptFiscalDivergence {
  // O produto contra o qual a nota foi conferida. Se a linha passa a apontar
  // para outro item, a divergencia deixa de ser dele e some da tela.
  sku: string;
  field: "ncm" | "cest" | "st";
  catalogValue: string;
  invoiceValue: string;
  message: string;
}

export interface ReceiptLineSuggestion {
  sku: string;
  name: string;
  scorePercent: number;
  /** O código de barras da nota é o mesmo do item — não é palpite pelo nome. */
  byBarcode: boolean;
}

export interface ReceiptLinePreview {
  line: ReceiptLine;
  material: Material;
  conversion: MaterialConversion | null;
  purchaseUnitLabel: string;
  baseQty: number;
  // A quantidade na unidade-base so e CONHECIDA quando a conversao esta
  // resolvida. Enquanto nao esta, `baseQty` e o produto por fator 1 — que e
  // justamente o numero errado do QA ("10 unidades" lidas como "10 kg"). A tela
  // le esta flag para nao imprimir um total que ninguem apurou ainda.
  baseQtyKnown: boolean;
  /** Custo na unidade de leitura: R$ 110 por 1200 g = R$ 91,67/kg, nunca R$ 0,09/g. */
  readingUnitLabel: string;
  readingCostQ: number;
  totalCostQ: number;
  approximate: boolean;
  suggestion: ReceiptLineSuggestion | null;
  // O que a nota diz, em uma linha — a ancora do card. Vazio quando a entrada
  // e manual (sem NF), e ai o card nao finge ter documento.
  invoiceSummary: string;
  // A frase do que fazer AGORA nesta linha. Uma so, a mais urgente.
  nextStep: string;
  // O gesto pendente ja esta escrito no card do proprio campo (insumo ou
  // embalagem), entao o aviso do topo da linha se cala para nao repetir.
  nextStepIsOnField: boolean;
  // EM QUE campo do card mora o gesto que falta. E o que permite a tela levar o
  // operador ate la em vez de so acusar a falta la embaixo, no rodape.
  nextStepField: ReceiptFieldAnchor | null;
  // Pereciveis nao entram no estoque sem validade — e a nota nem sempre a traz.
  needsExpiry: boolean;
  conversionSuggestion: ReceiptConversionSuggestion | null;
  // A nota traz os dois eixos e a linha ainda espera conversao: da para propor
  // "usar o que a NF diz" mesmo sem o fator calculado aqui.
  invoiceAxes: string;
  conversionDiverges: boolean;
  // O que a nota diz de diferente do cadastro fiscal do item desta linha.
  fiscalDivergences: ReceiptFiscalDivergence[];
  warnings: ReceiptWarning[];
}

export interface ReceiptWarning {
  key:
    | "missing-material"
    | "confirm-suggestion"
    | "confirm-conversion"
    | "diverging-conversion"
    | "fiscal-divergence"
    | "missing-conversion"
    | "missing-cost"
    | "unreconciled-invoice"
    | "missing-expiry"
    | "approximate-conversion"
    | "manual-source"
    | "invalid-qty"
    | "difference-reason";
  label: string;
  tone: ReceiptWarningTone;
}

/**
 * Em que pé está UM item da entrada — a cor da linha na lista, em uma palavra.
 *
 * Antes isto era um ternário no template somado a `preview.nextStep`,
 * `line.checked` e `conversionDiverges`: três lugares decidindo a mesma coisa,
 * e nenhum deles com nome. Um item tem UM estado, e a lista, o cabeçalho da
 * gaveta e a pendência do rodapé têm de dizer o mesmo.
 *
 * - `blocked` — falta algo que segura a entrada inteira (insumo, embalagem,
 *   quantidade, validade). É o que o operador tem de resolver.
 * - `checked` — o operador conferiu e assinou. Fecha o item.
 * - `attention` — nada trava, mas há o que olhar: a NF diverge da conversão, a
 *   conversão é estimada, o valor ainda não foi conferido.
 * - `matched` — bate com a nota (quantidade, valor e embalagem): entra pela
 *   contagem de volumes, sem o ok da linha.
 * - `ready` — está completo e ninguém marcou como conferido ainda.
 */
export type ReceiptLineStatus = "blocked" | "checked" | "matched" | "attention" | "ready";

/** Como o estado se apresenta: a palavra e o ícone. A cor mora na tela. */
export interface ReceiptLineStatusBadge {
  label: string;
  icon: string;
}

/**
 * UMA linha da lista de itens da entrada — a visão geral da nota.
 *
 * A tela do recebimento era uma pilha de formulários abertos: para saber o que
 * faltava numa nota de dez itens o operador rolava dez cards. A lista responde
 * "como está a entrada?" de uma olhada, e a edição de cada item acontece na
 * gaveta. Tudo aqui já vem pronto para desenhar — a linha não calcula nada.
 */
export interface ReceiptLineRow {
  id: string;
  /** O nome do item, o MESMO que a gaveta e a pendência dizem. */
  label: string;
  /** O que já está apurado ("4 × saco 25 kg = 100 kg · R$ 730,00"), ou o que a nota diz. */
  digest: string;
  status: ReceiptLineStatus;
  statusLabel: string;
  statusIcon: string;
  /** O gesto que falta neste item. Vazio quando não falta nada. */
  nextStep: string;
  /** A ocorrência anotada pelo operador (avaria, falta, ressalva). */
  note: string;
  /** O dinheiro da linha, já formatado. O da NOTA enquanto ninguém digitou o valor. */
  total: string;
}

/**
 * Onde, dentro do card da linha, mora o gesto que falta.
 *
 * A ancora e o endereco do campo na TELA — o painel de pendencias e o botao de
 * confirmar usam isto para rolar ate o campo e focar nele. Sem ela o aviso sabe
 * o QUE falta e nao sabe ONDE, que era o buraco: "informe a validade" no rodape
 * de uma nota de dez itens nao diz em qual item.
 */
export type ReceiptFieldAnchor = "material" | "conversion" | "package" | "qty" | "reason" | "expiry" | "check";

/** Onde mora um gesto que nao esta dentro de nenhuma linha. */
export type ReceiptDocumentAnchor = "invoice" | "supplier" | "volumes";

/** Uma pendencia da entrada, com nome do item e endereco do campo. */
export interface ReceiptPendingItem {
  id: string;
  label: string;
  step: string;
  field: ReceiptFieldAnchor;
  tone: ReceiptWarningTone;
}

/**
 * O PRIMEIRO gesto que falta para confirmar — o que o botao responde.
 *
 * Confirmar com pendencia deixou de ser um botao morto: ele responde com esta
 * pendencia, e a tela leva o operador ate ela.
 */
export interface ReceiptBlocker {
  scope: "document" | "supplier" | "volumes" | "line";
  /** O gesto, em uma frase: "Informe a validade". */
  step: string;
  /** De que item se trata. Vazio quando a pendencia nao e de uma linha. */
  label: string;
  lineId: string;
  field: ReceiptFieldAnchor | null;
  anchor: ReceiptDocumentAnchor | null;
}

/**
 * O que ENTROU (ou voltou), guardado antes de o rascunho zerar.
 *
 * Confirmar limpa o rascunho — e um rascunho vazio nao sabe dizer o que acabou
 * de acontecer. O resumo e capturado antes da limpeza para o aviso de sucesso
 * ter o que mostrar: quantos itens, quanto, de quem.
 */
export interface ReceiptOutcome {
  kind: "confirmed" | "rejected";
  at: string;
  mode: ReceiptMode;
  lineCount: number;
  totalCostQ: number;
  supplierName: string;
}

export interface InvoiceProbe {
  raw: string;
  accessKey: string | null;
  valid: boolean;
}

export interface PurchaseScanInvoicePayload {
  qrPayload: string;
}

export interface PurchaseReceiptConfirmPayload {
  mode: ReceiptMode;
  supplierRef: string;
  invoiceAccessKey: string | null;
  note: string;
  lines: ReceiptLine[];
  /** Volumes que a nota declara (eco do rascunho). */
  invoiceVolumes?: number;
  /** O ato físico: quantos volumes o recebedor contou na doca. */
  volumes?: { counted: number };
}

export type PurchaseReceiptRejectPayload = PurchaseReceiptConfirmPayload & {
  /** "Devolver só este item": devolução de UMA linha, o rascunho segue com as outras. */
  partial?: boolean;
};

export interface PurchaseRequestActionPayload {
  materialSku: string;
}

export interface PurchaseRequestSendPayload extends PurchaseRequestActionPayload {
  /** Confirma que uma pessoa reviu este pedido antes do envio. */
  reviewed: boolean;
}

export interface PurchaseConversionDeclarePayload {
  materialSku: string;
  supplierRef: string;
  label?: string;
  factor?: string;
  kind?: ConversionKind;
  // Alternativa a label+factor: manda o PAR da nota e o servidor deriva. A
  // fisica mora no Python; uma copia aqui seria a segunda tabela de conversao
  // que a ADR-024 existe para impedir.
  invoiceQty?: number;
  invoiceUnit?: string;
  invoiceTaxQty?: number;
  invoiceTaxUnit?: string;
  invoiceDescription?: string;
}

export interface PurchaseCostUpsertPayload {
  materialSku: string;
  supplierRef: string;
  conversionId: string | null;
  costInput: string;
  makePreferred: boolean;
  /** Ausente só ao trocar o padrão, que reenvia o mesmo preço. */
  origin?: CostOriginDraft;
}

/** Uma linha da tabela de preços do fornecedor. */
export interface PurchaseCostBatchLine {
  materialSku: string;
  costInput: string;
  conversionId: string | null;
}

export interface PurchaseCostBatchPayload {
  supplierRef: string;
  makePreferred: boolean;
  origin: CostOriginDraft;
  costs: PurchaseCostBatchLine[];
}

/**
 * Estoque mínimo declarado por insumo.
 *
 * Sem consumo medido o alvo de reposição é zero e o insumo nunca é sugerido —
 * declarar o mínimo é o que o traz de volta para o Compras. Valor vazio ou zero
 * apaga a declaração.
 */
export interface PurchaseMinStockPayload {
  minimums: { materialSku: string; minStock: string }[];
}

/**
 * Erro de UMA linha do lote, como o servidor devolve em `error.lines`.
 *
 * O dialeto `errors` da casa fala por campo; um lote erra por linha, e a linha
 * não cabe ali sem torcer o contrato.
 */
export interface PurchaseCostBatchLineError {
  index: number;
  materialSku: string;
  field: string;
  detail: string;
}

export interface PurchaseKeptDefault {
  materialSku: string;
  supplierRef: string;
}

export interface PurchaseActionResponse {
  ok?: boolean;
  outcome?: "applied" | "not_applied" | "unknown";
  detail?: string;
  purchase?: PurchaseProjection;
  message?: string;
  /** Só o lote de custos: insumos cujo padrão continuou em outro fornecedor. */
  keptDefault?: PurchaseKeptDefault[];
  /** Registro criado pela ação. Evita procurar por nome numa projeção com homônimos. */
  resource?: { kind: "material" | "supplier"; ref: string };
  // Só a rota de declarar conversão devolve: é por ele que a linha que estava
  // travada seleciona a conversão recém-criada, sem procurar por rótulo.
  conversionId?: string;
}

export interface CountItem {
  sku: string;
  name: string;
  unit: MaterialUnit;
  category: string;
  isActive: boolean;
  systemQty: number;
}

export interface PurchaseCountProjection {
  items: CountItem[];
}

export interface PurchaseCountResponse {
  count: PurchaseCountProjection;
}

export interface CountLinePayload {
  materialSku: string;
  countedQty: number;
  reason: string;
}

export interface PurchaseCountConfirmPayload {
  counts: CountLinePayload[];
}

export interface PurchaseCountActionResponse {
  ok: boolean;
  count?: PurchaseCountProjection;
  message?: string;
  /** Sobrou saldo em lote vencido: a mensagem diz de quê, e a tela a segura. */
  hasExpired?: boolean;
  /** Entre o vencido há insumo comprado, que se acerta em Receber (o feito aqui, não). */
  expiredToReceive?: boolean;
  /** O que a falta baixou, um texto por insumo: quanto saiu e de qual saldo. */
  taken?: string[];
}

export interface CountRow {
  item: CountItem;
  input: string;
  reason: string;
  counted: number | null;
  diff: number;
  divergent: boolean;
  missingReason: boolean;
}

export interface CountSummary {
  filled: number;
  divergent: number;
  missingReason: number;
  ready: boolean;
}

/**
 * A nota × o que chegou, numa linha que veio de nota. `difference` é chegou
 * menos nota, na unidade da linha: negativo é falta.
 */
export interface ReceiptLineDifference {
  invoiceQty: number;
  arrivedQty: number;
  difference: number;
}

/** Um atalho de validade: um toque grava a data e passa para o próximo. */
export interface ReceiptExpiryShortcut {
  key: "last" | "typical";
  label: string;
  date: string;
  /** "12/10 · seg": a data por extenso curto, com o dia da semana. */
  caption: string;
}

/**
 * A conferência por exceção da entrada, pronta para desenhar.
 *
 * O que bate com a nota entra com UM ato físico (contar os volumes); o que não
 * bate pede atenção item a item; a validade de perecível é pedida sempre, uma
 * linha por vez.
 */
export interface ReceiptExceptionView {
  /** Existe o atalho? Só com nota e com um número de volumes para conferir. */
  available: boolean;
  /** Quantos volumes devem estar na doca, dado o que chegou. */
  expectedVolumes: number | null;
  /** O que o recebedor declarou ter contado; `null` antes de contar. */
  countedVolumes: number | null;
  countOk: boolean;
  /** As linhas que batem com a nota (entram pela contagem). */
  matched: ReceiptLinePreview[];
  /** As linhas que não batem: cada uma pede o seu ok. */
  exceptions: ReceiptLinePreview[];
  /** Os perecíveis da entrada, na ordem da nota. */
  perishables: ReceiptLinePreview[];
  /** Quantos perecíveis já têm validade. */
  expiryDone: number;
  /** O próximo perecível sem validade; `null` quando não falta nenhum. */
  nextExpiry: ReceiptLinePreview | null;
  /** O passo da vez: contar, validade, resolver exceção, ou pronto. */
  step: "count" | "expiry" | "exceptions" | "done";
}

/**
 * A contagem do cabeçalho "Itens da entrada", dita sem mentir.
 *
 * `ready` só conta o item que entra se o operador confirmar agora: assinado
 * (ok da linha ou contagem de volumes que fechou) E sem nada que bloqueie,
 * validade inclusa. Bater com a nota não é estar pronto.
 */
export interface ReceiptConferenceTally {
  total: number;
  ready: number;
  /** Perecíveis ainda sem validade. */
  missingExpiry: number;
  label: string;
}

// ── Cadastro da Base (criar, editar e duplicar) ─────────────────────────────
// O Compras já operava; o cadastro morava no Admin. Estes contratos são os do
// casco de cadastro da suíte (OperatorFormShell), com o que a tela é dona do
// payload; o servidor valida e devolve a projeção inteira.

export interface PurchaseMaterialUpsertPayload {
  sku: string;
  name: string;
  unit: MaterialUnit;
  shelfLifeDays: number | null;
  isActive: boolean;
  category: string;
}

/** Editar não muda o SKU: renomear identificador é gesto do Admin. */
export type PurchaseMaterialPatchPayload = Partial<Omit<PurchaseMaterialUpsertPayload, "sku">> & {
  expectedRevision?: string;
};

export interface PurchaseMaterialDuplicatePayload {
  sku: string;
  name: string;
  expectedRevision?: string;
}

export interface PurchaseSupplierUpsertPayload {
  ref: string;
  name: string;
  tradeName: string;
  document: string;
  email: string;
  phone: string;
  isActive: boolean;
  leadTimeDays: number;
  paymentTerm: string;
  sendDirectly: boolean;
}

/** Editar não muda a referência: renomear identificador é gesto do Admin. */
export type PurchaseSupplierPatchPayload = Partial<Omit<PurchaseSupplierUpsertPayload, "ref">> & {
  expectedRevision?: string;
};

export interface PurchaseSupplierDuplicatePayload {
  ref: string;
  name: string;
  expectedRevision?: string;
}

export interface PurchaseContactUpsertPayload {
  name: string;
  role: SupplierContact["role"];
  email: string;
  phone: string;
  notes: string;
  isPrimary: boolean;
  isActive: boolean;
}

export type PurchaseContactPatchPayload = Partial<PurchaseContactUpsertPayload>;

export interface PurchaseConversionUpsertPayload {
  label: string;
  factor: string;
  kind: ConversionKind;
  supplierRef: string | null;
  isActive: boolean;
}

export type PurchaseConversionPatchPayload = Partial<PurchaseConversionUpsertPayload>;

/** O cadastro que o painel de edição está editando (ou o original da cópia). */
export type PurchaseFormMode = "create" | "edit" | "duplicate";

