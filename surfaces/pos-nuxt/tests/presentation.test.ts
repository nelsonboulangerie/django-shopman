import { describe, expect, it } from "vitest";

import type {
  Action,
  POSCartItem,
  POSCashRuntimeProjection,
  POSCheckoutContractProjection,
  POSCollectionProjection,
  POSPaymentCollectionProjection,
  POSPaymentMethodProjection,
  POSPaymentResultProjection,
  POSPaymentTenderDraft,
  POSProductProjection,
  POSTabProjection,
} from "../app/types/pos";
import { findAction, hasAction, resolveAffordance } from "../app/presentation/actions";
import {
  enterTargetProduct,
  filterProducts,
  normalizeSearchText,
  orderCollections,
  productFallbackIcon,
  productFallbackStyle,
} from "../app/presentation/catalog";
import { countOpenTabs, filterTabs, filterTabsByQuery, newlyReadyTabs, sanitizeTabRef, sortTabs, tabCardView } from "../app/presentation/tabBoard";
import { nextFreeNumericTabRef } from "../app/utils/posTabLifecycle";
import { clampPercent, clampQty, popDigit, pushDigit } from "../app/presentation/numpad";
import {
  cashNoteLabel,
  cashNotesQ,
  cashTenderSumQ,
  changeForShortfallQ,
  collectionsForFulfillment,
  injectableMethods,
  isPaymentCovered,
  machineTenderLines,
  methodLabel,
  nonCashExcessQ,
  paymentChangeQ,
  methodShortcuts,
  paymentIcon,
  paymentDeadlineLabel,
  paymentProofView,
  paymentRemainingQ,
  qrCodeSrc,
  splitBaseRemainingQ,
  splitDraftTender,
  splitHint,
  splitShareQ,
  tenderLineView,
  tenderSumQ,
} from "../app/presentation/payment";
import {
  amountEcho,
  amountInputError,
  amountToQ,
  canRegisterMovement,
  canRequestChange,
  canSubmitCashAmount,
  changeDenominations,
  changeRequestSummary,
  denominationCountTotalQ,
  formatAmountInput,
  formatOpenedAt,
  formatRequestedAt,
  movementLabel,
  movementReasons,
  parseAmountToQ,
  requiresOpenShiftForSale,
  sessionScreenState,
} from "../app/presentation/cash";
import type { ManagerAction } from "../../operator-kit/app/presentation/managerAuth";
import { MANAGER_ACTIONS, managerAuthReason, managerAuthTitle } from "../../operator-kit/app/presentation/managerAuth";
import {
  allowsExistingTab,
  allowsNewTab,
  buildMovePayload,
  filterTargets,
  freeSpotOptions,
  freezesPriceOnMove,
  linesToMove,
  moveLineId,
  moveTargetOptions,
  movingSummary,
  resolveDestination,
  transferCta,
} from "../app/presentation/moveLines";
import {
  allLinesFired,
  kitchenBoundSkus,
  kitchenHandoffNote,
  kitchenRoutedSkus,
  kitchenSurplusQty,
  fireBarView,
  inKitchenCount,
  readyCount,
  kitchenBadge,
  kitchenLineState,
  unfiredCount,
} from "../app/presentation/kitchen";
import { countUnits, pruneSelection, selectedItems, selectionView, toggleSelected } from "../app/presentation/selection";
import { cashLandedInDrawer, receiptFiscalHandoffLine, receiptItemFromCart, receiptLineTotalQ, receiptLines, receiptPaymentPending, receiptPayments, type PosReceiptSnapshot } from "../app/presentation/receipt";
import type { ActionAffordance } from "../app/presentation/actions";
import { formatBRL } from "../app/utils/posIntent";

function cartItem(overrides: Partial<POSCartItem> & { sku: string }): POSCartItem {
  return {
    line_id: `L-${overrides.sku}`,
    name: overrides.sku,
    price_q: 0,
    qty: 1,
    notes: "",
    ...overrides,
  };
}

function affordance(overrides: Partial<ActionAffordance> = {}): ActionAffordance {
  return {
    ref: "fire_tab",
    present: true,
    label: "Enviar itens",
    priority: "normal",
    enabled: true,
    reason: "",
    href: "",
    method: "POST",
    idempotency: "none",
    confirmation: {},
    ...overrides,
  };
}

function tender(method: string, amountQ: number): POSPaymentTenderDraft {
  return { method, amount_q: amountQ, collection: "terminal" };
}

const METHODS: POSPaymentMethodProjection[] = [
  { ref: "cash", label: "Dinheiro" },
  { ref: "pix", label: "Pix" },
  { ref: "card", label: "Cartão" },
  { ref: "mixed", label: "Misto" },
];

function action(overrides: Partial<Action> & { ref: string }): Action {
  return {
    kind: "mutation",
    label: "",
    priority: "secondary",
    enabled: true,
    reason: "",
    href: "",
    method: "POST",
    payload_schema: {},
    idempotency: "none",
    confirmation: {},
    ...overrides,
  };
}

function product(overrides: Partial<POSProductProjection> & { sku: string }): POSProductProjection {
  return {
    name: overrides.sku,
    // Com preço: produto sem preço não vende (a busca pula, o tile fica inerte).
    price_q: 100,
    price_display: "",
    collection_ref: "",
    collection_color: "",
    collection_icon: "",
    
    image_url: "",
    ...overrides,
  };
}

function tab(overrides: Partial<POSTabProjection> & { ref: string }): POSTabProjection {
  return {
    display_ref: overrides.ref,
    session_key: "",
    state: "empty",
    status_label: "",
    status_class: "",
    customer_name: "",
    customer_phone: "",
    item_count: 0,
    line_count: 0,
    total_display: "",
    last_touched_display: "",
    items_preview: "",
    ...overrides,
  };
}

describe("presentation/actions — Action → affordance", () => {
  const actions = [
    action({ ref: "open_tab", label: "Abrir", href: "/api/v1/backstage/pos/tabs/{tab_ref}/open/" }),
    action({ ref: "fire_tab", label: "Cozinha", enabled: false, reason: "Caixa fechado", priority: "primary" }),
  ];

  it("finds actions and reports presence", () => {
    expect(findAction(actions, "open_tab")?.label).toBe("Abrir");
    expect(findAction(actions, "missing")).toBeUndefined();
    expect(hasAction(actions, "fire_tab")).toBe(true);
    expect(hasAction(actions, "missing")).toBe(false);
  });

  it("substitutes path params into the concrete href", () => {
    const aff = resolveAffordance(actions, "open_tab", { params: { tab_ref: "00001007" } });
    expect(aff.present).toBe(true);
    expect(aff.enabled).toBe(true);
    expect(aff.href).toBe("/api/v1/backstage/pos/tabs/00001007/open/");
  });

  it("reflects enabled/reason verbatim from the projection (zero policy)", () => {
    const aff = resolveAffordance(actions, "fire_tab");
    expect(aff.enabled).toBe(false);
    expect(aff.reason).toBe("Caixa fechado");
    expect(aff.priority).toBe("primary");
  });

  it("returns an absent affordance with the fallback href when the action is missing", () => {
    const aff = resolveAffordance(actions, "close_sale", { fallbackHref: "/fallback/" });
    expect(aff.present).toBe(false);
    expect(aff.enabled).toBe(false);
    expect(aff.href).toBe("/fallback/");
    expect(aff.method).toBe("POST");
    // Ação ausente da projection não pode ler como "não precisa de trava de
    // replay": o fallback repete o default restritivo do backend.
    expect(aff.idempotency).toBe("required");
  });
});

describe("presentation/catalog — grid shaping", () => {
  const collections: POSCollectionProjection[] = [
    { ref: "doces", name: "Doces" },
    { ref: "paes", name: "Pães" },
    { ref: "bebidas", name: "Bebidas" },
  ];

  it("orders favourites first, then alphabetically (pt-BR)", () => {
    expect(orderCollections(collections, ["paes"]).map((c) => c.ref)).toEqual([
      "paes",
      "bebidas",
      "doces",
    ]);
  });

  it("filters by collection and query (name or sku)", () => {
    const products = [
      product({ sku: "PAO-FRANCES", name: "Pão Francês", collection_ref: "paes" }),
      product({ sku: "CROISSANT", name: "Croissant", collection_ref: "paes" }),
      product({ sku: "CAFE", name: "Café", collection_ref: "bebidas" }),
    ];
    expect(filterProducts(products, { collectionRef: "paes" }).map((p) => p.sku)).toEqual([
      "PAO-FRANCES",
      "CROISSANT",
    ]);
    expect(filterProducts(products, { query: "cafe" }).map((p) => p.sku)).toEqual(["CAFE"]);
    expect(filterProducts(products, { query: "croiss" }).map((p) => p.sku)).toEqual(["CROISSANT"]);
    expect(filterProducts(products, {}).length).toBe(3);
  });

  it("o leitor de código de barras acha o produto pelo GTIN", () => {
    // O leitor é um teclado: ele DIGITA os dígitos no campo de busca e manda
    // Enter. Sem o GTIN no índice, bipar o pote de geleia não achava nada.
    const products = [
      product({ sku: "PAO-FRANCES", name: "Pão Francês", collection_ref: "paes" }),
      product({
        sku: "STDALFOUR-GELEIA-FIGO-284",
        name: "Geleia de Figo St. Dalfour 284g",
        collection_ref: "mercearia",
        gtin: "0084380959042",
      }),
    ];

    expect(filterProducts(products, { query: "0084380959042" }).map((p) => p.sku)).toEqual([
      "STDALFOUR-GELEIA-FIGO-284",
    ]);
    // Código de barras casa INTEIRO: pedaço de código não vira produto errado.
    expect(filterProducts(products, { query: "008438" })).toEqual([]);
  });

  it("o produto bipado vem na frente do que só contém os dígitos no nome", () => {
    const products = [
      product({ sku: "VALE-084", name: "Vale 0084380959042", collection_ref: "doces" }),
      product({ sku: "GELEIA", name: "Geleia", collection_ref: "mercearia", gtin: "0084380959042" }),
    ];

    // O Enter que o leitor manda em seguida pega o PRIMEIRO da lista.
    expect(filterProducts(products, { query: "0084380959042" }).map((p) => p.sku)).toEqual([
      "GELEIA",
      "VALE-084",
    ]);
  });

  it("acha produto sem acento e prioriza início de palavra", () => {
    const products = [
      product({ sku: "TRUFA-PAPAIA", name: "Trufa de Papaia", collection_ref: "doces" }),
      product({ sku: "PAO-QUEIJO", name: "Pão de Queijo", collection_ref: "paes" }),
      product({ sku: "CAFE", name: "Café", collection_ref: "bebidas" }),
    ];
    // "pao" (sem acento) acha "Pão de Queijo"
    expect(filterProducts(products, { query: "pao" }).map((p) => p.sku)).toEqual(["PAO-QUEIJO"]);
    // "que" bate no início da palavra "Queijo"
    expect(filterProducts(products, { query: "que" }).map((p) => p.sku)).toEqual(["PAO-QUEIJO"]);
    // "pa": início de palavra ("Pão", "Papaia") vence quem só CONTÉM ("truPA" não existe,
    // mas "Trufa de Papaia" também tem palavra começando com "pa") — ambos aparecem,
    // com word-start primeiro na ordem original filtrada
    expect(filterProducts(products, { query: "pa" }).map((p) => p.sku)).toEqual([
      "TRUFA-PAPAIA",
      "PAO-QUEIJO",
    ]);
    // match só no MEIO da palavra vem depois do match em início de palavra
    const mixed = [
      product({ sku: "COMPADRE", name: "Compadre", collection_ref: "doces" }),
      product({ sku: "PAO-FORMA", name: "Pão de Forma", collection_ref: "paes" }),
    ];
    expect(filterProducts(mixed, { query: "pa" }).map((p) => p.sku)).toEqual([
      "PAO-FORMA",
      "COMPADRE",
    ]);
    expect(normalizeSearchText("Pão de Açúcar")).toBe("pao de acucar");
  });

  it("Enter na busca mira o primeiro resultado DISPONÍVEL (esgotado pula)", () => {
    const products = [
      product({ sku: "PAO-FRANCES", name: "Pão Francês", sold_out: true }),
      product({ sku: "PAO-QUEIJO", name: "Pão de Queijo" }),
      product({ sku: "PAO-FORMA", name: "Pão de Forma" }),
    ];
    // O primeiro da ordem está esgotado: Enter adiciona o próximo disponível.
    expect(enterTargetProduct(products, "pao")?.sku).toBe("PAO-QUEIJO");
    // Um único resultado disponível → é ele.
    expect(enterTargetProduct([product({ sku: "CAFE", name: "Café" })], "cafe")?.sku).toBe("CAFE");
    // Único resultado, mas esgotado → nada a adicionar.
    expect(enterTargetProduct([product({ sku: "CAFE", name: "Café", sold_out: true })], "cafe")).toBeNull();
    // Busca vazia não decide: Enter não adiciona o primeiro produto da grade.
    expect(enterTargetProduct(products, "")).toBeNull();
    expect(enterTargetProduct(products, "   ")).toBeNull();
    // Sem resultado algum → nada.
    expect(enterTargetProduct([], "xyz")).toBeNull();
    // Sem preço no catálogo não vende: Enter pula como pula o esgotado.
    expect(enterTargetProduct([product({ sku: "CAFE", name: "Café", price_q: 0 })], "cafe")).toBeNull();
  });

  it("o tile sem foto veste cor e ícone da coleção primária", () => {
    const p = product({
      sku: "BF",
      name: "Baguette",
      collection_ref: "rusticos",
      collection_color: "#B49B7F",
      collection_icon: "wheat",
    });
    // A cor sai como custom property; os tints (claro/escuro) são do CSS.
    expect(productFallbackStyle(p)).toEqual({ "--tile-color": "#B49B7F" });
    expect(productFallbackIcon(p)).toBe("lucide:wheat");
    // Sem configuração: nenhuma property (o CSS cai no par neutro) e ícone calmo.
    const bare = product({ sku: "Y", name: "" });
    expect(productFallbackStyle(bare)).toEqual({});
    expect(productFallbackIcon(bare)).toBe("lucide:package");
  });
});

describe("presentation/tabBoard — board shaping", () => {
  const tabs = [
    tab({ ref: "00001003", state: "empty", status_label: "Livre" }),
    tab({ ref: "00001001", state: "in_use", status_label: "Em uso", item_count: 2, total_display: "R$ 24,00", customer_name: "Ana" }),
    tab({ ref: "00001002", state: "in_use", status_label: "Em uso", item_count: 1, total_display: "R$ 8,00", fired: true }),
  ];

  it("sorts open tabs first, then numerically by display ref", () => {
    expect(sortTabs(tabs).map((t) => t.ref)).toEqual(["00001001", "00001002", "00001003"]);
  });

  it("a comanda pronta sobe para o topo e veste o selo (dono, 13/10/2026)", () => {
    const ready = tab({ ref: "00001009", session_key: "sk-9", state: "in_use", item_count: 1, fired: true, kitchen_ready: true });
    expect(sortTabs([...tabs, ready]).map((t) => t.ref)).toEqual(["00001009", "00001001", "00001002", "00001003"]);
    expect(tabCardView(ready)).toMatchObject({ kitchenReady: true, isUnpaid: true });
    expect(tabCardView(tabs[2]!).kitchenReady).toBe(false);
    // Comanda sem item não é "pronta" (o dado pode sobrar de uma comanda esvaziada).
    expect(tabCardView({ ...ready, item_count: 0 }).kitchenReady).toBe(false);
  });

  it("toca só o que FICOU pronto com a tela aberta, uma vez", () => {
    const a = tab({ ref: "1", session_key: "sk-a", state: "in_use", item_count: 1, kitchen_ready: true });
    const b = tab({ ref: "2", session_key: "sk-b", state: "in_use", item_count: 1 });
    // Primeira leitura: o que já estava pronto ao abrir não toca.
    const first = newlyReadyTabs(null, [a, b]);
    expect(first.fresh).toEqual([]);
    // A cozinha termina a B: toca a B.
    const second = newlyReadyTabs(first.ready, [a, { ...b, kitchen_ready: true }]);
    expect(second.fresh).toEqual(["sk-b"]);
    // A mesma leitura de novo (o poll, outro aviso): não toca outra vez.
    expect(newlyReadyTabs(second.ready, [a, { ...b, kitchen_ready: true }]).fresh).toEqual([]);
  });

  it("filters and counts the in-use tabs", () => {
    expect(filterTabs(tabs, "in_use").map((t) => t.ref)).toEqual(["00001001", "00001002"]);
    expect(filterTabs(tabs, "all").length).toBe(3);
    expect(countOpenTabs(tabs)).toBe(2);
  });

  it("builds the per-tab card view", () => {
    const open = tabCardView(tabs[1]!, "00001001");
    expect(open).toMatchObject({
      displayRef: "00001001",
      isInUse: true,
      isFree: false,
      isUnpaid: false,
      pendingKitchen: true,
      identity: "Ana",
      summary: "2 itens · R$ 24,00",
      selected: true,
    });

    const free = tabCardView(tabs[0]!);
    expect(free).toMatchObject({ isFree: true, pendingKitchen: false, summary: "", identity: "", selected: false });
    // "Livre" mora só no selo (dono, 13/10/2026): o corpo do cartão livre não o repete.

    const fired = tabCardView(tabs[2]!);
    expect(fired).toMatchObject({ isUnpaid: true, pendingKitchen: false, summary: "1 item · R$ 8,00" });
  });

  it("filtra os cards pelo que o operador digita (nome/ref, sem acento)", () => {
    expect(filterTabsByQuery(tabs, "ana").map((t) => t.ref)).toEqual(["00001001"]);
    expect(filterTabsByQuery(tabs, "Anã").map((t) => t.ref)).toEqual(["00001001"]);
    expect(filterTabsByQuery(tabs, "1002").map((t) => t.ref)).toEqual(["00001002"]);
    expect(filterTabsByQuery(tabs, "").length).toBe(3);
    expect(filterTabsByQuery(tabs, "zzz")).toEqual([]);
  });

  it("aponta a próxima comanda numérica livre, com o padding do contrato", () => {
    // 1001 e 1002 em uso; 1003 livre → a próxima livre é a 1003.
    expect(nextFreeNumericTabRef(tabs, 8)).toBe("00001003");
    // Todas em uso → a seguinte à maior (nova).
    const allBusy = tabs.map((t) => ({ ...t, state: "in_use" }));
    expect(nextFreeNumericTabRef(allBusy, 8)).toBe("00001004");
    // Sem comanda numérica nenhuma → começa do 1.
    expect(nextFreeNumericTabRef([{ ref: "mesa-vip", state: "in_use" }], 4)).toBe("0001");
    expect(nextFreeNumericTabRef([], 0)).toBe("1");
  });

  it("sanitizes a tab ref to the channel's allowed shape", () => {
    const opts = { maxLength: 8, disallowedChars: ["/", "#"] };
    // Collapses runs of whitespace to one space (does not trim — faithful to the
    // original) and clamps to maxLength.
    expect(sanitizeTabRef("Mesa  12", opts)).toBe("Mesa 12");
    expect(sanitizeTabRef("a/b#c", opts)).toBe("abc");
    expect(sanitizeTabRef("123456789", opts)).toBe("12345678");
    expect(sanitizeTabRef("li\tn\ne", opts)).toBe("line");
  });
});

describe("presentation/numpad — quantity/discount buffer", () => {
  it("replaces on the first fresh keystroke, then appends up to maxLength", () => {
    expect(pushDigit("5", "3", { fresh: true, maxLength: 3 })).toBe("3");
    expect(pushDigit("3", "2", { fresh: false, maxLength: 3 })).toBe("32");
    expect(pushDigit("999", "1", { fresh: false, maxLength: 3 })).toBe("999");
    expect(pushDigit("12", "a", { fresh: false, maxLength: 3 })).toBe("12");
  });

  it("pops the last digit", () => {
    expect(popDigit("123")).toBe("12");
    expect(popDigit("")).toBe("");
  });

  it("clamps quantity and discount percentage", () => {
    expect(clampQty("500", 999)).toBe(500);
    expect(clampQty("1500", 999)).toBe(999);
    expect(clampQty("", 999)).toBe(0);
    expect(clampPercent("40")).toBe(40);
    expect(clampPercent("150")).toBe(100);
  });
});

describe("presentation/payment — tender math & method affordance", () => {
  it("drops the derived 'mixed' pseudo-method from the injectable buttons", () => {
    expect(injectableMethods(METHODS).map((method) => method.ref)).toEqual(["cash", "pix", "card"]);
  });

  it("offers 'Em conta' only for a customer with a house account", () => {
    expect(injectableMethods(METHODS, { houseAccount: true }).map((method) => method.ref)).toEqual([
      "cash", "pix", "card", "account",
    ]);
    expect(injectableMethods(METHODS, { houseAccount: false }).map((method) => method.ref)).toEqual(["cash", "pix", "card"]);
    expect(methodLabel("account", injectableMethods(METHODS, { houseAccount: true }))).toBe("Em conta");
  });

  it("offers each method only in the sales modes the projection declares (link is Encomendas only)", () => {
    // O link é do pedido remoto anotado; no Balcão o servidor recusa
    // (`link_requires_order_mode`). A regra mora na projeção, não aqui.
    const withLink = [
      { ref: "cash", label: "Dinheiro", sales_modes: ["counter", "order"] as Array<"counter" | "order"> },
      { ref: "link", label: "Link de pagamento", sales_modes: ["order"] as Array<"counter" | "order"> },
    ];
    expect(injectableMethods(withLink, { salesMode: "counter" }).map((method) => method.ref)).toEqual(["cash"]);
    expect(injectableMethods(withLink, { salesMode: "order" }).map((method) => method.ref)).toEqual(["cash", "link"]);
    // Sem `sales_modes` declarado, a forma vale nos dois modos.
    expect(injectableMethods(METHODS, { salesMode: "counter" }).map((method) => method.ref)).toEqual(["cash", "pix", "card"]);
  });

  it("resolves the method label and icon, with fallbacks", () => {
    expect(methodLabel("pix", METHODS)).toBe("Pix");
    // Ref cru nunca chega à tela: fallback pt-BR digno.
    expect(methodLabel("external", METHODS)).toBe("Outro meio");
    expect(methodLabel("unknown", METHODS)).toBe("Outro meio");
    expect(paymentIcon("cash")).toBe("lucide:banknote");
    expect(paymentIcon("weird")).toBe("lucide:wallet");
  });

  it("sums tenders and derives remaining/change/covered against the authoritative total", () => {
    const tenders = [tender("cash", 3000), tender("pix", 1000)];
    expect(tenderSumQ(tenders)).toBe(4000);
    expect(paymentRemainingQ(tenders, 5000)).toBe(1000);
    expect(paymentRemainingQ(tenders, 3500)).toBe(-500);
    expect(paymentChangeQ(tenders, 3500)).toBe(500);
    expect(paymentChangeQ(tenders, 5000)).toBe(0);
    expect(isPaymentCovered(tenders, 4000)).toBe(true);
    expect(isPaymentCovered(tenders, 5000)).toBe(false);
    expect(isPaymentCovered([], 0)).toBe(false);
  });

  // Troco sai da gaveta: só dinheiro em espécie recebido a mais é troco. Antes,
  // R$ 5.000,00 digitados na linha do cartão numa venda de R$ 42,00 faziam o PDV
  // mandar devolver R$ 4.958,00 de verdade.
  it("never turns a non-cash overpay into change", () => {
    const card = [tender("card", 500000)];
    expect(paymentChangeQ(card, 4200)).toBe(0);
    expect(nonCashExcessQ(card, 4200)).toBe(495800);

    const pix = [tender("pix", 10000)];
    expect(paymentChangeQ(pix, 4200)).toBe(0);
  });

  it("limits change to the cash share of a mixed payment", () => {
    const tenders = [tender("card", 4200), tender("cash", 1000)];
    expect(paymentChangeQ(tenders, 4200)).toBe(1000);
    expect(nonCashExcessQ(tenders, 4200)).toBe(0);
    expect(cashTenderSumQ(tenders)).toBe(1000);
  });

  it("aponta a falta quando o troco-para da entrega não cobre o total", () => {
    // Pedido de R$ 42,00; cliente diz que paga com R$ 40,00 → faltam R$ 2,00.
    expect(changeForShortfallQ(4000, 4200)).toBe(200);
    // Cobriu (ou sobrou): nada a avisar.
    expect(changeForShortfallQ(4200, 4200)).toBe(0);
    expect(changeForShortfallQ(5000, 4200)).toBe(0);
    // Opcional: vazio/zero não avisa.
    expect(changeForShortfallQ(0, 4200)).toBe(0);
  });

  it("shapes a tender line view", () => {
    expect(tenderLineView(tender("pix", 2599), METHODS)).toEqual({
      method: "pix",
      label: "Pix",
      icon: "lucide:qr-code",
      amountQ: 2599,
      amountDisplay: formatBRL(2599),
    });
  });

  it("o trilho de cédulas vem do contrato; sem contrato, as notas BR padrão", () => {
    const contract = { cash_tender_delta_presets_q: [0, 1000, 5000] } as POSCheckoutContractProjection;
    // Valores não-positivos do contrato não viram cédula.
    expect(cashNotesQ(contract)).toEqual([1000, 5000]);
    expect(cashNotesQ(null)).toEqual([200, 500, 1000, 2000, 5000, 10000]);
    expect(cashNotesQ()).toEqual([200, 500, 1000, 2000, 5000, 10000]);
    expect(cashNotesQ({ cash_tender_delta_presets_q: [] } as unknown as POSCheckoutContractProjection)).toEqual([200, 500, 1000, 2000, 5000, 10000]);
  });

  it("filters payment collections by fulfillment type", () => {
    const collections: POSPaymentCollectionProjection[] = [
      { ref: "terminal", label: "No balcão", description: "", fulfillment_types: ["pickup", "delivery"], payment_method_refs: [] },
      { ref: "on_delivery", label: "Na entrega", description: "", fulfillment_types: ["delivery"], payment_method_refs: [] },
    ];
    expect(collectionsForFulfillment(collections, "pickup").map((c) => c.ref)).toEqual(["terminal"]);
    expect(collectionsForFulfillment(collections, "delivery").map((c) => c.ref)).toEqual(["terminal", "on_delivery"]);
  });
});

describe("presentation/payment — digital proof (PCI SAQ A)", () => {
  it("returns null for cash or empty results", () => {
    expect(paymentProofView(null)).toBeNull();
    expect(paymentProofView(undefined)).toBeNull();
    expect(paymentProofView({ method: "cash" } as POSPaymentResultProjection)).toBeNull();
  });

  it("shapes a PIX proof with a render-ready QR src and copy-paste", () => {
    const proof = paymentProofView({
      method: "pix",
      amount_q: 5000,
      amount_display: "R$ 50,00",
      status: "pending",
      message: "Aguarde confirmação.",
      qr_code: "iVBORw0KGgo=",
      copy_paste: "00020126BR.GOV.BCB.PIX",
    } as POSPaymentResultProjection);
    expect(proof).not.toBeNull();
    expect(proof!.isPix).toBe(true);
    expect(proof!.tone).toBe("info");
    expect(proof!.qrCodeSrc).toBe("data:image/png;base64,iVBORw0KGgo=");
    expect(proof!.copyPaste).toBe("00020126BR.GOV.BCB.PIX");
    expect(proof!.hasProof).toBe(true);
  });

  it("shapes a card proof with a checkout link and never invents proof", () => {
    const proof = paymentProofView({
      method: "card",
      amount_q: 9900,
      amount_display: "R$ 99,00",
      status: "error",
      checkout_url: "https://checkout.stripe.com/x",
    } as POSPaymentResultProjection);
    expect(proof!.isCard).toBe(true);
    expect(proof!.tone).toBe("danger");
    expect(proof!.checkoutUrl).toBe("https://checkout.stripe.com/x");
    expect(proof!.qrCodeSrc).toBe("");
    expect(proof!.hasProof).toBe(true);
  });

  it("passes through data/http QR URIs and wraps bare base64", () => {
    expect(qrCodeSrc("")).toBe("");
    expect(qrCodeSrc("data:image/png;base64,abc")).toBe("data:image/png;base64,abc");
    expect(qrCodeSrc("https://x/qr.png")).toBe("https://x/qr.png");
    expect(qrCodeSrc("abc123")).toBe("data:image/png;base64,abc123");
  });
});

describe("presentation/cash — blind drawer shaping", () => {
  // O REF continua `sangria`/`suprimento` (identificador do domínio, viaja na
  // API); o RÓTULO diz a direção, porque quem confere o caixa lê a filipeta
  // dias depois e pode nunca ter ouvido a palavra "sangria".
  it("labels movement kinds with a fallback", () => {
    expect(movementLabel("sangria")).toBe("Saída de caixa");
    expect(movementLabel("suprimento")).toBe("Entrada de caixa");
    expect(movementLabel("custom")).toBe("custom");
  });

  it("formats the opening timestamp, falling back gracefully", () => {
    expect(formatOpenedAt(null)).toBe("");
    expect(formatOpenedAt("")).toBe("");
    expect(formatOpenedAt("not-a-date")).toBe("not-a-date");
    expect(formatOpenedAt("2026-06-06T13:05:00")).toMatch(/06\/06/);
  });

  it("requires an open shift for sale unless the contract opts out", () => {
    // Ausência da capability (ou da flag) = exigido — o default seguro.
    expect(requiresOpenShiftForSale(null)).toBe(true);
    expect(requiresOpenShiftForSale(undefined)).toBe(true);
    expect(requiresOpenShiftForSale({})).toBe(true);
    expect(requiresOpenShiftForSale({ requires_open_shift_for_sale: true })).toBe(true);
    expect(requiresOpenShiftForSale({ requires_open_shift_for_sale: false })).toBe(false);
  });

  it("derives the session lobby screen state from the runtime", () => {
    const base = { has_open_shift: false, shift_id: null, terminal_ref: "t1", terminal_label: "T1", operator_username: "", opened_at: "" } as POSCashRuntimeProjection;
    // Dois estados, nao tres. `occupied` existia quando a custodia era da
    // PESSOA: a segunda do balcao achava a gaveta ocupada por outra e ficava
    // presa sem vender. Com a custodia na gaveta, quem chega trabalha no turno
    // que ja esta aberto.
    expect(sessionScreenState(base, true)).toBe("open");
    expect(sessionScreenState(base, false)).toBe("closed");
  });

  // O motivo responde PARA ONDE o dinheiro foi (sangria) ou DE ONDE veio
  // (suprimento). Repetir o tipo no campo motivo é o que acontece quando a única
  // saída é digitar com a fila andando.
  // Os motivos vêm do SERVIDOR (capability `cash_management`). Repetir a lista
  // aqui daria dois donos para a mesma pergunta.
  const capacidade = {
    movement_reasons: { sangria: ["Sangria", "Fornecedor"], suprimento: [] },
  };

  it("offers the saída reasons the server sent", () => {
    expect(movementReasons(capacidade, "sangria")).toEqual(["Sangria", "Fornecedor"]);
  });

  // "Entrada de caixa" já é a resposta inteira. Um campo com uma opção só
  // ensina o balcão a preencher qualquer coisa para passar.
  it("asks nothing on the entrada side", () => {
    expect(movementReasons(capacidade, "suprimento")).toEqual([]);
  });

  // Sem capability (contrato antigo, servidor mudo) a tela cai no campo livre em
  // vez de esconder a única porta que sobrou.
  it("falls back to the free field when the server said nothing", () => {
    expect(movementReasons(null, "sangria")).toEqual([]);
    expect(movementReasons(capacidade, "custom")).toEqual([]);
  });

  // O motivo é exigência da SUPERFÍCIE (o servidor aceita `reason` vazio). Se este
  // gate afrouxar, passa sangria sem motivo e a trilha perde o que ela existe para
  // contar.
  it("requires kind, amount and reason before a movement can be registered", () => {
    expect(canRegisterMovement("sangria", "50", "Cofre")).toBe(true);
    expect(canRegisterMovement("", "50", "Cofre")).toBe(false);
    expect(canRegisterMovement("sangria", "", "Cofre")).toBe(false);
    expect(canRegisterMovement("sangria", "   ", "Cofre")).toBe(false);
    expect(canRegisterMovement("sangria", "50", "")).toBe(false);
    expect(canRegisterMovement("sangria", "50", "   ")).toBe(false);
  });

  // Movimento de zero não move nada; "1,2,3" colado virava "0" no servidor e
  // entrava calado na trilha. Agora o valor precisa ser legível E positivo.
  it("rejects a movement whose amount is illegible or zero", () => {
    expect(canRegisterMovement("sangria", "1,2,3", "Cofre")).toBe(false);
    expect(canRegisterMovement("sangria", "abc", "Cofre")).toBe(false);
    expect(canRegisterMovement("sangria", "0", "Cofre")).toBe(false);
    expect(canRegisterMovement("suprimento", "0,00", "")).toBe(false);
    expect(canRegisterMovement("suprimento", "25,00", "")).toBe(true);
  });
});

describe("presentation/cash — valores explícitos (abrir/fechar caixa)", () => {
  // "0" e "ilegível" são respostas diferentes: no fechamento, zero é gaveta
  // esvaziada; ilegível é pergunta sem resposta. `parseAmountToQ` esmaga os
  // dois em 0 (serve ao troco, que exige positivo); `amountToQ` os separa.
  it("amountToQ distingue zero de ilegível", () => {
    expect(amountToQ("120,50")).toBe(12050);
    expect(amountToQ("120.50")).toBe(12050);
    expect(amountToQ("0")).toBe(0);
    expect(amountToQ("0,00")).toBe(0);
    expect(amountToQ("")).toBeNull();
    expect(amountToQ("   ")).toBeNull();
    expect(amountToQ("1,2,3")).toBeNull();
    expect(amountToQ("abc")).toBeNull();
    expect(amountToQ("10,555")).toBeNull();
  });

  // Beta 05/11 (PDV-01): "5.000,00", que é como a tela escreve o valor de volta,
  // era "Valor ilegível", enquanto "5000" passava calado como R$ 5.000,00.
  it("amountToQ aceita milhar com vírgula decimal, como o servidor", () => {
    expect(amountToQ("5.000,00")).toBe(500000);
    expect(amountToQ("R$ 1.234,56")).toBe(123456);
    expect(amountToQ("12,")).toBe(1200);
    expect(amountToQ("1.2,00")).toBeNull();
    expect(amountToQ("12,,30")).toBeNull();
  });

  it("amountEcho diz o valor por extenso antes de registrar", () => {
    expect(amountEcho("5000")).toBe(formatBRL(500000));
    expect(amountEcho("50,00")).toBe(formatBRL(5000));
    expect(amountEcho("")).toBe("");
    expect(amountEcho("abc")).toBe("");
    expect(amountEcho("0")).toBe("");
  });

  it("parseAmountToQ continua esmagando ilegível em 0 (contrato do troco)", () => {
    expect(parseAmountToQ("120,50")).toBe(12050);
    expect(parseAmountToQ("abc")).toBe(0);
  });

  // Campo vazio virava "0" calado no fechar caixa: o turno fechava com uma
  // contagem que ninguém fez. O CTA só arma com resposta explícita — e zero
  // digitado É resposta (abrir sem fundo, fechar gaveta esvaziada).
  it("abrir/fechar exigem valor explícito e legível; zero digitado vale", () => {
    expect(canSubmitCashAmount("200,00")).toBe(true);
    expect(canSubmitCashAmount("0")).toBe(true);
    expect(canSubmitCashAmount("")).toBe(false);
    expect(canSubmitCashAmount("   ")).toBe(false);
    expect(canSubmitCashAmount("1,2,3")).toBe(false);
  });

  // A mensagem inline só aparece quando HÁ texto e ele não é um valor: gritar
  // antes de a pessoa digitar é validação que atrapalha.
  it("amountInputError acusa só o texto ilegível", () => {
    expect(amountInputError("")).toBe("");
    expect(amountInputError("120,50")).toBe("");
    expect(amountInputError("0")).toBe("");
    expect(amountInputError("1,2,3")).not.toBe("");
    expect(amountInputError("abc")).not.toBe("");
  });

  it("formatAmountInput devolve o texto que o campo aceita de volta", () => {
    expect(formatAmountInput(12050)).toBe("120,50");
    expect(formatAmountInput(20000)).toBe("200,00");
    expect(formatAmountInput(0)).toBe("0,00");
    // Ida e volta estável: o que o contador escreve, o CTA aceita.
    expect(amountToQ(formatAmountInput(12345))).toBe(12345);
  });

  // O contador de denominações é AJUDA: qty ilegível ou vazia conta zero, e a
  // soma nunca trava a contagem de quem digita direto.
  it("denominationCountTotalQ soma qty × denominação, ignorando o ilegível", () => {
    expect(denominationCountTotalQ({})).toBe(0);
    expect(denominationCountTotalQ({ 2000: "2", 50: "3" })).toBe(4150);
    expect(denominationCountTotalQ({ 2000: "", 50: "abc" })).toBe(0);
    expect(denominationCountTotalQ({ 2000: "0" })).toBe(0);
    // "12abc" digitado num campo numérico: parseInt lê o prefixo — o campo já
    // filtra por pattern, isto é só a rede de baixo.
    expect(denominationCountTotalQ({ 100: "12" })).toBe(1200);
  });
});

describe("presentation/cash — pedido de troco (o dinheiro não anda)", () => {
  const denominacoes = {
    change_denominations: [
      { q: 2000, label: "20", shape: "note" as const },
      { q: 500, label: "5", shape: "note" as const },
      { q: 50, label: "0,50", shape: "coin" as const },
    ],
  };

  // A lista de dinheiro é do servidor. Se ela vivesse aqui, o dia em que uma
  // moeda saísse de circulação deixaria o pedido falando de dinheiro que não
  // existe — e ninguém descobriria pela tela.
  it("reads the denominations from the server, not from a local list", () => {
    expect(changeDenominations(denominacoes).map((d) => d.q)).toEqual([2000, 500, 50]);
    expect(changeDenominations(null)).toEqual([]);
  });

  // Antes havia um pedido "aproximado": quem ia ao cofre lia "moedas", tinha de
  // adivinhar quanto, e voltava com o que achou.
  it("always demands a real number — the value IS the request", () => {
    expect(canRequestChange("")).toBe(false);
    expect(canRequestChange("   ")).toBe(false);
    expect(canRequestChange("0")).toBe(false);
    expect(canRequestChange("abc")).toBe(false);
    expect(canRequestChange("50,00")).toBe(true);
    expect(canRequestChange("100")).toBe(true);
  });

  it("reads centavos the way the counter types them", () => {
    expect(parseAmountToQ("100")).toBe(10000);
    expect(parseAmountToQ("50,50")).toBe(5050);
    expect(parseAmountToQ("50.50")).toBe(5050);
    expect(parseAmountToQ("-5")).toBe(0);
    expect(parseAmountToQ("1,234")).toBe(0);
  });

  // "R$ 100 em notas de 5 e moedas de 0,50" é uma frase que se diz de verdade.
  it("summarises what was asked, and in what", () => {
    const base = {
      ref: "a1", amount_q: 10000, amount_display: "R$ 100,00",
      denominations: [500, 50], note: "", requested_by: "marina", requested_at: "",
    };
    expect(changeRequestSummary(base, denominacoes)).toBe("R$ 100,00 em nota de R$ 5 e moeda de R$ 0,50");
    // Beta 05/11 (PDV-24): "em 2" não dizia 2 o quê.
    expect(changeRequestSummary({ ...base, denominations: [2000, 500] }, denominacoes))
      .toBe("R$ 100,00 em notas de R$ 20 e R$ 5");
  });

  // Sem denominação é um pedido INTEIRO, não um pedido pela metade: o gerente
  // resolve com o que houver no cofre.
  it("a bare value is a complete request", () => {
    const base = {
      ref: "a1", amount_q: 10000, amount_display: "R$ 100,00",
      denominations: [], note: "", requested_by: "marina", requested_at: "",
    };
    expect(changeRequestSummary(base, denominacoes)).toBe("R$ 100,00");
  });

  it("formats the request time, falling back gracefully", () => {
    expect(formatRequestedAt(null)).toBe("");
    expect(formatRequestedAt("")).toBe("");
    expect(formatRequestedAt("not-a-date")).toBe("not-a-date");
    expect(formatRequestedAt("2026-06-06T13:05:00")).toMatch(/13h05/);
  });
});

describe("presentation/managerAuth — o que se assina e quem assina", () => {
  // O motivo do SERVIDOR ganha do fixo do ato: quando a review disse por que
  // parou, é isso que o gerente precisa ler, não a frase genérica da exceção.
  it("prefers the review codes over the action's fixed reason", () => {
    expect(
      managerAuthReason({ action: "cash_out", reasons: ["discount_over_threshold"], thresholdQ: 5000 }),
    ).toBe(`Desconto acima de ${formatBRL(5000)}.`);
  });

  // ⚠️ Frase curta, sem explicação. A copy antiga explicava a política dentro do
  // diálogo ("Retirar dinheiro da gaveta é exceção auditada: um gerente precisa
  // autorizar") e o dono achou prolixo: quem está de pé com fila não lê parágrafo.
  it("a frase de cada ato é curta", () => {
    for (const acao of Object.keys(MANAGER_ACTIONS) as ManagerAction[]) {
      const frase = MANAGER_ACTIONS[acao].reason;
      expect(frase.length).toBeLessThanOrEqual(40);
      expect(frase).not.toContain(":");
    }
  });

  // O título nomeia O ATO — "Autorizar destrave da gaveta", não "Autorização".
  it("o título nomeia o ato", () => {
    expect(managerAuthTitle("drawer_unlock")).toBe("Autorizar destrave da gaveta");
    expect(managerAuthTitle(undefined)).toBe("Autorização do gerente");
  });

  // Conta na casa com limite (decisão do dono, 14/10/2026): o gerente lê o
  // saldo em aberto, o limite e quanto esta venda passa ANTES de assinar.
  it("conta acima do limite diz em aberto, limite e quanto passa", () => {
    const text = managerAuthReason({
      reasons: ["house_account_over_limit"],
      houseAccountLimit: { balance_q: 18000, limit_q: 20000, charge_q: 5000, over_q: 3000 },
    });
    expect(text).toBe(
      `Conta na casa acima do limite. Em aberto ${formatBRL(18000)}, limite ${formatBRL(20000)}: esta venda passa ${formatBRL(3000)}.`,
    );
    expect(text).not.toContain("—");
    expect(managerAuthReason({ reasons: ["house_account_over_limit"] })).toBe("Conta na casa acima do limite.");
  });

  it("spells out the review codes, threshold included", () => {
    const text = managerAuthReason({ reasons: ["discount_over_threshold"], thresholdQ: 1500 });
    expect(text).toContain("Desconto acima de");
    expect(text).toContain("15,00");
  });

  // ⚠️ Havia um segundo código, `price_override` — o operador digitava o preço à
  // mão. O mecanismo saiu inteiro: preço à mão não passava pela régua do
  // desconto (limite da loja, motivo, "maior desconto ganha") e tinha portão
  // próprio. Código sem tradução cai na frase genérica, que é o certo: dizer
  // pouco é melhor que dizer errado.
  it("um código que a tela não conhece cai no genérico, não inventa motivo", () => {
    expect(managerAuthReason({ reasons: ["price_override"] })).toBe("Precisa de um gerente.");
  });

  // Dizer pouco é melhor que dizer errado: o diálogo já afirmou "desconto acima de
  // R$ X" quando o gatilho era preço alterado, e o gerente assinou sem saber o quê.
  it("falls back to a generic line instead of guessing a reason", () => {
    expect(managerAuthReason({})).toBe("Precisa de um gerente.");
    expect(managerAuthReason({ reasons: ["codigo_desconhecido"] })).toBe("Precisa de um gerente.");
  });

  // Sem username o servidor não sabe contra QUAL credencial validar o PIN, e a
  // assinatura em `approved_by` sairia da pessoa errada.
});

describe("presentation/moveLines — Transferir, a ação única (dono, N=1, 13/10/2026)", () => {
  const tabs = [
    { ref: "00000012", display_ref: "12", session_key: "s12", state: "in_use", customer_name: "Ana Souza" },
    { ref: "MESA 6", display_ref: "Mesa 6", session_key: "s6", state: "in_use", customer_name: "" },
    { ref: "00000013", display_ref: "13", session_key: "s13", state: "in_use", customer_name: "" },
  ] as unknown as POSTabProjection[];
  const options = moveTargetOptions(tabs, "s13");
  const resolve = (input: string, extra: Partial<Parameters<typeof resolveDestination>[0]> = {}) =>
    resolveDestination({ input, options, sourceDisplay: "13", suggested: "13-2", allowsNew: true, allowsExisting: true, ...extra });

  it("os destinos são as comandas em uso, menos a de origem", () => {
    expect(options.map((o) => o.label)).toEqual(["#12 · Ana Souza", "Mesa 6"]);
  });

  it("o campo casa o número (com ou sem #, com zeros), o nome, ou vira comanda nova", () => {
    expect(resolve("12")).toEqual({ kind: "existing", sessionKey: "s12", title: "#12" });
    expect(resolve("#0012")).toEqual({ kind: "existing", sessionKey: "s12", title: "#12" });
    expect(resolve("mesa 6")).toEqual({ kind: "existing", sessionKey: "s6", title: "Mesa 6" });
    expect(resolve("13-2")).toEqual({ kind: "new", tabRef: "13-2", title: "13-2" });
    expect(resolve("13")).toMatchObject({ kind: "invalid" });
    expect(resolve("")).toMatchObject({ kind: "invalid" });
    expect(resolve("13/2")).toEqual({ kind: "invalid", reason: "A comanda não pode ter barra. Use um hífen, por exemplo 13-2." });
  });

  it("o canal decide o que pode (comanda nova, comanda em uso)", () => {
    expect(resolve("13-2", { allowsNew: false })).toMatchObject({ kind: "invalid" });
    expect(resolve("12", { allowsExisting: false })).toMatchObject({ kind: "invalid" });
    expect(allowsNewTab({ allows_split: false })).toBe(false);
    expect(allowsExistingTab({ allows_transfer: false, allows_merge: true })).toBe(true);
    expect(allowsNewTab(null)).toBe(true);
    expect(freezesPriceOnMove({ freezes_price_on_move: false })).toBe(false);
  });

  it("a lista filtra pelo começo do número ou pelo nome; no nome sugerido, mostra todas", () => {
    expect(filterTargets(options, "13-2", "13-2")).toHaveLength(2);
    expect(filterTargets(options, "1", "13-2").map((o) => o.title)).toEqual(["#12"]);
    expect(filterTargets(options, "ana", "13-2").map((o) => o.title)).toEqual(["#12"]);
    expect(filterTargets(options, "13-9", "13-2")).toHaveLength(2);
  });

  it("vão as marcadas, ou a comanda inteira sem marca", () => {
    const items = [cartItem({ sku: "CR", line_id: "L1", qty: 2 }), cartItem({ sku: "PC", line_id: "L2" })];
    expect(linesToMove(items, ["L2"]).map(moveLineId)).toEqual(["L2"]);
    expect(linesToMove(items, []).map(moveLineId)).toEqual(["L1", "L2"]);
    expect(movingSummary(items).units).toBe(3);
  });

  it("a mesa do Salão é destino: ocupada leva à comanda dela, livre abre a nova já nela (dono, M=1)", () => {
    const spots = [
      { ref: "M4", label: "Mesa 4", short_label: "M4", area: "Salão", kind: "table" },
      { ref: "M5", label: "Mesa 5", short_label: "M5", area: "Salão", kind: "table" },
      { ref: "M7", label: "Mesa 7", short_label: "M7", area: "Salão", kind: "table" },
    ];
    const seatedTabs = [
      { ref: "00000012", display_ref: "12", session_key: "s12", state: "in_use", customer_name: "", seating_spot_ref: "M4" },
      { ref: "00000013", display_ref: "13", session_key: "s13", state: "in_use", customer_name: "", seating_spot_ref: "M7" },
    ] as unknown as POSTabProjection[];
    const seatedOptions = moveTargetOptions(seatedTabs, "s13", spots);
    const free = freeSpotOptions(spots, seatedTabs, "M7");
    expect(seatedOptions.map((o) => o.title)).toEqual(["Mesa 4 (#12)"]);
    expect(free.map((o) => o.title)).toEqual(["Mesa 5"]);
    const at = (input: string) =>
      resolveDestination({ input, options: seatedOptions, spots: free, sourceDisplay: "13", sourceSpotKeys: ["Mesa 7", "M7"], suggested: "13-2", allowsNew: true, allowsExisting: true });
    expect(at("mesa 4")).toEqual({ kind: "existing", sessionKey: "s12", title: "Mesa 4 (#12)" });
    expect(at("M5")).toEqual({ kind: "new", tabRef: "13-2", title: "13-2", spotRef: "M5", spotTitle: "Mesa 5" });
    expect(at("Mesa 7")).toMatchObject({ kind: "invalid" });
    expect(transferCta({ units: 3, all: false, destination: at("mesa 4"), sourceTitle: "#13" })).toBe("Levar 3 itens para a Mesa 4 (#12)");
    expect(transferCta({ units: 2, all: false, destination: at("mesa 5"), sourceTitle: "#13" })).toBe("Separar 2 itens na comanda nova 13-2 (Mesa 5)");
    const items = [cartItem({ sku: "CR", line_id: "L1" }), cartItem({ sku: "PC", line_id: "L2" })];
    expect(buildMovePayload({ items, lineIds: ["L1"], destination: at("mesa 5") }))
      .toEqual({ mode: "split", lineIds: ["L1"], toTabRef: "13-2", seatingSpotRef: "M5" });
  });

  it("o botão diz o resultado em palavras", () => {
    const existing = { kind: "existing", sessionKey: "s12", title: "#12" } as const;
    const fresh = { kind: "new", tabRef: "13-2", title: "13-2" } as const;
    expect(transferCta({ units: 3, all: false, destination: existing, sourceTitle: "#13" })).toBe("Levar 3 itens para a #12");
    expect(transferCta({ units: 1, all: false, destination: existing, sourceTitle: "#13" })).toBe("Levar 1 item para a #12");
    expect(transferCta({ units: 5, all: true, destination: existing, sourceTitle: "#13" })).toBe("Levar tudo para a #12 e liberar a #13");
    expect(transferCta({ units: 2, all: false, destination: fresh, sourceTitle: "#13" })).toBe("Separar 2 itens na comanda nova 13-2");
    expect(transferCta({ units: 5, all: true, destination: fresh, sourceTitle: "#13" })).toBe("Levar tudo para a comanda nova 13-2 e liberar a #13");
  });

  it("o comando: comanda em uso é transfer, nova é split; levar tudo pede a liberação da origem", () => {
    const items = [cartItem({ sku: "CR", line_id: "L1" }), cartItem({ sku: "PC", line_id: "L2" })];
    expect(buildMovePayload({ items, lineIds: ["L1"], destination: { kind: "existing", sessionKey: "s12", title: "#12" } }))
      .toEqual({ mode: "transfer", lineIds: ["L1"], toSessionKey: "s12" });
    expect(buildMovePayload({ items, lineIds: ["L1", "L2"], destination: { kind: "existing", sessionKey: "s12", title: "#12" } }))
      .toEqual({ mode: "transfer", lineIds: ["L1", "L2"], toSessionKey: "s12", closeSource: true });
    expect(buildMovePayload({ items, lineIds: ["L2"], destination: { kind: "new", tabRef: "13-2", title: "13-2" } }))
      .toEqual({ mode: "split", lineIds: ["L2"], toTabRef: "13-2" });
    expect(buildMovePayload({ items, lineIds: ["L1"], destination: { kind: "invalid", reason: "x" } })).toBeNull();
    expect(buildMovePayload({ items, lineIds: [], destination: { kind: "new", tabRef: "13-2", title: "13-2" } })).toBeNull();
  });
});

describe("presentation/kitchen — fire-to-kitchen shaping", () => {
  it("counts fired vs unfired lines", () => {
    const items = [cartItem({ sku: "A", fired: true }), cartItem({ sku: "B" }), cartItem({ sku: "C" })];
    expect(inKitchenCount(items)).toBe(1);
    // A pronta e a cancelada já saíram da cozinha: o cabeçalho não as conta lá.
    const settled = [
      cartItem({ sku: "A", fired: true, kitchen_status: "in_progress" }),
      cartItem({ sku: "B", fired: true, kitchen_status: "done" }),
      cartItem({ sku: "C", fired: true, kitchen_status: "cancelled" }),
    ];
    expect(inKitchenCount(settled)).toBe(1);
    expect(readyCount(settled)).toBe(1);
    expect(unfiredCount(items)).toBe(2);
    expect(allLinesFired(items)).toBe(false);
    expect(allLinesFired([cartItem({ sku: "A", fired: true })])).toBe(true);
    expect(allLinesFired([])).toBe(false);
  });

  it("mais um do mesmo item vira LINHA NOVA, e é ela que o botão conta", () => {
    // ⚠️ O defeito que isto tranca, e o modelo que o resolveu: enquanto havia
    // uma linha por SKU, pedir mais um chá aumentava a quantidade de uma linha
    // já enviada — o botão dizia "Enviado" e o segundo chá nunca era feito,
    // porque o fire deduplica por `line_id`. Agora o segundo chá é outra linha,
    // com identidade própria, e não existe meia-linha para contar.
    const jaFoi = cartItem({ sku: "CHA", line_id: "L-cha-1", qty: 1, fired: true, fired_qty: 1 });
    const novo = cartItem({ sku: "CHA", line_id: "L-cha-2", qty: 1 });

    expect(unfiredCount([jaFoi, novo])).toBe(1);
    expect(allLinesFired([jaFoi, novo])).toBe(false);
    expect(allLinesFired([jaFoi])).toBe(true);
    // A linha enviada não anuncia sobra nenhuma: ela foi inteira.
    expect(kitchenBadge(jaFoi)).toEqual({ label: "Na cozinha", tone: "neutral" });

    const bar = fireBarView({ items: [jaFoi, novo], affordance: affordance(), hasOpenTab: true, busy: false });
    expect(bar.disabled).toBe(false);
    expect(bar.unfired).toBe(1);
  });

  it("a contagem é de UNIDADES, não de linhas", () => {
    // "Enviar 1" com três croissants pendentes é o número errado: o que a
    // cozinha vai fazer são três.
    const items = [cartItem({ sku: "CROISSANT", qty: 3 })];
    expect(unfiredCount(items)).toBe(3);
  });

  it("a cozinha fazendo MAIS do que a conta cobra aparece na linha", () => {
    // ⚠️ A diferença NEGATIVA: a linha foi com 3 e o operador baixou para 1
    // (cliente desistiu, digitou errado). Nada é disparado — certo, ninguém quer
    // duplicar — e nada é desfeito: o fogão segue com 3 e a conta cobra 1. Sem
    // este selo, a tela dizia só "Na cozinha" e dois pães saíam sem pagamento.
    const sobra = cartItem({ sku: "PAO", qty: 1, fired: true, fired_qty: 3 });
    expect(kitchenSurplusQty(sobra)).toBe(2);
    expect(kitchenBadge(sobra)).toEqual({ label: "3 na cozinha · 1 na conta", tone: "warning" });

    // Nada a mais na cozinha, nada a dizer.
    expect(kitchenSurplusQty(cartItem({ sku: "PAO", qty: 3, fired: true, fired_qty: 3 }))).toBe(0);
    expect(kitchenSurplusQty(cartItem({ sku: "PAO", qty: 4, fired: true, fired_qty: 3 }))).toBe(0);
  });

  it("linha enviada sem `fired_qty` não inventa sobra", () => {
    // O `fired_qty` existe para UMA pergunta só — quanto o fogão está fazendo a
    // mais do que a conta cobra. Sem ele não há divergência a anunciar, e a
    // linha segue simplesmente enviada.
    const semQuantia = cartItem({ sku: "CHA", qty: 2, fired: true });
    expect(kitchenSurplusQty(semQuantia)).toBe(0);
    expect(kitchenBadge(semQuantia)).toEqual({ label: "Na cozinha", tone: "neutral" });
    expect(allLinesFired([semQuantia])).toBe(true);
    expect(unfiredCount([semQuantia])).toBe(0);
  });

  it("derives per-line kitchen state", () => {
    expect(kitchenLineState(cartItem({ sku: "A" }), { canUnfire: true })).toBe("unfired");
    expect(kitchenLineState(cartItem({ sku: "A", fired: true, line_id: "L1" }), { canUnfire: true })).toBe("fired_cancellable");
    // Fired but no unfire affordance → non-interactive.
    expect(kitchenLineState(cartItem({ sku: "A", fired: true, line_id: "L1" }), { canUnfire: false })).toBe("fired");
  });

  it("linha que a cozinha já encerrou não oferece mais desfazer o envio", () => {
    // Desfazer o envio de algo que já saiu do fogão não é gesto de tela: é
    // conversa com quem está lá dentro. Oferecer o botão convidava o operador a
    // "cancelar" um prato pronto e achar que o cancelamento chegou.
    const pronto = cartItem({ sku: "A", fired: true, line_id: "L1", kitchen_status: "done" });
    const cancelado = cartItem({ sku: "A", fired: true, line_id: "L1", kitchen_status: "cancelled" });
    const preparando = cartItem({ sku: "A", fired: true, line_id: "L1", kitchen_status: "in_progress" });

    expect(kitchenLineState(pronto, { canUnfire: true })).toBe("fired");
    expect(kitchenLineState(cancelado, { canUnfire: true })).toBe("fired");
    expect(kitchenLineState(preparando, { canUnfire: true })).toBe("fired_cancellable");
  });

  it("o selo da linha segue o ticket, e a cor só aparece onde tem significado", () => {
    // "Na cozinha" era selo FIXO: o ticket virava pronto (ou era cancelado) e o
    // balcão seguia anunciando o estado do minuto do disparo.
    expect(kitchenBadge(cartItem({ sku: "A", fired: true }))).toEqual({ label: "Na cozinha", tone: "neutral" });
    expect(kitchenBadge(cartItem({ sku: "A", fired: true, kitchen_status: "pending" })))
      .toEqual({ label: "Na cozinha", tone: "neutral" });
    expect(kitchenBadge(cartItem({ sku: "A", fired: true, kitchen_status: "in_progress" })))
      .toEqual({ label: "Preparando", tone: "neutral" });
    expect(kitchenBadge(cartItem({ sku: "A", fired: true, kitchen_status: "done" })))
      .toEqual({ label: "Pronto", tone: "success" });
    expect(kitchenBadge(cartItem({ sku: "A", fired: true, kitchen_status: "cancelled" })))
      .toEqual({ label: "Cancelado na cozinha", tone: "destructive" });
  });

  it("shapes the fire bar: Action label + delta, all-fired state, disabled logic", () => {
    const items = [cartItem({ sku: "A", fired: true }), cartItem({ sku: "B" })];
    const bar = fireBarView({ items, affordance: affordance(), hasOpenTab: true, busy: false });
    expect(bar.visible).toBe(true);
    // A contagem saiu do RÓTULO e virou badge na tela — o texto do botão é o
    // que a Action manda, sem número colado.
    expect(bar.label).toBe("Enviar itens");
    expect(bar.unfired).toBe(1);
    expect(bar.disabled).toBe(false);

    const allFired = fireBarView({
      items: [cartItem({ sku: "A", fired: true })],
      affordance: affordance(),
      hasOpenTab: true,
      busy: false,
    });
    expect(allFired.label).toBe("Enviado");
    expect(allFired.allFired).toBe(true);
    expect(allFired.disabled).toBe(true); // nothing left to fire

    expect(fireBarView({ items, affordance: affordance({ present: false }), hasOpenTab: true, busy: false }).visible).toBe(false);
    expect(fireBarView({ items, affordance: affordance(), hasOpenTab: false, busy: false }).visible).toBe(false);
    expect(fireBarView({ items: [], affordance: affordance(), hasOpenTab: true, busy: false }).visible).toBe(false);
    expect(fireBarView({ items, affordance: affordance(), hasOpenTab: true, busy: true }).disabled).toBe(true);
    expect(fireBarView({ items, affordance: affordance({ enabled: false }), hasOpenTab: true, busy: false }).disabled).toBe(true);
  });
});

describe("presentation/selection — multi-select batch shaping", () => {
  const items = [
    cartItem({ sku: "A", line_id: "L1" }),
    cartItem({ sku: "B", line_id: "L2", fired: true }),
    cartItem({ sku: "C", line_id: "L3" }),
  ];

  it("toggles a line immutably", () => {
    const a = toggleSelected(new Set<string>(), "L1");
    expect([...a]).toEqual(["L1"]);
    const b = toggleSelected(a, "L2");
    expect([...b].sort()).toEqual(["L1", "L2"]);
    expect([...toggleSelected(b, "L1")].sort()).toEqual(["L2"]);
    // original set is untouched (new Set each time)
    expect([...a]).toEqual(["L1"]);
  });

  // ⚠️ ITEM é unidade em todo o PDV: três croissants numa linha são três
  // itens. `count` conta LINHAS e é grandeza interna (quantos `line_id`s
  // viajam); quem vai à tela é `units`. O carrinho dizia "2 itens" onde o
  // pagamento, o quadro de comandas e a tela do cliente diziam "4".
  it("units conta ITENS (Σ qty) e count conta linhas — nunca se trocam", () => {
    const comQtd = [
      cartItem({ sku: "CROISSANT", line_id: "L1", qty: 3 }),
      cartItem({ sku: "CAFE", line_id: "L2", qty: 1 }),
    ];
    expect(countUnits(comQtd)).toBe(4);
    const view = selectionView(comQtd, new Set(["L1", "L2"]));
    expect(view.units).toBe(4);
    expect(view.count).toBe(2);
    // marcar só a linha dos três croissants seleciona TRÊS itens
    expect(selectionView(comQtd, new Set(["L1"])).units).toBe(3);
    expect(countUnits([])).toBe(0);
  });

  it("shapes the batch toolbar: counts, firable vs unfirable line_ids", () => {
    const view = selectionView(items, new Set(["L1", "L2", "L3"]));
    expect(view.count).toBe(3);
    expect(view.lineIds).toEqual(["L1", "L2", "L3"]);
    // A não foi à cozinha → pode ir; C também não.
    expect(view.firableLineIds).toEqual(["L1", "L3"]);
    expect(view.canFire).toBe(true);
    // B já foi → pode voltar.
    expect(view.unfirableLineIds).toEqual(["L2"]);
    expect(view.canUnfire).toBe(true);
  });

  it("duas linhas do MESMO sku são selecionáveis uma sem a outra", () => {
    // ⚠️ Com a seleção chaveada por sku, marcar o segundo chá marcava os dois: o
    // lote agia sobre uma linha que o operador não escolheu, e o "1 selec." da
    // barra mentia. A identidade da linha é o que separa as duas.
    const dosChas = [
      cartItem({ sku: "CHA", line_id: "L-cha-1", fired: true }),
      cartItem({ sku: "CHA", line_id: "L-cha-2" }),
    ];
    const view = selectionView(dosChas, new Set(["L-cha-2"]));
    expect(view.count).toBe(1);
    expect(view.lineIds).toEqual(["L-cha-2"]);
    expect(view.firableLineIds).toEqual(["L-cha-2"]);
    expect(view.canUnfire).toBe(false);
    expect(selectedItems(dosChas, new Set(["L-cha-1"])).map((i) => i.line_id)).toEqual(["L-cha-1"]);
  });

  it("empty selection has no batch affordances", () => {
    const view = selectionView(items, new Set());
    expect(view.count).toBe(0);
    expect(view.canFire).toBe(false);
    expect(view.canUnfire).toBe(false);
  });

  it("prunes selected lines no longer in the cart", () => {
    const pruned = pruneSelection(new Set(["L1", "L-fantasma"]), items);
    expect([...pruned]).toEqual(["L1"]);
  });

  it("selectedItems returns the cart items whose line is selected", () => {
    expect(selectedItems(items, new Set(["L1", "L3"])).map((i) => i.sku)).toEqual(["A", "C"]);
    expect(selectedItems(items, new Set())).toEqual([]);
    expect(selectedItems(items, new Set(["L-fantasma"]))).toEqual([]);
  });
});

describe("presentation/receipt — print shaping (D3)", () => {
  const snap: PosReceiptSnapshot = {
    orderRef: "PED-1",
    tabDisplay: "1007",
    customerName: "João",
    items: [
      { name: "Croissant", qty: 2, list_price_q: 1300, charged_price_q: 1300 },
      { name: "Café", qty: 1, list_price_q: 1000, charged_price_q: 900 },
    ],
    totalDisplay: "R$ 35,00",
    payments: [{ method: "cash", amount_q: 3500 }],
    fulfillmentLabel: "Retirada",
    printedAtMs: 0,
  };

  it("the line total is the server's charged price times the quantity", () => {
    expect(receiptLineTotalQ(snap.items[0]!)).toBe(2600); // no discount
    expect(receiptLineTotalQ(snap.items[1]!)).toBe(900); // charged 900 of 1000
  });

  it("shapes receipt lines with net total and the discount in reais", () => {
    const lines = receiptLines(snap);
    expect(lines[0]).toMatchObject({ name: "Croissant", qty: 2, totalDisplay: formatBRL(2600), discountDisplay: "" });
    expect(lines[1]).toMatchObject({ name: "Café", totalDisplay: formatBRL(900), discountDisplay: `Desconto −${formatBRL(100)}` });
  });

  // Defeito de 11/11: o congelamento lia `discount.value` como percentual sem
  // olhar `discount.type`. R$ 5,00 de desconto numa linha de R$ 20,00 saía no
  // papel como 5% (R$ 19,00) enquanto o servidor cobrava R$ 15,00.
  it("a fixed R$ 5,00 manual discount prints the R$ 15,00 the server charged", () => {
    const item = receiptItemFromCart({
      sku: "BOLO", name: "Bolo", qty: 1, price_q: 2000, list_price_q: 2000, charged_price_q: 1500,
      discount: { value: 5, reason: "cortesia", type: "fixed" },
    } as never);
    expect(receiptLineTotalQ(item)).toBe(1500);
    expect(receiptLines({ ...snap, items: [item] })[0]).toMatchObject({
      totalDisplay: formatBRL(1500),
      discountDisplay: `Desconto −${formatBRL(500)}`,
    });
  });

  // "Maior desconto ganha, um por item" (`modifiers.py`): a Xepa −25% vence a
  // cortesia −10%, que o servidor DESCARTA. O papel não pode aplicar os 10%.
  it("a manual discount the server discarded is not applied on paper", () => {
    const item = receiptItemFromCart({
      sku: "BATARD", name: "Batard", qty: 2, price_q: 1200, list_price_q: 1200, charged_price_q: 900,
      discount: { value: 10, reason: "cortesia", type: "percent" },
      pricing_discount: { type: "batch", label: "Hora da Xepa", amount_q: 300, percent: 25 },
    } as never);
    expect(receiptLineTotalQ(item)).toBe(1800);
    expect(receiptLines({ ...snap, items: [item] })[0]!.discountDisplay).toBe(`Desconto −${formatBRL(600)}`);
  });

  it("the receipt lines add up to the total", () => {
    const items = [
      receiptItemFromCart({ sku: "A", name: "A", qty: 3, price_q: 1300, list_price_q: 1300, charged_price_q: 1300 } as never),
      receiptItemFromCart({ sku: "B", name: "B", qty: 1, price_q: 2000, list_price_q: 2000, charged_price_q: 1500, discount: { value: 5, reason: "x", type: "fixed" } } as never),
    ];
    expect(items.reduce((sum, item) => sum + receiptLineTotalQ(item), 0)).toBe(3900 + 1500);
  });

  it("labels payments from the method projection", () => {
    const methods = [{ ref: "cash", label: "Dinheiro", icon: "", requires_change: true }] as any;
    expect(receiptPayments(snap, methods)).toEqual([{ label: "Dinheiro", amountDisplay: formatBRL(3500) }]);
  });

  // O recibo do navegador é o FALLBACK da bobina e imprimia a linha como
  // digitada ("Dinheiro R$ 100,00"); o servidor imprime "Dinheiro R$ 42 /
  // Recebido R$ 100 / Troco R$ 58". Dois papéis da mesma venda, dois valores.
  it("com troco, imprime como o servidor: forma pelo total, Recebido e Troco", () => {
    const methods = [{ ref: "cash", label: "Dinheiro" }] as any;
    const comTroco: PosReceiptSnapshot = {
      ...snap,
      totalDisplay: formatBRL(4200),
      payments: [{ method: "cash", amount_q: 10000, collection: "terminal" }],
      tenderedQ: 10000,
      changeQ: 5800,
    };
    expect(receiptPayments(comTroco, methods)).toEqual([
      { label: "Dinheiro", amountDisplay: formatBRL(4200) },
      { label: "Recebido", amountDisplay: formatBRL(10000) },
      { label: "Troco", amountDisplay: formatBRL(5800) },
    ]);
    expect(receiptPaymentPending(comTroco)).toBe(false);
  });

  it("Recebido é medição: sem `tenderedQ` a linha não existe, mesmo com dinheiro", () => {
    const methods = [{ ref: "cash", label: "Dinheiro" }] as any;
    expect(receiptPayments({ ...snap, changeQ: 0 }, methods)).toEqual([
      { label: "Dinheiro", amountDisplay: formatBRL(3500) },
    ]);
  });

  it("cobrança na entrega: PAGAMENTO PENDENTE, sem Recebido nem Troco", () => {
    const methods = [{ ref: "cash", label: "Dinheiro" }] as any;
    const naEntrega: PosReceiptSnapshot = {
      ...snap,
      payments: [{ method: "cash", amount_q: 10000, collection: "on_delivery" }],
      tenderedQ: 0,
      changeQ: 0,
      paymentPending: true,
    };
    expect(receiptPaymentPending(naEntrega)).toBe(true);
    expect(receiptPayments(naEntrega, methods)).toEqual([{ label: "Dinheiro", amountDisplay: formatBRL(10000) }]);
    // e a marca também nasce das linhas, quando o snapshot antigo não a traz
    expect(receiptPaymentPending({ ...naEntrega, paymentPending: undefined })).toBe(true);
    expect(receiptPaymentPending(snap)).toBe(false);
  });
});

describe("troco não é sangria", () => {
  it("nenhum motivo de sangria oferece trocar nota", () => {
    // Trocar uma nota não muda o dinheiro que existe na gaveta: saem R$ 50,
    // entram 5×R$ 10. Lançar como sangria derruba o esperado por um dinheiro
    // que nunca saiu, e o turno fecha com falta fantasma se ninguém lembrar do
    // suprimento gêmeo. Gaveta que abre sem mover dinheiro é "abrir sem venda".
    expect(movementReasons("sangria").some((r) => /troco/i.test(r))).toBe(false);
  });

  it("o ajuste não existe mais e não devolve motivo nenhum", () => {
    expect(movementReasons("ajuste")).toEqual([]);
  });
});


describe("atalhos das formas de pagamento", () => {
  const m = (ref: string, label: string) => ({ ref, label }) as never;

  it("as quatro formas do balcão têm tecla, e nenhuma disputa a do vizinho", () => {
    // ⚠️ A tecla era DERIVADA da inicial do rótulo, e a derivação morreu no dia
    // em que o balcão passou a distinguir crédito de débito: "Dinheiro" e
    // "Débito" disputam o D, "Cartão" e "Crédito" disputam o C. Quem chegasse
    // depois ficava mudo, sem nada na tela dizendo por quê. O dinheiro virou R,
    // de Reais, e o D ficou com o débito.
    expect(methodShortcuts([
      m("cash", "Dinheiro"),
      m("pix", "Pix"),
      m("credit", "Crédito"),
      m("debit", "Débito"),
    ])).toEqual({ cash: "R", pix: "P", credit: "C", debit: "D" });
  });

  it("a tecla vem do REF, não do rótulo — renomear a forma não move a tecla", () => {
    // O músculo do operador é da tecla, não da palavra. Se a casa resolver
    // chamar de "Cartão de crédito", o C continua sendo o C.
    expect(methodShortcuts([m("credit", "Cartão de crédito")])).toEqual({ credit: "C" });
    expect(methodShortcuts([m("cash", "Espécie")])).toEqual({ cash: "R" });
  });

  it("forma fora do mapa cai na inicial do rótulo, como antes", () => {
    // "Em conta" (E) é o caso vivo: só aparece para cliente com conta na casa.
    expect(methodShortcuts([m("account", "Em conta")])).toEqual({ account: "E" });
  });

  it("F, I e M são RESERVADAS — nenhuma forma nova as toma pela inicial", () => {
    // As três teclas da seção Nota fiscal: F (CPF na nota), I (impressa) e M
    // (por e-mail). Bastaria a casa cadastrar "Fiado" para o F trocar de dono em
    // silêncio, e o operador lançaria uma forma de pagamento onde esperava ligar
    // o CPF, com o cliente na frente. A forma fica sem atalho — o botão continua
    // na tela, que é o mesmo destino de qualquer colisão.
    expect(methodShortcuts([m("fiado", "Fiado")])).toEqual({});
    expect(methodShortcuts([m("interno", "Interno")])).toEqual({});
    expect(methodShortcuts([m("maquina", "Máquina")])).toEqual({});
    // E não estraga a fila: quem vem depois continua ganhando a letra dele.
    expect(methodShortcuts([m("fiado", "Fiado"), m("account", "Em conta")])).toEqual({ account: "E" });
  });

  it("colisão ainda deixa o segundo SEM atalho, nunca com o do vizinho", () => {
    // Melhor sem tecla do que com uma que lança a forma errada com o cliente na
    // frente. `card` e `credit` compartilham o C de propósito — eles nunca
    // aparecem juntos, porque o balcão só oferece um dos dois.
    const keys = methodShortcuts([m("credit", "Crédito"), m("card", "Cartão")]);
    expect(keys).toEqual({ credit: "C" });
    expect(keys.card).toBeUndefined();
  });
});

describe("dividir a conta depois de uma forma lançada sozinha", () => {
  const rascunho = { method: "debit", amount_q: 1200, collection: "terminal" as const, _virgin: true };

  it("a forma intocada com o total inteiro é rascunho: as prévias dividem o TOTAL", () => {
    // Beta test de 05/11/2026: o modal oferecia "R$ 0,00" de 2 a 6 pessoas.
    expect(splitDraftTender([rascunho], 1200)).toBe(rascunho);
    expect(splitBaseRemainingQ([rascunho], 1200, 0)).toBe(1200);
    expect(splitShareQ(1200, 2, 0, splitBaseRemainingQ([rascunho], 1200, 0))).toBe(600);
  });

  it("forma editada, parcial ou acompanhada não é rascunho", () => {
    expect(splitDraftTender([{ ...rascunho, _virgin: false }], 1200)).toBeNull();
    expect(splitDraftTender([{ ...rascunho, amount_q: 600 }], 1200)).toBeNull();
    expect(splitDraftTender([rascunho, { ...rascunho, amount_q: 0 }], 1200)).toBeNull();
    expect(splitBaseRemainingQ([{ ...rascunho, _virgin: false }], 1200, 0)).toBe(0);
  });
});

describe("dividir a conta — a máquina faz a conta, não o operador", () => {
  it("dois iguais numa conta par", () => {
    expect(splitShareQ(10000, 2, 0, 10000)).toBe(5000);
    expect(splitShareQ(10000, 2, 1, 5000)).toBe(5000);
  });

  it("os centavos FECHAM numa conta que não divide redondo", () => {
    // 100,00 ÷ 3. Três vezes 33,33 deixaria um centavo órfão para o operador
    // caçar com três clientes olhando.
    const total = 10000;
    let restante = total;
    const parcelas: number[] = [];
    for (let i = 0; i < 3; i++) {
      const parcela = splitShareQ(total, 3, i, restante);
      parcelas.push(parcela);
      restante -= parcela;
    }
    // O centavo sobrando cai na parcela do MEIO — consequência da acumulação
    // (round(10000·2/3) = 6667). Onde ele cai não importa; que a soma feche, sim.
    expect(parcelas).toEqual([3333, 3334, 3333]);
    expect(parcelas.reduce((a, b) => a + b, 0)).toBe(total);
    expect(restante).toBe(0);
  });

  it("fecha para qualquer total e qualquer número de pessoas", () => {
    for (const total of [1, 99, 4245, 9945, 123457]) {
      for (const n of [2, 3, 4, 5, 6, 7]) {
        let restante = total;
        for (let i = 0; i < n; i++) restante -= splitShareQ(total, n, i, restante);
        expect(restante).toBe(0);
      }
    }
  });

  it("a ÚLTIMA parcela leva o que restou, mesmo depois de o operador editar", () => {
    // "Esse aqui paga os R$ 50, o resto divide": a primeira linha foi editada
    // para 5000 num total de 9945, dividido em 3.
    const total = 9945;
    // já existem 2 linhas somando 5000 + 2000 → faltam 2945
    expect(splitShareQ(total, 3, 2, 2945)).toBe(2945);
  });

  it("nunca lança mais do que falta", () => {
    expect(splitShareQ(10000, 4, 0, 900)).toBe(900);
  });

  it("sem divisão, a próxima linha é o restante inteiro", () => {
    expect(splitShareQ(10000, 1, 0, 10000)).toBe(10000);
    expect(splitShareQ(10000, 0, 0, 7000)).toBe(7000);
  });

  it("total já coberto não lança nada", () => {
    expect(splitShareQ(10000, 3, 1, 0)).toBe(0);
  });
});

describe("splitHint — quanto pedir a quem está na frente", () => {
  it("manda FAZER, e diz de quem é a vez", () => {
    // ⚠️ `formatBRL` separa com espaço NÃO-QUEBRÁVEL. Comparar com um espaço
    // comum passa despercebido na leitura e reprova no runner.
    // O verbo entrou quando a frase virou a instrução do rodapé do checkout,
    // lida de longe e dita em voz alta: "R$ 33,15 · pessoa 1 de 3" é etiqueta de
    // mostrador; "Peça R$ 33,15" é o que fazer agora.
    expect(splitHint(9945, 3, 0, 9945)).toBe(`Peça ${formatBRL(3315)} · pessoa 1 de 3`);
    expect(splitHint(9945, 3, 1, 6630)).toBe(`Peça ${formatBRL(3315)} · pessoa 2 de 3`);
  });

  it("coberto, avisa que acabou", () => {
    expect(splitHint(9945, 3, 3, 0)).toBe("Dividido em 3. Total coberto.");
  });

  it("sem divisão, sem frase", () => {
    expect(splitHint(9945, 1, 0, 9945)).toBe("");
  });
});

describe("cashLandedInDrawer — a gaveta só abre com dinheiro que ENTROU nela", () => {
  // ⚠️ A pergunta parece "teve dinheiro?" e não é: é "teve dinheiro AQUI?".
  // Numa entrega paga na porta o operador ainda precisa lançar uma linha de
  // dinheiro para liberar o Validar — e a gaveta do balcão chutava e abria com o
  // dinheiro ainda na rua. Gaveta aberta sem motivo é caixa exposto.
  const linha = (method: string, collection?: string) => ({ method, amount_q: 1000, collection });

  it("dinheiro no terminal abre", () => {
    expect(cashLandedInDrawer([linha("cash", "terminal")])).toBe(true);
  });

  it("dinheiro NA PORTA não abre", () => {
    expect(cashLandedInDrawer([linha("cash", "on_delivery")])).toBe(false);
  });

  it("misto com uma parte na gaveta abre", () => {
    expect(cashLandedInDrawer([linha("card", "terminal"), linha("cash", "terminal")])).toBe(true);
  });

  it("cartão e Pix nunca abrem", () => {
    expect(cashLandedInDrawer([linha("card", "terminal"), linha("pix", "terminal")])).toBe(false);
  });

  it("sem coleta declarada, dinheiro é dinheiro na gaveta (o padrão do balcão)", () => {
    expect(cashLandedInDrawer([linha("cash")])).toBe(true);
  });

  it("venda sem pagamento nenhum não abre", () => {
    expect(cashLandedInDrawer([])).toBe(false);
  });
});

describe("formas de pagamento do balcão — o que vai ao gateway e o que não vai", () => {
  const m = (ref: string, label: string) => ({ ref, label }) as never;

  it("as cinco formas do balcão têm tecla própria", () => {
    expect(methodShortcuts([
      m("cash", "Dinheiro"),
      m("pix", "Pix"),
      m("credit", "Crédito"),
      m("debit", "Débito"),
      m("link", "Link de pagamento"),
    ])).toEqual({ cash: "R", pix: "P", credit: "C", debit: "D", link: "L" });
  });

  it("crédito e débito NÃO têm comprovante remoto — a maquininha é física", () => {
    // A prova deles é o papel que a maquininha imprime. Oferecer um QR ou um
    // link ali seria a tela prometendo uma cobrança que não existe.
    for (const method of ["credit", "debit", "cash"]) {
      expect(paymentProofView({ method, status: "pending" } as never)).toBeNull();
    }
  });

  it("o LINK tem comprovante: é uma URL para o cliente abrir depois", () => {
    // Ele é o oposto do cartão de balcão — não há maquininha, há gateway, e o
    // dinheiro chega quando o cliente paga.
    const proof = paymentProofView({
      method: "link",
      status: "pending",
      checkout_url: "https://pay.example.com/abc",
      amount_display: "R$ 63,00",
    } as never);
    expect(proof).not.toBeNull();
    expect(proof!.isPix).toBe(false);
    expect(proof!.isLink).toBe(true);
    // ⚠️ NÃO é `isCard`. O cartão da loja online ABRE o checkout numa aba — faz
    // sentido lá, onde quem está na frente da tela é quem compra. No balcão quem
    // está na frente é o OPERADOR, e abrir a página de pagamento ali significaria
    // ele digitando o cartão do cliente — o oposto do que a maquininha existe
    // para evitar. O link é para ENTREGAR: copiar e mandar.
    expect(proof!.isCard).toBe(false);
    expect(proof!.checkoutUrl).toBe("https://pay.example.com/abc");
    expect(proof!.hasProof).toBe(true);
  });

  it("o cartão da loja online continua sendo para ABRIR, não para entregar", () => {
    const proof = paymentProofView({
      method: "card", status: "pending", checkout_url: "https://pay.stripe.com/x",
    } as never);
    expect(proof!.isCard).toBe(true);
    expect(proof!.isLink).toBe(false);
  });
});

describe("vale até — o prazo do link, dito como o operador diz", () => {
  // Terça, 2 de setembro de 2026, 15:00 no fuso local da tela.
  const agora = new Date(2026, 8, 2, 15, 0, 0);
  const local = (y: number, m: number, d: number, h: number, min = 0) => new Date(y, m - 1, d, h, min).toISOString();

  it("hoje, amanhã, e depois o dia da semana com a data curta", () => {
    expect(paymentDeadlineLabel(local(2026, 9, 2, 18), agora)).toBe("hoje às 18h");
    expect(paymentDeadlineLabel(local(2026, 9, 3, 9), agora)).toBe("amanhã às 9h");
    expect(paymentDeadlineLabel(local(2026, 9, 5, 14), agora)).toBe("sáb. 5/9 às 14h");
    expect(paymentDeadlineLabel(local(2026, 9, 10, 8), agora)).toBe("qui. 10/9 às 8h");
  });

  it("minuto só aparece quando não é cheio", () => {
    expect(paymentDeadlineLabel(local(2026, 9, 3, 9, 30), agora)).toBe("amanhã às 9h30");
    expect(paymentDeadlineLabel(local(2026, 9, 3, 0, 5), agora)).toBe("amanhã às 0h05");
  });

  it("'amanhã' é o dia civil seguinte, não 'daqui a 24 h'", () => {
    // Às 23h, um link que vence à 0h30 já é amanhã — e o das 15h de amanhã também.
    const tarde = new Date(2026, 8, 2, 23, 0, 0);
    expect(paymentDeadlineLabel(local(2026, 9, 3, 0, 30), tarde)).toBe("amanhã às 0h30");
    expect(paymentDeadlineLabel(local(2026, 9, 3, 15), tarde)).toBe("amanhã às 15h");
  });

  it("lê o ISO com fuso do servidor e traduz para a hora local da tela", () => {
    // O servidor grava tz-aware (UTC); a tela fala na hora do balcão.
    const utc = new Date(2026, 8, 3, 9, 0, 0).toISOString();
    expect(paymentDeadlineLabel(utc, agora)).toBe("amanhã às 9h");
  });

  it("sem prazo (ou lixo), sem frase", () => {
    expect(paymentDeadlineLabel("", agora)).toBe("");
    expect(paymentDeadlineLabel("ontem", agora)).toBe("");
  });

  it("o comprovante do LINK carrega o prazo; o do Pix, não", () => {
    const link = paymentProofView({
      method: "link",
      status: "pending",
      checkout_url: "https://pay.example.com/abc",
      expires_at: local(2026, 9, 3, 9),
    } as never, agora);
    expect(link!.expiresDisplay).toBe("amanhã às 9h");

    const pix = paymentProofView({
      method: "pix",
      status: "pending",
      copy_paste: "000201",
      expires_at: local(2026, 9, 2, 15, 30),
    } as never, agora);
    expect(pix!.expiresDisplay).toBe("");

    const semPrazo = paymentProofView({
      method: "link",
      status: "pending",
      checkout_url: "https://pay.example.com/abc",
    } as never, agora);
    expect(semPrazo!.expiresDisplay).toBe("");
  });
});

describe("a maquininha e as cédulas", () => {
  const linha = (method: string) => ({
    method,
    label: method,
    icon: "lucide:credit-card",
    amountQ: 2500,
    amountDisplay: "R$ 25,00",
  });

  it("só crédito e débito pedem conferência na maquininha", () => {
    // Pix, dinheiro e link não passam por terminal físico: pedir confirmação
    // neles seria um clique a mais em todo atendimento do balcão.
    const lines = [linha("cash"), linha("credit"), linha("pix"), linha("debit"), linha("link")];
    expect(machineTenderLines(lines).map((l) => l.method)).toEqual(["credit", "debit"]);
  });

  it("cédula perde o centavo, preset quebrado o mantém", () => {
    expect(cashNoteLabel(200)).toBe("R$ 2");
    expect(cashNoteLabel(10000)).toBe("R$ 100");
    expect(cashNoteLabel(250)).toBe(formatBRL(250));
  });
});

describe("a frase da cozinha no checkout conta unidades", () => {
  // ⚠️ Ela contava LINHAS: com três chás numa linha só, dizia "1 item já está na
  // cozinha" — número errado justamente na tela onde o operador confere o que já
  // saiu. E depois da identidade por linha, "linha" virou artefato interno: o
  // mesmo produto ocupa duas, e ninguém fala "linha" em voz alta.
  const linha = (o: Partial<POSCartItem> & { sku: string }) => cartItem(o);

  it("nada enviado: anuncia o que vai sair", () => {
    expect(kitchenHandoffNote([linha({ sku: "CHA", qty: 3 })]))
      .toBe("Ao validar, os 3 itens vão para a cozinha.");
    expect(kitchenHandoffNote([linha({ sku: "CHA", qty: 1 })]))
      .toBe("Ao validar, o item vai para a cozinha.");
  });

  it("encomenda para outro dia: vai para a cozinha no DIA, não ao finalizar", () => {
    expect(kitchenHandoffNote([linha({ sku: "CHA", qty: 1 })], { deferred: true }))
      .toBe("O item vai para a cozinha no dia da encomenda.");
    expect(kitchenHandoffNote([linha({ sku: "CHA", qty: 3 })], { deferred: true }))
      .toBe("Os 3 itens vão para a cozinha no dia da encomenda.");
  });

  it("parte na cozinha: os dois números, ambos em unidades", () => {
    const note = kitchenHandoffNote([
      linha({ sku: "CHA", qty: 3, fired: true, fired_qty: 3 }),
      linha({ sku: "PAO", qty: 2 }),
    ]);
    expect(note).toBe("3 itens já estão na cozinha; mais 2 vão ao validar.");
  });

  it("tudo enviado: fala do total, não de 'todos'", () => {
    expect(kitchenHandoffNote([linha({ sku: "CHA", qty: 3, fired: true, fired_qty: 3 })]))
      .toBe("Os 3 itens já estão na cozinha.");
  });

  it("a linha que encolheu não some da conta: a cozinha tem o que tem", () => {
    // O fogão está fazendo 3; a conta cobra 1. A frase fala do FOGÃO — quem
    // avisa da diferença é o selo âmbar da linha.
    expect(kitchenHandoffNote([linha({ sku: "CHA", qty: 1, fired: true, fired_qty: 3 })]))
      .toBe("Os 3 itens já estão na cozinha.");
  });

  it("carrinho vazio não fala", () => {
    expect(kitchenHandoffNote([])).toBe("");
  });

  it("no balcão, só promete cozinha ao que vai mesmo; pão de vitrine não (beta 05/11, PDV-09)", () => {
    const products = [
      { sku: "CAPU", kitchen_station: "Cafés", kitchen_prep: true },
      { sku: "CROI", kitchen_station: "Encomendas", kitchen_prep: false },
      { sku: "BAG", kitchen_station: "Encomendas", kitchen_prep: false },
      { sku: "AGUA" },
    ];
    const counter = kitchenBoundSkus(products, { counter: true });
    expect(counter).toEqual({ CAPU: "Cafés" });
    expect(kitchenBoundSkus(products, { counter: false })).toEqual({ CAPU: "Cafés", CROI: "Encomendas", BAG: "Encomendas" });

    const goes = (item: POSCartItem) => Boolean(counter[item.sku]);
    expect(kitchenHandoffNote([linha({ sku: "CROI", qty: 4 }), linha({ sku: "BAG", qty: 2 })], { goesToKitchen: goes }))
      .toBe("");
    expect(kitchenHandoffNote([linha({ sku: "CROI", qty: 4 }), linha({ sku: "CAPU", qty: 1 })], { goesToKitchen: goes }))
      .toBe("Ao validar, o item vai para a cozinha.");
  });

  it("a comanda continua vendo a separação: o Enviar dela manda tudo que tem estação (revisão #2152)", () => {
    const products = [
      { sku: "CAPU", kitchen_station: "Cafés", kitchen_prep: true },
      { sku: "SUCO", kitchen_station: "Bar", kitchen_prep: false },
      { sku: "AGUA" },
    ];
    expect(kitchenRoutedSkus(products)).toEqual({ CAPU: "Cafés", SUCO: "Bar" });
  });
});

describe("receiptFiscalHandoffLine — o recibo da encomenda diz quando a nota sai", () => {
  it("fala a mesma frase do servidor (`receipt_escpos._fiscal_handoff_line`)", () => {
    expect(receiptFiscalHandoffLine("awaiting_pickup")).toBe("A nota fiscal sai na retirada.");
    expect(receiptFiscalHandoffLine("awaiting_delivery")).toBe("A nota fiscal sai na entrega.");
  });
  it("venda de balcão e nota já resolvida não ganham frase", () => {
    for (const state of ["queued", "authorized", "not_expected", "awaiting_payment", "failed"] as const) {
      expect(receiptFiscalHandoffLine(state)).toBe("");
    }
  });
});
