import type { ComputedRef, Ref } from "vue";
import { useOnline } from "@vueuse/core";

import type {
  Action,
  POSAddressAutocompleteProjection,
  POSDeliveryFeeQuote,
  POSCartItem,
  POSLineAuthorship,
  POSCheckoutCapabilities,
  POSCloseSaleResponse,
  POSCustomerLookupProjection,
  POSCustomerLookupResponse,
  POSCustomerMergeResponse,
  POSCustomerSearchResponse,
  POSCustomerSearchResult,
  POSCartItemOption,
  POSPaymentDeliveryProjection,
  POSProductProjection,
  POSWeighedEntry,
  POSReceiptIdentityChoice,
  POSProjection,
  POSOverPlanLine,
  POSSaleReviewProjection,
  POSPlanBacking,
  POSScheduleResponse,
  POSSaleReviewResponse,
  PosFiscalState,
  POSTabPayload,
  POSTabProjection,
  SavedAddressProjection,
  StructuredAddressProjection,
} from "~/types/pos";
import {
  actionHref,
  approvalPortrait,
  buildPosSaleIntent,
  cartTotalQ,
  concreteActionHref,
  formatBRL,
  isTotalChangedRefusal,
  moneyInputToQ,
  newLineId,
  POS_SALE_INTENT_VERSION,
  resolvePayment,
  withExpectedTotal,
} from "~/utils/posIntent";
import { cartQtyForSku, productsForOrderDate } from "~/presentation/catalog";
import { fireRefusalView, mergeKitchenState } from "~/presentation/kitchen";
import { lineUnits, productBlockedLabel } from "~/presentation/weighed";
import type { DrawerLockState } from "~/presentation/terminalHealth";
import { hasOptionGroups, lineUnitPriceQ, optionLineName, optionsSignature } from "~/presentation/productOptions";
import { sanitizeTabRef as sanitizeTabRefShape, sortTabs } from "~/presentation/tabBoard";
import { lastBookableDate, resolveWindowLabel, scheduleLabel, type ScheduleWindow } from "~/presentation/schedule";
import { collectionsForFulfillment, paymentProofView } from "~/presentation/payment";
import { pixAskLocked, pixBeingSettled, usePixStatusPoll, type PixStatusRead } from "~/composables/usePixStatusPoll";
import { usePosTenders } from "~/composables/usePosTenders";
import {
  draftAssociationTargetStates,
  nextFreeNumericTabRef,
  numericRefsZeroPaddedTo,
  requiresOpenTabForCart,
  requiresTabBeforeSave,
  tabRefDisallowedChars,
  tabRefMaxLength,
  tabRefPlaceholder,
} from "~/utils/posTabLifecycle";
import { saleTotalView } from "~/presentation/saleTotal";
import { composedAddressLine, emptyAddressDraft } from "~/presentation/address";
import { customerSearchErrorMessage } from "~/presentation/customerSearch";
import { cartNetTotalQ, cashLandedInDrawer, receiptFiscalHandoffLine, receiptItemFromCart, type PosReceiptSnapshot } from "~/presentation/receipt";
import {
  applyLinePrices,
  linesWithoutServerPrices,
  type DiscountPreview,
  type POSLinePrice,
} from "~/presentation/lineDiscounts";
import {
  cancelledSaleNotice, cancelSaleRefusalText, resolveFiscalState, type CardMachineRefundDue, type PosSaleResultSnapshot,
} from "~/presentation/saleResult";
import type {
  CustomerDecision,
  CustomerDecisionField,
  ServerConflictCandidate,
} from "~/presentation/customerDecision";
import {
  conflictDecision,
  conflictTypedSource,
  contactChangeDecision,
  customerMergeDescription,
  decisionFieldFromServer,
  decisionFieldLabel,
} from "~/presentation/customerDecision";
import { receiptContactArmed, receiptSaveOffers } from "~/presentation/receiptContact";
import { closeGuardNotice, type CommittedSale } from "~/presentation/closeGuard";
import { couponRefusalText, normalizeCouponCode } from "~/presentation/coupon";
import { applyLineAuthors } from "~/presentation/lineAuthorship";
import { orderUrl } from "~/presentation/crossAppLinks";
import { crossAppLinkAttrs } from "../../../operator-kit/app/presentation/appLaunch";
import { isInstalledDisplay } from "../../../operator-kit/app/utils/displayMode";
import type { OrderSetupIssue } from "~/presentation/orderSetup";
import { toast } from "vue-sonner";

import { hasPendingLines, keepPendingLines, pendingFields, savedLinesOf, type SavedLines } from "~/utils/pendingLines";
import {
  clearTabDraft,
  draftMatchesServer,
  pickTabDraftFields,
  readTabDraft,
  tabItemsKey,
  writeTabDraft,
  type TabDraft,
  type TabDraftFields,
} from "~/utils/tabDraft";
import type { ManagerApproval } from "~/composables/usePosCashSession";
import { pendingPixDeadlineMs, pendingPixExpired, readPendingPix, writePendingPix, type PendingPix } from "~/utils/pendingPixStore";
import { sourceReleasedMessage } from "~/presentation/moveLines";
import { tabTitleView } from "~/presentation/tabTitle";
import {
  OFFLINE_SALE_OFF_REASON,
  OFFLINE_SALES_LIST_LABEL,
  offlineSaleBlockers,
  offlineSaleOffReason,
  offlinePaymentLabel,
  offlineSaleLabel,
  offlineSaleReview,
} from "~/presentation/offlineSales";

type FulfillmentType = "pickup" | "delivery";
type PaymentCollection = "terminal" | "on_delivery";
const CLOSE_OUTCOME_UNCERTAIN_STORAGE_KEY = "shopman:pos:close-outcome-uncertain";
const CLOSE_GUARD_LOCK_NAME = "shopman:pos:close-sale";
/** A venda de Pix sozinho nasceu e o Pix não (``pos_sale_recovery.CHARGE_NOT_CREATED``). */
const CHARGE_NOT_CREATED = "sale_charge_not_created";
/** A venda foi cancelada sem ninguém pagar (`pos_sale_recovery.SALE_CANCELLED_UNCHARGED`): vender de novo. */
const SALE_CANCELLED_UNCHARGED = "sale_cancelled_uncharged";

type CloseGuardState = "pending" | "uncertain";

interface CloseGuardMarker {
  client_request_id: string;
  owner_id: string;
  state: CloseGuardState;
  recorded_at: string;
  /**
   * O corpo EXATO do fechamento que ficou sem resposta. É o que "Conferir agora"
   * reenvia: o mesmo corpo com o mesmo `client_request_id`, e o servidor (que é
   * idempotente por essa chave) devolve o pedido se ele nasceu, ou fecha agora se
   * não nasceu. Sem ele (marcador antigo) só resta a conferência manual.
   */
  body?: Record<string, unknown>;
  /**
   * A venda precisava de gerente. O corpo acima NÃO leva a assinatura (o PIN não
   * fica no `localStorage`, P1-4): a conferência pede o gerente de novo, e este é
   * o valor que ele vê no diálogo. Só números e códigos, nada que autorize.
   */
  approval?: CloseGuardApprovalView;
  /**
   * A venda de Pix sozinho nasceu e o Pix não (`sale_charge_not_created`). O aviso
   * troca "resultado não confirmado" por "O Pix não foi gerado", com as saídas.
   */
  charge_not_created_order_ref?: string;
  /**
   * O 409 com `order_created` (#5504): a venda nasceu e o pagamento não ficou
   * registrado. O aviso diz o pedido e a frase do servidor, também depois de
   * recarregar a página.
   */
  committed_sale?: CommittedSale;
}

function textOf(value: Record<string, unknown>, key: string): string {
  return typeof value[key] === "string" ? value[key] as string : "";
}

/** A recusa do servidor com `order_created` e `order_ref`, como a tela a guarda; senão `null`. */
function committedSaleOf(failure: unknown): CommittedSale | null {
  const value = (failure && typeof failure === "object" ? failure : {}) as Record<string, unknown>;
  const orderRef = textOf(value, "order_ref");
  if (value.order_created !== true || !orderRef) return null;
  return { orderRef, code: textOf(value, "code"), message: textOf(value, "message"), recovery: textOf(value, "recovery") };
}

/** A venda criada lida de volta do marcador; o que não tem pedido não volta. */
function storedCommittedSale(stored: unknown): CommittedSale | null {
  const value = (stored && typeof stored === "object" ? stored : {}) as Record<string, unknown>;
  const orderRef = textOf(value, "orderRef");
  if (!orderRef) return null;
  return { orderRef, code: textOf(value, "code"), message: textOf(value, "message"), recovery: textOf(value, "recovery") };
}

/** O que o diálogo do gerente mostra ao reconferir uma venda que pedia gerente. */
export interface CloseGuardApprovalView {
  discount_q: number;
  threshold_q: number;
  reasons: string[];
  house_account_limit: POSSaleReviewProjection["house_account_limit"] | null;
  /** Encomenda acima do plano: as linhas com os dois números que o gerente vê. */
  over_plan: POSOverPlanLine[];
}

const NO_APPROVAL_FIGURES: CloseGuardApprovalView = {
  discount_q: 0, threshold_q: 0, reasons: [], house_account_limit: null, over_plan: [],
};

function closeGuardApprovalView(raw: unknown): CloseGuardApprovalView | undefined {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return undefined;
  const view = raw as Partial<CloseGuardApprovalView>;
  return {
    discount_q: Number(view.discount_q) || 0,
    threshold_q: Number(view.threshold_q) || 0,
    reasons: Array.isArray(view.reasons) ? view.reasons.filter((reason) => typeof reason === "string") : [],
    house_account_limit: view.house_account_limit && typeof view.house_account_limit === "object"
      ? view.house_account_limit
      : null,
    over_plan: Array.isArray(view.over_plan)
      ? view.over_plan.filter((line): line is POSOverPlanLine => !!line && typeof line === "object" && typeof line.sku === "string")
      : [],
  };
}

/** O corpo do fechamento SEM a assinatura do gerente: é o que pode ir ao disco. */
function withoutManagerApproval(body: Record<string, unknown>): Record<string, unknown> {
  if (!("manager_approval" in body)) return body;
  const { manager_approval: _signature, ...rest } = body;
  return rest;
}

interface CloseGuardRead {
  marker: CloseGuardMarker | null;
  storageAvailable: boolean;
}

function readCloseOutcomeUncertain(): CloseGuardRead {
  try {
    const storage = globalThis.localStorage;
    if (!storage) return { marker: null, storageAvailable: false };
    const raw = storage.getItem(CLOSE_OUTCOME_UNCERTAIN_STORAGE_KEY);
    if (!raw) return { marker: null, storageAvailable: true };
    const parsed = JSON.parse(raw) as Partial<CloseGuardMarker>;
    // Marcadores da primeira versão não tinham state/owner. Eles continuam
    // bloqueando como outcome incerto e só saem por reconciliação explícita.
    const approval = closeGuardApprovalView(parsed.approval);
    const committed = storedCommittedSale(parsed.committed_sale);
    const marker: CloseGuardMarker = {
      client_request_id: typeof parsed.client_request_id === "string" ? parsed.client_request_id : "",
      owner_id: typeof parsed.owner_id === "string" ? parsed.owner_id : "",
      state: parsed.state === "pending" ? "pending" : "uncertain",
      recorded_at: typeof parsed.recorded_at === "string" ? parsed.recorded_at : "",
      ...(isReplayableCloseBody(parsed.body, parsed.client_request_id) ? { body: withoutManagerApproval(parsed.body) } : {}),
      ...(approval ? { approval } : {}),
      ...(typeof parsed.charge_not_created_order_ref === "string" && parsed.charge_not_created_order_ref
        ? { charge_not_created_order_ref: parsed.charge_not_created_order_ref }
        : {}),
      ...(committed ? { committed_sale: committed } : {}),
    };
    // O marcador gravado antes do WP-E1 levava o PIN do gerente no corpo. Ele sai
    // do disco na primeira leitura; a conferência daquela venda pede o gerente.
    if (parsed.body && typeof parsed.body === "object" && "manager_approval" in parsed.body) {
      marker.approval ||= { ...NO_APPROVAL_FIGURES };
      try {
        storage.setItem(CLOSE_OUTCOME_UNCERTAIN_STORAGE_KEY, JSON.stringify(marker));
      } catch {
        // silêncio-deliberado: a leitura continua valendo (o corpo em memória já
        // está sem o PIN) e a próxima leitura tenta regravar de novo.
      }
    }
    return { marker, storageAvailable: true };
  } catch {
    // Falha fechada: sem conseguir ler o marcador, não há prova de que uma
    // cobrança anterior terminou. A estação só volta após reconciliação.
    return { marker: null, storageAvailable: false };
  }
}

/** Só se reenvia o corpo que carrega a MESMA chave do marcador. */
function isReplayableCloseBody(body: unknown, clientRequestId: unknown): body is Record<string, unknown> {
  return Boolean(body) && typeof body === "object" && !Array.isArray(body)
    && typeof clientRequestId === "string" && clientRequestId !== ""
    && (body as Record<string, unknown>).client_request_id === clientRequestId;
}

function persistCloseGuard(marker: CloseGuardMarker): boolean {
  try {
    const storage = globalThis.localStorage;
    if (!storage) return false;
    const encoded = JSON.stringify(marker);
    storage.setItem(CLOSE_OUTCOME_UNCERTAIN_STORAGE_KEY, encoded);
    // setItem pode ser interceptado por storage degradado. Só há garantia se a
    // mesma prova for lida de volta antes de qualquer chamada de fechamento.
    return storage.getItem(CLOSE_OUTCOME_UNCERTAIN_STORAGE_KEY) === encoded;
  } catch {
    // silêncio-deliberado: o false vira a mensagem "Este navegador não conseguiu ativar a proteção contra cobrança duplicada" e o fechamento não segue
    return false;
  }
}

function sameCloseGuardOwner(marker: CloseGuardMarker | null, expected: CloseGuardMarker): boolean {
  return marker?.owner_id === expected.owner_id
    && marker.client_request_id === expected.client_request_id;
}

function transitionOwnedCloseGuard(expected: CloseGuardMarker, state: CloseGuardState): boolean {
  const current = readCloseOutcomeUncertain();
  if (!current.storageAvailable || !sameCloseGuardOwner(current.marker, expected)) return false;
  return persistCloseGuard({ ...expected, state, recorded_at: new Date().toISOString() });
}

function clearPersistedCloseOutcomeUncertain(expected?: CloseGuardMarker): boolean {
  try {
    const storage = globalThis.localStorage;
    if (!storage) return false;
    if (expected) {
      const current = readCloseOutcomeUncertain();
      if (!current.storageAvailable || !sameCloseGuardOwner(current.marker, expected)) return false;
    }
    storage.removeItem(CLOSE_OUTCOME_UNCERTAIN_STORAGE_KEY);
    return storage.getItem(CLOSE_OUTCOME_UNCERTAIN_STORAGE_KEY) === null;
  } catch {
    // silêncio-deliberado: o false mantém a guarda e põe a mensagem de falha na tela (releaseOwnedCloseGuard)
    return false;
  }
}

interface PosSaleDeps {
  /** Read-side slices of the terminal Projection (from usePosTerminal). */
  pos: ComputedRef<POSProjection | null>;
  tabs: ComputedRef<POSTabProjection[]>;
  actions: ComputedRef<Action[]>;
  refresh: () => Promise<void>;
  /** Relê só o quadro de comandas (`?only=tabs`); sem ele, a releitura inteira. */
  refreshTabs?: () => Promise<void>;
  /** Command transport (REST + Action) — created in the shell setup. */
  action: {
    call: <T = unknown>(
      path: string,
      options?: { method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE"; body?: Record<string, unknown>; timeoutMs?: number },
    ) => Promise<T>;
  };
  apiPath: (path: string) => string;
  requestHeaders: Record<string, string> | undefined;
  /** Absolute Gestor de Pedidos (orders app) origin for the post-sale "open in gestor" link. */
  ordersUrl: ComputedRef<string>;
  /** O estado da trava agora (`drawerLockState`); a sonda do agente mora na tela (DEV-2026-1486). */
  drawerLockStatus?: () => DrawerLockState;
  /** "Testar a gaveta" da trava que não viu o pulso (DEV-2026-1526). */
  testDrawer?: () => void;
  /** O aviso da cozinha (`usePosKitchenSignal`, que o shell alimenta pelo SSE): a
   *  comanda aberta relê o estado da cozinha das linhas dela. */
  kitchenSignal?: Ref<{ sessionKey: string; seq: number }>;
}

/** O destino de uma venda nova: onde se entrega e a taxa combinada para lá. */
const newDeliveryPlace = () => ({
  deliveryAddress: "",
  deliveryAddressStructured: {} as StructuredAddressProjection,
  deliveryStreetNumber: "",
  deliveryNeighborhood: "",
  deliveryComplement: "",
  deliveryInstructions: "",
  // A EXCEÇÃO da taxa, quando o operador a assume. Vazio: a taxa que o servidor resolveu.
  deliveryFeeOverrideInput: "",
  deliveryFeeOverride: false,
});

/** Os dados do cliente numa venda nova: tudo que é de quem compra, fora o cadastro (`customerRef`). */
const newCustomerData = () => ({
  customerName: "",
  customerPhone: "",
  customerTaxId: "",
  invoiceTaxId: "",
  /** "CPF na nota?" — pergunta do cliente, lembrada por `fiscal_prefs`. */
  wantsCpfOnInvoice: false,
  customerEmail: "",
  customerMemoryAction: "",
  receiptEmail: "",
  // A ORDEM de guardar o contato do comprovante no cadastro. `null` = o
  // operador ainda NÃO tocou, e vale o padrão da oferta (marcado só quando
  // não há cliente identificado — decisão do dono). Sem esta distinção, o
  // padrão seria reimposto a cada tecla e desfaria o desmarque de quem já
  // tinha respondido.
  saveReceiptContact: null as boolean | null,
  saveReceiptTaxId: null as boolean | null,
  // A SEGUNDA palavra sobre o CPF divergente. Marcar a caixa diz "quero"; isto
  // diz "eu sei o que isso troca". Só o CPF a exige — e-mail muda, CPF não —,
  // e sem ela a ordem não viaja: a fricção seria decorativa se o interruptor
  // bastasse.
  confirmReceiptTaxId: false,
});

/**
 * Write-side of the POS sale: the open comanda's draft (`cart`) and every
 * session command (add/qty/discount, open/save/clear/rename/move/fire,
 * checkout/close, cash shift) emitted as idempotent intents via `action.call`
 * over the Projection's `Action[]`. The shell owns the Nuxt-bound primitives
 * (`action`/`apiPath`/`requestHeaders`/`ordersUrl`) and passes them in, so
 * this stays a plain composable (no Nuxt composable runs after the shell's
 * `await`). It emits commands and tracks local draft state; the orchestrator
 * decides lifecycle/policy. Screens bind to the returned state and handlers.
 */
export function usePosSale(deps: PosSaleDeps) {
  const { pos, tabs, actions, refresh, action, apiPath, requestHeaders, ordersUrl } = deps;
  const refreshTabs = deps.refreshTabs ?? refresh;
  const confirmNewOrder = useConfirm();

  // O momento mais comum de abrir a gaveta é dar troco. Antes o único jeito era
  // a chave física — ou o gancho "abrir ao imprimir" do driver, que só dispara
  // se o operador lembrar de clicar imprimir. Falha silenciosa exatamente no
  // momento em que a mão já está esperando.
  const drawer = useCounterAgent(pos);
  // A trava da gaveta: o PDV recusa INICIAR a próxima venda enquanto SABE que a
  // gaveta está aberta. Vive num composable próprio (regras + diálogo); aqui só
  // se decide ONDE ela morde — no `openTab` E no primeiro item de uma venda sem
  // comanda, que neste balcão é a venda comum (ver `addProduct`).
  const drawerLock = useDrawerLock({ drawer, actions, action, lockState: deps.drawerLockStatus, testDrawer: deps.testDrawer });
  // Abrir a gaveta com autoria, de qualquer posto: no Balcão pelo agente local,
  // no tablet pelo relay do servidor. Toda abertura entra no livro-caixa.
  const drawerOpening = useDrawerOpening({ pos, actions, action, drawer });
  // O olho da hora morta: a trava só age quando alguém tenta vender, e gaveta
  // aberta no balcão parado não seria vista por ninguém.
  useDrawerIdleWatch({
    drawer,
    actions,
    action,
    minutes: computed(() => Number(pos.value?.cash_drawer?.idle_open_alert_minutes ?? 0)),
    blocked: computed(() => drawerLock.open.value),
    onUnknown: (state) => drawerLock.noteUnknown(state),
  });

  // A VENDA SEM CONEXÃO (WP-PDV-SEM-CONEXAO): a fila local que guarda a venda de
  // balcão feita sem rede e a reenvia, idempotente, quando a conexão volta.
  /**
   * A chave da loja (`offline_sale_enabled`, na projeção que a tela já carrega).
   * Desligada (o padrão, até existir NFC-e em contingência), sem rede o balcão
   * não cobra nem guarda venda: avisa e espera a conexão voltar.
   */
  const offlineSaleEnabled = computed(() => pos.value?.offline_sale_enabled === true);
  const offlineSales = usePosOfflineSales({ saleEnabled: () => offlineSaleEnabled.value });
  /**
   * Sem conexão AGORA: o navegador fora da rede OU o servidor fora do alcance
   * (wi-fi de pé, link caído). O mesmo sinal da faixa "Sem conexão" do kit.
   */
  const connectivity = useConnectivity();
  const reachability = connectivity.reachability;
  const offlineNow = () => import.meta.client
    && (globalThis.navigator?.onLine === false || !reachability.reachable.value);
  /**
   * A falha foi de TRANSPORTE (sem resposta, tempo esgotado, BFF sem o Django)?
   * Relata ao `useReachability` (o balcão passa ao modo sem conexão) e responde.
   * Antes só `navigator.onLine === false` contava: com o wi-fi de pé e o link
   * caído, toda venda caía em "resultado incerto" e travava o balcão.
   */
  const linkLost = (error: unknown) => import.meta.client && reachability.noteFailure(error);
  /**
   * A razão que barra Pagamento, Cobrar e Validar AGORA: sem rede e com a venda
   * sem conexão desligada na loja. Vazia quando a venda pode seguir.
   */
  const saleBlockedReason = computed(() => offlineSaleOffReason({
    online: connectivity.isOnline.value !== false,
    saleEnabled: offlineSaleEnabled.value,
  }));
  /**
   * Quando a tela leu os preços pela última vez: a nota do total sem conexão.
   * `useState`, e não `ref`: nasce na renderização do servidor e viaja no HTML.
   * A tela de venda que abre sem conexão (o HTML guardado pelo service worker)
   * traz a hora em que AQUELA leitura foi feita, e não a hora em que abriu.
   */
  const pricesAt = useState("pos-prices-at", () => new Date().toISOString());
  // A tela de resultado de uma venda guardada passa a dizer o pedido quando a
  // fila a envia (a venda pode subir com a tela ainda de pé).
  watch(() => offlineSales.sentOrderRefs.value, (sent) => {
    const offline = result.value?.offline;
    if (!offline || offline.sentOrderRef || !sent[offline.id]) return;
    result.value = { ...result.value!, offline: { ...offline, sentOrderRef: sent[offline.id] } };
  });
  watch(() => pos.value?.products, () => { pricesAt.value = new Date().toISOString(); });

  const tabInput = ref("");
  const busy = ref(false);
  const saving = ref(false);
  // Autosave FALHOU (wi-fi caiu): a comanda tem itens não persistidos. Antes o
  // erro era engolido (.catch(() => {})) e o operador seguia lançando itens numa
  // comanda que não estava sendo salva. A UI mostra um chip "não salvo".
  const unsaved = ref(false);
  /** Com a comanda mudada em outro dispositivo, repetir o gesto não dá certo: a saída é o aviso da tela. */
  const TAB_CONFLICT_WAY_OUT = "A comanda mudou em outro dispositivo. Os itens seguem na tela: toque em Descartar minhas alterações e atualizar, no aviso do topo.";
  const tabConflict = ref(false);
  /** A recusa que prendeu a comanda: o gesto seguinte repete o motivo dela, e não um genérico. */
  let tabRefusal: unknown = null;
  function holdTab(error: unknown) {
    tabConflict.value = true;
    tabRefusal = error;
  }
  /**
   * A versão velha prende a comanda: outro dispositivo gravou (o 409 da versão, com ou sem o código).
   * O dado recusado (CPF, cliente) não prende: se corrige e se grava de novo.
   */
  const refusedByVersion = (error: unknown) => {
    const code = httpErrorCode(error);
    return code ? ["tab_revision_conflict", "tab_revision_required"].includes(code) : httpError(error).status === 409;
  };
  // Auto-persist the comanda (Odoo-style): no manual "Salvar". tabLoading guards
  // against re-saving right after a programmatic load (setFromTabPayload).
  const tabLoading = ref(false);
  // A conta da comanda que ESTA estação pôs em uso (a abertura voltou `created`).
  // É a única que sair vazia devolve ao quadro (#2443).
  let createdHereSessionKey = "";
  // Os itens que o servidor tem desta comanda, pela última leitura ou gravação aceita:
  // é a base do rascunho do dispositivo (#3315, `utils/tabDraft`).
  let serverItemsKey = "";
  /** As linhas como a última gravação aceita (ou a leitura) as deixou: contra elas se vê o que falta gravar. */
  let savedLines: SavedLines = new Map();
  /** O mesmo para cliente, entrega e observação. */
  let savedFields: TabDraftFields | null = null;
  /** E para o desconto da venda, como a última gravação o levou. */
  let savedDiscount = "";
  const firing = ref(false);
  const renamingTab = ref(false);
  const cancellingSale = ref(false);
  const cancelSaleReason = ref("");
  const cancelSaleDialogOpen = ref(false);
  const cancelSaleError = ref("");
  // A tentativa de cancelamento em curso: o MESMO pedido com o MESMO motivo
  // reusa o `client_request_id`, e o servidor devolve a resposta da primeira
  // vez em vez de cancelar (ou reabrir) de novo quando a resposta se perdeu.
  let cancelSaleAttempt: { orderRef: string; reason: string; id: string } | null = null;
  const lookupBusy = ref(false);
  const serverError = ref("");
  // Errors surface as a dismissible floating toast (UI Thing Sonner), not an
  // inline banner. Clear the ref after showing so it doesn't linger.
  watch(serverError, (message) => {
    if (!message) return;
    toast.error(message);
    serverError.value = "";
  });
  // Falha de aprovação gerencial (PIN inválido/necessário): NÃO é um toast que some
  // — reabre o diálogo de autorização com a mensagem, senão o CTA vira "Validar" e
  // reenvia o mesmo PIN errado para sempre (beco sem saída).
  const managerApprovalError = ref("");
  // O servidor recusou com `focus: "customer"` (ex.: agendado sem cliente):
  // além do toast, a tela ABRE a identificação — motivo sem caminho de um
  // toque é beco sem saída, mesma filosofia do diálogo do gerente. Nonce, não
  // boolean: duas recusas seguidas precisam abrir duas vezes.
  const customerFocusNonce = ref(0);
  // O resultado da venda fechada — a TELA DE RESULTADO fica de pé enquanto ele
  // existe. `changeQ` é o troco CONGELADO no instante do fechamento (o cart
  // reseta logo depois e o troco computado voltaria a zero): uma fonte só para
  // o palco do operador e a tela do cliente.
  const result = ref<PosSaleResultSnapshot | null>(null);
  // O Django respondeu ao close, mas sem a prova mínima (`ok + order_ref`).
  // Repetir o mesmo gesto no escuro pode cobrar duas vezes; só a confirmação
  // explícita de que pedido e pagamento foram conferidos libera nova tentativa.
  // Começa falso também durante hydration; a página restaura localStorage no
  // mounted para o HTML do servidor não divergir do primeiro render do cliente.
  const closeOutcomeUncertain = ref(false);
  const closeGuardPending = ref(false);
  const closeGuardFailureMessage = ref("");
  // A cobrança em voo é DESTA aba: ela segura a trava e espera o servidor. O
  // marcador existe (é o que protege um reload no meio), mas não há o que
  // avisar — é o caminho feliz de toda venda. Sem esta distinção a faixa
  // vermelha "Cobrança em processamento ou interrompida" acendia em TODA
  // venda, durante o POST, com um botão de liberar a trava no meio da própria
  // cobrança.
  const closeInFlight = ref(false);
  // Outra aba deste navegador segura a trava agora (Web Locks). Distingue
  // "outra aba está cobrando" (espere) de "a aba que cobrava caiu" (confira).
  const closeGuardHeldElsewhere = ref(false);
  // A venda de Pix sozinho que nasceu sem o Pix: o aviso diz isto e oferece as
  // duas saídas. Lido do marcador, para sobreviver a recarregar a página.
  const chargeNotCreatedOrderRef = ref("");
  // A venda que nasceu sem o pagamento registrado (409 com `order_created`).
  const committedSale = ref<CommittedSale | null>(null);
  // O que não nasceu (o Pix da venda ou o link da encomenda), pelo corpo guardado.
  const notCreatedArtifact = ref<"pix" | "link">("pix");
  function artifactOf(marker: CloseGuardMarker | null | undefined): "pix" | "link" {
    return marker?.body?.payment_method === "link" ? "link" : "pix";
  }
  const closeOutcomeUncertainMessage = "Não foi possível confirmar o resultado desta venda. Confira o pedido e o pagamento antes de qualquer nova cobrança. Não repita esta venda.";
  const closeGuardUnavailableMessage = "Este navegador não conseguiu ativar a proteção contra cobrança duplicada. Nenhuma cobrança foi iniciada. Confira o armazenamento do navegador e reconcilie a venda antes de tentar novamente.";
  const closeGuardCoordinationUnavailableMessage = "Este navegador não oferece a coordenação segura entre abas exigida para cobrar. Nenhuma cobrança foi iniciada. Atualize o navegador ou use uma estação compatível.";
  const closeGuardActiveMessage = "Outra aba deste PDV está validando uma venda. Aguarde o resultado naquela aba antes de tentar de novo.";
  const closeGuardReconciliationFailedMessage = "Não foi possível registrar a reconciliação porque o armazenamento do navegador está indisponível. A proteção continua ativa e nenhuma nova cobrança será iniciada.";

  // Quem segura a trava agora? `navigator.locks.query()` responde sem pegá-la.
  // Sem a consulta, o conservador é supor que alguém está cobrando: o aviso
  // manda esperar, e liberar continua exigindo pegar a trava.
  async function probeCloseLockHolder(): Promise<void> {
    if (!closeGuardPending.value || closeInFlight.value) {
      closeGuardHeldElsewhere.value = false;
      return;
    }
    const lockManager = globalThis.navigator?.locks;
    if (!lockManager?.query) {
      closeGuardHeldElsewhere.value = true;
      return;
    }
    try {
      const snapshot = await lockManager.query();
      const held = Boolean(snapshot.held?.some((lock) => lock.name === CLOSE_GUARD_LOCK_NAME));
      closeGuardHeldElsewhere.value = held && closeGuardPending.value && !closeInFlight.value;
    } catch {
      closeGuardHeldElsewhere.value = true;
    }
  }

  function restoreUncertainClose(): Promise<void> {
    // A aba que está cobrando não se corrige pelo que ela mesma gravou: o
    // evento `storage` não chega a quem escreveu, mas o mount pode.
    if (closeInFlight.value) return Promise.resolve();
    const guard = readCloseOutcomeUncertain();
    closeOutcomeUncertain.value = !guard.storageAvailable || Boolean(guard.marker);
    closeGuardPending.value = guard.marker?.state === "pending";
    closeGuardFailureMessage.value = guard.storageAvailable ? "" : closeGuardUnavailableMessage;
    closeRecheckAvailable.value = Boolean(guard.marker?.body);
    chargeNotCreatedOrderRef.value = guard.marker?.charge_not_created_order_ref || "";
    committedSale.value = guard.marker?.committed_sale || null;
    notCreatedArtifact.value = artifactOf(guard.marker);
    if (!guard.storageAvailable) serverError.value = closeGuardUnavailableMessage;
    return probeCloseLockHolder();
  }

  function establishCloseGuard(body: Record<string, unknown>, approval?: CloseGuardApprovalView): CloseGuardMarker | null {
    const marker: CloseGuardMarker = {
      client_request_id: cart.clientRequestId,
      owner_id: newClientRequestId(),
      state: "pending",
      recorded_at: new Date().toISOString(),
      // O guarda vai ao `localStorage`: nunca com a assinatura do gerente.
      ...(isReplayableCloseBody(body, cart.clientRequestId) ? { body: withoutManagerApproval(body) } : {}),
      ...(approval ? { approval } : {}),
    };
    closeOutcomeUncertain.value = true;
    closeGuardPending.value = true;
    if (persistCloseGuard(marker)) {
      closeGuardFailureMessage.value = "";
      return marker;
    }
    closeGuardPending.value = false;
    closeGuardFailureMessage.value = closeGuardUnavailableMessage;
    serverError.value = closeGuardUnavailableMessage;
    return null;
  }

  function releaseOwnedCloseGuard(marker: CloseGuardMarker, failureMessage = closeGuardUnavailableMessage): boolean {
    if (!clearPersistedCloseOutcomeUncertain(marker)) {
      closeOutcomeUncertain.value = true;
      closeGuardPending.value = false;
      closeGuardFailureMessage.value = failureMessage;
      serverError.value = failureMessage;
      return false;
    }
    closeOutcomeUncertain.value = false;
    closeGuardPending.value = false;
    closeGuardFailureMessage.value = "";
    return true;
  }

  /** A venda nasceu e o Pix não: o marcador passa a dizer isto (a trava fica). */
  function rememberChargeNotCreated(orderRef: string) {
    chargeNotCreatedOrderRef.value = orderRef;
    const current = readCloseOutcomeUncertain();
    notCreatedArtifact.value = artifactOf(current.marker);
    if (current.storageAvailable && current.marker) {
      persistCloseGuard({ ...current.marker, charge_not_created_order_ref: orderRef });
    }
  }

  /** A venda nasceu e o pagamento não ficou registrado: o marcador passa a dizer isto (a trava fica). */
  function rememberCommittedSale(sale: CommittedSale) {
    const current = readCloseOutcomeUncertain();
    const saved = current.storageAvailable && Boolean(current.marker)
      && persistCloseGuard({ ...current.marker!, committed_sale: sale });
    // Sem gravar, o fato vive só nesta aba: o aviso diz isto em vez de calar.
    committedSale.value = saved ? sale : { ...sale, unsaved: true };
  }

  function markOwnedCloseGuardUncertain(marker: CloseGuardMarker) {
    transitionOwnedCloseGuard(marker, "uncertain");
    closeRecheckAvailable.value = Boolean(marker.body);
    closeOutcomeUncertain.value = true;
    closeGuardPending.value = false;
    closeGuardFailureMessage.value = "";
  }

  async function acknowledgeUncertainClose(): Promise<boolean> {
    const lockManager = globalThis.navigator?.locks;
    if (!lockManager?.request) {
      closeOutcomeUncertain.value = true;
      closeGuardFailureMessage.value = closeGuardCoordinationUnavailableMessage;
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return false;
    }
    try {
      return await lockManager.request(CLOSE_GUARD_LOCK_NAME, { ifAvailable: true }, (lock) => {
        if (!lock) {
          closeGuardHeldElsewhere.value = true;
          serverError.value = closeGuardActiveMessage;
          return false;
        }
        closeGuardHeldElsewhere.value = false;
        const current = readCloseOutcomeUncertain();
        if (!current.storageAvailable) {
          closeOutcomeUncertain.value = true;
          closeGuardPending.value = false;
          closeGuardFailureMessage.value = closeGuardReconciliationFailedMessage;
          serverError.value = closeGuardReconciliationFailedMessage;
          return false;
        }
        if (current.marker && !clearPersistedCloseOutcomeUncertain()) {
          closeOutcomeUncertain.value = true;
          closeGuardPending.value = false;
          closeGuardFailureMessage.value = closeGuardReconciliationFailedMessage;
          serverError.value = closeGuardReconciliationFailedMessage;
          return false;
        }
        closeOutcomeUncertain.value = false;
        closeGuardPending.value = false;
        closeGuardFailureMessage.value = "";
        serverError.value = "";
        return true;
      });
    } catch {
      closeOutcomeUncertain.value = true;
      closeGuardFailureMessage.value = closeGuardCoordinationUnavailableMessage;
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return false;
    }
  }

  // RECEBER DE OUTRA FORMA: a venda de Pix sozinho cujo Pix não nasceu sai (o
  // servidor confere que nada foi cobrado e solta o estoque), a trava sai junto,
  // e o carrinho segue na tela sem o Pix, com chave nova: a próxima validação é
  // outra venda, em dinheiro ou cartão. Na encomenda cujo link não nasceu, o mesmo
  // gesto se chama "Cancelar encomenda".
  /** O servidor disse que a venda foi cancelada e nada foi cobrado: a trava sai, e a sacola fica para outra venda. */
  function releaseUnchargedSale(artifact: "pix" | "link", says: string): boolean {
    if (!clearPersistedCloseOutcomeUncertain()) {
      serverError.value = closeGuardReconciliationFailedMessage;
      return false;
    }
    closeOutcomeUncertain.value = false;
    closeGuardPending.value = false;
    closeGuardFailureMessage.value = "";
    chargeNotCreatedOrderRef.value = "";
    serverError.value = "";
    cart.paymentTenders = cart.paymentTenders.filter((tender) => tender.method !== artifact);
    cart.clientRequestId = "";
    invalidateReview();
    toast.info(says);
    return true;
  }

  const payAnotherWayBusy = ref(false);
  async function payAnotherWay(): Promise<boolean> {
    const orderRef = chargeNotCreatedOrderRef.value;
    if (!orderRef || payAnotherWayBusy.value) return false;
    const lockManager = globalThis.navigator?.locks;
    if (!lockManager?.request) {
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return false;
    }
    const link = notCreatedArtifact.value === "link";
    payAnotherWayBusy.value = true;
    try {
      return await lockManager.request(CLOSE_GUARD_LOCK_NAME, { ifAvailable: true }, async (lock) => {
        if (!lock) {
          closeGuardHeldElsewhere.value = true;
          serverError.value = closeGuardActiveMessage;
          return false;
        }
        let released: { ok?: unknown; order_ref?: unknown } | null;
        try {
          released = await action.call<{ ok?: unknown; order_ref?: unknown } | null>(
            `/api/v1/backstage/pos/orders/${encodeURIComponent(orderRef)}/pay-another-way/`,
            { body: {} },
          );
        } catch (error) {
          // A recusa diz o fato e o próximo passo (message + recovery do servidor).
          const failure = (httpError(error).data as { error?: { message?: string; recovery?: string } } | null)?.error;
          serverError.value = [failure?.message, failure?.recovery].filter(Boolean).join(" ")
            || httpErrorMessage(error, link
              ? "Não deu para cancelar a encomenda agora. Tente de novo."
              : "Não deu para desfazer a venda agora. Tente de novo.");
          return false;
        }
        // Só a confirmação do servidor solta a trava: sem ela, a venda pode seguir de pé.
        if (released?.ok !== true || released.order_ref !== orderRef) {
          serverError.value = link
            ? "Não deu para confirmar que a encomenda foi cancelada. Confira nas Últimas vendas antes de cobrar de novo."
            : "Não deu para confirmar que a venda foi desfeita. Confira nas Últimas vendas antes de cobrar de novo.";
          return false;
        }
        return releaseUnchargedSale(link ? "link" : "pix", link
          ? `Encomenda ${orderRef} cancelada, nada foi cobrado.`
          : `Venda ${orderRef} desfeita, nada foi cobrado. Escolha outra forma de pagamento.`);
      });
    } catch {
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return false;
    } finally {
      payAnotherWayBusy.value = false;
    }
  }

  // CONFERIR AGORA: a venda que ficou sem resposta (tempo esgotado, servidor fora,
  // 5xx) não espera a conferência manual. O PDV reenvia o MESMO corpo com a MESMA
  // chave (`client_request_id`), e o servidor, idempotente por ela, devolve o
  // pedido se ele nasceu ou fecha agora se não nasceu: nunca cobra duas vezes.
  // Só a resposta que PROVA o pedido (`ok + order_ref`) solta a trava; qualquer
  // outra coisa a mantém, e o operador segue com a conferência manual.
  const closeRecheckBusy = ref(false);
  const closeRecheckAvailable = ref(false);
  function syncCloseRecheckAvailable() {
    closeRecheckAvailable.value = Boolean(readCloseOutcomeUncertain().marker?.body);
  }
  watch(closeOutcomeUncertain, (blocked) => {
    if (!import.meta.client) return;
    if (blocked) syncCloseRecheckAvailable();
    else {
      closeRecheckAvailable.value = false;
      chargeNotCreatedOrderRef.value = "";
      committedSale.value = null;
    }
  });
  const closeRecheckStillUnknownMessage = "A venda ainda não teve resposta. Ela segue protegida contra cobrança dupla, e conferimos de novo quando a conexão voltar.";
  // O reenvio voltou com outra coisa que não o pedido: a resposta do servidor
  // descreve a tentativa NOVA, não a primeira, e por isso não se mostra crua.
  const closeRecheckNotConfirmedMessage = "A conferência não confirmou o pedido. Confira no Gestor se ele foi criado antes de cobrar de novo.";

  /** O servidor mandou uma frase (detail ou error.message) junto da falha? */
  function serverSaidSomething(error: unknown): boolean {
    const data = httpError(error).data as { detail?: unknown; error?: { message?: unknown } } | null;
    return (typeof data?.detail === "string" && data.detail !== "")
      || (typeof data?.error?.message === "string" && data.error.message !== "");
  }

  // A venda que ficou sem resposta pedia gerente: o corpo guardado não tem a
  // assinatura (P1-4), e a conferência só sai com o gerente assinando de novo.
  // Enquanto isto não é `null`, a página mostra o diálogo dele com este valor.
  const closeRecheckApproval = ref<CloseGuardApprovalView | null>(null);
  const closeRecheckApprovalError = ref("");
  function dismissCloseRecheckApproval() {
    closeRecheckApproval.value = null;
    closeRecheckApprovalError.value = "";
  }

  // A venda como foi enviada, nesta aba. A tela segue editável enquanto a resposta não chega, e o servidor
  // responde pela venda enviada: recibo, troco e gaveta são os dela, não os do que se mudou depois.
  let sentSale: { requestId: string; content: string; cart: string; review: POSSaleReviewProjection | null } | null = null;
  function rememberSentSale() {
    sentSale = {
      requestId: cart.clientRequestId, content: intentContent(), cart: JSON.stringify(cart), review: review.value,
    };
  }
  /** A tela volta à venda enviada, com a revisão dela. Devolve se algo tinha mudado. */
  function restoreSentSale(requestId: string): boolean {
    if (sentSale?.requestId !== requestId || cart.clientRequestId !== requestId) return false;
    const changed = sentSale.content !== intentContent();
    if (changed) Object.assign(cart, JSON.parse(sentSale.cart));
    review.value = sentSale.review;
    return changed;
  }
  /** A venda confirmada se confere no pedido; a guardada, que ainda não tem pedido, na lista delas. */
  function warnSentSaleStands(button: ReturnType<typeof openInOrdersAction>) {
    toast.warning("A venda vale como foi enviada. O que mudou na tela depois não entrou: confira os itens e o pagamento com o cliente.", {
      duration: Infinity,
      action: button,
    });
  }
  /** A lista de vendas guardadas (`PosOfflineSalesDialog`), que o cabeçalho e o aviso abrem. */
  const offlineSalesOpen = ref(false);

  async function recheckUncertainClose(
    approval?: ManagerApproval,
  ): Promise<"resolved" | "unknown" | "unavailable" | "approval" | "charge_not_created"> {
    if (closeRecheckBusy.value || closeInFlight.value) return "unavailable";
    const lockManager = globalThis.navigator?.locks;
    if (!lockManager?.request) {
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return "unavailable";
    }
    closeRecheckBusy.value = true;
    try {
      return await lockManager.request(CLOSE_GUARD_LOCK_NAME, { ifAvailable: true }, async (lock) => {
        if (!lock) {
          closeGuardHeldElsewhere.value = true;
          serverError.value = closeGuardActiveMessage;
          return "unavailable" as const;
        }
        closeGuardHeldElsewhere.value = false;
        const current = readCloseOutcomeUncertain();
        const marker = current.marker;
        if (!current.storageAvailable || !marker?.body) {
          closeRecheckAvailable.value = false;
          return "unavailable" as const;
        }
        if (marker.approval && !approval) {
          closeRecheckApproval.value = marker.approval;
          closeRecheckApprovalError.value = "";
          return "approval" as const;
        }
        // O PIN é conferido no diálogo e vira o carimbo (#2558) dos números que o
        // gerente viu, para a comanda do corpo gravado. O carimbo viaja só no
        // POST abaixo e não volta ao disco.
        let signature: { token: string } | null = null;
        if (approval) {
          const shown = marker.approval || NO_APPROVAL_FIGURES;
          try {
            const signed = await requestSaleApprovalToken(approval, {
              tab_ref: typeof marker.body.tab_ref === "string" ? marker.body.tab_ref : "",
              reasons: shown.reasons,
              discount_q: shown.discount_q,
              account_over_q: shown.house_account_limit?.over_q || 0,
              over_plan: shown.over_plan,
            });
            if (signed.token) signature = { token: signed.token };
          } catch (error) {
            const failure = (httpError(error).data as { error?: { message?: string; recovery?: string } } | null)?.error;
            closeRecheckApproval.value = shown;
            closeRecheckApprovalError.value = failure?.recovery || failure?.message
              || httpErrorMessage(error, approval.badge ? "Não deu para conferir o crachá. Tente de novo." : "Não deu para conferir o PIN. Tente de novo.");
            return "approval" as const;
          }
        }
        let raw: unknown;
        try {
          raw = await action.call<unknown>(
            actionHref(actions.value, "close_sale", "/api/v1/backstage/pos/sale/close/"),
            {
              body: signature ? { ...marker.body, manager_approval: signature } : marker.body,
              timeoutMs: POS_CLOSE_SALE_TIMEOUT_MS,
            },
          );
        } catch (error) {
          const code = (httpError(error).data as {
            error?: { code?: string; message?: string; recovery?: string; order_ref?: string };
          } | null)?.error;
          if (code?.code === CHARGE_NOT_CREATED && code.order_ref) {
            // O Pix de novo não nasceu: a venda segue registrada e nada foi
            // cobrado. A conferência da venda interrompida também cai aqui: o
            // "pendente" vira o fato, e a frase do servidor e as duas saídas
            // ficam no aviso (o marcador guarda isto para depois de recarregar).
            markOwnedCloseGuardUncertain(marker);
            rememberChargeNotCreated(code.order_ref);
            serverError.value = [code.message, code.recovery].filter(Boolean).join(" ");
            return "charge_not_created" as const;
          }
          if (code?.code === SALE_CANCELLED_UNCHARGED && code.order_ref) {
            const says = [code.message, code.recovery].filter(Boolean).join(" ");
            return releaseUnchargedSale(artifactOf(marker), says) ? "resolved" as const : "unknown" as const;
          }
          const committed = committedSaleOf(code);
          if (committed) {
            // O servidor respondeu com o pedido: não é "não confirmou", é a venda
            // criada sem o pagamento registrado, com a frase dele.
            rememberCommittedSale(committed);
            serverError.value = [committed.message, committed.recovery].filter(Boolean).join(" ");
            closeOutcomeUncertain.value = true;
            return "unknown" as const;
          }
          if (code?.code === "manager_approval_invalid" || code?.code === "manager_approval_required") {
            closeRecheckApproval.value = marker.approval || { ...NO_APPROVAL_FIGURES };
            closeRecheckApprovalError.value = code.recovery || code.message || "Confira o gerente e digite o PIN de novo.";
            return "approval" as const;
          }
          // A reenvio não prova nada além do "ok": nem um 4xx (a regra pode ter
          // mudado depois que a primeira tentativa fechou). A trava fica.
          if (linkLost(error)) {
            serverError.value = closeRecheckStillUnknownMessage;
          } else {
            serverError.value = closeRecheckNotConfirmedMessage;
          }
          closeOutcomeUncertain.value = true;
          return "unknown" as const;
        }
        const response = raw && typeof raw === "object" ? raw as Partial<POSCloseSaleResponse> : null;
        const orderRef = typeof response?.order_ref === "string" ? response.order_ref.trim() : "";
        if (!response || response.ok !== true || !orderRef) {
          serverError.value = closeOutcomeUncertainMessage;
          closeOutcomeUncertain.value = true;
          return "unknown" as const;
        }
        if (!clearPersistedCloseOutcomeUncertain()) {
          toast.warning(`Pedido ${orderRef} confirmado, mas o navegador não conseguiu liberar a proteção local. A próxima cobrança ficará bloqueada até o armazenamento ser corrigido.`);
          return "resolved" as const;
        }
        closeOutcomeUncertain.value = false;
        closeGuardPending.value = false;
        closeGuardFailureMessage.value = "";
        closeRecheckAvailable.value = false;
        dismissCloseRecheckApproval();
        serverError.value = "";
        // O pedido se confirmou, seja qual for o carrinho na tela: o fato da gaveta é desta venda e se consome aqui.
        drawerLock.clearGate();
        // A venda ainda está na tela (o carrinho não foi zerado): a tela de
        // resultado sobe como no caminho feliz. Recarregou e o carrinho é outro:
        // o pedido é dito, e a venda da tela segue intacta.
        if (restoreSentSale(marker.client_request_id)) warnSentSaleStands(openInOrdersAction(orderRef));
        if (cart.items.length && cart.clientRequestId === marker.client_request_id && review.value) {
          await completeSale(response, orderRef);
        } else {
          toast.success(`Venda confirmada: pedido ${orderRef}.`);
          void refresh();
        }
        return "resolved" as const;
      });
    } catch {
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return "unavailable";
    } finally {
      closeRecheckBusy.value = false;
    }
  }
  // A volta da conexão confere sozinha: quem ficou sem resposta por causa do
  // link não precisa de toque nenhum.
  if (import.meta.client) {
    connectivity.onReconnect(async () => {
      // A que pedia gerente espera alguém tocar em "Conferir agora": sem o
      // gerente na frente do balcão, o reenvio sem assinatura só seria recusado.
      const marker = readCloseOutcomeUncertain().marker;
      if (closeOutcomeUncertain.value && marker?.body && !marker.approval) await recheckUncertainClose();
    });
  }

  // PIX no PDV: o proof mostra o QR e "aguarde confirmação", mas sem polling o
  // operador nunca via a confirmação chegar (tinha de ir ao gestor). Aqui pollamos
  // o status por-order (endpoint gateado por operate_pos). O estado é explícito
  // ('polling'|'paid'|'expired') para a UI nunca girar "aguardando…" no vácuo: ao
  // desistir (terminal/timeout) a tela acusa honestamente ([[feedback_transparent_timeouts]]).
  const pixStatus = ref<"idle" | "polling" | "paid" | "expired">("idle");
  // De qual pedido é o polling atual — o chip pendente compara com ele.
  const pixOrderRef = ref("");
  // TODO Pix aberto nesta estação, e não só o último: o cliente 1 ainda paga
  // quando o operador já atende o 2. Cada um fica aqui até resolver (pago,
  // cancelado/expirado ou desistência), e a lista sobrevive a recarregar a
  // página (`pendingPixStore`). O da tela de resultado é acompanhado pelo
  // polling da tela (`pixStatus`); os outros, pelo acompanhamento de fundo.
  // Começa vazia também durante a hydration (o HTML do servidor não sabe do
  // dispositivo); a página chama `restorePendingPix` no mounted.
  const pendingPix = ref<PendingPix[]>([]);
  /** Recarregou a página: os Pix que ficaram abertos voltam ao acompanhamento. */
  function restorePendingPix() {
    const known = new Set(pendingPix.value.map((entry) => entry.orderRef));
    const stored = readPendingPix().filter((entry) => !known.has(entry.orderRef));
    if (stored.length) savePendingPix([...pendingPix.value, ...stored]);
  }
  function savePendingPix(entries: PendingPix[]) {
    pendingPix.value = entries;
    writePendingPix(entries);
  }
  function trackPendingPix(orderRef: string, expiresAt?: string) {
    if (pendingPix.value.some((entry) => entry.orderRef === orderRef)) return;
    const validExpiry = expiresAt && !Number.isNaN(Date.parse(expiresAt)) ? { expiresAt } : {};
    savePendingPix([...pendingPix.value, { orderRef, since: new Date().toISOString(), ...validExpiry }]);
  }
  function forgetPendingPix(orderRef: string) {
    parkPixResult(orderRef, null);
    if (!pendingPix.value.some((entry) => entry.orderRef === orderRef)) return;
    savePendingPix(pendingPix.value.filter((entry) => entry.orderRef !== orderRef));
  }
  // A TELA DO PIX que o operador deixou para atender o próximo ("Nova venda mesmo
  // assim") fica guardada aqui, com o QR, para o selo do cabeçalho reabri-la: o
  // cliente 1 voltou ao balcão e o QR tem de aparecer de novo, na tela do operador
  // e na Tela do cliente (beta 07/11: o selo não levava a lugar nenhum). Só na
  // memória da aba: o `pendingPixStore` não guarda QR, então o Pix que voltou de
  // um recarregar segue no selo, acompanhado, mas sem tela para reabrir.
  const parkedPixResults = shallowRef(new Map<string, PosSaleResultSnapshot>());
  function parkPixResult(orderRef: string, snapshot: PosSaleResultSnapshot | null) {
    const next = new Map(parkedPixResults.value);
    if (snapshot) next.set(orderRef, snapshot);
    else if (!next.delete(orderRef)) return;
    parkedPixResults.value = next;
  }
  /** Reabre a tela de um Pix ainda aberto. `false` = não há tela guardada dele. */
  function reopenPendingPix(orderRef: string): boolean {
    const parked = parkedPixResults.value.get(orderRef);
    if (!parked || !pendingPix.value.some((entry) => entry.orderRef === orderRef)) return false;
    if (result.value) dismissResult();
    parkPixResult(orderRef, null);
    result.value = parked;
    startPixPolling(orderRef);
    return true;
  }
  /** Os selos do cabeçalho: os Pix abertos que NÃO estão na tela de resultado. */
  const pendingPixOrderRefs = computed(() => pendingPix.value
    .map((entry) => entry.orderRef)
    .filter((orderRef) => orderRef !== result.value?.orderRef));
  let deliveryPollTimer: ReturnType<typeof setInterval> | null = null;
  let deliveryPollGeneration = 0;
  function applyPaymentDelivery(orderRef: string, delivery?: POSPaymentDeliveryProjection | null) {
    if (result.value?.orderRef === orderRef && delivery) result.value.paymentDelivery = delivery;
  }
  function stopDeliveryPolling(expectedGeneration?: number) {
    if (expectedGeneration !== undefined && expectedGeneration !== deliveryPollGeneration) return;
    deliveryPollGeneration += 1;
    if (deliveryPollTimer) { clearInterval(deliveryPollTimer); deliveryPollTimer = null; }
  }
  function startDeliveryPolling(orderRef: string) {
    stopDeliveryPolling();
    let attempts = 0;
    let inFlight = false;
    const generation = deliveryPollGeneration;
    deliveryPollTimer = setInterval(async () => {
      if (generation !== deliveryPollGeneration) return;
      if (attempts >= 24 || result.value?.orderRef !== orderRef) return stopDeliveryPolling(generation);
      if (inFlight) return;
      attempts += 1;
      inFlight = true;
      try {
        const response = await $fetch<{ payment_delivery?: POSPaymentDeliveryProjection }>(
          apiPath(`/api/v1/backstage/pos/payment/${encodeURIComponent(orderRef)}/status/`),
          { credentials: "include", signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS) },
        );
        if (generation !== deliveryPollGeneration || result.value?.orderRef !== orderRef) return;
        applyPaymentDelivery(orderRef, response.payment_delivery);
        if (!response.payment_delivery || !["queued", "sending"].includes(response.payment_delivery.status)) {
          stopDeliveryPolling(generation);
        }
      } catch { /* silêncio-deliberado: o estado continua honesto; a próxima tentativa pode recuperar */ }
      finally { inFlight = false; }
    }, 2500);
  }
  // A espera é a mesma do saldo da encomenda no balcão (`usePixStatusPoll`).
  const pixPoll = usePixStatusPoll();
  function stopPixPolling() {
    pixPoll.stop();
  }
  function startPixPolling(orderRef: string) {
    pixOrderRef.value = orderRef;
    pixStatus.value = "polling";
    // O prazo é o do servidor (`payment.expires_at`, guardado com o Pix pendente):
    // quem decide que o Pix venceu é o status (`is_terminal`); a desistência local
    // só vale quando o servidor nem responde, e espera o prazo mais a folga.
    const tracked = pendingPix.value.find((entry) => entry.orderRef === orderRef);
    const deadlineMs = pendingPixDeadlineMs(tracked ?? { since: new Date().toISOString() });
    pixPoll.start(orderRef, {
      deadlineMs,
      onStatus: (status) => {
        if (pixOrderRef.value === orderRef) applyPaymentDelivery(orderRef, status.payment_delivery);
      },
      onOutcome: (outcome, status) => {
        if (pixOrderRef.value !== orderRef) return;
        if (outcome === "paid") {
          pixStatus.value = "paid";
          // A NFC-e que esperava o Pix agora está na fila: a tela de resultado
          // troca "sai quando o pagamento confirmar" por "na fila", e a
          // impressão automática começa a esperar a autorização.
          if (result.value?.orderRef === orderRef && result.value.fiscalState === "awaiting_payment") {
            markFiscalState(orderRef, "queued");
          }
          return;
        }
        // Cancelado/expirado no servidor, ou passou do prazo sem resposta: a
        // desistência fala alto (`pixStatus = "expired"` e o toast do watcher).
        // Cancelado, o pedido não recebe mais nada: a tela manda refazer a venda.
        if (status?.is_cancelled && result.value?.orderRef === orderRef) {
          result.value = { ...result.value, saleCancelled: true, cancelledAfterPayment: status.cancelled_after_payment, fiscalState: "not_issued" };
        } else if (outcome === "deadline" && result.value?.orderRef === orderRef) {
          result.value = { ...result.value, pixOutcomeUnknown: true };
        }
        pixStatus.value = "expired";
      },
    });
  }

  // O Pix da tela de resultado resolveu: sai da lista. A tela já diz o desfecho.
  watch(pixStatus, (status) => {
    if ((status === "paid" || status === "expired") && pixOrderRef.value) forgetPendingPix(pixOrderRef.value);
  });

  // ACOMPANHAMENTO DE FUNDO: cada Pix aberto que não está na tela é consultado
  // na mesma cadência, um de cada vez, e resolve em voz alta, nunca em silêncio:
  // confirmou → aviso de sucesso; cancelado/expirado ou passou do teto → aviso
  // honesto com o próximo passo. Em todos, o selo sai do cabeçalho.
  let backgroundPixTimer: ReturnType<typeof setInterval> | null = null;
  let backgroundPixInFlight = false;
  function resolveBackgroundPix(orderRef: string, outcome: "paid" | "expired" | "cancelled" | "refund") {
    if (!pendingPix.value.some((entry) => entry.orderRef === orderRef)) return;
    const parked = parkedPixResults.value.get(orderRef);
    forgetPendingPix(orderRef);
    if (outcome === "paid") {
      // O operador saiu da tela; quem pediu papel ainda quer o papel.
      if (parked) invoicePaperDue({ ...parked, fiscalState: "queued" });
      toast.success(`Pix do pedido ${orderRef} confirmado.`);
      return;
    }
    // O aviso traz o botão que resolve: a venda está fechada, o PDV não gera
    // outro Pix, e o pagamento se acerta no pedido, no Gestor. O link abre na
    // janela certa (instalado, o Gestor tem janela própria; na aba, a mesma).
    // Cancelado, o pedido não resolve mais nada: a saída é vender de novo.
    if (outcome === "cancelled") {
      toast.info(`O Pix do pedido ${orderRef} não foi pago e o pedido foi cancelado. Nada foi cobrado.`, {
        description: "Se o cliente ainda quer levar, faça a venda de novo.",
      });
      return;
    }
    if (outcome === "refund") {
      toast.warning(`O pedido ${orderRef} foi cancelado depois de pago. Confira a devolução no Gestor.`, { action: openInOrdersAction(orderRef) });
      return;
    }
    toast.warning(`O Pix do pedido ${orderRef} não foi confirmado.`, { action: openInOrdersAction(orderRef) });
  }
  function openInOrdersAction(orderRef: string) {
    const href = orderRef ? orderUrl(ordersUrl.value, orderRef) : "";
    if (!href) return undefined;
    return {
      label: "Abrir o pedido no Gestor",
      onClick: () => {
        const attrs = crossAppLinkAttrs({ installed: isInstalledDisplay(), href, currentOrigin: window.location.origin });
        window.open(href, attrs.target, attrs.rel);
      },
    };
  }
  async function pollBackgroundPix() {
    if (backgroundPixInFlight) return;
    const foreground = pixStatus.value === "polling" ? pixOrderRef.value : "";
    const entries = pendingPix.value.filter((entry) => entry.orderRef !== foreground);
    if (entries.length === 0) return;
    backgroundPixInFlight = true;
    try {
      for (const entry of entries) {
        try {
          const status = await $fetch<PixStatusRead>(
            apiPath(`/api/v1/backstage/pos/payment/${encodeURIComponent(entry.orderRef)}/status/`),
            { credentials: "include", signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS) },
          );
          if (status?.is_paid && !status.is_cancelled) resolveBackgroundPix(entry.orderRef, "paid");
          else if (status?.is_cancelled) resolveBackgroundPix(entry.orderRef, status.cancelled_after_payment ? "refund" : "cancelled");
          else if (status?.is_terminal || (!pixBeingSettled(status) && pendingPixExpired(entry, Date.now()))) resolveBackgroundPix(entry.orderRef, "expired");
        } catch (error) {
          // silêncio-deliberado: falha transiente segue tentando; só a desistência
          // (passou do teto sem resposta) fala, e fala alto. Posto travado espera destravar.
          if (!pixAskLocked(error) && pendingPixExpired(entry, Date.now())) resolveBackgroundPix(entry.orderRef, "expired");
        }
      }
    } finally {
      backgroundPixInFlight = false;
    }
  }
  function stopBackgroundPix() {
    if (backgroundPixTimer) { clearInterval(backgroundPixTimer); backgroundPixTimer = null; }
  }
  watch(
    () => pendingPix.value.length > 0,
    (hasPending) => {
      if (hasPending && !backgroundPixTimer) backgroundPixTimer = setInterval(() => { void pollBackgroundPix(); }, 2500);
      else if (!hasPending) stopBackgroundPix();
    },
    { immediate: true },
  );

  /**
   * Fecha a tela de resultado (CTA "Nova venda", F2, Enter). PIX ainda
   * aguardando não é descartado: vira o chip pendente no header e o polling
   * continua até resolver/expirar. Sem prova pendente, o polling encerra.
   */
  /**
   * A tela de resultado descobre o estado da nota DEPOIS do fechamento: a
   * impressão automática vê o 409 virar 200 (`authorized`), o polling do Pix vê
   * o pagamento confirmar (`awaiting_payment` → `queued`). Só a venda que está
   * na tela é promovida; a de uma venda que já saiu não tem onde aparecer.
   */
  function markFiscalState(orderRef: string, state: PosFiscalState) {
    if (!result.value || result.value.orderRef !== orderRef) return;
    if (result.value.fiscalState === state) return;
    result.value = { ...result.value, fiscalState: state };
    invoicePaperDue(result.value);
  }

  // O PAPEL DA NOTA PEDIDO NO FECHAMENTO: um caminho só, qualquer fechamento
  // (Validar, fechamento automático, retomada depois do cadastro, Pix que
  // confirmou com a tela aberta ou já fora dela). A nota devida entra aqui UMA
  // vez; a página entrega à impressão (`usePosDanfePrint`). Antes, só a página
  // vigiava a tela de resultado no estado `queued`: a nota que já chegava
  // autorizada e o Pix confirmado fora da tela nunca imprimiam, calados.
  const invoicePapersDue = ref<string[]>([]);
  function invoicePaperDue(snapshot: PosSaleResultSnapshot) {
    if (!snapshot.wantsPrintedInvoice || snapshot.offline) return;
    if (snapshot.fiscalState !== "queued" && snapshot.fiscalState !== "authorized") return;
    if (invoicePapersDue.value.includes(snapshot.orderRef)) return;
    invoicePapersDue.value = [...invoicePapersDue.value, snapshot.orderRef];
  }

  function dismissResult() {
    if (!result.value) return;
    stopDeliveryPolling();
    // O Pix ainda aguardando NÃO é descartado: segue na lista (já estava nela
    // desde a cobrança), vira selo no cabeçalho e passa ao acompanhamento de
    // fundo. A tela de resultado larga o polling dela.
    if (pixStatus.value === "polling" && pixOrderRef.value === result.value.orderRef) {
      parkPixResult(result.value.orderRef, result.value);
    }
    stopPixPolling();
    pixStatus.value = "idle";
    pixOrderRef.value = "";
    result.value = null;
  }

  // Reenvio do link de pagamento — "não chegou". O servidor enfileira UMA
  // Directive nova (mesma URL, mesma cadeia WhatsApp → e-mail → SMS) e recusa
  // com motivo quando não deve: link vencido, pedido pago/cancelado, envio
  // ainda em andamento, clique cedo demais. A recusa é toast com o `detail`
  // do servidor; o botão não some, porque o motivo muda com o tempo.
  const resendingLink = ref(false);
  async function sendPaymentNotice(requestedAction?: "send" | "resend"): Promise<boolean> {
    const orderRef = result.value?.orderRef;
    if (!orderRef || resendingLink.value) return false;
    const requested = requestedAction || result.value?.paymentDelivery?.action || "send";
    resendingLink.value = true;
    try {
      const response = await action.call<{ payment_delivery?: POSPaymentDeliveryProjection }>(
        `/api/v1/backstage/pos/orders/${encodeURIComponent(orderRef)}/send-payment-notice/`,
        { body: { action: requested } },
      );
      applyPaymentDelivery(orderRef, response?.payment_delivery);
      const notice = response?.payment_delivery?.notice || (requested === "resend" ? "Reenvio colocado na fila." : "Envio colocado na fila.");
      toast.success(notice);
      if (response?.payment_delivery && ["queued", "sending"].includes(response.payment_delivery.status)) {
        if (!result.value?.payment?.isPix) startDeliveryPolling(orderRef);
      }
      return true;
    } catch (error) {
      const delivery = (httpError(error).data as { payment_delivery?: POSPaymentDeliveryProjection } | null)?.payment_delivery;
      applyPaymentDelivery(orderRef, delivery);
      toast.error(httpErrorMessage(error, "Não foi possível enviar a cobrança. Copie e mande você."));
      return false;
    } finally {
      resendingLink.value = false;
    }
  }
  async function resendPaymentLink(): Promise<boolean> {
    return sendPaymentNotice("resend");
  }

  /**
   * Uma venda cancelada FORA da tela de resultado (Últimas vendas): se era a
   * venda em cena — palco, chip ou polling — o vestígio dela sai junto.
   */
  function onExternalSaleCancelled(orderRef: string) {
    forgetPendingPix(orderRef);
    if (pixOrderRef.value === orderRef) {
      stopPixPolling();
      pixStatus.value = "idle";
    }
    if (result.value?.orderRef === orderRef) result.value = null;
    void refresh();
  }

  const checkoutMode = ref(false);
  // Odoo-style: the Tabs screen is the first screen; opening a tab moves to the
  // sale workspace. "Comandas" returns to the Tabs screen with the tab still open.
  const showTabs = ref(true);
  const moveDialogOpen = ref(false);
  // O diálogo de mover abre imediatamente; isto marca a fase de preparo
  // (persist + reload da comanda) para o spinner interno do diálogo.
  const movePreparing = ref(false);
  const review = ref<POSSaleReviewProjection | null>(null);
  // O TOTAL TEM UM DONO SÓ: a revisão do servidor. Toda mudança que mexe nele
  // invalida a revisão e avança a GERAÇÃO. Uma resposta que volta de uma geração
  // anterior descreve um carrinho que já não existe (o desconto mudou com a
  // revisão em voo) e é descartada. Sem isto, a resposta velha caía por cima da
  // invalidação nova: a tela mostrava como confirmado o total SEM o desconto que
  // o operador acabara de dar, o Validar liberava, e a maquininha era passada
  // pelo valor errado antes de o fechamento recusar.
  let reviewGeneration = 0;
  let reviewedGeneration = -1;
  function invalidateReview() {
    reviewGeneration += 1;
    review.value = null;
  }
  /** O motivo da última falha de revisão, para a tela dizer por que não há total. */
  const reviewFailureReason = ref("");
  const customerLookup = ref<POSCustomerLookupProjection | null>(null);
  /** O cadastro como régua da oferta: falta o campo, é igual, ou diverge. */
  const offerCustomer = () =>
    customerLookup.value
      ? {
          name: customerLookup.value.name,
          email: customerLookup.value.email,
          tax_id: customerLookup.value.tax_id,
        }
      : null;
  const tabDialogOpen = ref(false);
  const tabDialogReason = ref<"start" | "save" | "cart">("start");
  /** As ofertas do comprovante — a MESMA função que a tela lê para perguntar. */
  const receiptOffers = () =>
    receiptSaveOffers({
      customerRef: cart.customerRef,
      receiptEmail: cart.receiptEmail,
      customerEmail: cart.customerEmail,
      invoiceTaxId: cart.invoiceTaxId,
      wantsCpfOnInvoice: cart.wantsCpfOnInvoice,
      customerTaxId: cart.customerTaxId,
      customer: offerCustomer(),
    });

  const cart = reactive({
    tabRef: "",
    tabDisplay: "",
    tabNumber: "",
    tabOpenedAt: "",
    tabSeatingSpot: "",
    tabTransferredFrom: null as { label: string; title: string } | null,
    tabSessionKey: "",
    expectedRevision: "",
    items: [] as POSCartItem[],
    customerRef: "",
    ...newCustomerData(),
    fulfillmentType: "pickup" as FulfillmentType,
    fulfillmentConfirmed: true,
    salesMode: "counter" as "counter" | "order",
    ...newDeliveryPlace(),
    deliveryDate: "",
    deliveryTimeSlot: "",
    orderNotes: "",
    // No balcão, comer aqui ou levar (#3193). "Consumir aqui" é o que o chip já dizia.
    counterService: "here" as "here" | "to_go",
    paymentMethod: "",
    paymentCollection: "terminal" as PaymentCollection,
    paymentTenders: [] as Array<{ method: string; amount_q: number; collection: PaymentCollection; reference?: string; pix_confirmed?: boolean; _virgin?: boolean }>,
    tenderedAmountInput: "",
    /** "Troco para quanto?" do dinheiro na entrega (entrada livre, "50" / "50,00"). */
    changeForInput: "",
    receiptChannels: [] as string[],
    discountType: "percent" as "percent" | "fixed",
    discountValue: "",
    discountReason: "",
    /** O cupom aplicado (vai no intent). O que o operador digita mora no diálogo. */
    couponCode: "",
    clientRequestId: "",
    /**
     * Comanda aberta SEM CONEXÃO: só o número, na tela, sem sessão no servidor
     * (não há servidor para abri-la). Fecha como venda de balcão direta; o
     * número fica só na tela e no recibo. Ver `openTab`.
     */
    localTab: false,
  });
  /** A recusa do cupom (motivo e o que fazer), dita junto do campo do cupom. */
  const couponRefusal = ref("");

  const receiptIdentityChoices = ref<POSReceiptIdentityChoice[]>([]);
  const customerDraftPending = computed(() => !cart.customerRef.trim()
    && Boolean(cart.customerName.trim() || cart.customerPhone.trim() || cart.customerTaxId.trim() || cart.customerEmail.trim()));
  const customerDraftMessage = "Conclua o cadastro ou remova os dados do cliente antes de continuar.";
  function requireCustomerDraftDecision() {
    if (!customerDraftPending.value) return false;
    unsaved.value = true;
    serverError.value = customerDraftMessage;
    customerFocusNonce.value += 1;
    return true;
  }
  const orderSetupComplete = ref(false);
  const orderSetupIssue = computed<OrderSetupIssue>(() => {
    if (cart.salesMode !== "order") return "";
    // A ordem é a do funil da casa e a de `validate_sales_mode` no servidor:
    // cliente, para quando, recebimento e, na entrega, o endereço. "Para quando"
    // vem em segundo porque é a data que diz o que a casa pode prometer (decisão
    // do dono, 19/11/2026, #2754).
    if (!cart.customerRef.trim()) return "customer";
    if (!/^\d{4}-\d{2}-\d{2}$/.test(cart.deliveryDate)
      || (pos.value?.delivery_today && cart.deliveryDate < pos.value.delivery_today)) return "schedule";
    if (!cart.fulfillmentConfirmed) return "fulfillment";
    if (cart.fulfillmentType === "delivery" && !hasDeliveryAddress()) return "address";
    return "";
  });
  /** A entrega em edição já tem endereço (o digitado ou o que veio do cadastro). */
  function hasDeliveryAddress() {
    return Boolean(cart.deliveryAddress.trim() || cart.deliveryAddressStructured.route?.trim());
  }
  const orderSetupPending = computed(() => cart.salesMode === "order"
    && (!orderSetupComplete.value || Boolean(orderSetupIssue.value)));
  function completeOrderSetup() {
    if (!orderSetupIssue.value) {
      orderSetupComplete.value = true;
      scheduleAutosave();
    }
  }
  /** O endereço novo se escreve no cartão do assistente (#2578). Na encomenda já montada (a
   *  comanda reaberta), a primeira letra da rua já resolve a regra, e o assistente sairia no
   *  meio do endereço: escrever nele o segura até o "Montar encomenda". */
  function holdOrderSetup() {
    if (cart.salesMode === "order") orderSetupComplete.value = false;
  }
  function setSalesMode(mode: "counter" | "order") {
    if (mode === cart.salesMode) return;
    cart.salesMode = mode;
    orderSetupComplete.value = false;
    checkoutMode.value = false;
    invalidateReview();
    cart.fulfillmentConfirmed = mode === "counter";
    if (mode === "counter") {
      cart.fulfillmentType = "pickup";
      cart.deliveryDate = "";
      cart.deliveryTimeSlot = "";
      Object.assign(cart, newDeliveryPlace());
      cart.paymentCollection = "terminal";
      cart.paymentTenders = [];
      cart.changeForInput = "";
    }
  }

  const checkoutContract = computed(() => pos.value?.checkout || null);
  // O bloco "Nota e comprovante" existe na tela? MESMA régua do workspace
  // (`supports_fiscal_document`, ausente = não). Quando ele não existe, a venda
  // não carrega pedido fiscal nenhum: o operador não vê CPF, papel nem e-mail,
  // não tem onde desmarcar, e o resolver emitiria uma nota que ninguém pediu na
  // tela. Os padrões do cliente continuam no CADASTRO; só não pré-marcam a venda.
  const fiscalFormOffered = computed(
    () => checkoutContract.value?.capabilities?.supports_fiscal_document === true,
  );
  const checkoutCapabilities = computed<POSCheckoutCapabilities>(
    () => (checkoutContract.value?.capabilities ?? {}) as POSCheckoutCapabilities,
  );
  const kitchenHandoff = computed(() => checkoutCapabilities.value.kitchen_handoff ?? null);
  const canFireTab = computed(() => Boolean(kitchenHandoff.value?.fire_action_ref));
  const tabManipulation = computed(() => checkoutCapabilities.value.tab_manipulation ?? null);
  const canRenameTab = computed(() => Boolean(tabManipulation.value?.rename_action_ref));
  const saleCorrection = computed(() => checkoutCapabilities.value.sale_correction ?? null);
  const canCancelRecentSale = computed(() => Boolean(saleCorrection.value?.cancel_recent_action_ref));
  const tabMaxLength = computed(() => tabRefMaxLength(checkoutCapabilities.value));
  const tabPlaceholder = computed(() => tabRefPlaceholder(checkoutCapabilities.value));
  const tabDisallowedChars = computed(() => tabRefDisallowedChars(checkoutCapabilities.value));
  const tabZeroPadTo = computed(() => numericRefsZeroPaddedTo(checkoutCapabilities.value));
  const tabDraftTargetStates = computed(() => draftAssociationTargetStates(checkoutCapabilities.value));
  const tabRequiredForCart = computed(() => requiresOpenTabForCart(checkoutCapabilities.value));
  const tabRequiredForSave = computed(() => requiresTabBeforeSave(checkoutCapabilities.value));
  const addressAutocomplete = computed<POSAddressAutocompleteProjection | null>(() => {
    const raw = checkoutContract.value?.capabilities?.address_autocomplete;
    return raw && typeof raw === "object" ? raw as POSAddressAutocompleteProjection : null;
  });
  const totalDisplay = computed(() => formatBRL(cartTotalQ(cart.items)));
  const itemCount = computed(() => cart.items.reduce((sum, item) => sum + lineUnits(item), 0));
  const hasOpenTab = computed(() => Boolean(cart.tabSessionKey));
  const inSaleView = computed(() => !showTabs.value && (hasOpenTab.value || cart.localTab));
  function goToTabs() {
    showTabs.value = true;
    // Voltar ao quadro também é sair: a comanda nova que segue sem item volta a
    // ser livre, em vez de ficar "Em uso" vazia no quadro (PDV2-13).
    void releaseAbandonedTab({ resetAfter: true });
  }
  const hasDraftWithoutTab = computed(() => !hasOpenTab.value && cart.items.length > 0);
  const canUseCart = computed(() => !tabRequiredForCart.value || hasOpenTab.value);
  // A taxa EXIBIDA vem da review (o servidor resolveu pelo endereço); a exceção
  // digitada só existe quando o operador a liga. Uma pergunta, um dono.
  const deliveryFeeOverrideQ = computed<number | null>(
    () => (cart.deliveryFeeOverride ? moneyInputToQ(cart.deliveryFeeOverrideInput) : null),
  );

  // A ASSINATURA DO GERENTE (P0-1 e P1-4, WP-E1). Vale para um retrato (a comanda,
  // os itens, o desconto, a forma) e para nenhum outro: a Caixa voltava da
  // maquininha, trocava R$ 6 por R$ 30 e a venda fechava em nome de quem só viu
  // R$ 6. O que fica aqui é o CARIMBO que o servidor emite no diálogo (#2558),
  // nunca o PIN, e ele mora só na memória desta aba, fora do carrinho: não vai ao
  // autosave, à revisão, ao guarda do fechamento nem à fila sem conexão. Sai
  // quando o retrato muda, quando a venda acaba e depois de cada tentativa de
  // fechar (a retentativa pede a assinatura de novo). O servidor confere o mesmo
  // do lado dele: carimbo de outro valor ou de outra comanda é recusa.
  const managerSignature = shallowRef<{ token: string; portrait: string; approvedBy: string } | null>(null);
  const currentApprovalPortrait = computed(() => approvalPortrait({
    tabRef: cart.localTab ? "" : cart.tabRef,
    tabSessionKey: cart.tabSessionKey,
    items: cart.items,
    discountType: cart.discountType,
    discountValue: cart.discountValue,
    paymentCollection: cart.paymentCollection,
    paymentTenders: cart.paymentTenders,
    customerRef: cart.customerRef,
    deliveryFeeOverrideQ: deliveryFeeOverrideQ.value,
    deliveryDate: cart.deliveryDate,
  }));
  /** O gerente assinou ESTE retrato. É o que libera "Validar". */
  const managerApproved = computed(() => managerSignature.value?.portrait === currentApprovalPortrait.value);
  /** Quem assinou o retrato da tela, pelo nome da lista de gerentes (#2666): a venda
   *  autorizada diz quem autorizou. Some junto com a assinatura. */
  const managerApprovedBy = computed(() => {
    const username = managerApproved.value ? managerSignature.value?.approvedBy || "" : "";
    if (!username) return "";
    return pos.value?.managers?.find((manager) => manager.username === username)?.name || username;
  });
  // A assinatura não espera o próximo fechamento para sumir: mudou o retrato, sai agora.
  watch(currentApprovalPortrait, (portrait) => {
    if (managerSignature.value && managerSignature.value.portrait !== portrait) managerSignature.value = null;
  });
  function forgetManagerApproval() {
    managerSignature.value = null;
  }
  /** A assinatura que acompanha o POST do fechamento, se ainda vale para a tela. */
  function signedManagerApproval(): { token: string } | null {
    const signature = managerSignature.value;
    if (!signature || signature.portrait !== currentApprovalPortrait.value) return null;
    return { token: signature.token };
  }
  /** O que o gerente vê, guardado no marcador quando a venda pedia gerente. */
  function approvalViewForGuard(): CloseGuardApprovalView | undefined {
    const shown = review.value;
    if (!shown?.requires_manager_approval) return undefined;
    return {
      discount_q: (shown.line_discount_q || 0) + (shown.order_discount_q || 0),
      threshold_q: shown.manager_approval_threshold_q || 0,
      reasons: [...(shown.approval_reasons || [])],
      house_account_limit: shown.house_account_limit ?? null,
      over_plan: [...(shown.preorder_over_plan || [])],
    };
  }
  // A TAXA NA TELA DE VENDA (#2402). A review, que resolve a taxa, só roda no
  // pagamento; o Recebimento dizia "calculada no pagamento" com o cliente no
  // telefone perguntando quanto fica. Fora do pagamento, a tela pergunta a taxa à
  // porta `pos/delivery-fee/` (o mesmo motor da review) assim que há endereço de
  // entrega, e de novo quando o endereço, o cliente ou o valor da venda mudam
  // (frete grátis depende dos dois últimos). No pagamento, a review manda.
  const deliveryQuote = ref<(POSDeliveryFeeQuote & { key: string }) | null>(null);
  const deliveryQuoteBusy = ref(false);
  const deliveryQuoteFailed = ref(false);
  let deliveryQuoteTimer: ReturnType<typeof setTimeout> | null = null;
  let deliveryQuoteSeq = 0;
  const deliveryQuoteKey = computed(() => {
    if (cart.fulfillmentType !== "delivery") return "";
    if (!cart.deliveryAddress.trim() && !cart.deliveryNeighborhood.trim()) return "";
    return JSON.stringify([
      cart.deliveryAddress, cart.deliveryNeighborhood, cart.deliveryStreetNumber,
      cart.deliveryAddressStructured, cart.customerRef, cartNetTotalQ(cart.items),
    ]);
  });
  /** A resposta da porta vale para o endereço e a venda de AGORA, e só fora do pagamento. */
  const freshDeliveryQuote = computed(() => {
    const quote = deliveryQuote.value;
    return !review.value && quote && quote.key === deliveryQuoteKey.value ? quote : null;
  });
  async function fetchDeliveryQuote(key: string) {
    const seq = ++deliveryQuoteSeq;
    deliveryQuoteBusy.value = true;
    deliveryQuoteFailed.value = false;
    try {
      const intent = buildCurrentIntent();
      const response = await $fetch<POSDeliveryFeeQuote>(apiPath("/api/v1/backstage/pos/delivery-fee/"), {
        method: "POST",
        credentials: "include",
        headers: requestHeaders,
        signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS),
        body: {
          delivery_address_structured: intent.delivery_address_structured || {},
          delivery_address: intent.delivery_address || "",
          customer_ref: cart.customerRef,
          merchandise_q: cartNetTotalQ(cart.items),
        },
      });
      // Resposta velha chegando depois da nova trocaria a taxa pela do endereço anterior.
      if (seq !== deliveryQuoteSeq) return;
      deliveryQuote.value = { ...response, key };
    } catch {
      if (seq === deliveryQuoteSeq) deliveryQuoteFailed.value = true;
    } finally {
      if (seq === deliveryQuoteSeq) deliveryQuoteBusy.value = false;
    }
  }
  watch([deliveryQuoteKey, checkoutMode], ([key, inCheckout]) => {
    if (deliveryQuoteTimer) clearTimeout(deliveryQuoteTimer);
    deliveryQuoteTimer = null;
    if (!key || inCheckout) return;
    if (deliveryQuote.value?.key === key) return;
    deliveryQuoteTimer = setTimeout(() => {
      deliveryQuoteTimer = null;
      void fetchDeliveryQuote(key);
    }, 300);
  });
  const deliveryFeeQ = computed(() => review.value?.delivery_fee_q ?? freshDeliveryQuote.value?.delivery_fee_q ?? 0);
  const deliveryFeeSource = computed(
    () => review.value?.delivery_fee_source ?? freshDeliveryQuote.value?.delivery_fee_source ?? "",
  );
  const deliveryFeeWaiver = computed(
    () => review.value?.delivery_fee_waiver ?? freshDeliveryQuote.value?.delivery_fee_waiver ?? null,
  );
  // No pagamento a taxa é a da review. Fora dele, a da porta da taxa; enquanto ela
  // não respondeu para o endereço de agora, "Calculando".
  const deliveryFeeStatus = computed<"resolved" | "calculating" | "failed" | "at_payment">(() => {
    if (review.value) return "resolved";
    if (checkoutMode.value) return reviewFailed.value ? "failed" : "calculating";
    if (freshDeliveryQuote.value) return "resolved";
    if (!deliveryQuoteKey.value) return "at_payment";
    return deliveryQuoteFailed.value && !deliveryQuoteBusy.value ? "failed" : "calculating";
  });
  const deliveryDistanceKm = computed(
    () => review.value?.delivery_distance_km ?? freshDeliveryQuote.value?.delivery_distance_km ?? null,
  );
  // A data que vale: a escolhida, a que a review usou, ou o HOJE da loja. O
  // último termo é o que faz o formulário abrir já respondendo — a review só
  // existe depois que há endereço, e até lá o campo ficava vazio, que é
  // exatamente o defeito que o dono apontou.
  const deliveryDateEffective = computed(
    () => cart.deliveryDate || review.value?.delivery_date || pos.value?.delivery_today || "",
  );
  // AGENDAMENTO — as datas que a casa opera e as janelas do dia escolhido, já
  // anotadas com a prontidão DESTE carrinho.
  //
  // A review responde isso, mas só no checkout — e o agendamento acontece na
  // ABERTURA do atendimento, com o operador no telefone e o carrinho ainda pela
  // metade. Ficar sem resposta até a tela de pagamento é o que empurrava a data
  // para o fim do fluxo, onde ela nunca deveria ter morado.
  const schedule = ref<POSScheduleResponse | null>(null);
  const scheduleBusy = ref(false);
  /** A última busca falhou — a tela diz isso em vez de "carregando" para sempre. */
  const scheduleFailed = ref(false);
  let scheduleTimer: ReturnType<typeof setTimeout> | null = null;
  let scheduleSeq = 0;

  async function fetchSchedule() {
    const seq = ++scheduleSeq;
    scheduleBusy.value = true;
    scheduleFailed.value = false;
    try {
      const skus = [...new Set(cart.items.map((item) => item.sku).filter(Boolean))].join(",");
      const query = new URLSearchParams();
      if (cart.deliveryDate) query.set("date", cart.deliveryDate);
      if (skus) query.set("skus", skus);
      const response = await $fetch<POSScheduleResponse>(
        apiPath(`/api/v1/backstage/pos/schedule/?${query.toString()}`),
        { method: "GET", credentials: "include", headers: requestHeaders, signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS) },
      );
      // Resposta velha chegando depois da nova reescreveria as janelas do dia
      // ERRADO — o operador troca de data mais rápido que a rede responde.
      if (seq !== scheduleSeq) return;
      schedule.value = response;
    } catch {
      // Falhar aqui não pode travar a venda — mas também não pode se disfarçar
      // de "carregando" para sempre. A tela dizia "Carregando os horários…"
      // eternamente quando o endpoint errava, e nada distinguia falha de
      // pendência. O servidor recusa a janela impossível de qualquer jeito.
      if (seq === scheduleSeq) {
        schedule.value = null;
        scheduleFailed.value = true;
      }
    } finally {
      if (seq === scheduleSeq) scheduleBusy.value = false;
    }
  }

  function scheduleRefreshSchedule() {
    if (scheduleTimer) clearTimeout(scheduleTimer);
    scheduleTimer = setTimeout(() => {
      scheduleTimer = null;
      void fetchSchedule();
    }, 200);
  }

  // O carrinho entra na pergunta: lançar a baguete de tradição DEPOIS de marcar
  // as 09:00 tem que apagar aquela janela na hora. Sem isto a escolha virava
  // impossível em silêncio e o servidor só recusava no fim, com o cliente já
  // tendo ouvido o horário.
  //
  // Mas só quando há agendamento em jogo. A venda dominante do balcão é para
  // agora e sem hora marcada: buscar a grade a cada item lançado seria uma
  // requisição por toque no produto para responder uma pergunta que ninguém fez.
  // Abrir o diálogo também busca (`refreshSchedule`), então quem VAI agendar
  // encontra a resposta pronta.
  watch(
    () => [cart.deliveryDate, cart.deliveryTimeSlot, cart.items.map((item) => item.sku).join(",")].join("|"),
    () => {
      if (!cart.deliveryDate && !cart.deliveryTimeSlot) return;
      scheduleRefreshSchedule();
    },
  );

  // A grade que o operador vê: na encomenda para outro dia, o esgotado é o
  // daquele dia (`productsForOrderDate`).
  const gridProducts = computed(() => productsForOrderDate(pos.value?.products || [], schedule.value, cart.deliveryDate));
  const scheduleToday = computed(() => schedule.value?.today || pos.value?.delivery_today || "");
  /** O lastro da data da encomenda, por SKU (WP-E2): só a resposta DESTA data. */
  const planBySku = computed<Record<string, POSPlanBacking>>(() => {
    const answer = schedule.value;
    if (!answer || answer.is_today || !cart.deliveryDate || answer.date !== cart.deliveryDate) return {};
    return answer.plan_by_sku ?? {};
  });
  const scheduleAvailableDates = computed(() => schedule.value?.available_dates ?? []);
  const scheduleBottleneckName = computed(() => schedule.value?.bottleneck_name || "");
  const scheduleReadyAt = computed(() => schedule.value?.ready_at || "");
  /** A última data encomendável. O servidor sempre recusa além dela; isto só
   *  evita que o operador chegue a digitá-la. */
  const scheduleMaxDate = computed(() => lastBookableDate(schedule.value?.available_dates ?? []));

  // A data que vale: a escolhida, a que a review usou, ou o HOJE da loja. O
  // último termo é o que faz o formulário abrir já respondendo.
  // As janelas do dia escolhido. A review manda quando existe (ela conhece o
  // endereço e a taxa); fora do checkout, o agendamento responde. Nunca se diz
  // "sem janela" só porque a resposta ainda não chegou.
  const deliverySlots = computed<ScheduleWindow[]>(() => {
    if (review.value?.delivery_slots?.length) return review.value.delivery_slots;
    if (schedule.value && schedule.value.date === deliveryDateEffective.value) {
      return schedule.value.windows ?? [];
    }
    const today = pos.value?.delivery_today || "";
    if (today && deliveryDateEffective.value === today) return pos.value?.delivery_slots_today ?? [];
    return [];
  });
  const deliverySlotsPending = computed(
    () => scheduleBusy.value || (!review.value && !schedule.value && !scheduleFailed.value),
  );
  // Os slots CANÔNICOS da casa, com o rótulo real do servidor. A grade acima só
  // conhece o dia carregado: uma comanda salva com `slot-09` para HOJE, antes de
  // alguém buscar a agenda, mostrava o ref cru no chip e na leitura de volta.
  const canonicalDeliverySlots = computed<ScheduleWindow[]>(() => pos.value?.delivery_slots_canonical ?? []);
  /** O rótulo da janela escolhida: grade do dia → canônicos → humanização. */
  const deliveryWindowLabel = computed(
    () => resolveWindowLabel(cart.deliveryTimeSlot, [deliverySlots.value, canonicalDeliverySlots.value]),
  );

  // Payment by injection (Odoo-style): the operator adds tender lines in any form;
  // the method is derived (no "mixed" selection). Finalize is gated until covered.
  //
  // Total interino: enquanto a review não chega (debounce de 450ms + round-trip),
  // o total NÃO cai no bruto do carrinho — cair no bruto fazia o `addTender`
  // lançar a linha acima do total real e o hero saltar. A ordem é: review viva →
  // último total de review desta sessão de checkout (mudou desconto/entrega e a
  // review foi invalidada) → estimativa líquida local (a mesma conta do "Total
  // parcial" do carrinho, descontos de linha aplicados).
  const lastReviewTotalQ = ref(0);
  watch(review, (value) => {
    if (value) lastReviewTotalQ.value = value.total_q;
  });
  // AS FORMAS ACOMPANHAM O TOTAL QUE MUDOU (beta test de 05/11/2026). A linha
  // lançada com R$ 36,00 continuava em R$ 36,00 depois de o operador voltar e
  // tirar a baguete (total R$ 13,00), e a tela mostrava "TROCO R$ 23,00" numa
  // encomenda que só se paga na retirada; o "Exato" em R$ 43,00 seguido de um
  // desconto deixava "Dinheiro R$ 43,00 · TROCO R$ 20,00" e a gaveta pagava troco
  // que o cliente nunca deu (PDV-13).
  //
  // Só a linha que o SISTEMA preencheu se move (a digitada é o que o cliente
  // entregou), e só uma: a selecionada, ou a única virgem. Com mais de uma virgem
  // (divisão por pessoas), cada parcela é de alguém e ninguém é remexido em
  // silêncio. A única linha de uma venda que não recebe nada agora (pagamento na
  // retirada/entrega) sempre vale o total. A comparação é com o último total
  // CONFIRMADO (há review), não com o "calculando" de um instante antes.
  let tendersTotalQ = 0;
  watch(() => review.value?.total_q, (total) => {
    if (typeof total !== "number") return;
    const before = tendersTotalQ;
    tendersTotalQ = total;
    if (!before || before === total) return;
    const tenders = cart.paymentTenders;
    if (tenders.length === 1 && cart.paymentCollection === "on_delivery") {
      tenders[0]!.amount_q = total;
      tenders[0]!._virgin = true;
      return;
    }
    const virgins = tenders.map((line, idx) => ({ line, idx })).filter(({ line }) => line._virgin);
    const selected = tenders[selectedTenderIndex.value];
    const target = selected?._virgin
      ? { line: selected, idx: selectedTenderIndex.value }
      : virgins.length === 1 ? virgins[0]! : null;
    if (!target) return;
    const others = tenders.reduce((sum, line, idx) => (idx === target.idx ? sum : sum + line.amount_q), 0);
    target.line.amount_q = Math.max(0, total - others);
  });
  watch(checkoutMode, (open) => {
    // Fora do checkout o carrinho volta a mudar (itens novos): o total retido
    // ficaria mentindo — zera e a próxima entrada recomeça do zero.
    if (!open) {
      lastReviewTotalQ.value = 0;
      // A divisão é desta conta. Sair do checkout com "3 pessoas" ligado faria a
      // PRÓXIMA venda lançar um terço no primeiro toque, sem ninguém ter pedido.
      tenders.resetSplit();
    }
  });
  // ⚠️ O interino é CONTA, nunca TELA. Regra do dono: total que ainda pode mudar
  // não aparece como se fosse o total. Ele serve à aritmética que não pode ver
  // zero no meio do caminho (excedente em cartão, por exemplo); a tela lê
  // `totalStatus` e só mostra número com `confirmed`.
  const paymentTotalQ = computed(
    () => review.value?.total_q ?? (lastReviewTotalQ.value || cartNetTotalQ(cart.items)),
  );
  /** De quem é o total agora: do servidor (`confirmed`), em cálculo, ou sem
   *  resposta (`failed`, com o motivo em `reviewFailureReason`). */
  const totalStatus = computed<"confirmed" | "calculating" | "failed">(() => {
    if (review.value) return "confirmed";
    return reviewFailed.value ? "failed" : "calculating";
  });
  const totalPendingMessage = () => (reviewFailed.value
    ? "O total não foi calculado. Toque em Tentar de novo."
    : "Calculando o total. A forma libera assim que ele chegar.");
  // AS LINHAS DE PAGAMENTO moram em `usePosTenders`, o mesmo instrumento do
  // "Receber e entregar" da encomenda (gesto de dinheiro tem uma tela só, dono
  // 16/11/2026). Aqui fica só o que é da VENDA: o total vem da review, e a coleta
  // (no caixa, na retirada, na entrega) é a do carrinho.
  const tenders = usePosTenders({
    tenders: () => cart.paymentTenders,
    totalQ: () => paymentTotalQ.value,
    totalStatus: () => totalStatus.value,
    totalPendingMessage,
    collection: () => cart.paymentCollection,
  });
  const {
    paymentRemainingQ,
    paymentChangeQ,
    paymentCovered,
    selectedTenderIndex,
    selectedTenderMethod,
    splitCount,
    splitPaidCount,
    splitNextShareQ,
    splitNote,
    setSplitCount,
    removeTender,
    confirmPixTenders,
    selectTender,
    tenderDigit,
    tenderComma,
    tenderBackspace,
    tenderClear,
    tenderAdd,
    tenderExact,
  } = tenders;

  // ⚠️ ONDE O DINHEIRO É RECEBIDO É DA VENDA, e as linhas TÊM que acompanhar.
  //
  // A `collection` era congelada no instante em que a linha nascia. Numa entrega
  // paga em misto: o operador lança Dinheiro R$ 40 + Cartão R$ 26,30 com "No
  // caixa" marcado, o cliente então diz que paga na porta, ele troca para "Na
  // entrega" — e as duas linhas continuavam `terminal`. O servidor grava
  // `status: "received"`, carimba `received_at` e soma os R$ 40 no LIVRO-CAIXA:
  // dinheiro que nunca entrou na gaveta, e sobra falsa no fechamento do turno.
  //
  // A tela oferece UM seletor de coleta para a venda inteira, então nunca há
  // motivo legítimo para uma linha discordar dele. Trocar reescreve todas.
  watch(() => cart.paymentCollection, (collection) => {
    for (const tender of cart.paymentTenders) tender.collection = collection;
  });

  function addTender(method: string) {
    if (cart.paymentCollection === "on_delivery" && !["cash", "credit", "debit"].includes(method)) {
      const handoff = cart.fulfillmentType === "pickup" ? "retirada" : "entrega";
      toast.info(`Na ${handoff}, use dinheiro ou cartão na maquininha. Pix Efí exige confirmação automática.`);
      return;
    }
    tenders.addTender(method);
  }
  const tabDialogTitle = computed(() => {
    if (tabDialogReason.value === "save") return "Associar comanda";
    return "Abrir comanda";
  });
  const tabDialogDescription = computed(() => {
    if (hasDraftWithoutTab.value) {
      return "Escolha uma comanda livre ou digite uma nova referência para salvar este atendimento sem perder recuperação no caixa.";
    }
    return "Digite uma referência de comanda ou busque uma comanda salva para iniciar o atendimento.";
  });

  const sortedTabs = computed(() => sortTabs(tabs.value));
  const otherOpenTabs = computed(() =>
    sortedTabs.value.filter((tab) => tab.state === "in_use" && tab.session_key && tab.ref !== cart.tabRef),
  );
  // O nome da comanda nova que o Transferir propõe (dono, N=1): "13-2", ou o próximo
  // livre ("13-3") quando o "13-2" já está em uso.
  const suggestedNewTabRef = computed(() => {
    const base = String(cart.tabDisplay || "").trim();
    if (!base) return "";
    const taken = new Set(sortedTabs.value.filter((tab) => tab.session_key).map((tab) => String(tab.display_ref || tab.ref).toLowerCase()));
    let n = 2;
    while (taken.has(`${base}-${n}`.toLowerCase())) n += 1;
    return `${base}-${n}`;
  });

  // ⚠️ Sem cláusula de método. `cart.paymentMethod` é campo LEGADO (o primeiro
  // método da projeção, "cash", ou o que a comanda salva trouxe): filtrar por
  // ele fazia o watcher abaixo reescrever "Na entrega" para "No caixa" em
  // silêncio numa comanda reaberta com `payment_method: "pix"`. Os tenders são a
  // verdade, e o workspace já valida cada linha contra a coleta (`blockedForDelivery`).
  // Encomenda de outro dia não fica "Na retirada" (D-041): a mesma regra do
  // Pagamento (`collectionsForFulfillment`), e o watch abaixo tira a escolha que
  // deixou de valer quando a data muda.
  const preorderOtherDay = computed(
    () => Boolean(scheduleToday.value) && (deliveryDateEffective.value || "") > scheduleToday.value,
  );
  const availablePaymentCollections = computed(() =>
    collectionsForFulfillment(
      pos.value?.payment_collections || [],
      cart.fulfillmentType,
      cart.salesMode,
      preorderOtherDay.value,
    ),
  );

  watch(pos, (projection) => {
    if (!projection) return;
    if (!cart.paymentMethod) cart.paymentMethod = projection.payment_methods[0]?.ref || "cash";
    if (cart.salesMode === "counter") return;
    const defaultFulfillment = projection.terminal_default_fulfillment_type === "delivery" ? "delivery" : "pickup";
    if (!cart.fulfillmentType) {
      cart.fulfillmentType = defaultFulfillment;
      cart.fulfillmentConfirmed = false;
    }
    if (!projection.fulfillment_options.some((option) => option.ref === cart.fulfillmentType)) {
      cart.fulfillmentType = projection.fulfillment_options[0]?.ref || "pickup";
      cart.fulfillmentConfirmed = false;
    }
  }, { immediate: true });

  watch(availablePaymentCollections, (collections) => {
    if (!collections.some((collection) => collection.ref === cart.paymentCollection)) {
      cart.paymentCollection = collections[0]?.ref || "terminal";
    }
  }, { immediate: true });

  // Odoo has no manual "review" step — the total is live. When something that
  // affects the TOTAL changes during checkout (discount/fulfillment/delivery
  // fee), auto re-review (debounced) so the total updates on its own. Finalize
  // stays disabled while the fresh total is in flight. Payment tenders, method,
  // fiscal/receipt and customer metadata do NOT change the total → no re-review.
  let autoReviewTimer: ReturnType<typeof setTimeout> | null = null;
  function scheduleAutoReview() {
    if (!checkoutMode.value) return;
    invalidateReview();
    reviewFailed.value = false;
    reviewFailureReason.value = "";
    queueReview(450);
  }
  // ⚠️ A revisão agendada NUNCA se perde. Ela já era descartada em silêncio
  // quando o timer disparava com outra revisão em voo (`busy`): a resposta da
  // revisão anterior chegava depois, e a tela ficava com o total velho como se
  // fosse o novo. Agora, com algo em voo, ela espera a vez; e se a revisão já
  // respondeu pela geração atual, não há o que pedir de novo.
  function queueReview(delayMs: number) {
    if (autoReviewTimer) clearTimeout(autoReviewTimer);
    autoReviewTimer = setTimeout(() => {
      autoReviewTimer = null;
      if (!checkoutMode.value || !cart.items.length) return;
      if (review.value && reviewedGeneration === reviewGeneration) return;
      if (reviewFailed.value) return;
      if (busy.value) {
        queueReview(150);
        return;
      }
      void reviewCheckout();
    }, delayMs);
  }
  watch(() => [
    cart.salesMode,
    cart.fulfillmentConfirmed,
    cart.fulfillmentType,
    cart.deliveryAddress,
    cart.deliveryAddressStructured,
    cart.deliveryStreetNumber,
    cart.deliveryNeighborhood,
    cart.deliveryComplement,
    cart.deliveryInstructions,
    cart.deliveryDate,
    cart.deliveryTimeSlot,
    cart.deliveryFeeOverrideInput,
    cart.deliveryFeeOverride,
    cart.discountType,
    cart.discountValue,
    cart.discountReason,
    cart.couponCode,
  ], () => scheduleAutoReview());

  /** Quanto deste produto está no carrinho, somando todas as linhas dele — a
   *  mesma conta do selo no card do grid (`cartQtyForSku`). */
  function productQty(sku: string): number {
    return cartQtyForSku(cart.items, sku);
  }

  /** A quantidade DESTA linha — o que os steppers do carrinho incrementam. */
  function lineQty(lineId: string): number {
    return cart.items.find((item) => item.line_id === lineId)?.qty || 0;
  }

  /**
   * ⚠️ A trava da gaveta morde AQUI, e não só no `openTab`.
   *
   * A trava nasceu presa ao `openTab` — "o único portão de entrada na venda".
   * Isso era verdade quando a comanda era obrigatória, e deixou de ser: este
   * balcão roda com `requires_open_tab_for_cart: false` e
   * `allows_direct_checkout_without_tab: true`, ou seja, a venda comum de
   * balcão (toca o produto, cobra, entrega) NUNCA passa por `openTab`. A trava
   * existia e não agia na venda que mais acontece.
   *
   * O ponto certo é o PRIMEIRO item de uma venda nova sem comanda: é o
   * equivalente exato do `openTab` neste fluxo. A regra decidida não muda —
   * trava ao INICIAR, nunca no meio: `setQty`, `restoreItem` e os itens
   * seguintes seguem livres, porque venda começada não vira refém.
   */
  /**
   * A pergunta aberta antes de lançar um produto: a etiqueta (ou o peso) do fracionado, ou as
   * escolhas, mesmo só opcionais. Só a confirmação lança a linha, pelo mesmo `addProduct`, com
   * a trava da gaveta e tudo. Cada abertura é uma CÓPIA do produto, e a cópia é a identidade
   * dela: o diálogo devolve a que recebeu, e `answerQuestion` só aceita a que está aberta agora.
   */
  const openQuestion = shallowRef<POSProductProjection | null>(null);
  const weighedPrompt = computed(() => (openQuestion.value?.sold_by_weight ? openQuestion.value : null));
  const optionsPrompt = computed(() => (openQuestion.value?.sold_by_weight ? null : openQuestion.value));

  function addProduct(product: POSProductProjection, weighed?: POSWeighedEntry, options?: POSCartItemOption[]) {
    if (!canUseCart.value) {
      requestTabAssociation("cart");
      return;
    }
    // Sem preço, ou esgotado NA GRADE QUE O OPERADOR VÊ, não entra no pedido. O
    // tile já vem inerte; isto cobre o "repetir último pedido" e o favorito, que
    // chegam com o produto do catálogo de hoje (P2-10: lançavam o esgotado). A
    // régua é a da grade: na encomenda, o esgotado é o da data (o pão que acabou
    // hoje entra numa encomenda para amanhã com lote planejado), e o item sem lote
    // planejado na data entra como pedido à Produção (WP-E3). O toque diz o motivo,
    // como o tile; o id junta as repetições do "repetir" num aviso só.
    const onGrid = gridProducts.value.find((entry) => entry.sku === product.sku);
    const blocked = productBlockedLabel({
      price_q: product.price_q,
      sold_out: onGrid ? onGrid.sold_out : product.sold_out,
      sold_out_reason: onGrid ? onGrid.sold_out_reason : product.sold_out_reason,
    });
    if (blocked) {
      toast.info(`${product.name}: ${blocked}.`, { id: `pos-blocked-${product.sku}` });
      return;
    }
    if (product.sold_by_weight && !weighed) {
      if (orderSetupPending.value) return;
      openQuestion.value = { ...product };
      return;
    }
    if (!product.sold_by_weight && hasOptionGroups(product) && options === undefined) {
      if (orderSetupPending.value) return;
      openQuestion.value = { ...product };
      return;
    }
    // Balcão sem agente não tem trava nenhuma (gaveta de chave): pular o
    // `guard` aqui não muda o resultado — `readState` responderia "não sei", que
    // nunca trava — e evita atravessar um `await` no gesto mais quente do PDV.
    const startsNewSale = drawer.canKick.value && !hasOpenTab.value && !cart.items.length;
    if (startsNewSale) {
      void drawerLock.guardItem(() => pushProduct(product, weighed, options));
      return;
    }
    pushProduct(product, weighed, options);
  }

  /** A resposta a uma pergunta que já não é a aberta não lança nada nem fecha a outra. */
  function answerQuestion(asked: POSProductProjection | null, launch?: () => void) {
    if (!asked || asked !== openQuestion.value) return;
    openQuestion.value = null;
    launch?.();
    askNextAfterClose();
  }

  /** A confirmação do diálogo de peso: a peça entra como linha própria. */
  function addWeighedProduct(asked: POSProductProjection, weighed: POSWeighedEntry) {
    answerQuestion(asked, () => addProduct(asked, weighed));
  }

  /** A confirmação do diálogo de escolhas (lista vazia = nada do opcional). */
  function addOptionsProduct(asked: POSProductProjection, options: POSCartItemOption[]) {
    answerQuestion(asked, () => addProduct(asked, undefined, options));
  }

  const cancelProductQuestion = (asked: POSProductProjection | null) => answerQuestion(asked);

  /**
   * Os itens do "Último pedido" que perguntam, na vez de cada um: o diálogo é um só, e abrir
   * todos de uma vez perdia os outros. Cancelar um passa ao seguinte.
   */
  let toAsk: POSProductProjection[] = [];
  /** A pergunta aberta e a fila são desta venda: outra comanda, outra venda, outro cliente ou a volta ao quadro fecha as duas. */
  function dropQuestions() {
    toAsk = [];
    openQuestion.value = null;
  }
  watch(() => cart.tabSessionKey, dropQuestions, { flush: "sync" });
  // O último pedido é de quem saiu. Identificar quem ainda não tinha cadastro não é troca.
  watch(() => cart.customerRef, (_, before) => { if (before) dropQuestions(); }, { flush: "sync" });
  /** Respondida ou cancelada uma pergunta, a seguinte. O diálogo fecha antes, para abrir limpo. */
  function askNextAfterClose() {
    if (toAsk.length) void nextTick(askNextProduct);
  }
  function askNextProduct() {
    while (toAsk.length && !openQuestion.value) addProduct(toAsk.shift()!);
  }

  /**
   * ⚠️ AGREGA ENQUANTO NÃO FOI PARA A COZINHA, e nunca depois.
   *
   * Tocar duas vezes antes de enviar continua fazendo uma linha com qty 2 — é o
   * gesto do balcão e ele não muda. Mas quando a linha JÁ foi ao fogão, somar
   * mais um nela era pedir um chá que ninguém ia fazer: o servidor deduplica por
   * `line_id`, a linha já estava disparada, e o segundo chá ficava preso dentro
   * de uma linha marcada "enviada". A partir daí o toque cria uma linha NOVA,
   * com identidade nova — que é o que a cozinha precisa para receber um ticket.
   */
  function pushProduct(product: POSProductProjection, weighed?: POSWeighedEntry, options?: POSCartItemOption[]) {
    if (orderSetupPending.value) return;
    // Lançar item é sair da tela de resultado: pelo mesmo caminho do CTA
    // (PIX aguardando vira chip, nunca é descartado calado).
    dismissResult();
    invalidateReview();
    checkoutMode.value = false;
    // Cada peça pesada é uma linha: duas etiquetas são duas peças, com pesos
    // diferentes — somar "mais um" a uma linha de 0,312 kg não quer dizer nada.
    if (weighed) {
      cart.items.push({
        line_id: newLineId(),
        sku: product.sku,
        name: product.name,
        // Preço DO QUILO, o do catálogo. O servidor confirma no save/review.
        price_q: product.price_q,
        qty: weighed.weight_g / 1000,
        weighed,
        notes: "",
      });
      return;
    }
    // A LINHA é o SKU com AS MESMAS escolhas: Croque com ovo e Croque sem ovo
    // são duas linhas; com ovo duas vezes é uma linha com qty 2.
    const chosen = options?.length ? options.map((option) => ({ ...option })) : [];
    const signature = optionsSignature(chosen);
    const openLine = cart.items.find(
      (item) => item.sku === product.sku && !item.fired && !item.weighed && optionsSignature(item.options) === signature,
    );
    if (openLine) {
      openLine.qty += 1;
      return;
    }
    cart.items.push({
      line_id: newLineId(),
      sku: product.sku,
      // Nome com o resumo e preço com os acréscimos, como o servidor devolve.
      name: optionLineName(product.name, chosen),
      price_q: lineUnitPriceQ(product.price_q, chosen),
      qty: 1,
      ...(chosen.length ? { options: chosen } : {}),
      notes: "",
    });
  }

  /**
   * MAIS numa linha que JÁ FOI À COZINHA (o + do editor, ou um número maior digitado):
   * as unidades novas vão numa linha a enviar, nunca na linha enviada (o servidor
   * deduplica por `line_id`, e a unidade nova não chegaria ao KDS). Soma na linha irmã
   * ainda não enviada (mesmo produto, mesmas escolhas) quando existe; senão cria uma.
   * Devolve o `line_id` da linha que recebeu as unidades.
   */
  function addLineLike(lineId: string, qty = 1): string {
    if (!canUseCart.value || orderSetupPending.value) return "";
    const source = cart.items.find((item) => item.line_id === lineId);
    if (!source || source.weighed || qty <= 0) return "";
    invalidateReview();
    checkoutMode.value = false;
    const signature = optionsSignature(source.options);
    const sibling = cart.items.find(
      (item) => item.sku === source.sku && !item.fired && !item.weighed && optionsSignature(item.options) === signature,
    );
    if (sibling) {
      sibling.qty += qty;
      return sibling.line_id;
    }
    const line: POSCartItem = {
      line_id: newLineId(),
      sku: source.sku,
      name: source.name,
      price_q: source.price_q,
      qty,
      ...(source.options?.length ? { options: source.options.map((option) => ({ ...option })) } : {}),
      notes: "",
    };
    cart.items.push(line);
    return line.line_id;
  }

  function setQty(lineId: string, qty: number) {
    if (!canUseCart.value || orderSetupPending.value) return;
    invalidateReview();
    checkoutMode.value = false;
    const existing = cart.items.find((item) => item.line_id === lineId);
    if (!existing) return;
    if (qty <= 0) {
      removedFrom.set(lineId, tabOfTheTap());
      cart.items = cart.items.filter((item) => item.line_id !== lineId);
      return;
    }
    existing.qty = qty;
  }

  // Observação da linha (Odoo Note): o autosave persiste e o fire leva ao KDS.
  // Por LINHA, não por produto — "o segundo sem lactose" é exatamente o pedido
  // que a chave por SKU não sabia escrever.
  function setLineNotes(lineId: string, notes: string) {
    const item = cart.items.find((entry) => entry.line_id === lineId);
    if (!item) return;
    item.notes = notes;
  }

  /** A comanda de onde cada linha saiu: o Desfazer é dela (DEV-2026-1405). */
  const removedFrom = new Map<string, ReturnType<typeof tabOfTheTap>>();

  // "Desfazer" da remoção direta: devolve a linha como estava (qty, desconto,
  // observação, identidade), na comanda de onde ela saiu e em nenhuma outra. Se a
  // Caixa já está em outra conta, a linha não entra nela: o aviso diz onde ela era e
  // abre aquela comanda. Idempotente: se a linha voltou por outro caminho, não duplica.
  function restoreItem(item: POSCartItem) {
    const tap = removedFrom.get(item.line_id);
    if (tap && !tap.current()) {
      // Um aviso só, mesmo quando o Desfazer devolve várias linhas.
      toast.warning("O que você removeu não voltou", tap.tabRef
        ? {
          id: `pos-restore-${tap.sessionKey}`,
          description: `A comanda ${tap.label} já não está aberta aqui. Volte a ela e lance de novo.`,
          action: { label: `Abrir a comanda ${tap.label}`, onClick: () => { void openTab(tap.tabRef); } },
        }
        : { id: "pos-restore-sale", description: "A venda mudou depois da remoção. Se o item for desta venda, lance de novo." });
      return;
    }
    if (!canUseCart.value) return;
    if (cart.items.some((entry) => entry.line_id === item.line_id)) return;
    removedFrom.delete(item.line_id);
    invalidateReview();
    cart.items.push({ ...item });
  }

  // ── Desconto de linha: o MOTOR decide, a tela não faz a conta ────────────
  // (laudo de soberania, 18/10/2026). A tela calculava o preço da linha com a
  // régua dela e adivinhava se o desconto do operador tinha perdido para o
  // automático; quando as duas réguas divergiam, a venda pagava. Agora o preço
  // e o descarte vêm do servidor: da prévia do editor (antes do Aplicar), da
  // revisão e do eco do salvar. Entre o toque e a resposta, a linha diz
  // "calculando" (`price_pending`) em vez de um número que ainda pode mudar.

  /** As linhas em que o operador ACABOU de pedir desconto: o eco que disser que
   *  o motor descartou o pedido vira o aviso, uma vez, no momento do pedido. */
  const discardNoticeLines = new Set<string>();

  /** Aplica o preço que o servidor deu a cada linha e diz o descarte pedido. */
  function acceptLinePrices(linePrices: Record<string, POSLinePrice> | undefined | null) {
    if (!linePrices) return;
    const discarded = new Set(applyLinePrices(cart.items, linePrices));
    for (const lineId of Object.keys(linePrices)) {
      if (!discardNoticeLines.delete(lineId) || !discarded.has(lineId)) continue;
      const item = cart.items.find((entry) => entry.line_id === lineId);
      if (!item) continue;
      // "Maior desconto ganha, um por item": a linha mostra só o vencedor; o
      // descarte se diz aqui, no momento do pedido.
      const winner = item.pricing_discount?.label;
      toast.info(
        winner
          ? `Desconto não aplicado em ${item.name}: "${winner}" é maior, e só um desconto vale por item.`
          : `Desconto não aplicado em ${item.name}: a linha já tem um desconto maior, e só um vale por item.`,
      );
    }
  }

  /** Sem resposta do servidor para dar, a linha sai do "calculando" e fica com o
   *  último preço que ele disse; o total da venda diz que não foi calculado. */
  function releasePendingPrices() {
    for (const item of cart.items) if (item.price_pending) item.price_pending = false;
    discardNoticeLines.clear();
  }

  // A PRÉVIA do editor: o operador digita "10" e, antes do Aplicar, a tela mostra
  // o que a revisão do servidor diz desse desconto nesta linha ("10% · R$ 2,40 na
  // linha", ou que ele não vale). Debounce curto; resposta velha é descartada.
  const discountPreview = ref<DiscountPreview | null>(null);
  let discountPreviewTimer: ReturnType<typeof setTimeout> | null = null;
  let discountPreviewSeq = 0;
  /** Quanto a última prévia levou, ida e volta (ms), para quem mede. */
  const discountPreviewMs = ref(0);
  function sameDraft(preview: DiscountPreview | null, lineId: string, kind: string, value: number): boolean {
    return Boolean(preview && preview.lineId === lineId && preview.kind === kind && preview.value === value);
  }
  function previewLineDiscount(lineId: string, kind: "percent" | "fixed", value: number) {
    if (sameDraft(discountPreview.value, lineId, kind, value) && discountPreview.value?.status !== "failed") return;
    discountPreviewSeq += 1;
    if (discountPreviewTimer) clearTimeout(discountPreviewTimer);
    discountPreviewTimer = null;
    const item = cart.items.find((entry) => entry.line_id === lineId);
    if (!item || !(value > 0) || offlineNow()) {
      discountPreview.value = null;
      return;
    }
    discountPreview.value = { lineId, kind, value, status: "pending" };
    const seq = discountPreviewSeq;
    discountPreviewTimer = setTimeout(() => {
      discountPreviewTimer = null;
      void runDiscountPreview(seq, lineId, kind, value);
    }, 250);
  }
  async function runDiscountPreview(seq: number, lineId: string, kind: "percent" | "fixed", value: number) {
    const state = currentIntentState();
    const items = state.items.map((entry) => (entry.line_id === lineId
      ? { ...entry, discount: { value, reason: entry.discount?.reason || "cortesia", type: kind } }
      : entry));
    const started = performance.now();
    try {
      const response = await action.call<POSSaleReviewResponse>(
        actionHref(actions.value, "review_sale", "/api/v1/backstage/pos/sale/review/"),
        { body: buildPosSaleIntent({ ...state, items }, checkoutContract.value?.intent_version) },
      );
      if (seq !== discountPreviewSeq) return;
      discountPreviewMs.value = Math.round(performance.now() - started);
      const price = response.review.line_prices?.[lineId];
      discountPreview.value = { lineId, kind, value, status: price ? "ready" : "failed", price };
    } catch {
      if (seq !== discountPreviewSeq) return;
      discountPreview.value = { lineId, kind, value, status: "failed" };
    }
  }

  function setLineDiscount(lineId: string, value: number, reason: string, type: "percent" | "fixed" = "percent") {
    const item = cart.items.find((entry) => entry.line_id === lineId);
    if (!item) return;
    invalidateReview();
    if (value > 0) {
      item.discount = { value, reason, type };
      discardNoticeLines.add(lineId);
    } else {
      delete item.discount;
      discardNoticeLines.delete(lineId);
    }
    // O preço da linha é o que o motor disser. A prévia do editor já perguntou
    // por ESTE desconto nesta linha: a resposta dela vale agora, e o eco da
    // gravação confirma. Sem ela, a linha diz "calculando" até o eco.
    const preview = discountPreview.value;
    if (value > 0 && preview?.status === "ready" && preview.price && sameDraft(preview, lineId, type, value)) {
      acceptLinePrices({ [lineId]: preview.price });
    } else {
      item.price_pending = true;
    }
    discountPreview.value = null;
  }

  function resetCart() {
    // Só se chega aqui depois de algo que o servidor confirmou (venda validada,
    // comanda liberada, itens transferidos) ou no caminho sem conexão, que tem fila
    // própria: o rascunho desta comanda não tem mais o que devolver.
    clearTabDraft();
    clearAutosave();
    savedLines = new Map();
    savedFields = null;
    savedDiscount = "";
    tabConflict.value = false;
    receiptIdentityChoices.value = [];
    nextCustomer();
    dropQuestions(); // a venda sem comanda não muda de `tabSessionKey`
    cart.tabRef = "";
    cart.tabDisplay = "";
    cart.tabNumber = "";
    cart.tabOpenedAt = "";
    cart.tabSeatingSpot = "";
    cart.tabTransferredFrom = null;
    cart.tabSessionKey = "";
    cart.expectedRevision = "";
    cart.items = [];
    cart.customerRef = "";
    Object.assign(cart, newCustomerData());
    cart.fulfillmentType = "pickup";
    cart.fulfillmentConfirmed = true;
    cart.salesMode = "counter";
    orderSetupComplete.value = false;
    Object.assign(cart, newDeliveryPlace());
    cart.deliveryDate = "";
    cart.deliveryTimeSlot = "";
    cart.orderNotes = "";
    cart.counterService = "here";
    cart.paymentCollection = "terminal";
    cart.paymentTenders = [];
    selectedTenderIndex.value = -1;
    cart.tenderedAmountInput = "";
    cart.changeForInput = "";
    cart.receiptChannels = [];
    cart.discountType = "percent";
    cart.discountValue = "";
    cart.discountReason = "";
    cart.couponCode = "";
    couponRefusal.value = "";
    forgetManagerApproval();
    toast.dismiss?.(LOCAL_DRAFT_STORAGE_TOAST_ID);
    cart.clientRequestId = "";
    cart.localTab = false;
    customerLookup.value = null;
    checkoutMode.value = false;
    invalidateReview();
    showTabs.value = true;
  }

  function sanitizeTabRef(value: string): string {
    return sanitizeTabRefShape(value, {
      maxLength: tabMaxLength.value,
      disallowedChars: tabDisallowedChars.value,
    });
  }

  function assignTabIdentityFromPayload(payload: POSTabPayload) {
    cart.tabRef = payload.tab_ref;
    cart.tabDisplay = payload.tab_display;
    cart.tabNumber = payload.tab_number || "";
    cart.tabOpenedAt = payload.opened_at_display || "";
    cart.tabSeatingSpot = payload.seating_spot_ref || "";
    cart.tabTransferredFrom = payload.transferred_from ? { label: payload.transferred_from.label, title: payload.transferred_from.title } : null;
    cart.tabSessionKey = payload.tab_session_key || payload.session_key;
    cart.expectedRevision = payload.revision || "";
    showTabs.value = false;
  }

  /** Há desconto de verdade na tela? Campo zerado não é desconto. */
  const saleIsDiscounted = () => Boolean(buildCurrentIntent().manual_discount || cart.couponCode);
  const saleDiscountKey = () => (saleIsDiscounted()
    ? JSON.stringify([cart.discountType, cart.discountValue, cart.discountReason, cart.couponCode])
    : "");
  /** De volta à comanda, o desconto da venda não volta ao campo: a tela diz, em vez de cobrar cheio calada. */
  function sayDiscountLeftBehind(tab: POSTabPayload) {
    const value = Number(tab.discount_value) || 0;
    const amount = tab.discount_type === "fixed" ? formatBRL(Math.round(value * 100)) : `${String(value).replace(".", ",")}%`;
    const had = [value ? `${amount} de desconto na venda` : "", tab.coupon_code ? `o cupom ${tab.coupon_code}` : ""].filter(Boolean);
    if (!had.length) return;
    toast.info(`A comanda ${tab.tab_display || tab.tab_ref} tinha ${had.join(" e ")}. Se ainda vale, lance de novo no Pagamento.`);
  }

  /** `keepPending`: a comanda na tela relida (Cozinha, Transferir, renomear) mantém o que falta gravar. */
  async function setFromTabPayload(payload: POSTabPayload, options: { preserveCheckout?: boolean; keepPending?: boolean } = {}) {
    tabConflict.value = false;
    unsaved.value = false;
    tabLoading.value = true;
    // Renomeada, a comanda é a mesma: quem a identifica é a sessão.
    const sameTab = cart.tabSessionKey === (payload.tab_session_key || payload.session_key);
    const customerBefore = cart.customerRef;
    if (!sameTab) clearAutosave();
    const fulfillmentWasConfirmed = sameTab && cart.fulfillmentConfirmed && cart.fulfillmentType === payload.fulfillment_type;
    // Relida com a Caixa já no quadro: a comanda se atualiza por baixo, e o quadro fica.
    const onBoard = Boolean(options.keepPending) && showTabs.value;
    assignTabIdentityFromPayload(payload);
    // O desconto da venda que segue na tela já vem embutido no preço gravado: a linha fica com
    // o preço de antes dele. Senão o próximo salvar tiraria os 10% do que já caiu 10%.
    const beforeDiscount = new Map(
      sameTab && saleIsDiscounted() ? cart.items.map((item) => [item.line_id, item.price_q]) : [],
    );
    if (onBoard) showTabs.value = true;
    const read = (payload.items || []).map((item) => ({ ...item, price_q: beforeDiscount.get(item.line_id) ?? item.price_q }));
    const kept = options.keepPending && sameTab ? keepPendingLines(read, cart.items, savedLines, newLineId) : null;
    cart.items = kept ? kept.items : read;
    savedLines = savedLinesOf(read);
    const typed = options.keepPending && sameTab ? pendingFields(pickTabDraftFields(cart), savedFields) : {};
    const setupComplete = orderSetupComplete.value;
    if (kept?.sentMeanwhile.length) {
      toast.info(`${kept.sentMeanwhile.map((item) => item.name).join(", ")}: já tinha ido para a cozinha e voltou à comanda.`, {
        description: "Remova de novo para cancelar lá.",
      });
    }
    serverItemsKey = tabItemsKey(payload.items);
    cart.customerName = payload.customer_name || "";
    cart.customerRef = payload.customer_ref || "";
    cart.customerPhone = payload.customer_phone || "";
    cart.customerTaxId = payload.customer_tax_id || "";
    cart.customerEmail = payload.customer_email || "";
    cart.fulfillmentType = payload.fulfillment_type === "delivery" ? "delivery" : "pickup";
    cart.salesMode = payload.sales_mode || (payload.fulfillment_type === "delivery" || payload.delivery_date || payload.delivery_time_slot ? "order" : "counter");
    cart.fulfillmentConfirmed = cart.salesMode === "counter" || fulfillmentWasConfirmed || Boolean(payload.fulfillment_type);
    orderSetupComplete.value = cart.salesMode === "order" && Boolean(payload.items?.length);
    cart.deliveryAddress = payload.delivery_address || "";
    cart.deliveryAddressStructured = payload.delivery_address_structured || {};
    cart.deliveryStreetNumber = payload.delivery_address_structured?.street_number || "";
    cart.deliveryNeighborhood = payload.delivery_address_structured?.neighborhood || "";
    cart.deliveryComplement = payload.delivery_address_structured?.complement || "";
    cart.deliveryInstructions = payload.delivery_address_structured?.delivery_instructions || payload.delivery_address_structured?.reference || "";
    cart.deliveryDate = payload.delivery_date || "";
    cart.deliveryTimeSlot = payload.delivery_time_slot || "";
    cart.deliveryFeeOverride = payload.delivery_fee_override_q != null;
    cart.deliveryFeeOverrideInput = payload.delivery_fee_override_q != null
      ? (Number(payload.delivery_fee_override_q) / 100).toFixed(2).replace(".", ",")
      : "";
    cart.orderNotes = payload.order_notes || "";
    cart.counterService = payload.counter_service === "to_go" ? "to_go" : "here";
    savedFields = pickTabDraftFields(cart);
    Object.assign(cart, typed);
    if (typed.salesMode) orderSetupComplete.value = setupComplete;
    if (!sameTab || cart.customerRef !== customerBefore) nextCustomer();
    // preserveCheckout: o operador pode JÁ estar lançando o pagamento (método,
    // tenders, valor recebido) enquanto a comanda recarrega por baixo do shell —
    // sobrescrever aqui apagava a entrada dele no meio do gesto. Os campos de
    // ENTRADA do checkout são do operador; o payload só manda fora do checkout.
    if (!options.preserveCheckout) {
      cart.paymentMethod = payload.payment_method || cart.paymentMethod || pos.value?.payment_methods[0]?.ref || "cash";
      cart.paymentCollection = payload.payment_collection === "on_delivery" ? "on_delivery" : "terminal";
      // Spec: do not replay saved/default tender lines as operator payment input.
      cart.paymentTenders = [];
      selectedTenderIndex.value = -1;
      cart.tenderedAmountInput = payload.tendered_q ? (Number(payload.tendered_q) / 100).toFixed(2).replace(".", ",") : "";
      cart.changeForInput = "";
      cart.invoiceTaxId = String(payload.fiscal_tax_id || "");
      cart.wantsCpfOnInvoice = Boolean(cart.invoiceTaxId);
      cart.receiptChannels = [...(payload.receipt_channels || [])];
      cart.receiptEmail = payload.receipt_email || "";
      // A ordem não volta da comanda reaberta: é decisão de QUEM está fechando
      // agora, sobre o cadastro como ele está agora. A oferta se recalcula.
      cart.saveReceiptContact = null;
      cart.saveReceiptTaxId = null;
      cart.confirmReceiptTaxId = false;
      // Recarregar a comanda que JÁ está na tela (abrir o Transferir, enviar à cozinha)
      // não tira o desconto que a pessoa lançou: ele sumia calado.
      if (!sameTab) {
        cart.discountType = "percent";
        cart.discountValue = "";
        cart.discountReason = "";
        cart.couponCode = "";
        couponRefusal.value = "";
        savedDiscount = "";
      }
      forgetManagerApproval();
    }
    if (!sameTab || !receiptIdentityChoices.value.length) cart.clientRequestId = "";
    if (!cart.customerRef) customerLookup.value = null;
    else if (customerLookup.value?.ref !== cart.customerRef) {
      customerLookup.value = null;
      await fetchCustomerLookup();
    }
    // preserveCheckout: o checkout otimista recarrega a comanda POR BAIXO do shell
    // de pagamento já aberto — sair do modo aqui devolveria o operador à venda.
    if (!options.preserveCheckout) {
      checkoutMode.value = false;
      invalidateReview();
    }
    void nextTick(() => {
      tabLoading.value = false;
      // Lançado enquanto a comanda chegava: a carga não agenda gravação, então ela sai daqui.
      if (hasOpenTab.value && (Object.keys(typed).length || hasPendingLines(cart.items, savedLines))) {
        unsaved.value = true;
        recordTabDraft();
        scheduleAutosave();
      }
    });
  }

  /**
   * A comanda virtual da EDIÇÃO de uma encomenda (`usePosOrderEdit`): o servidor
   * a monta com os itens (preço vendido), o cliente, o recebimento, a data e a
   * observação do pedido. Carrega como qualquer comanda e vai direto à venda.
   */
  /**
   * Carrega na venda uma comanda que o SERVIDOR montou: a comanda virtual da
   * edição de encomenda e a comanda do "Cancelar e refazer".
   */
  async function loadPreparedTab(payload: POSTabPayload) {
    await setFromTabPayload(payload);
    showTabs.value = false;
  }

  /** A intenção da comanda aberta — o que "Salvar alterações" da edição lê. */
  function editIntent(): Record<string, unknown> {
    return buildCurrentIntent();
  }

  async function reloadConflictingTab() {
    if (!tabConflict.value || !cart.tabRef || busy.value) return;
    busy.value = true;
    const sessionKey = cart.tabSessionKey;
    try {
      const payload = await action.call<POSTabPayload>(concreteActionHref(actions.value, "read_tab",
        "/api/v1/backstage/pos/tabs/{tab_ref}/open/", { tab_ref: cart.tabRef }), { method: "GET" });
      if (cart.tabSessionKey !== sessionKey || payload.session_key !== sessionKey) throw new Error("A comanda original foi encerrada.");
      await setFromTabPayload(payload);
    } catch (error) {
      serverError.value = `${httpErrorMessage(error, "Não foi possível carregar a comanda atual.")} Nada foi perdido: os itens seguem na tela. Tente de novo.`;
    } finally {
      busy.value = false;
    }
  }

  /**
   * A cozinha mexeu na comanda ABERTA (Iniciar preparo, Pronto, cancelar): relê o GET
   * dela (`read_tab`, o fetch canônico, ADR-016) e encaixa nas linhas só o que é da
   * cozinha (`mergeKitchenState`). O selo da linha e o "N na cozinha" do cabeçalho
   * leem as mesmas linhas, então os dois andam juntos. Antes, o aviso relia só o
   * quadro: a linha ficava "Na cozinha" depois do Pronto até alguém reabrir a comanda.
   *
   * O resto da linha é do operador (o que ele lançou e ainda não gravou), e a revisão
   * da comanda não muda com a cozinha (o estado mora no ticket, não na sessão): nada
   * aqui grava, nem passa por cima do que está na tela. Uma leitura por vez; o aviso
   * que chega durante ela pede UMA leitura nova logo depois (Iniciar e Pronto
   * seguidos). Falhou: a linha fica como estava, e o próximo aviso, o poll ou a volta
   * à aba relê.
   */
  let kitchenReading: Promise<void> | null = null;
  /** As chaves que pediram leitura enquanto outra estava em voo (`""` = a aberta,
   *  qualquer que seja). Um booleano perdia QUAL comanda pediu: com A em voo, o
   *  operador abria B e o aviso de B virava uma releitura de A, que o filtro
   *  descartava; B ficava "Na cozinha" até o próximo aviso (#5763). */
  const kitchenPending = new Set<string>();
  function rereadKitchen(sessionKey: string) {
    if (cart.localTab || !cart.tabRef || !cart.tabSessionKey) return;
    if (sessionKey && sessionKey !== cart.tabSessionKey) return;
    if (!cart.items.some((item) => item.fired)) return;
    if (kitchenReading) {
      kitchenPending.add(sessionKey);
      return;
    }
    const openKey = cart.tabSessionKey;
    kitchenReading = (async () => {
      try {
        const payload = await action.call<POSTabPayload>(concreteActionHref(actions.value, "read_tab",
          "/api/v1/backstage/pos/tabs/{tab_ref}/open/", { tab_ref: cart.tabRef }), { method: "GET" });
        if (cart.tabSessionKey !== openKey || (payload.tab_session_key || payload.session_key) !== openKey) return;
        const merged = mergeKitchenState(cart.items, payload.items || []);
        if (merged === cart.items) return;
        // Carga programática, como a abertura: a mudança da cozinha não é do
        // operador e não pede gravação nem rascunho (`tabLoading`).
        tabLoading.value = true;
        cart.items = [...merged];
        void nextTick(() => { tabLoading.value = false; });
      } catch {
        // silêncio-deliberado: a linha fica como estava; o próximo aviso da cozinha, o poll ou a volta à aba relê
      } finally {
        kitchenReading = null;
        // No fim, a comanda aberta AGORA relê se algum pedido pendente era dela.
        const pendingForOpen = kitchenPending.has("") || kitchenPending.has(cart.tabSessionKey);
        kitchenPending.clear();
        if (pendingForOpen) rereadKitchen(cart.tabSessionKey);
      }
    })();
  }
  if (deps.kitchenSignal) {
    const signal = deps.kitchenSignal;
    watch(() => signal.value.seq, () => rereadKitchen(signal.value.sessionKey));
  }

  function requestTabAssociation(reason: "start" | "save" | "cart" = "start") {
    tabDialogReason.value = reason;
    serverError.value = "";
    tabDialogOpen.value = true;
  }

  async function openTab(
    tab: POSTabProjection | string,
    options: {
      preserveDraft?: boolean;
      drawerChecked?: boolean;
      salesMode?: "counter" | "order";
      // A "Próxima livre": o servidor escolhe e RESERVA a comanda (#2443). O
      // `tab` é só a leitura do quadro, que vale sem conexão.
      nextFree?: boolean;
    } = {},
  ) {
    if (busy.value) return; // guarda de reentrância
    const tabRef = sanitizeTabRef(typeof tab === "string" ? tab : tab.ref);
    if (!tabRef) return;
    if (hasDraftWithoutTab.value && !options.preserveDraft) {
      tabInput.value = tabRef;
      requestTabAssociation("start");
      return;
    }
    // A comanda que está na mão, com algo por gravar: volta a ela como está, sem reler por cima.
    if (!options.preserveDraft && !options.nextFree && tabRef === cart.tabRef && pendingToSave()) {
      showTabs.value = false;
      scheduleAutosave();
      return;
    }
    // A trava morde AQUI, no toque que inicia a próxima venda — e só aqui.
    // `preserveDraft` é uma venda JÁ começada escolhendo comanda: não vira refém.
    // `drawerChecked` é a volta pela trava (fechou ou o gerente liberou): não
    // pergunta duas vezes.
    if (!options.preserveDraft && !options.drawerChecked) {
      await drawerLock.guard(() => openTab(tab, { ...options, drawerChecked: true }));
      return;
    }
    serverError.value = "";
    // Abrir comanda com a tela de resultado ainda de pé é sair dela: passa pelo
    // mesmo caminho do CTA (PIX aguardando vira chip, nunca é descartado).
    dismissResult();
    // SEM CONEXÃO: só comanda LIVRE abre, e abre só na tela. A em uso tem itens
    // e dono no servidor, que não dá para ler agora.
    if (offlineNow()) {
      const known = tabs.value.find((row) => row.ref === tabRef);
      if (known && known.state !== "empty") {
        serverError.value = `Sem conexão, a comanda ${known.display_ref || tabRef} não abre: ela está em uso. Escolha uma comanda livre.`;
        return;
      }
      if (!options.preserveDraft) {
        if (!(await savedBeforeLeaving())) return;
        resetCart();
      }
      cart.tabRef = tabRef;
      cart.tabDisplay = known?.display_ref || tabRef;
      cart.tabNumber = tabRef;
      cart.localTab = true;
      tabInput.value = "";
      showTabs.value = false;
      return;
    }
    if (!options.preserveDraft && !(await savedBeforeLeaving())) return;
    busy.value = true;
    try {
      // Duas estações que tocavam juntas na "Próxima livre" abriam a MESMA comanda:
      // a escolha era deste quadro, e o servidor só carregava a conta da outra.
      // Agora o servidor escolhe e reserva; o número pode ser outro que o do botão.
      const path = options.nextFree
        ? concreteActionHref(actions.value, "open_next_free_tab", "/api/v1/backstage/pos/tabs/next-free/", {})
        : concreteActionHref(
          actions.value,
          "open_tab",
          "/api/v1/backstage/pos/tabs/{tab_ref}/open/",
          { tab_ref: tabRef },
        );
      // A reserva leva a chave da tentativa: repetida (a resposta se perdeu), ela
      // devolve a mesma comanda em vez de pôr outra em uso.
      const payload = options.nextFree
        ? await action.call<POSTabPayload>(path, { body: { client_request_id: newClientRequestId() } })
        : await action.call<POSTabPayload>(path);
      if (options.preserveDraft && cart.items.length) {
        if ((payload.items || []).length) {
          throw new Error("Esta comanda já possui pedido. Abra a comanda separadamente ou escolha uma comanda livre.");
        }
        assignTabIdentityFromPayload(payload);
        checkoutMode.value = false;
        invalidateReview();
      } else {
        const returning = cart.tabSessionKey !== (payload.tab_session_key || payload.session_key);
        await setFromTabPayload(payload);
        if (returning) sayDiscountLeftBehind(payload);
        // A comanda que ESTA abertura pôs em uso é desta estação: sair dela vazia
        // a devolve ao quadro (`releaseAbandonedTab`). A que já estava em uso não.
        createdHereSessionKey = payload.created ? cart.tabSessionKey : "";
        await applyTabDraft(payload);
        // `salesMode`: a comanda abre já no modo pedido (a "Nova encomenda" da
        // seção Encomendas). Só numa comanda VAZIA: se outra estação a ocupou no
        // meio do caminho, ela abre como está, e a venda de quem a ocupou não
        // troca de modo pelas costas.
        if (options.salesMode && !(payload.items || []).length) setSalesMode(options.salesMode);
      }
      tabInput.value = "";
      // Abrir a comanda muda o QUADRO (ela passa a estar em uso), não o catálogo,
      // o turno nem os operadores. A releitura inteira aqui custava 2,6 s de CPU
      // no alpha e disputava com a revisão do total que a tela pede em seguida.
      await refreshTabs();
    } catch (error) {
      serverError.value = httpErrorMessage(error, "Não foi possível abrir a comanda. Confira a referência ou escolha uma no quadro.");
    } finally {
      busy.value = false;
    }
  }

  /**
   * A próxima comanda livre só entra em uso depois da confirmação explícita.
   *
   * Responde se a encomenda abriu (ou se a vazia de antes voltou à tela): é a deixa
   * de quem mostra o assistente para levar o foco à etapa da vez (#2824). Antes, o
   * diálogo "Iniciar nova encomenda?" devolvia o foco a quem o tinha na abertura (a
   * busca do quadro de comandas), o quadro saía da tela com a encomenda aberta, e o
   * foco morria no `body`.
   */
  let openingNewOrder = false;
  async function openNewOrder(): Promise<boolean> {
    if (openingNewOrder || busy.value) return false;
    // Reabrir a encomenda vazia existente não cria outra comanda.
    if (isAbandonedOrderTab()) {
      showTabs.value = false;
      return true;
    }
    openingNewOrder = true;
    try {
      if (!(await confirmNewOrder({
        tone: "primary",
        title: "Iniciar nova encomenda?",
        description: "A próxima comanda livre ficará em uso para montar esta encomenda. O pedido só será registrado ao validar.",
        confirmLabel: "Iniciar encomenda",
        cancelLabel: "Voltar sem iniciar",
        // O sim troca a tela: o foco vai à etapa da vez do assistente (quem abre a
        // encomenda o leva), e não de volta à busca do quadro, que sai da tela.
        returnFocusOnConfirm: false,
      }))) return false;
      // Quem escolhe a comanda é o servidor, na hora (#2443); a leitura do quadro
      // só vale sem conexão.
      const tabRef = nextFreeNumericTabRef(tabs.value, tabZeroPadTo.value);
      if (!tabRef) return false;
      const before = cart.tabSessionKey;
      await openTab(tabRef, { salesMode: "order", nextFree: true });
      return cart.localTab ? cart.tabRef === tabRef : Boolean(cart.tabSessionKey) && cart.tabSessionKey !== before;
    } finally {
      openingNewOrder = false;
    }
  }

  /**
   * "Nova venda" (o CTA da tela de resultado, F2 e Enter): sai do resultado direto
   * para a GRADE da próxima comanda livre, sem passar pelo quadro (WP-E8, D5 do
   * dono). Responde se a comanda abriu; senão, quem chama mostra o quadro, que é o
   * caminho de sempre (comanda nenhuma livre, gaveta pedindo conferência, falha).
   * A comanda é reservada pelo servidor (#2443) e, como toda comanda que esta
   * estação põe em uso, volta a ser livre se o operador sair dela sem lançar nada
   * (``releaseAbandonedTab``): o quadro não enche de vazias.
   */
  async function openNextSale(): Promise<boolean> {
    dismissResult();
    if (busy.value) return false;
    const tabRef = nextFreeNumericTabRef(tabs.value, tabZeroPadTo.value);
    if (!tabRef) return false;
    const before = cart.tabSessionKey;
    await openTab(tabRef, { nextFree: true });
    return Boolean(cart.tabSessionKey) && cart.tabSessionKey !== before;
  }

  /** O "Próxima livre" do quadro: a comanda que o servidor reservar (#2443). */
  async function openNextFreeTab(): Promise<void> {
    const tabRef = nextFreeNumericTabRef(tabs.value, tabZeroPadTo.value);
    if (!tabRef) return;
    await openTab(tabRef, { nextFree: true });
  }

  async function openTabFromDialog(tab: POSTabProjection | string) {
    const reason = tabDialogReason.value;
    const preserveDraft = hasDraftWithoutTab.value;
    const proceed = async () => {
      await openTab(tab, { preserveDraft, drawerChecked: true });
      if (!cart.tabSessionKey) return;
      tabDialogOpen.value = false;
      if (reason === "save" && cart.items.length) {
        await saveTab();
      }
    };
    // A trava passa por fora do `openTab` aqui para que, liberada, o fechamento
    // do seletor venha junto — senão o diálogo ficaria aberto sobre a venda.
    if (preserveDraft) {
      await proceed();
      return;
    }
    await drawerLock.guard(proceed);
  }

  function currentIntentState() {
    const structured: StructuredAddressProjection = {
      ...cart.deliveryAddressStructured,
      route: cart.deliveryAddress.trim() || cart.deliveryAddressStructured.route || "",
      street_number: cart.deliveryStreetNumber.trim() || cart.deliveryAddressStructured.street_number || "",
      neighborhood: cart.deliveryNeighborhood.trim() || cart.deliveryAddressStructured.neighborhood || "",
      complement: cart.deliveryComplement.trim() || cart.deliveryAddressStructured.complement || "",
      delivery_instructions: cart.deliveryInstructions.trim() || cart.deliveryAddressStructured.delivery_instructions || "",
      reference: cart.deliveryInstructions.trim() || cart.deliveryAddressStructured.reference || "",
    };
    // A linha do endereço é RECOMPOSTA dos campos, como na loja (`addressForm`):
    // a do Google ficava velha no instante em que o operador corrigia o número, e
    // era ela que ia para o pedido, a nota e o entregador.
    //
    // A exceção é o endereço ESCOLHIDO DO CADASTRO e não mexido: ele viaja com a
    // linha do próprio cadastro. O servidor reconhece o endereço do cliente por
    // essa linha (`_ensure_customer_address`), e a recomposta, escrita de outro
    // jeito, fazia cada comanda salva gravar o mesmo endereço de novo, como "Casa".
    const composed = (place: StructuredAddressProjection) => composedAddressLine({
      ...emptyAddressDraft(),
      route: place.route || "",
      street_number: place.street_number || "",
      neighborhood: place.neighborhood || "",
      city: place.city || "",
      state_code: place.state_code || "",
    });
    const fromRecord = cart.deliveryAddressStructured;
    const untouched = Boolean(fromRecord.formatted_address) && composed(structured) === composed(fromRecord);
    structured.formatted_address = (untouched ? fromRecord.formatted_address : composed(structured))
      || structured.formatted_address || "";
    const deliveryAddress = structured.formatted_address;
    const discountValueNum = Number(String(cart.discountValue).replace(",", ".").replace(/[^0-9.]/g, "")) || 0;
    const manualDiscount = discountValueNum > 0
      ? { type: cart.discountType, value: discountValueNum, reason: cart.discountReason || "cortesia" }
      : null;
    const resolvedPayment = resolvePayment(cart.paymentTenders, paymentTotalQ.value);
    return {
      // A comanda aberta sem conexão não existe no servidor: a venda sobe como
      // balcão direto, sem identidade de comanda (senão o servidor pediria a
      // sessão que nunca nasceu).
      tabRef: cart.localTab ? "" : cart.tabRef,
      tabSessionKey: cart.tabSessionKey,
      expectedRevision: cart.expectedRevision,
      items: cart.items,
      customerName: cart.customerName,
      customerRef: cart.customerRef,
      customerPhone: cart.customerPhone,
      customerTaxId: cart.customerTaxId,
      // O switch é que decide se o documento viaja. Desligado, o valor fica
      // guardado na tela (religar devolve) mas NÃO vai para a nota.
      invoiceTaxId: fiscalFormOffered.value && cart.wantsCpfOnInvoice ? cart.invoiceTaxId : "",
      customerEmail: cart.customerEmail,
      customerMemoryAction: cart.customerMemoryAction,
      salesMode: cart.salesMode,
      fulfillmentType: cart.salesMode === "order" && !cart.fulfillmentConfirmed ? "" as const : cart.fulfillmentType,
      deliveryAddress,
      deliveryAddressStructured: structured,
      deliveryComplement: cart.deliveryComplement,
      deliveryInstructions: cart.deliveryInstructions,
      deliveryDate: cart.deliveryDate,
      deliveryTimeSlot: cart.deliveryTimeSlot,
      deliveryFeeOverrideQ: deliveryFeeOverrideQ.value,
      orderNotes: cart.orderNotes,
      counterService: cart.counterService,
      paymentMethod: resolvedPayment.paymentMethod,
      paymentCollection: cart.paymentCollection,
      paymentTenders: resolvedPayment.paymentTenders,
      tenderedQ: resolvedPayment.tenderedQ,
      // "Troco para quanto?" só existe quando o operador PERGUNTOU: a linha de
      // dinheiro virgem é o auto-preenchimento do sistema (= total), e mandá-la
      // gravava "troco para R$ 42 num pedido de R$ 42" sem ninguém ter falado
      // com o cliente — o entregador saía com troco zero por engano.
      changeForQ: cart.paymentCollection === "on_delivery"
        && cart.paymentTenders.some((t) => t.method === "cash" && !t._virgin)
        ? cart.paymentTenders.filter((t) => t.method === "cash").reduce((sum, t) => sum + t.amount_q, 0)
        : 0,
      // Mesma regra do CPF acima: sem o bloco na tela, nenhum canal de
      // documento viaja — nem o que veio de comanda reaberta.
      receiptChannels: fiscalFormOffered.value ? cart.receiptChannels : [],
      receiptEmail: fiscalFormOffered.value && cart.receiptChannels.includes("email") ? cart.receiptEmail || cart.customerEmail : "",
      // O padrão da oferta vale enquanto o operador não tocar — e a régua é o
      // cadastro que o lookup trouxe, a mesma que a tela usou para perguntar.
      saveReceiptContact: fiscalFormOffered.value && cart.receiptChannels.includes("email") && receiptContactArmed(receiptOffers().email, cart.saveReceiptContact, true),
      // ⚠️ `receiptContactArmed` e não `receiptContactChecked`: no CPF divergente
      // a caixa marcada sem a reconfirmação não grava NADA. É aqui que a
      // fricção deixa de ser conversa de tela e vira consequência.
      saveReceiptTaxId: receiptContactArmed(
        receiptOffers().taxId, cart.saveReceiptTaxId, cart.confirmReceiptTaxId,
      ),
      // A segunda palavra viaja JUNTO, e não dissolvida na ordem: o servidor
      // recusa sobrescrever o CPF do cadastro sem ela, e é ele quem decide se
      // este caso é sobrescrita ou lacuna. A tela só passa adiante o que já
      // sabe — que o operador confirmou.
      saveReceiptTaxIdConfirmed: cart.confirmReceiptTaxId,
      receiptIdentityChoices: receiptIdentityChoices.value,
      manualDiscount,
      couponCode: cart.couponCode,
      clientRequestId: cart.clientRequestId || newClientRequestId(),
    };
  }

  /**
   * O endereço do cadastro SUBSTITUI o da entrega em edição, campo a campo.
   * Mesclar (como a sugestão da busca faz) deixava o complemento e as instruções
   * do endereço anterior grudados no novo, e trocar de endereço com a seta
   * mandaria o "apto 12" de um para a rua do outro.
   */
  function applySavedAddress(address: SavedAddressProjection) {
    cart.deliveryAddressStructured = { ...address };
    cart.deliveryAddress = address.route || address.formatted_address;
    cart.deliveryStreetNumber = address.street_number || "";
    cart.deliveryNeighborhood = address.neighborhood || "";
    cart.deliveryComplement = address.complement || "";
    cart.deliveryInstructions = address.delivery_instructions || address.reference || "";
  }

  /**
   * Tira o endereço DESTA entrega: ela volta a "sem endereço" e o funil volta a
   * pedi-lo. O cadastro do cliente não é tocado; o endereço continua na lista.
   *
   * O que saiu fica guardado para o Desfazer: um endereço digitado na hora não
   * está em cadastro nenhum, e sem a volta ele teria de ser ditado de novo. O
   * Desfazer mora na tela, ao lado de onde o endereço estava, e não num aviso
   * passageiro: o gesto também existe dentro do diálogo de Recebimento, e por
   * cima de um diálogo o aviso passageiro não recebe toque.
   */
  const removedDeliveryAddress = ref<{
    tabSessionKey: string;
    customerRef: string;
    address: string;
    structured: StructuredAddressProjection;
    streetNumber: string;
    neighborhood: string;
    complement: string;
    instructions: string;
  } | null>(null);
  /** Há um endereço recém-tirado DESTA comanda para devolver, e nada no lugar dele. */
  const canRestoreDeliveryAddress = computed(() => removedDeliveryAddress.value?.tabSessionKey === cart.tabSessionKey
    && removedDeliveryAddress.value.customerRef === cart.customerRef
    && cart.fulfillmentType === "delivery"
    && !hasDeliveryAddress());
  // Outro endereço entrou no lugar: o que saiu antes deixa de ser "o último".
  watch(() => hasDeliveryAddress(), (has) => {
    if (has) removedDeliveryAddress.value = null;
  });
  function clearDeliveryAddress() {
    if (!hasDeliveryAddress()) return;
    removedDeliveryAddress.value = {
      tabSessionKey: cart.tabSessionKey,
      customerRef: cart.customerRef,
      address: cart.deliveryAddress,
      structured: { ...cart.deliveryAddressStructured },
      streetNumber: cart.deliveryStreetNumber,
      neighborhood: cart.deliveryNeighborhood,
      complement: cart.deliveryComplement,
      instructions: cart.deliveryInstructions,
    };
    cart.deliveryAddress = "";
    cart.deliveryAddressStructured = {};
    cart.deliveryStreetNumber = "";
    cart.deliveryNeighborhood = "";
    cart.deliveryComplement = "";
    cart.deliveryInstructions = "";
  }
  function restoreDeliveryAddress() {
    const before = removedDeliveryAddress.value;
    if (!before || !canRestoreDeliveryAddress.value) return;
    cart.deliveryAddress = before.address;
    cart.deliveryAddressStructured = before.structured;
    cart.deliveryStreetNumber = before.streetNumber;
    cart.deliveryNeighborhood = before.neighborhood;
    cart.deliveryComplement = before.complement;
    cart.deliveryInstructions = before.instructions;
    removedDeliveryAddress.value = null;
  }

  /**
   * O número do cliente em curso: muda quando a comanda, a venda ou o cliente muda, com
   * cadastro ou sem, e na volta ao quadro. A pergunta em aberto, a que ainda vem a caminho e a
   * venda que esperava por ela acabam com o número; os padrões do rascunho, com o cliente.
   */
  let customerTurn = 0;
  function nextCustomer() {
    pendingCustomerPrefs.value = {};
    customerResolvedNew.value = false;
    endCustomerDecision();
  }
  function endCustomerDecision() {
    customerTurn += 1;
    customerDecision.value = null;
    pendingReceiptDecision.value = null;
    takeInterruptedSaleTotal();
  }
  // Voltar ao quadro também é sair da comanda.
  watch(showTabs, (left) => { if (left) { endCustomerDecision(); dropQuestions(); } });

  /**
   * A venda passa a ser de outro cliente, ou de ninguém: o destino e os dados de quem sai voltam
   * aos da venda nova, com o Desfazer. Quem está só no rascunho também sai; `samePerson` é o
   * rascunho que ganhou cadastro, e nele nada se perde.
   */
  function setTabCustomer(ref: string, samePerson = false) {
    const previous = cart.customerRef.trim();
    const next = ref.trim();
    if (previous && previous === next) return;
    const leaving = previous || (!samePerson && customerDraftPending.value);
    if (leaving) Object.assign(cart, newDeliveryPlace());
    if (leaving) dropQuestions(); // quem está só no rascunho não muda `customerRef`
    if (leaving || !next) Object.assign(cart, newCustomerData(), { receiptChannels: cart.receiptChannels.filter((channel) => channel !== "email") });
    removedDeliveryAddress.value = null;
    nextCustomer();
    // O cadastro carregado também era de quem saiu: o padrão dele não serve ao próximo.
    if (customerLookup.value?.ref !== next) customerLookup.value = null;
    cart.customerRef = next;
  }

  /** Entrega sem endereço e cliente com cadastro: o endereço padrão já vem escolhido. */
  function preselectDefaultAddress(customer: POSCustomerLookupProjection | null = customerLookup.value) {
    if (cart.fulfillmentType !== "delivery" || hasDeliveryAddress()) return;
    if (customer?.default_address) applySavedAddress(customer.default_address);
  }

  /**
   * O operador AFIRMOU como o pedido será recebido (no assistente ou no diálogo
   * de Recebimento). Na entrega, o endereço padrão do cliente já vem escolhido:
   * basta confirmar, ou trocar pela lista.
   */
  function chooseFulfillment(type: "pickup" | "delivery") {
    cart.fulfillmentType = type;
    cart.fulfillmentConfirmed = true;
    preselectDefaultAddress();
  }

  let customerLookupRequest = 0;
  async function fetchCustomerLookup() {
    // O ref vence: é a chave exata do cadastro (cliente sem telefone existe, e
    // dois cadastros podem dividir um telefone de recado). O telefone segue
    // como fallback do fluxo antigo (digitou o fone no form e pediu lookup).
    const customerRef = cart.customerRef.trim();
    const phone = cart.customerPhone.trim();
    if (!customerRef && !phone) return;
    const requestId = ++customerLookupRequest;
    const tabSessionKey = cart.tabSessionKey;
    lookupBusy.value = true;
    serverError.value = "";
    try {
      // POST com o telefone no corpo: na URL ele ia para o log de acesso
      // (beta test de 05/11/2026, PDV2-07).
      const path = concreteActionHref(actions.value, "customer_lookup", "/api/v1/backstage/pos/customer/lookup/", {});
      const response = await $fetch<POSCustomerLookupResponse>(apiPath(path), {
        method: "POST",
        body: { phone, ref: customerRef },
        credentials: "include",
        headers: requestHeaders,
        signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS),
      });
      if (requestId !== customerLookupRequest || cart.customerRef.trim() !== customerRef || cart.customerPhone.trim() !== phone || cart.tabSessionKey !== tabSessionKey) return null;
      customerLookup.value = response.customer;
      return response.customer;

    } catch (error) {
      if (requestId === customerLookupRequest && cart.customerRef.trim() === customerRef && cart.tabSessionKey === tabSessionKey) {
        serverError.value = `${httpErrorMessage(error, "Não deu para buscar o cadastro do cliente.")} A venda segue na tela. Tente de novo ou siga sem identificar o cliente.`;
      }
      return null;
    } finally {
      if (requestId === customerLookupRequest) lookupBusy.value = false;
    }
  }

  // Defaults pertencem à escolha de um cliente; reabrir comanda só recupera o cadastro.
  /** O cliente é de um grupo com desconto no balcão: o operador fica sabendo que
   *  ele entra sozinho (e por quê), em vez de descobrir o preço menor na linha. */
  function announceGroupDiscount(customer: POSCustomerLookupProjection) {
    if (!customer.group_discount_label) return;
    toast.info(`Desconto do grupo: ${customer.group_discount_label}`, {
      description: "Entra sozinho na venda.",
      duration: 6000,
    });
  }

  function applyCustomerDefaults(customer: POSCustomerLookupProjection) {
    setTabCustomer(customer.ref, true);
    cart.customerName = customer.name || cart.customerName;
    cart.customerPhone = customer.phone || cart.customerPhone;
    cart.customerEmail = customer.email || cart.customerEmail;
    // CPF conhecido entra como DEFAULT; o campo continua editável — o cliente
    // pode pedir outro CPF nesta venda sem tocar no cadastro.
    cart.customerTaxId = cart.customerTaxId || customer.tax_id || "";
    // O cliente que já optou uma vez chega com o checkout PRÉ-MARCADO — e o
    // operador pode desligar nesta venda ("hoje não"): pré-marcar não é impor.
    // O CPF do cadastro entra como DEFAULT do campo da nota; o switch é que
    // decide se ele viaja.
    const prefs = fiscalFormOffered.value ? (customer.fiscal_prefs || {}) : {};
    cart.invoiceTaxId = cart.invoiceTaxId || customer.tax_id || "";
    if (prefs.cpf_na_nota) cart.wantsCpfOnInvoice = true;
    if (prefs.email_receipt && !cart.receiptChannels.includes("email")) {
      cart.receiptChannels = [...cart.receiptChannels, "email"];
    }
    // Aniversário HOJE: aviso elegante e discreto ao operador — omotenashi de
    // balcão. Só promete desconto se uma promoção de aniversariante EXISTE
    // configurada (o Core a aplica sozinho no reprice); sem promoção, o aviso
    // é só o parabéns.
    announceGroupDiscount(customer);
    if (customer.is_birthday_today) {
      const nome = (customer.name || "").split(" ")[0] || "o cliente";
      toast.info(`🎂 Hoje é aniversário de ${nome}!`, {
        description: customer.birthday_promo_label
          ? `A promoção "${customer.birthday_promo_label}" se aplica sozinha na venda.`
          : "Um parabéns cai bem.",
        duration: 8000,
      });
    }
    if (customer.is_staff) cart.customerMemoryAction = "";
    // Tirado de propósito, o endereço não volta sozinho: a tela oferece o Desfazer.
    if (!canRestoreDeliveryAddress.value) preselectDefaultAddress(customer);
  }

  /** Carrega o cadastro da comanda; `false` quando ele não veio (falha ou resposta velha). */
  async function lookupCustomer() {
    const customer = await fetchCustomerLookup();
    if (customer) applyCustomerDefaults(customer);
    return Boolean(customer);
  }

  // Just-in-time get-or-create: when the operator finishes defining a customer
  // (picks a result, or types a new name+phone and concludes), resolve OR create
  // the record NOW — not deferred to order commit — so the customer (ref, memory,
  // address) exists and attaches to the cart/tab immediately. Idempotent: an
  // existing customer is found, a fresh one is created once.
  // A escolha que é DO OPERADOR: conflito de contato (o WhatsApp digitado já é
  // de outro cadastro) ou correção de contato (o do cliente associado vai
  // mudar). Enquanto ela existe, o modal fica aberto esperando a resposta.
  const customerDecision = ref<CustomerDecision | null>(null);
  const pendingReceiptDecision = ref<{
    fields: Array<{ field: "tax_id" | "email"; value: string; owner_ref: string; name: string; active: boolean }>;
    customer_ref: string;
    client_request_id: string;
    origin: "review" | "close";
    /** O total que a tela mostrava quando o Validar foi recusado (só no fechamento). */
    shown_total_q: number | null;
  } | null>(null);

  function receiptIdentityValue(field: "tax_id" | "email") {
    return field === "tax_id"
      ? (cart.wantsCpfOnInvoice ? cart.invoiceTaxId.replace(/\D/g, "") : "")
      : cart.receiptChannels.includes("email") ? (cart.receiptEmail || cart.customerEmail).trim().toLowerCase() : "";
  }

  watch(() => [receiptIdentityValue("tax_id"), receiptIdentityValue("email"), cart.customerRef, cart.tabSessionKey, cart.clientRequestId], () => {
    receiptIdentityChoices.value = [];
    pendingReceiptDecision.value = null;
    if (customerDecision.value?.kind === "receipt_identity") customerDecision.value = null;
  }, { flush: "sync" });

  function receiptDecisionMatches() {
    const pending = pendingReceiptDecision.value;
    return Boolean(pending && pending.fields.every((item) => receiptIdentityValue(item.field) === item.value)
      && cart.customerRef === pending.customer_ref && cart.clientRequestId === pending.client_request_id);
  }

  function handleReceiptIdentityFailure(error: unknown, origin: "review" | "close"): boolean {
    const failure = (httpError(error).data as { error?: {
      code?: string; field?: string; value?: string; customer_ref?: string; client_request_id?: string;
      candidates?: ServerConflictCandidate[];
      conflicts?: Array<{ field: string; value: string; candidates: ServerConflictCandidate[] }>;
    } } | null)?.error;
    if (failure?.code !== "receipt_identity_conflict") return false;
    const conflicts = failure.conflicts?.length ? failure.conflicts : [failure];
    const fields = conflicts.map((conflict) => {
      const field = conflict.field === "fiscal_tax_id" ? "tax_id" as const : "email" as const;
      const owner = conflict.candidates?.find((candidate) => !candidate.is_current);
      return { field, value: conflict.value || "", owner_ref: owner?.ref || "", name: owner?.name || "", active: !owner?.owner_inactive };
    });
    if (fields.some((item) => !item.value || receiptIdentityValue(item.field) !== item.value)
      || cart.customerRef !== (failure.customer_ref || "") || cart.clientRequestId !== failure.client_request_id) {
      invalidateReview();
      serverError.value = "Os dados do documento mudaram. Revise a venda novamente.";
      return true;
    }
    const first = fields[0]!;
    pendingReceiptDecision.value = {
      fields, customer_ref: cart.customerRef, client_request_id: cart.clientRequestId, origin,
      shown_total_q: origin === "close" ? review.value?.total_q ?? null : null,
    };
    customerDecision.value = {
      kind: "receipt_identity", field: first.field, typed: first.value,
      current: cart.customerRef ? { ref: cart.customerRef, name: cart.customerName, value: "" } : null,
      other: { ref: first.owner_ref, name: first.name, value: first.value },
      receiptFields: fields.map((item) => ({ field: item.field, value: item.value,
        owner: { ref: item.owner_ref, name: item.name, value: item.value }, active: item.active })),
      candidates: failure.candidates,
      receiptCreate: !cart.customerRef && fields.every((item) => !item.owner_ref),
      receiptSave: !!cart.customerRef && fields.some((item) => !item.owner_ref),
      fromReceipt: true,
    };
    customerFocusNonce.value += 1;
    return true;
  }

  /**
   * A recusa que abriu o painel interrompeu um FECHAMENTO (e não uma edição no
   * modal do cliente)?
   *
   * É o que permite a venda seguir sozinha depois que o operador resolve o
   * conflito: quem apertou "Concluir" já disse o que queria, e devolvê-lo a um
   * botão para dizer de novo é cobrar duas vezes a mesma decisão com o cliente
   * esperando.
   */
  const pendingSaleAfterDecision = ref(false);
  /** O total que a tela mostrava quando a recusa de cliente interrompeu o Validar. */
  let interruptedSaleTotalQ: number | null = null;

  /**
   * O desvio terminou: a venda segue para o Validar que o operador já deu.
   *
   * Identificar o cliente no meio do fechamento (o e-mail ou o CPF da nota é de
   * um cadastro, o WhatsApp é de outro) é um desvio, não uma mudança de ideia.
   * Devolver o operador a um segundo Validar é cobrar duas vezes a mesma
   * decisão com o cliente na frente. Só uma coisa para a venda: o cadastro
   * mudou o TOTAL (faixa de preço, desconto do grupo). Aí o total novo aparece
   * na tela, a frase diz por quê, e o Validar é o único toque que falta. O
   * desconto se comunica, nunca se pergunta.
   *
   * `shownTotalQ` nulo é um desvio que não nasceu de um Validar (revisão do
   * Cobrar): a revisão refaz o total e o operador segue de onde estava.
   */
  async function resumeSaleAfterDetour(shownTotalQ: number | null) {
    if (customerDecision.value || !checkoutMode.value) return;
    invalidateReview();
    await reviewCheckout();
    const fresh = review.value;
    if (shownTotalQ === null || !fresh || customerDecision.value) return;
    if (fresh.total_q === shownTotalQ) {
      await submitSale();
      return;
    }
    toast.info(`O total mudou para ${formatBRL(fresh.total_q)} com o cadastro. Confira com o cliente e valide.`);
  }

  /**
   * Qual campo DA TELA brigou, e com que valor.
   *
   * O e-mail e o documento existem em DOIS lugares — o painel do cliente
   * (identidade) e o comprovante (destino da nota) — e a recusa do servidor
   * acusa só `customer_email`. Sem escolher pelo campo culpado, o painel
   * anunciava o telefone numa briga de e-mail, e "Manter Ana" limpava o campo do
   * painel enquanto o valor recusado seguia intacto no comprovante: o operador
   * tentava de novo e batia na mesma parede, com o cliente na frente.
   *
   * A precedência é a do servidor, e o documento só conta quando o switch da
   * nota está ligado — igual ao que o intent manda.
   */
  function conflictSource(field: CustomerDecisionField | "") {
    return conflictTypedSource({
      field,
      customerPhone: cart.customerPhone,
      customerEmail: cart.customerEmail,
      customerTaxId: cart.customerTaxId,
      receiptEmail: cart.receiptEmail,
      invoiceTaxId: fiscalFormOffered.value && cart.wantsCpfOnInvoice ? cart.invoiceTaxId : "",
    });
  }

  // O PIN DO GERENTE É CONFERIDO NO DIÁLOGO (beta test de 05/11/2026). Antes o
  // diálogo guardava o PIN e fechava, e o PIN errado só voltava no fechamento,
  // depois de o operador já ter confirmado "Recebi o Pix" com o cliente. A
  // conferência é a mesma do fechamento, com a mesma trava; não grava nada.
  /**
   * Confere o PIN no servidor e devolve o CARIMBO (#2558): preso ao operador, à
   * comanda e aos números que o diálogo mostrou ao gerente. Só o gatilho que
   * chamou o gerente leva número; o outro vai zero, como o servidor confere.
   * Lança o erro do servidor (PIN errado, trava) para quem chamou mostrar.
   */
  async function requestSaleApprovalToken(
    approval: ManagerApproval & { note?: string },
    shown: { tab_ref: string; reasons: string[]; discount_q: number; account_over_q: number; over_plan?: POSOverPlanLine[] },
  ): Promise<{ token: string; approvedBy: string }> {
    const path = actionHref(actions.value, "manager_approval_check", "/api/v1/backstage/pos/manager-approval/check/");
    const scope = {
      tab_ref: shown.tab_ref,
      discount_q: shown.reasons.includes("discount_over_threshold") ? shown.discount_q : 0,
      account_over_q: shown.reasons.includes("house_account_over_limit") ? shown.account_over_q : 0,
      // A encomenda acima do plano: as linhas com o pedido, a fornada e o livre
      // que o diálogo mostrou. O carimbo vale só para esses números.
      over_plan: shown.reasons.includes("preorder_over_plan") ? (shown.over_plan ?? []) : [],
    };
    // PIN (`{username, pin}`) ou crachá (`{badge}`): o servidor aceita as duas portas
    // (`validate_manager_override`) e devolve o mesmo carimbo (#2691).
    const managerApproval = approval.badge ? { badge: approval.badge } : { username: approval.username, pin: approval.pin };
    // O motivo que o gerente escreveu ao liberar acima do plano (#3688) entra no
    // carimbo: o fechamento o grava no pedido sem que o corpo da venda o carregue.
    const note = scope.over_plan.length ? String(approval.note ?? "").trim() : "";
    const answer = await action.call<{ token?: string; approved_by?: string }>(path, {
      body: { manager_approval: managerApproval, scope, ...(note ? { note } : {}) },
    });
    return {
      token: typeof answer?.token === "string" ? answer.token : "",
      approvedBy: typeof answer?.approved_by === "string" ? answer.approved_by : "",
    };
  }

  const managerCheckBusy = ref(false);
  async function checkManagerApproval(approval: ManagerApproval & { note?: string }): Promise<boolean> {
    if (managerCheckBusy.value) return false;
    managerCheckBusy.value = true;
    managerApprovalError.value = "";
    // O retrato é o do momento em que o gerente olhou o diálogo, não o da volta
    // da conferência: um toque feito durante a ida já não é o que ele assinou.
    const portrait = currentApprovalPortrait.value;
    try {
      // O que o gerente VIU no diálogo vai junto (#2558), e o carimbo que volta
      // vale só para isso. O PIN fica no diálogo; o carimbo mora na memória da
      // aba, preso ao retrato (`managerSignature`).
      const current = review.value;
      const signed = await requestSaleApprovalToken(approval, {
        tab_ref: cart.localTab ? "" : cart.tabRef,
        reasons: current?.approval_reasons || [],
        discount_q: (current?.line_discount_q || 0) + (current?.order_discount_q || 0),
        account_over_q: current?.house_account_limit?.over_q || 0,
        over_plan: current?.preorder_over_plan || [],
      });
      if (!signed.token) return false;
      managerSignature.value = { token: signed.token, portrait, approvedBy: signed.approvedBy };
      return currentApprovalPortrait.value === portrait;
    } catch (error) {
      const failure = (httpError(error).data as { error?: { message?: string; recovery?: string } } | null)?.error;
      managerApprovalError.value = failure?.recovery || failure?.message
        || httpErrorMessage(error, approval.badge ? "Não deu para conferir o crachá. Tente de novo." : "Não deu para conferir o PIN. Tente de novo.");
      return false;
    } finally {
      managerCheckBusy.value = false;
    }
  }

  /**
   * O cliente do toque: todo pedido sobre ele leva o número (e, sem cadastro, o que estava
   * digitado) e só entra na tela se ainda for o mesmo, no sucesso e no erro. O que volta
   * tarde se diz, sem tocar em quem está nela.
   */
  function customerOfTheTap() {
    const draft = () => [cart.customerName, cart.customerPhone, cart.customerTaxId, cart.customerEmail].join("\n");
    const tap = tabOfTheTap();
    const turn = customerTurn;
    const typed = cart.customerRef.trim() ? "" : draft();
    return {
      current: () => turn === customerTurn && tap.current() && (Boolean(cart.customerRef.trim()) || typed === draft()),
      say: (kind: "info" | "warning", title: string, reason = "") => {
        const left = !tap.current() || showTabs.value;
        const description = [reason, left
          ? `Você saiu da comanda no caminho. Confira o cliente da comanda ${tap.label}.`
          : "O cliente da comanda mudou no caminho e segue como está na tela."].filter(Boolean).join(" ");
        toast[kind](title, {
          description,
          ...(left && tap.tabRef ? { action: { label: `Abrir a comanda ${tap.label}`, onClick: () => { void openTab(tap.tabRef); } } } : {}),
        });
      },
    };
  }

  async function resolveCustomer(options: { contactCorrection?: boolean } = {}): Promise<boolean> {
    const customerRef = cart.customerRef.trim();
    const name = cart.customerName.trim();
    const phone = cart.customerPhone.trim();
    const taxId = cart.customerTaxId.trim();
    const email = cart.customerEmail.trim();
    if (!customerRef && !name && !phone && !taxId && !email) return false;

    // CORRIGIR o contato do cliente associado é mudar a identidade de contato
    // de um cadastro — o número por onde ele recebe aviso de pronto. Isso é dito
    // ANTES de acontecer, com os dois valores nomeados. Sem a palavra do
    // operador, o servidor segue só preenchendo lacuna.
    if (!options.contactCorrection) {
      const change = contactChangeDecision({
        customerRef,
        customerName: name || customerLookup.value?.name || "",
        registeredPhone: customerLookup.value?.phone || "",
        typedPhone: phone,
        registeredEmail: customerLookup.value?.email || "",
        typedEmail: email,
      });
      if (change) {
        customerDecision.value = change;
        return false;
      }
    }

    const asked = customerOfTheTap();
    const who = name || "cliente sem nome";
    lookupBusy.value = true;
    serverError.value = "";
    try {
      const path = actionHref(actions.value, "customer_resolve", "/api/v1/backstage/pos/customer/resolve/");
      const response = await action.call<POSCustomerLookupResponse>(path, {
        body: {
          // ⚠️ O cliente JÁ ASSOCIADO viaja. Sem ele o servidor achava um único
          // candidato pelo telefone digitado e TROCAVA o dono do pedido em
          // silêncio — com o ref, os dois candidatos aparecem e a recusa
          // devolve a escolha para quem está no balcão.
          customer_ref: customerRef,
          customer_name: name,
          customer_phone: phone,
          customer_tax_id: taxId,
          customer_email: email,
          ...(options.contactCorrection ? { customer_contact_correction: true } : {}),
          ...(customerRef ? { customer_name_correction: true } : {}),
          // Os padrões virados no modal ANTES do cadastro existir nascem junto
          // com ele. Só sem ref: com cadastro o modal já gravou no perfil.
          ...(!customerRef && Object.values(pendingCustomerPrefs.value).some(Boolean)
            ? { fiscal_prefs: { ...pendingCustomerPrefs.value } }
            : {}),
        },
      });
      if (!asked.current()) {
        if (response.customer) asked.say("info", `Cadastro salvo: ${who}`);
        else asked.say("warning", `Cadastro não salvo: ${who}`);
        return false;
      }
      customerDecision.value = null;
      if (!response.customer) return false;
      setTabCustomer(response.customer.ref, true);
      // "Criei agora" ≠ "achei": a confirmação visual do modal distingue.
      customerResolvedNew.value = !!response.created;
      customerLookup.value = response.customer;
      cart.customerName = response.customer.name || cart.customerName;
      cart.customerPhone = response.customer.phone || cart.customerPhone;
      cart.customerEmail = response.customer.email || cart.customerEmail;
      // CPF conhecido entra como DEFAULT; o campo continua editável — o cliente
      // pode pedir outro CPF nesta venda sem tocar no cadastro.
      cart.customerTaxId = cart.customerTaxId || response.customer.tax_id || "";
      // O cliente que já optou uma vez chega com o checkout PRÉ-MARCADO — e o
      // operador pode desligar nesta venda ("hoje não"): pré-marcar não é impor.
      // O CPF do cadastro entra como DEFAULT do campo da nota; o switch é que
      // decide se ele viaja.
      const prefs = fiscalFormOffered.value ? (response.customer.fiscal_prefs || {}) : {};
      cart.invoiceTaxId = cart.invoiceTaxId || response.customer.tax_id || "";
      if (prefs.cpf_na_nota) cart.wantsCpfOnInvoice = true;
      if (prefs.email_receipt && !cart.receiptChannels.includes("email")) {
        cart.receiptChannels = [...cart.receiptChannels, "email"];
      }
      // Aniversário HOJE: aviso elegante e discreto ao operador — omotenashi de
      // balcão. Só promete desconto se uma promoção de aniversariante EXISTE
      // configurada (o Core a aplica sozinho no reprice); sem promoção, o aviso
      // é só o parabéns.
      announceGroupDiscount(response.customer);
      if (response.customer.is_birthday_today) {
        const nome = (response.customer.name || "").split(" ")[0] || "o cliente";
        toast.info(`🎂 Hoje é aniversário de ${nome}!`, {
          description: response.customer.birthday_promo_label
            ? `A promoção "${response.customer.birthday_promo_label}" se aplica sozinha na venda.`
            : "Um parabéns cai bem.",
          duration: 8000,
        });
      }
      if (!canRestoreDeliveryAddress.value) preselectDefaultAddress(response.customer);
      toast.success(response.created ? "Cliente cadastrado." : "Cadastro do cliente salvo.");
      return true;
    } catch (error) {
      if (!asked.current()) {
        asked.say("warning", `Cadastro não salvo: ${who}`, httpErrorMessage(error, "Confira os dados e salve o cadastro de novo."));
        return false;
      }
      const data = (httpError(error).data || {}) as { error?: { field?: string; candidates?: ServerConflictCandidate[] } };
      if (httpErrorCode(error) === "customer_conflict") {
        const decision = conflictDecision({
          field: data.error?.field,
          candidates: data.error?.candidates,
          typed: conflictSource(decisionFieldFromServer(data.error?.field)).typed,
          typedField: conflictSource(decisionFieldFromServer(data.error?.field)).typedField,
        });
        if (decision) {
          customerDecision.value = decision;
          return false;
        }
      }
      serverError.value = `${httpErrorMessage(error, "O cadastro do cliente não foi salvo.")} O que você digitou segue no formulário. Tente de novo.`;
      return false;
    } finally {
      lookupBusy.value = false;
    }
  }

  /** Passar a atender OUTRO cadastro — sempre pelo caminho explícito. */
  async function attendCustomer(ref: string, name: string) {
    setTabCustomer(ref);
    cart.customerName = name;
    // Os campos do cliente ANTERIOR não podem sobrar: o CPF da nota era dele, e
    // o `lookupCustomer` pelo ref repõe tudo que é do cadastro novo.
    cart.customerPhone = "";
    cart.customerEmail = "";
    cart.customerTaxId = "";
    cart.invoiceTaxId = "";
    cart.wantsCpfOnInvoice = false;
    cart.customerMemoryAction = "";
    customerLookup.value = null;
    customerSearchResults.value = [];
    customerResolvedNew.value = false;
    return lookupCustomer();
  }

  /** O operador assumiu a mudança. Trocar de cliente pelo caminho EXPLÍCITO —
   *  o mesmo destino da busca, e nunca um efeito colateral de digitar. */
  async function confirmCustomerDecision(ownerRef?: string) {
    const decision = customerDecision.value;
    if (!decision) return;
    if (decision.kind === "receipt_identity") {
      if (receiptDecisionBusy) return;
      const pending = pendingReceiptDecision.value;
      const owners = pending?.fields.filter((item) => item.active && item.owner_ref) || [];
      const unknown = pending?.fields.filter((item) => !item.owner_ref) || [];
      const confirmedOverwrite = ownerRef === "__save_confirmed__";
      if (confirmedOverwrite && !decision.receiptTaxIdOverwrite) return;
      const actionTarget = confirmedOverwrite ? receiptOverwriteTarget : ownerRef;
      const create = actionTarget === "__create__" && decision.receiptCreate;
      const saveCurrent = actionTarget === "__save__" && decision.receiptSave;
      const chosen = actionTarget ? owners.find((item) => item.owner_ref === actionTarget)
        : new Set(owners.map((item) => item.owner_ref)).size === 1 ? owners[0] : undefined;
      if (!receiptDecisionMatches() || !pending || (!chosen && !create && !saveCurrent)) return;
      const targetRef = create ? "" : saveCurrent ? pending.customer_ref : chosen!.owner_ref;
      const document = { invoiceTaxId: cart.invoiceTaxId, wantsCpfOnInvoice: cart.wantsCpfOnInvoice,
        receiptEmail: cart.receiptChannels.includes("email") ? (cart.receiptEmail || cart.customerEmail) : cart.receiptEmail, receiptChannels: [...cart.receiptChannels] };
      const saleId = cart.clientRequestId;
      const session = cart.tabSessionKey;
      receiptDecisionBusy = true;
      pendingSaleAfterDecision.value = false;
      try {
        // Validate the selected owner before changing the cart. A failed or stale
        // lookup must never acknowledge either document identity.
        lookupBusy.value = true;
        let response: POSCustomerLookupResponse;
        if (targetRef) {
          const path = concreteActionHref(actions.value, "customer_lookup", "/api/v1/backstage/pos/customer/lookup/", {});
          response = await $fetch<POSCustomerLookupResponse>(apiPath(path), {
            method: "POST", body: { phone: "", ref: targetRef }, credentials: "include", headers: requestHeaders, signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS),
          });
          if (customerDecision.value !== decision || pendingReceiptDecision.value !== pending || !receiptDecisionMatches()
            || session !== cart.tabSessionKey || !response.customer || response.customer.ref !== targetRef) return;
          const newTaxId = unknown.find((item) => item.field === "tax_id")?.value;
          const oldTaxId = (response.customer.tax_id || "").replace(/\D/g, "");
          if (newTaxId && oldTaxId && newTaxId !== oldTaxId && (!confirmedOverwrite || decision.receiptTaxIdOverwrite?.from !== oldTaxId)) {
            receiptOverwriteTarget = actionTarget || targetRef;
            customerDecision.value = { ...decision, receiptTaxIdOverwrite: { from: oldTaxId, to: newTaxId, customerName: response.customer.name, targetRef } };
            return;
          }
        } else response = { customer: null };
        if (unknown.length) {
          const path = actionHref(actions.value, "customer_resolve", "/api/v1/backstage/pos/customer/resolve/");
          response = await action.call<POSCustomerLookupResponse>(path, { body: { receipt_identity_action: {
            action: create ? "create" : "save", client_request_id: saleId, customer_ref: pending.customer_ref,
            target_ref: targetRef, fields: pending.fields.map(({ field, value, owner_ref }) => ({ field, value, owner_ref })),
            tax_id_overwrite_confirmed: confirmedOverwrite,
            ...(confirmedOverwrite ? { tax_id_before: decision.receiptTaxIdOverwrite!.from } : {}),
          } } });
        }
        if (customerDecision.value !== decision || pendingReceiptDecision.value !== pending || !receiptDecisionMatches()
          || session !== cart.tabSessionKey || !response.customer || (targetRef && response.customer.ref !== targetRef)) return;
        const resolvedRef = response.customer.ref;
        customerLookup.value = response.customer;
        cart.customerName = "";
        cart.customerPhone = "";
        cart.customerEmail = "";
        cart.customerTaxId = "";
        applyCustomerDefaults(response.customer);
        customerSearchResults.value = [];
        customerResolvedNew.value = !!response.created;
        Object.assign(cart, document);
        cart.saveReceiptContact = false;
        cart.saveReceiptTaxId = false;
        cart.confirmReceiptTaxId = false;
        receiptIdentityChoices.value = pending.fields.filter((item) => item.owner_ref && item.owner_ref !== resolvedRef).map((item) => ({
          field: item.field, value: item.value, owner_ref: item.owner_ref, customer_ref: resolvedRef,
          client_request_id: saleId, choice: "receipt_only" as const,
        }));
        customerDecision.value = null;
        pendingReceiptDecision.value = null;
        await resumeSaleAfterDetour(pending.shown_total_q);
      } catch (error) {
        if (customerDecision.value === decision && receiptDecisionMatches()) {
          if (handleReceiptIdentityFailure(error, pending.origin)) return;
          serverError.value = `${httpErrorMessage(error, "O cadastro do cliente não foi salvo.")} O que você digitou segue no formulário. Tente de novo.`;
        }
      } finally {
        receiptDecisionBusy = false;
        lookupBusy.value = false;
      }
      return;
    }
    // Trocar de cliente pode mudar a faixa de preço: a venda retoma sozinha só
    // se o total for o mesmo que a tela mostrava (ver `resumeSaleAfterDetour`).
    const shownTotalQ = takeInterruptedSaleTotal();
    if (decision.kind === "contact_change") {
      customerDecision.value = null;
      if (await resolveCustomer({ contactCorrection: true })) await resumeSaleAfterDetour(shownTotalQ);
      return;
    }
    // ⚠️ Dono DESATIVADO não passa por aqui: atender não dá (o cadastro não
    // existe mais para o balcão) e unificar o Core recusa, então o painel não
    // oferece confirmar — a saída é o botão de LIBERAR, uma vez só.
    const other = decision.other;
    if (!other) return;
    customerDecision.value = null;
    // Cadastro que não carregou não fecha venda: o operador vê a falha e valida.
    if (await attendCustomer(other.ref, other.name)) await resumeSaleAfterDetour(shownTotalQ);
  }

  /** O total do Validar interrompido, uma vez: quem o toma decide se a venda segue. */
  function takeInterruptedSaleTotal() {
    const shown = pendingSaleAfterDecision.value ? interruptedSaleTotalQ : null;
    pendingSaleAfterDecision.value = false;
    interruptedSaleTotalQ = null;
    return shown;
  }

  /** Da LISTA de candidatos: "Atender este". */
  async function pickConflictCandidate(candidate: ServerConflictCandidate) {
    customerDecision.value = null;
    const shownTotalQ = takeInterruptedSaleTotal();
    if (await attendCustomer(candidate.ref, candidate.name)) await resumeSaleAfterDetour(shownTotalQ);
  }

  /** É a MESMA pessoa: os dois cadastros viram um, e a comanda segue no alvo.
   *
   *  O candidato viaja quando a escolha foi por LINHA (a lista, onde o dado
   *  solto é um dos vários lados e `decision.other` é só o primeiro deles). No
   *  painel de um lado só ele não vem, e o doador é o `other` de sempre.
   */
  const customerMergeBusy = ref(false);
  async function mergeConflictCustomers(candidate?: ServerConflictCandidate) {
    const decision = customerDecision.value;
    const other = candidate
      ? { ref: candidate.ref, name: candidate.name, value: "" }
      : decision?.other;
    const current = decision?.current;
    if (!other || !current) return;
    const asked = customerOfTheTap();
    customerMergeBusy.value = true;
    try {
      const path = actionHref(actions.value, "customer_merge", "/api/v1/backstage/pos/customer/merge/");
      // Quem SOBREVIVE é o cadastro da comanda: é nele que a venda em curso
      // está pendurada, e é dele que o operador acabou de falar com o cliente.
      const response = await action.call<POSCustomerMergeResponse>(path, {
        body: { source_ref: other.ref, target_ref: current.ref },
      });
      // O prazo do desfazer é a metade da notícia que faltava: unificar é
      // destrutivo, e quem fez precisa saber que dá para voltar atrás e até
      // quando — a janela fecha sozinha em 24h.
      const description = customerMergeDescription({
        migrated: response.merge?.migrated,
        undoDeadline: response.merge?.undo_deadline,
      });
      toast.success(`Cadastros unificados em ${response.customer?.name || current.name}.`, {
        description: description || undefined,
        // Mais tempo do que o toast comum: são duas frases, e a segunda tem
        // prazo. Ler pela metade aqui é perder o desfazer.
        duration: 12000,
      });
      if (!asked.current()) return;
      customerDecision.value = null;
      // A comanda segue no ALVO — e o lookup repõe memória e endereço já
      // unificados, sem o operador ter de buscar de novo.
      const shownTotalQ = takeInterruptedSaleTotal();
      if (await lookupCustomer()) await resumeSaleAfterDetour(shownTotalQ);
    } catch (error) {
      const reason = `${httpErrorMessage(error, "Não foi possível unificar os cadastros.")} Os dois seguem separados. Tente de novo.`;
      if (asked.current()) serverError.value = reason;
      else asked.say("warning", "Cadastros não unificados", reason);
    } finally {
      customerMergeBusy.value = false;
    }
  }

  /** O campo da tela traduzido de volta para o dialeto do servidor. */
  const SERVER_FIELD: Record<string, string> = {
    phone: "customer_phone",
    email: "customer_email",
    tax_id: "customer_tax_id",
  };

  /** Soltar o contato preso num cadastro DESATIVADO — e seguir a venda.
   *
   *  `value` chega preenchido quando a liberação parte de uma LINHA da lista de
   *  candidatos; sem ele vale o valor que o painel nomeou.
   *
   *  ⚠️ `confirmed: true` é a segunda palavra do operador, e ela é obrigatória
   *  do outro lado: o service recusa a liberação sem ela. A tela cobra a
   *  reconfirmação ANTES de chamar aqui — a fricção mora no ato destrutivo. */
  const customerReleaseBusy = ref(false);
  async function releaseConflictContact(value = "") {
    const decision = customerDecision.value;
    if (!decision) return;
    const field = SERVER_FIELD[decision.field];
    const target = value.trim() || decision.typed || decision.other?.value || "";
    if (!field || !target) return;
    const { typedField } = conflictSource(decision.field);
    const asked = customerOfTheTap();
    customerReleaseBusy.value = true;
    try {
      const path = actionHref(
        actions.value,
        "customer_contact_release",
        "/api/v1/backstage/pos/customer/contact/release/",
      );
      await action.call(path, { body: { field, value: target, confirmed: true } });
      if (!asked.current()) {
        asked.say("info", `O ${decisionFieldLabel(decision.field)} foi liberado.`);
        return;
      }
      customerDecision.value = null;
      toast.success(`O ${decisionFieldLabel(decision.field)} foi liberado. A venda segue.`);
      // Liberado o contato, o mesmo gesto que falhou agora passa. Só o campo do
      // PAINEL precisa do resolve — e com a correção assumida, senão a pergunta
      // de troca de contato volta em cima do valor recém-liberado.
      if (typedField === "customer_phone" || typedField === "customer_email" || typedField === "customer_tax_id") {
        await resolveCustomer({ contactCorrection: true });
        return;
      }
      // ⚠️ E do COMPROVANTE a venda segue SOZINHA. O operador já disse o que
      // queria — liberou o contato e reconfirmou —, e obrigá-lo a apertar
      // "Concluir" de novo é cobrar duas vezes a mesma decisão com o cliente na
      // frente: exatamente o beco que esta tela nasceu para matar. O reenvio é
      // seguro porque o `client_request_id` da venda é o mesmo, e o servidor
      // trata o repetido pela idempotência em vez de abrir um segundo pedido.
      if (pendingSaleAfterDecision.value) {
        pendingSaleAfterDecision.value = false;
        await submitSale();
      }
    } catch (error) {
      if (asked.current()) serverError.value = `${httpErrorMessage(error, "Não foi possível liberar o contato.")} A decisão segue pendente na tela. Tente de novo.`;
      else asked.say("warning", `O ${decisionFieldLabel(decision.field)} não foi liberado`, `${httpErrorMessage(error, "Não foi possível liberar o contato.")} Salve o cadastro e tente de novo.`);
    } finally {
      customerReleaseBusy.value = false;
    }
  }

  /** O operador ficou com o que estava.
   *
   *  ⚠️ Do campo CERTO. O valor recusado pode estar no comprovante, e limpar o
   *  do painel do cliente deixava a parede de pé: o operador apertava "manter",
   *  refazia a venda e batia na mesma recusa.
   *
   *  ⚠️ E no comprovante o que cai é a ORDEM DE SALVAR, não o valor. O conflito
   *  era sobre GRAVAR, nunca sobre ENVIAR: o cliente pediu a nota naquele
   *  e-mail (naquele CPF) e continua querendo. Esvaziar o campo junto respondia
   *  a pergunta errada — tirava do cliente a nota que ele veio buscar para
   *  resolver uma briga de cadastro que ele nem viu acontecer. Agora "Manter
   *  Ana" cancela o salvamento, o valor fica onde estava, e a nota sai.
   *
   *  No PAINEL do cliente é diferente e continua como estava: ali o valor É
   *  identidade, e descartá-lo significa voltar ao que o cadastro tem. */
  let receiptDecisionBusy = false;
  let receiptOverwriteTarget: string | undefined;
  async function cancelCustomerDecision() {
    const decision = customerDecision.value;
    if (decision?.kind === "receipt_identity") {
      const pending = pendingReceiptDecision.value;
      if (!pending || receiptDecisionBusy) return;
      if (!receiptDecisionMatches()) {
        customerDecision.value = null;
        return;
      }
      receiptIdentityChoices.value = [
        ...receiptIdentityChoices.value.filter((choice) => !pending.fields.some((item) => item.field === choice.field)),
        ...pending.fields.map((item) => ({ field: item.field, value: item.value, customer_ref: pending.customer_ref,
          owner_ref: item.owner_ref, client_request_id: pending.client_request_id, choice: "receipt_only" as const })),
      ];
      if (pending.fields.some((item) => item.field === "tax_id")) {
        cart.saveReceiptTaxId = false;
        cart.confirmReceiptTaxId = false;
      }
      if (pending.fields.some((item) => item.field === "email")) cart.saveReceiptContact = false;
      receiptDecisionBusy = true;
      pendingReceiptDecision.value = null;
      lookupBusy.value = true;
      try {
        if (pending.origin === "close") await submitSale();
        else await reviewCheckout();
        if (customerDecision.value === decision) customerDecision.value = null;
      } finally {
        receiptDecisionBusy = false;
        lookupBusy.value = false;
      }
      return;
    }
    customerDecision.value = null;
    const pendia = pendingSaleAfterDecision.value;
    pendingSaleAfterDecision.value = false;
    if (!decision || decision.kind === "existing_customer") return;
    const restored = decision.current?.value || "";
    let doComprovante = false;
    switch (conflictSource(decision.field).typedField) {
      case "customer_phone": cart.customerPhone = restored; break;
      case "customer_email": cart.customerEmail = restored; break;
      case "customer_tax_id": cart.customerTaxId = restored; break;
      case "receipt_email": cart.saveReceiptContact = false; doComprovante = true; break;
      case "invoice_tax_id":
        cart.saveReceiptTaxId = false;
        cart.confirmReceiptTaxId = false;
        doComprovante = true;
        break;
    }
    // ⚠️ "É só a nota" é UM TOQUE, do começo ao fim. No comprovante nada mudou
    // do que o cliente vai receber — o valor continua no campo, a nota sai nele,
    // e o que caiu foi só a ordem de gravar no cadastro. Devolver o operador a
    // um segundo "Concluir" seria pôr atrito justo no caminho mais frequente do
    // balcão (a nota no CPF do marido), e atrito no caminho comum é o que
    // ensina a clicar no reflexo.
    //
    // No PAINEL não: ali um valor voltou ao do cadastro, e isso é mudança que o
    // operador precisa ver antes de fechar.
    if (pendia && doComprovante) await submitSale();
  }

  // Multi-key customer search (name/phone/CPF/email): the customer modal's search
  // field hits this; results are a list to pick from. Picking one fills the cart
  // and runs the full lookup (memory + saved address).
  const customerSearchResults = ref<POSCustomerSearchResult[]>([]);
  const customerSearchBusy = ref(false);
  // A busca FALHOU (rede, servidor, limite de buscas): não é "nenhum cadastro".
  // A lista vazia de antes dizia que a pessoa não existe e oferecia cadastrá-la
  // de novo (P1-8). Vazio quando a última busca respondeu.
  const customerSearchError = ref("");
  // O cliente associado foi CRIADO agora (resolve just-in-time devolveu
  // created=true) — a confirmação do modal distingue novo × encontrado.
  const customerResolvedNew = ref(false);
  // Os PADRÕES do cliente (CPF na nota / nota por e-mail) virados no modal
  // ANTES de o cadastro existir. Com cadastro, o modal grava direto no perfil
  // e aqui só a venda de agora muda; sem cadastro, o rascunho mora AQUI (é o
  // que o interruptor mostra) e viaja no "Cadastrar cliente" como
  // `fiscal_prefs` do resolve. Zera quando o cadastro nasce, ao remover o
  // cliente e ao trocar de comanda.
  const pendingCustomerPrefs = ref<{ cpf_na_nota?: boolean; email_receipt?: boolean }>({});
  // Só a resposta da ÚLTIMA busca vale: uma resposta lenta de "ma" chegando
  // depois da de "maria" pintava a lista do termo velho (beta test 05/11/2026).
  let customerSearchSeq = 0;
  async function searchCustomers(query: string) {
    const q = (query || "").trim();
    const seq = ++customerSearchSeq;
    // Só número (telefone, CPF) pede 4 dígitos, a mesma régua do servidor
    // (`CUSTOMER_SEARCH_MIN_DIGITS`): com "11" a lista varria a base (beta 07/11).
    const onlyNumber = !/\p{L}/u.test(q);
    customerSearchError.value = "";
    if (q.length < 2 || (onlyNumber && q.replace(/\D/g, "").length < 4)) {
      customerSearchResults.value = [];
      customerSearchBusy.value = false;
      return;
    }
    customerSearchBusy.value = true;
    try {
      // POST: o termo (nome, telefone, CPF, e-mail) viaja no CORPO, fora do log
      // de acesso e do cache, como o telefone do lookup (#2335).
      const path = concreteActionHref(actions.value, "customer_search", "/api/v1/backstage/pos/customer/search/", {});
      const response = await $fetch<POSCustomerSearchResponse>(apiPath(path), {
        method: "POST",
        body: { q },
        credentials: "include",
        headers: requestHeaders,
        signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS),
      });
      if (seq !== customerSearchSeq) return;
      customerSearchResults.value = response.results || [];
    } catch (error) {
      if (seq !== customerSearchSeq) return;
      customerSearchResults.value = [];
      customerSearchError.value = customerSearchErrorMessage(httpError(error).status);
    } finally {
      if (seq === customerSearchSeq) customerSearchBusy.value = false;
    }
  }
  async function selectCustomerResult(result: POSCustomerSearchResult) {
    // A lista traz telefone, CPF e e-mail MASCARADOS (é para reconhecer, não
    // para ler): nada dela vai para a venda além do ref e do nome. Os contatos
    // do cliente anterior também saem, e o lookup por ref, logo abaixo, traz o
    // cadastro completo (beta 07/11).
    setTabCustomer(result.ref);
    cart.customerName = result.name;
    cart.customerPhone = "";
    cart.customerEmail = "";
    cart.customerTaxId = "";
    customerSearchResults.value = [];
    customerResolvedNew.value = false; // escolhido da lista = cadastro existente
    // Load memory + saved address for the chosen customer — pelo ref, que é a
    // chave exata (o gate por telefone deixava cliente sem fone sem memória).
    await lookupCustomer();
  }

  // Disassociate the customer from the tab (Odoo's UNSELECT): drop every customer
  // field + the loaded lookup so nothing lingers (clearing only the name would
  // leave customerRef attached). The debounced autosave then persists the removal.
  // Virar um padrão no modal vale NESTA venda, na hora — e nas próximas (o
  // perfil ou o cadastro novo gravam por fora). `cpf_na_nota` segue a MESMA
  // regra de `applyCustomerDefaults`: o CPF do cadastro entra como DEFAULT do
  // campo da nota, sem passar por cima de um já digitado; o switch decide se
  // ele viaja. `email_receipt` liga ou desliga o canal de e-mail do comprovante.
  function applyCustomerPreference(key: "cpf_na_nota" | "email_receipt", value: boolean) {
    if (!cart.customerRef.trim()) {
      pendingCustomerPrefs.value = { ...pendingCustomerPrefs.value, [key]: value };
    }
    // Sem o bloco na tela, o padrão vai para o cadastro e para aí.
    if (!fiscalFormOffered.value) return;
    if (key === "cpf_na_nota") {
      cart.wantsCpfOnInvoice = value;
      if (value && !cart.invoiceTaxId.trim()) {
        cart.invoiceTaxId = cart.customerTaxId.trim() || customerLookup.value?.tax_id || "";
      }
      return;
    }
    if (value && !cart.receiptChannels.includes("email")) {
      cart.receiptChannels = [...cart.receiptChannels, "email"];
    } else if (!value && cart.receiptChannels.includes("email")) {
      cart.receiptChannels = cart.receiptChannels.filter((channel) => channel !== "email");
    }
  }

  function clearCustomer() {
    setTabCustomer("");
    customerSearchResults.value = [];
  }

  function productFromMemoryItem(item: Record<string, unknown>): POSProductProjection | null {
    const sku = String(item.sku || "");
    return pos.value?.products.find((product) => product.sku === sku) || null;
  }

  function addProductQty(product: POSProductProjection, qty: number) {
    // Produto por peso não se repete por quantidade: a peça de hoje tem outra
    // etiqueta. Abre o diálogo uma vez.
    // Produto com escolhas também abre o diálogo UMA vez: a escolha de hoje
    // não se adivinha a partir do pedido de ontem.
    if (product.sold_by_weight || hasOptionGroups(product)) {
      addProduct(product);
      return;
    }
    for (let idx = 0; idx < Math.max(1, qty); idx += 1) addProduct(product);
  }

  function applyCustomerFavorite() {
    const item = customerLookup.value?.memory.favorite_item;
    if (!item) return;
    const product = productFromMemoryItem(item);
    if (!product) return;
    addProductQty(product, 1);
    cart.customerMemoryAction = "favorite_item";
  }

  function repeatCustomerLastOrder() {
    const items = customerLookup.value?.memory.last_order_items || [];
    if (!items.length) return;
    // No assistente da encomenda nenhum produto entra ainda: diz, em vez de não fazer nada.
    if (orderSetupPending.value) {
      toast.info("Monte a encomenda antes de repetir o último pedido.");
      return;
    }
    const missing: string[] = [];
    const asked: string[] = [];
    toAsk = [];
    for (const item of items) {
      const product = productFromMemoryItem(item);
      const qty = Number.parseInt(String(item.qty || 1), 10) || 1;
      if (!product) {
        missing.push(String(item.name || item.sku));
      } else if (product.sold_by_weight || hasOptionGroups(product)) {
        toAsk.push(product);
        if (qty > 1 && !product.sold_by_weight) asked.push(`${product.name} (eram ${qty})`);
      } else {
        addProductQty(product, qty);
      }
    }
    if (missing.length) {
      toast.info(`Não entrou na comanda: ${missing.join(", ")}`, { description: "Estava no último pedido e não está à venda no balcão agora.", duration: 8000 });
    }
    if (asked.length) {
      toast.info(`Confira a quantidade: ${asked.join(", ")}`, { description: "O produto com escolhas entra um de cada vez.", duration: 8000 });
    }
    cart.customerMemoryAction = "last_order";
    askNextProduct();
  }

  function buildCurrentIntent() {
    return buildPosSaleIntent(
      currentIntentState(),
      checkoutContract.value?.intent_version,
    );
  }

  /** O conteúdo de uma intenção: sem a revisão (muda a cada ida) e sem a chave de
   *  idempotência. A chave nasce nova a cada leitura enquanto a comanda não tem uma
   *  (`newClientRequestId()`, e a comanda que volta do servidor a zera): com ela aqui,
   *  duas leituras da mesma tela nunca batiam, e qualquer eco depois do envio à
   *  cozinha virava "mudança", rascunho e outra gravação (#5548). */
  function contentOf(intent: Record<string, unknown>): string {
    return JSON.stringify({ ...intent, expected_revision: undefined, client_request_id: undefined });
  }
  /** A comanda como o salvar a grava. */
  function intentContent(): string {
    return contentOf(buildCurrentIntent());
  }
  /** O conteúdo da última gravação que o servidor aceitou. */
  let lastPersistedContent = "";

  // Serialize all tab persistence so the debounced autosave can never race the
  // explicit save inside checkout/fire/move (concurrent save_tab → DB lock).
  type SavedTab = {
    revision?: string;
    line_authors?: Record<string, POSLineAuthorship>;
    /** O preço que cada linha cobra agora (`line_id` → cobrado, etiqueta, automático). */
    line_prices?: Record<string, POSLinePrice>;
    /** Só com `{ review: true }`: a revisão da venda, calculada logo depois do salvar. */
    review?: POSSaleReviewProjection;
    review_error?: { status?: number; detail?: string };
  };
  let persistQueue: Promise<unknown> = Promise.resolve();
  function persistTab(quiet = false, options: { review?: boolean } = {}): Promise<SavedTab | undefined> {
    const run = async (): Promise<SavedTab | undefined> => {
      if (orderSetupPending.value && cart.items.length) {
        unsaved.value = true;
        return undefined;
      }
      const state = currentIntentState();
      cart.clientRequestId = state.clientRequestId;
      if (tabConflict.value) throw tabRefusal ?? new Error("Confira a versão atual da comanda antes de salvar.");
      // A comanda que esta gravação leva. Se a Caixa abre outra enquanto ela vai, a
      // resposta é da antiga: não muda a versão, a autoria nem o rascunho da nova.
      const sessionKey = cart.tabSessionKey;
      const body = buildPosSaleIntent(state, checkoutContract.value?.intent_version);
      const savedContent = contentOf(body);
      const sentLines = savedLinesOf(state.items);
      const sentFields = pickTabDraftFields(cart);
      const sentDiscount = saleDiscountKey();
      let saved: SavedTab | undefined;
      const path = actionHref(actions.value, "save_tab", "/api/v1/backstage/pos/tabs/save/");
      try {
        // `?review=1`: o servidor salva e devolve a revisão na mesma resposta (uma
        // ida, não duas). É o caminho do Pagamento, onde o total é o que se espera.
        saved = await action.call<SavedTab>(options.review ? `${path}${path.includes("?") ? "&" : "?"}review=1` : path, { body });
      } catch (error) {
        if (refusedByVersion(error) && cart.tabSessionKey === sessionKey) holdTab(error);
        throw error;
      }
      if (cart.tabSessionKey !== sessionKey) return saved;
      cart.expectedRevision = saved?.revision || cart.expectedRevision;
      lastPersistedContent = savedContent;
      serverItemsKey = tabItemsKey(body.items as POSCartItem[]);
      savedLines = sentLines;
      savedFields = sentFields;
      savedDiscount = sentDiscount;
      // O autosave fica na comanda: a autoria que o servidor carimbou volta aqui.
      applyLineAuthors(cart.items, saved?.line_authors);
      unsaved.value = savedContent !== intentContent();
      // O servidor tem tudo o que está na tela: o rascunho do dispositivo sai (#3315).
      if (!unsaved.value) clearTabDraft();
      // E o preço que cada linha cobra, decidido pelo servidor (desconto manual
      // contra o automático). Só quando a tela ainda é a que foi gravada: um toque
      // feito durante a ida já tem o próprio preço, e o próximo salvar o confirma.
      if (!unsaved.value) {
        acceptLinePrices(saved?.line_prices);
        // O eco é do servidor, não do operador: a etiqueta (`list_price_q`) que ele
        // acabou de dizer entra no conteúdo da comanda, mas não é mudança a gravar.
        // Sem isto, cada linha nova gravava duas vezes e deixava no dispositivo um
        // rascunho que só a segunda gravação apagava; quem chegasse antes dela (o
        // bloqueio, a troca de operador, outra página) herdava a comanda (#5548).
        lastPersistedContent = intentContent();
      }
      if (!quiet) await refresh();
      return saved;
    };
    const queued = persistQueue.then(run, run);
    persistQueue = queued;
    return queued;
  }

  // Retry do autosave: numa rede instável, uma comanda parada com save falho
  // precisa tentar de novo sozinha (o próximo lançamento também reagenda).
  let autosaveRetryTimer: ReturnType<typeof setTimeout> | null = null;
  function onAutosaveFailed(error?: unknown) {
    // Recusa não se repete sozinha: a versão velha espera o aviso da tela; o dado recusado, a correção dele.
    if (tabConflict.value || [409, 422].includes(httpError(error).status)) {
      unsaved.value = true;
      serverError.value = httpErrorMessage(error, "A comanda mudou. Seus dados estão nesta tela; confira a versão atual antes de salvar.");
      return;
    }
    unsaved.value = true;
    if (autosaveRetryTimer) return;
    autosaveRetryTimer = setTimeout(() => {
      autosaveRetryTimer = null;
      if (busy.value || saving.value || tabInAction.value) scheduleAutosave();
      else if (hasOpenTab.value && !customerDraftPending.value && !checkoutMode.value) {
        persistTab(true).catch((error) => onAutosaveFailed(error));
      }
    }, 5000);
  }

  // Debounced auto-persist: fires on cart/sale-data changes while a tab is open,
  // outside checkout. Quiet save (no projection refresh) to stay light.
  let autosaveTimer: ReturnType<typeof setTimeout> | null = null;
  /** O relógio é da comanda que o ligou: aberta outra, ele não grava em nome dela. */
  function clearAutosave() {
    for (const timer of [autosaveTimer, autosaveRetryTimer]) if (timer) clearTimeout(timer);
    autosaveTimer = autosaveRetryTimer = null;
  }
  /** Cozinha e renomear mudam a versão da comanda: gravar no meio seria recusado, ou derrubaria a ação. */
  const tabInAction = computed(() => firing.value || renamingTab.value);
  function scheduleAutosave() {
    if (tabConflict.value) return;
    if (customerDraftPending.value) {
      unsaved.value = true;
      if (autosaveTimer) clearTimeout(autosaveTimer);
      autosaveTimer = null;
      return;
    }
    if (tabLoading.value || !hasOpenTab.value || checkoutMode.value || (orderSetupPending.value && cart.items.length)) return;
    if (autosaveTimer) clearTimeout(autosaveTimer);
    autosaveTimer = setTimeout(() => {
      autosaveTimer = null;
      // Outra ação em curso: a gravação espera a vez, em vez de ficar para o próximo toque.
      if (busy.value || saving.value || tabInAction.value) { scheduleAutosave(); return; }
      if (!hasOpenTab.value || customerDraftPending.value || checkoutMode.value || (orderSetupPending.value && cart.items.length)) return;
      // O eco do servidor (autoria, preço cobrado) também mexe nas linhas e passa
      // por aqui; gravar de novo a mesma comanda seria uma ida à toa.
      if (lastPersistedContent && intentContent() === lastPersistedContent) return;
      persistTab(true).catch((error) => onAutosaveFailed(error));
    }, 1200);
  }
  /** Falta gravar algo desta comanda? Vale com a gravação agendada, pulada, recusada ou impedida. */
  function pendingToSave(): boolean {
    if (!hasOpenTab.value || (lastPersistedContent && intentContent() === lastPersistedContent)) return false;
    return Boolean(autosaveTimer || autosaveRetryTimer) || unsaved.value
      || hasPendingLines(cart.items, savedLines) || saleDiscountKey() !== savedDiscount;
  }
  /**
   * Trocar de comanda leva antes ao servidor o que falta gravar da que fica para trás. Se não dá
   * (sem rede, recusa, encomenda pela metade), a troca para uma vez e diz; o segundo toque segue,
   * para a venda seguinte nunca ficar presa.
   */
  let leaveWarnedFor = "";
  async function savedBeforeLeaving(): Promise<boolean> {
    if (!pendingToSave()) return true;
    if (!offlineNow()) {
      busy.value = true;
      if (tabInAction.value) await new Promise<void>((done) => { watch(tabInAction, () => done(), { once: true }); });
      await persistQueue.catch(() => undefined); // silêncio-deliberado: quem gravou já disse; aqui só se espera
      if (pendingToSave() && !customerDraftPending.value) {
        await persistTab(true).catch(() => undefined); // silêncio-deliberado: dito logo abaixo, com a comanda e a saída
      }
      busy.value = false;
    }
    if (!pendingToSave()) return true;
    const content = intentContent();
    if (leaveWarnedFor === content) return true;
    leaveWarnedFor = content;
    unsaved.value = true;
    scheduleAutosave();
    serverError.value = `O que você lançou por último na comanda ${cart.tabDisplay || cart.tabRef} não foi salvo. `
      + "Abra a comanda de novo para conferir. Tocar outra vez na próxima segue sem esses itens.";
    return false;
  }
  watch(() => [
    cart.items,
    cart.customerName,
    cart.customerRef,
    cart.customerPhone,
    cart.customerTaxId,
    cart.customerEmail,
    cart.salesMode,
    cart.fulfillmentConfirmed,
    cart.fulfillmentType,
    cart.deliveryAddress,
    cart.deliveryStreetNumber,
    cart.deliveryNeighborhood,
    cart.deliveryComplement,
    cart.deliveryInstructions,
    cart.deliveryDate,
    cart.deliveryTimeSlot,
    cart.deliveryFeeOverrideInput,
    cart.deliveryFeeOverride,
    cart.orderNotes,
    cart.counterService,
  ], () => {
    recordTabDraft();
    scheduleAutosave();
  }, { deep: true });

  // O QUE NÃO CHEGOU AO SERVIDOR (#3315). Com a sessão caída, o salvamento volta
  // 401, a casca troca a venda pelo login e o login recarrega a página: o que foi
  // lançado depois do último salvamento sumia. Cada mudança ainda não salva fica no
  // dispositivo (`utils/tabDraft`); depois de entrar de novo, a comanda reabre e o
  // rascunho volta por cima dela, se ela não mudou no servidor nesse meio tempo.
  const { data: operatorSessionData } = useNuxtData<{ operator?: { id?: number | string } | null }>("operator-session");
  function currentOperatorId(): string {
    const id = operatorSessionData.value?.operator?.id;
    return id == null ? "" : String(id);
  }
  const LOCAL_DRAFT_STORAGE_TOAST_ID = "pos-local-draft-storage";
  function recordTabDraft() {
    if (!import.meta.client) return;
    if (tabLoading.value) return;
    // Comanda aberta SEM CONEXÃO: não há sessão no servidor nem salvamento
    // automático que a guarde. O rascunho no dispositivo é a única cópia dos
    // itens até a venda ser validada; um recarregar não pode apagá-los (#3319).
    if (cart.localTab) {
      if (!cart.tabRef) return;
      const previous = readTabDraft();
      const sameTab = previous?.localTab === true && previous.tabRef === cart.tabRef;
      const stored = writeTabDraft({
        tabRef: cart.tabRef,
        tabDisplay: cart.tabDisplay,
        tabSessionKey: "",
        localTab: true,
        baseItemsKey: sameTab ? previous!.baseItemsKey : tabItemsKey([]),
        operatorId: currentOperatorId(),
        savedAt: new Date().toISOString(),
        fields: pickTabDraftFields(cart),
      });
      // Sem storage não há segunda cópia: a pessoa precisa saber antes de
      // recarregar. O MESMO id atualiza o aviso a cada mudança (não empilha),
      // ele fica na tela SEM prazo enquanto a gravação falha, e o próximo
      // lançamento o recria se a pessoa fechar. Sai quando a gravação volta
      // (O2: o aviso vive enquanto a causa vive).
      if (!stored) {
        toast.warning(
          "A comanda sem conexão não está salva neste dispositivo. Confira o armazenamento "
            + "e não recarregue a página antes de validar: os itens podem se perder.",
          {
            id: LOCAL_DRAFT_STORAGE_TOAST_ID,
            duration: Infinity,
            action: { label: "Tentar de novo", onClick: () => recordTabDraft() },
          },
        );
      } else {
        toast.dismiss?.(LOCAL_DRAFT_STORAGE_TOAST_ID);
      }
      return;
    }
    if (!hasOpenTab.value || !cart.tabSessionKey) return;
    if (lastPersistedContent && intentContent() === lastPersistedContent) {
      clearTabDraft();
      return;
    }
    const previous = readTabDraft();
    const sameTab = previous?.tabSessionKey === cart.tabSessionKey;
    writeTabDraft({
      tabRef: cart.tabRef,
      tabSessionKey: cart.tabSessionKey,
      // Os itens que o servidor tinha quando o rascunho COMEÇOU: é contra eles que a
      // volta confere se outra estação mexeu na comanda.
      baseItemsKey: sameTab ? previous!.baseItemsKey : serverItemsKey,
      operatorId: currentOperatorId(),
      savedAt: new Date().toISOString(),
      fields: pickTabDraftFields(cart),
    });
  }
  /** A comanda acabou de abrir: o rascunho dela, se houver, volta por cima. */
  async function applyTabDraft(payload: POSTabPayload) {
    if (!import.meta.client) return;
    const draft = readTabDraft();
    if (!draft || draft.localTab || draft.tabSessionKey !== (payload.tab_session_key || payload.session_key)) return;
    if (draft.operatorId !== currentOperatorId()) return; // é de outra pessoa: espera por ela
    if (draftMatchesServer(draft, payload.items || [])) {
      // A gravação chegou e só a resposta se perdeu: nada a devolver.
      clearTabDraft();
      return;
    }
    if (tabItemsKey(payload.items) !== draft.baseItemsKey) {
      // Outra estação mexeu na comanda: reaplicar por cima apagaria o que ela fez.
      clearTabDraft();
      const lost = draft.fields.items.length;
      toast.warning(
        `A comanda ${cart.tabDisplay || cart.tabRef} mudou em outro dispositivo enquanto a sessão estava fora. `
          + `O que foi lançado aqui antes (${lost === 1 ? "1 item" : `${lost} itens`} na tela) não foi reaplicado: confira a comanda.`,
      );
      return;
    }
    Object.assign(cart, draft.fields);
    await nextTick();
    tabLoading.value = false;
    unsaved.value = true;
    scheduleAutosave();
    toast.success("O que foi lançado antes de a sessão cair voltou para a comanda.");
  }
  /** A comanda local voltou do dispositivo: sem servidor, o rascunho é a venda. */
  function applyLocalTabDraft(draft: TabDraft) {
    cart.tabRef = draft.tabRef;
    cart.tabDisplay = draft.tabDisplay || draft.tabRef;
    cart.tabNumber = draft.tabRef;
    cart.localTab = true;
    Object.assign(cart, draft.fields);
    showTabs.value = false;
    tabLoading.value = false;
    invalidateReview();
    toast.success("A comanda sem conexão voltou como você deixou.");
  }
  // Depois de entrar de novo (o login recarrega a página), a venda reabre sozinha na
  // comanda do rascunho, uma vez, quando o terminal já respondeu. Retomar não é
  // começar venda nova: a trava da gaveta não morde aqui.
  let draftResumeTried = false;
  watch(() => pos.value, (projection) => {
    if (!import.meta.client || draftResumeTried || !projection) return;
    draftResumeTried = true;
    const draft = readTabDraft();
    if (!draft || draft.operatorId !== currentOperatorId()) return;
    // Depois do setup: a venda inteira já existe quando a comanda abre.
    void nextTick(() => {
      if (hasOpenTab.value || cart.localTab || cart.items.length) return;
      if (draft.localTab) {
        applyLocalTabDraft(draft);
        return;
      }
      void openTab(draft.tabRef, { drawerChecked: true });
    });
  }, { immediate: true });

  async function saveTab() {
    if (tabRequiredForSave.value && !hasOpenTab.value) {
      requestTabAssociation("save");
      return;
    }
    serverError.value = "";
    saving.value = true;
    try {
      await persistTab();
    } catch (error) {
      serverError.value = httpErrorMessage(error, "Não foi possível salvar a comanda. Os itens seguem na tela; confira a conexão e tente de novo.");
    } finally {
      saving.value = false;
    }
  }

  async function reloadCurrentTab(options: { preserveCheckout?: boolean } = {}) {
    if (!cart.tabRef) return;
    const path = concreteActionHref(
      actions.value,
      "open_tab",
      "/api/v1/backstage/pos/tabs/{tab_ref}/open/",
      { tab_ref: cart.tabRef },
    );
    const sessionKey = cart.tabSessionKey;
    const payload = await action.call<POSTabPayload>(path);
    // A Caixa abriu outra comanda enquanto esta chegava: a da tela é a dela.
    if (cart.tabSessionKey !== sessionKey) return;
    await setFromTabPayload(payload, { ...options, keepPending: true });
    await refresh();
  }

  /** O total sem o servidor, pela última leitura de preços (ver `offlineSaleReview`). */
  function localReview(): POSSaleReviewProjection {
    return offlineSaleReview({
      items: cart.items,
      tenders: cart.paymentTenders,
      intentVersion: checkoutContract.value?.intent_version || POS_SALE_INTENT_VERSION,
      pricesAt: pricesAt.value,
    });
  }

  /** O que impede esta venda de seguir sem conexão (vazio = pode). */
  function currentOfflineBlockers(): string[] {
    return offlineSaleBlockers(offlineBlockerInputs());
  }
  function sentSaleOfflineBlockers(): string[] {
    const sent = sentSale?.requestId === cart.clientRequestId ? (JSON.parse(sentSale.cart) as typeof cart) : cart;
    return offlineSaleBlockers(offlineBlockerInputs(sent));
  }

  function offlineBlockerInputs(sale = cart) {
    return {
      saleEnabled: offlineSaleEnabled.value,
      salesMode: sale.salesMode,
      fulfillmentType: sale.fulfillmentType,
      items: sale.items,
      orderDiscountValue: sale.discountValue,
      couponCode: sale.couponCode,
      tenderMethods: sale.paymentTenders.map((tender) => tender.method),
      paymentCollection: sale.paymentCollection,
    };
  }

  /**
   * A revisão recusou o CUPOM: o motivo fica no diálogo do cupom, o cupom sai da
   * venda e a revisão refaz o total sem ele (o `watch` de `cart.couponCode`). A
   * venda não fica presa num total que não sai: o operador corrige o código ou
   * segue sem cupom.
   */
  function takeCouponRefusal(error: unknown): boolean {
    const text = couponRefusalText(httpError(error).data);
    if (!text || !cart.couponCode) return false;
    couponRefusal.value = text;
    cart.couponCode = "";
    return true;
  }
  function applyCoupon(raw: string) {
    couponRefusal.value = "";
    cart.couponCode = normalizeCouponCode(raw);
  }
  function removeCoupon() {
    couponRefusal.value = "";
    cart.couponCode = "";
  }

  async function reviewSale() {
    if (!cart.items.length) return null;
    const state = currentIntentState();
    cart.clientRequestId = state.clientRequestId;
    const generation = reviewGeneration;
    if (offlineNow()) {
      const local = localReview();
      review.value = local;
      reviewedGeneration = generation;
      return local;
    }
    try {
      const response = await action.call<POSSaleReviewResponse>(
        actionHref(actions.value, "review_sale", "/api/v1/backstage/pos/sale/review/"),
        { body: buildPosSaleIntent(state, checkoutContract.value?.intent_version) },
      );
      // Resposta de um carrinho que já mudou: descartada (ver `invalidateReview`).
      if (generation !== reviewGeneration) return null;
      review.value = response.review;
      acceptLinePrices(response.review.line_prices);
      reviewedGeneration = generation;
      return response.review;
    } catch (error) {
      // A falha também é do carrinho velho: quem responde pelo atual é a
      // revisão que a mudança já agendou.
      if (generation !== reviewGeneration) return null;
      if (handleReceiptIdentityFailure(error, "review")) return null;
      if (takeCouponRefusal(error)) return null;
      // A rede (ou o link) caiu com a revisão em voo: o total sai da última leitura.
      if (linkLost(error)) {
        const local = localReview();
        review.value = local;
        reviewedGeneration = generation;
        return local;
      }
      throw error;
    }
  }

  async function prepareCheckout() {
    if (!cart.items.length || requireCustomerDraftDecision() || orderSetupPending.value) return;
    // Sem rede e com a venda sem conexão desligada: o Pagamento nem abre. A tela
    // já diz por quê (aviso do cabeçalho e razão sob o botão); isto é a trava do F4.
    if (offlineNow() && !offlineSaleEnabled.value) {
      serverError.value = OFFLINE_SALE_OFF_REASON;
      return;
    }
    serverError.value = "";
    dismissResult();
    busy.value = true;
    // Otimista: o shell de pagamento abre JÁ (total interino, review por baixo) em
    // vez de segurar o operador na tela de venda durante os round-trips de
    // persistência — era isso que fazia a tela "piscar" duas vezes no Cobrar.
    checkoutMode.value = true;
    invalidateReview();
    // O total é a primeira coisa que o Pagamento precisa, e só ele bloqueia a
    // cobrança. Por isso UMA ida ao servidor: com comanda, salvar e revisar na
    // mesma resposta; sem comanda, só revisar. Eram cinco em série (salvar,
    // reler a projeção do terminal, reabrir a comanda, reler a projeção, revisar),
    // e no alpha isso passava de 20 s. A projeção do terminal não muda o total;
    // e a revisão lê a comanda gravada, então não há o que recarregar antes.
    const generation = reviewGeneration;
    // SEM CONEXÃO não há comanda a salvar nem revisão a pedir: o total sai da
    // última leitura de preços (`reviewSale` responde local) e a venda segue.
    if (offlineNow()) {
      await reviewSale();
      busy.value = false;
      return;
    }
    try {
      let reviewed = false;
      if (hasOpenTab.value) {
        const saved = await persistTab(true, { review: true });
        if (saved?.review && generation === reviewGeneration) {
          review.value = saved.review;
          reviewedGeneration = generation;
          reviewed = true;
        }
      }
      // Sem comanda, ou a revisão não veio junto (recusa no corpo): a revisão
      // avulsa diz o motivo pelo caminho de sempre.
      if (!reviewed && generation === reviewGeneration) await reviewSale();
      if (generation !== reviewGeneration) queueReview(0);
    } catch (error) {
      if (handleReceiptIdentityFailure(error, "review")) return;
      // O link caiu ao salvar a comanda: o Pagamento abre com o total da última
      // leitura, como sem rede (a revisão responde local a partir daqui). Com a
      // venda sem conexão desligada, não: o Pagamento fecha com o motivo.
      if (linkLost(error) && offlineSaleEnabled.value) {
        await reviewSale();
        return;
      }
      // O checkout não abriu de verdade: volta à venda com o motivo no toast.
      checkoutMode.value = false;
      serverError.value = refusedByVersion(error) && tabConflict.value
        ? `A cobrança não abriu. ${TAB_CONFLICT_WAY_OUT}`
        : `${httpErrorMessage(error, "A cobrança não abriu.")} A venda voltou para a tela com os itens intactos. Tente de novo.`;
    } finally {
      busy.value = false;
    }
  }

  /** A última revisão FALHOU e não há total válido na tela. Ver `reviewCheckout`. */
  const reviewFailed = ref(false);

  async function reviewCheckout() {
    // Guarda de reentrância: com algo em voo, a revisão espera a vez em vez de
    // sumir (ver `queueReview`).
    if (busy.value) {
      queueReview(150);
      return;
    }
    if (!cart.items.length) return;
    serverError.value = "";
    dismissResult();
    busy.value = true;
    const generation = reviewGeneration;
    try {
      await reviewSale();
      if (generation !== reviewGeneration) {
        // O carrinho mudou com a revisão em voo: a resposta foi descartada, e a
        // do carrinho atual é pedida agora.
        queueReview(0);
        return;
      }
      reviewFailed.value = false;
      reviewFailureReason.value = "";
    } catch (error) {
      // ⚠️ SEM ISTO O PDV TRAVAVA PARA SEMPRE. `scheduleAutoReview` zera a
      // `review` e agenda o refetch; se ele lançasse (um piscar de Wi-Fi), o
      // catch emitia um toast que some em segundos e a `review` ficava `null`
      // sem ninguém reagendar. Resultado: botão desabilitado, com spinner,
      // escrito "Atualizando…", e o motivo do bloqueio devolvia string vazia
      // justo nesse ramo — zero explicação na tela, com o cliente na frente. A
      // única saída era F4 (não documentado) ou Esc, que derruba o checkout.
      reviewFailed.value = true;
      // O motivo FICA na tela (o toast some em segundos): é o que explica por
      // que não há total e por que o botão virou "Tentar de novo".
      reviewFailureReason.value = httpErrorMessage(error, "Não deu para calcular o total. Tente de novo.");
      serverError.value = `${httpErrorMessage(error, "Não deu para calcular o total.")} Os itens seguem na comanda e nada foi cobrado. Tente de novo.`;
    } finally {
      busy.value = false;
    }
  }

  type GuardedCloseResult =
    | { kind: "ok"; response: Partial<POSCloseSaleResponse>; orderRef: string }
    | { kind: "error"; error: unknown }
    | { kind: "invalid" }
    | { kind: "blocked" }
    /** A rede caiu com o fechamento em voo e a venda pode esperar na fila. */
    | { kind: "queue" };

  /** Em balcão com gaveta por software, a venda leva o fato da gaveta que a liberou (DEV-2026-1528). */
  function withDrawerGate(body: Record<string, unknown>): Record<string, unknown> {
    return drawer.canKick.value ? { ...body, drawer_gate: drawerLock.gateFact() } : body;
  }

  async function requestCloseUnderGuard(expectedTotalQ: number): Promise<GuardedCloseResult> {
    const lockManager = globalThis.navigator?.locks;
    if (!lockManager?.request) {
      closeOutcomeUncertain.value = true;
      closeGuardPending.value = false;
      closeGuardFailureMessage.value = closeGuardCoordinationUnavailableMessage;
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return { kind: "blocked" };
    }
    try {
      // O lock cobre check + PENDING + POST + transição/clear. Assim nenhuma
      // aba pode iniciar nem reconciliar enquanto o resultado ainda está em voo.
      return await lockManager.request(CLOSE_GUARD_LOCK_NAME, { ifAvailable: true }, async (lock) => {
        if (!lock) {
          const current = readCloseOutcomeUncertain();
          closeOutcomeUncertain.value = true;
          closeGuardPending.value = current.marker?.state === "pending";
          closeGuardHeldElsewhere.value = true;
          serverError.value = closeGuardActiveMessage;
          return { kind: "blocked" };
        }
        // Com a trava na mão, ninguém mais está cobrando: um marcador
        // "pending" aqui é de uma aba que caiu antes da resposta.
        closeGuardHeldElsewhere.value = false;
        const current = readCloseOutcomeUncertain();
        if (!current.storageAvailable || current.marker) {
          closeOutcomeUncertain.value = true;
          closeGuardPending.value = current.marker?.state === "pending";
          closeGuardFailureMessage.value = current.storageAvailable ? "" : closeGuardUnavailableMessage;
          serverError.value = current.storageAvailable
            ? closeOutcomeUncertainMessage
            : closeGuardUnavailableMessage;
          return { kind: "blocked" };
        }
        const closeBody = withDrawerGate(withExpectedTotal(buildCurrentIntent(), expectedTotalQ));
        // A assinatura entra SÓ no POST, nunca no corpo que o guarda grava. E é
        // gasta aqui: a tentativa seguinte, qualquer que seja o motivo, pede o
        // gerente de novo.
        const signature = signedManagerApproval();
        forgetManagerApproval();
        const marker = establishCloseGuard(closeBody, approvalViewForGuard());
        if (!marker) return { kind: "blocked" };
        rememberSentSale();
        closeInFlight.value = true;
        try {
          const rawResponse = await action.call<unknown>(
            actionHref(actions.value, "close_sale", "/api/v1/backstage/pos/sale/close/"),
            { body: signature ? { ...closeBody, manager_approval: signature } : closeBody, timeoutMs: POS_CLOSE_SALE_TIMEOUT_MS },
          );
          const response = rawResponse && typeof rawResponse === "object"
            ? rawResponse as Partial<POSCloseSaleResponse>
            : null;
          const orderRef = typeof response?.order_ref === "string" ? response.order_ref.trim() : "";
          if (!response || response.ok !== true || !orderRef) {
            markOwnedCloseGuardUncertain(marker);
            return { kind: "invalid" };
          }
          closeOutcomeUncertain.value = false;
          closeGuardPending.value = false;
          closeGuardFailureMessage.value = "";
          if (!clearPersistedCloseOutcomeUncertain(marker)) {
            toast.warning(`Pedido ${orderRef} confirmado, mas o navegador não conseguiu liberar a proteção local. A próxima cobrança ficará bloqueada até o armazenamento ser corrigido.`);
          }
          return { kind: "ok", response, orderRef };
        } catch (error) {
          const errorInfo = httpError(error);
          const failure = (errorInfo.data as {
            error?: { code?: string; order_created?: boolean; order_ref?: string; message?: string; recovery?: string };
          } | null)?.error;
          const outcomeUnknown = Boolean(failure?.order_created)
            || failure?.code === "sale_payment_outcome_unknown";
          if (failure?.code === CHARGE_NOT_CREATED && failure.order_ref) {
            // A venda nasceu e o Pix não: a trava fica (o reenvio é o "Gerar o
            // Pix de novo"), mas o aviso diz o fato, não "resultado não confirmado".
            markOwnedCloseGuardUncertain(marker);
            rememberChargeNotCreated(failure.order_ref);
            return { kind: "error", error };
          }
          if (failure?.code === SALE_CANCELLED_UNCHARGED && failure.order_ref) {
            // Cancelada no meio da cobrança: a mesma chave traria a mesma recusa para sempre.
            releaseUnchargedSale(artifactOf(marker), [failure.message, failure.recovery].filter(Boolean).join(" "));
            return { kind: "blocked" };
          }
          const committed = committedSaleOf(failure);
          if (committed) {
            // O servidor respondeu: a venda nasceu e o pagamento não ficou
            // registrado. A trava fica, e o aviso diz o pedido e a frase dele.
            markOwnedCloseGuardUncertain(marker);
            rememberCommittedSale(committed);
            return { kind: "error", error };
          }
          // A rede caiu no meio do fechamento de uma venda que pode esperar
          // (dinheiro ou maquininha): ela vai para a fila com a MESMA chave. Se
          // o servidor chegou a fechar, o reenvio devolve o mesmo pedido
          // (`client_request_id`); se não chegou, fecha agora. Por isso o
          // marcador de resultado incerto pode sair: a dúvida passa para a fila,
          // que a resolve sozinha, em vez de travar o balcão. "Caiu" é falha de
          // TRANSPORTE (sem resposta, tempo esgotado, BFF sem o Django), com o
          // wi-fi de pé ou não: o navegador não sabe do link.
          // Quem decide é a venda ENVIADA: a tela pode ter mudado de Pix para dinheiro
          // no meio, e o Pix enviado não vai para a fila.
          if (linkLost(error) && !sentSaleOfflineBlockers().length) {
            releaseOwnedCloseGuard(marker);
            return { kind: "queue" };
          }
          // Só 4xx sem sinal de outcome incerto prova rejeição pré-commit. Status
          // 0 e TODO 5xx retêm o marcador, mesmo quando trazem error.code.
          if (errorInfo.status >= 400 && errorInfo.status < 500 && !outcomeUnknown) {
            releaseOwnedCloseGuard(marker);
          } else {
            markOwnedCloseGuardUncertain(marker);
          }
          return { kind: "error", error };
        } finally {
          closeInFlight.value = false;
        }
      });
    } catch {
      closeOutcomeUncertain.value = true;
      closeGuardPending.value = false;
      closeGuardFailureMessage.value = closeGuardCoordinationUnavailableMessage;
      serverError.value = closeGuardCoordinationUnavailableMessage;
      return { kind: "blocked" };
    }
  }

  async function submitSale() {
    if (busy.value) return; // guarda de reentrância: duplo-toque não dispara 2 close_sale
    if (closeOutcomeUncertain.value) {
      // A primeira resposta não provou se o servidor concluiu a operação. O
      // botão pode voltar a ser acionado (mouse, toque ou Enter), mas nunca
      // dispara outro close até a venda ser explicitamente reiniciada.
      serverError.value = closeGuardHeldElsewhere.value
        ? closeGuardActiveMessage
        : closeGuardFailureMessage.value || closeOutcomeUncertainMessage;
      return;
    }
    if (!cart.items.length || requireCustomerDraftDecision()) return;
    if (!checkoutMode.value) {
      await prepareCheckout();
      return;
    }
    if (orderSetupPending.value || !cart.fulfillmentConfirmed) {
      serverError.value = "Escolha Entrega ou Retirada antes de validar.";
      return;
    }
    // Spec: the commit click must not hide an implicit review. If the review is
    // stale (sale data changed), return to review instead of committing.
    if (!review.value) {
      await reviewCheckout();
      return;
    }
    serverError.value = "";
    managerApprovalError.value = "";
    if (offlineNow()) {
      await closeOffline();
      return;
    }
    result.value = null;
    busy.value = true;
    try {
      // O total que a tela MOSTROU viaja junto (D42): o servidor recalcula e,
      // se o dele for outro, recusa sem fechar. É o da revisão viva, que o
      // `if (!review.value)` acima garante existir neste ponto.
      const guarded = await requestCloseUnderGuard(review.value.total_q);
      if (guarded.kind === "blocked") return;
      if (guarded.kind === "queue") {
        const changed = restoreSentSale(cart.clientRequestId);
        busy.value = false;
        await closeOffline();
        if (changed && serverError.value) {
          serverError.value += " A tela voltou à venda como foi enviada: confira os itens e o pagamento.";
        } else if (changed) {
          warnSentSaleStands({ label: OFFLINE_SALES_LIST_LABEL, onClick: () => { offlineSalesOpen.value = true; } });
        }
        return;
      }
      if (guarded.kind === "invalid") {
        serverError.value = closeOutcomeUncertainMessage;
        return;
      }
      if (guarded.kind === "error") throw guarded.error;
      const { response, orderRef } = guarded;
      if (restoreSentSale(cart.clientRequestId)) warnSentSaleStands(openInOrdersAction(orderRef));
      await completeSale(response, orderRef);
    } catch (error) {
      const errorInfo = httpError(error);
      const failure = (errorInfo.data as {
        error?: {
          code?: string; message?: string; recovery?: string; focus?: string;
          order_ref?: string; order_created?: boolean;
          field?: string; candidates?: ServerConflictCandidate[];
        };
      } | null)?.error;
      if (handleReceiptIdentityFailure(error, "close")) return;
      // O cupom venceu ou esgotou entre a revisão e o Validar: nada fechou. O
      // motivo e a saída ficam junto do botão do cupom (alerta), o cupom sai e a
      // revisão refaz o total sem ele; o operador confere e valida de novo.
      if (takeCouponRefusal(error)) return;
      if (isTotalChangedRefusal(failure?.code)) {
        // O total do servidor não é o que a tela mostrou: nada fechou. A frase
        // do servidor diz os dois valores; a revisão é refeita para o operador
        // conferir o total novo com o cliente e finalizar de novo.
        serverError.value = httpErrorMessage(error, "O total mudou. Confira com o cliente antes de cobrar.");
        invalidateReview();
        const generation = reviewGeneration;
        try {
          await reviewSale();
          if (generation !== reviewGeneration) queueReview(0);
          reviewFailed.value = false;
          reviewFailureReason.value = "";
        } catch (reviewError) {
          reviewFailed.value = true;
          reviewFailureReason.value = httpErrorMessage(reviewError, "Não deu para calcular o total. Tente de novo.");
        }
        return;
      }
      // ⚠️ O conflito de cliente também recusa no FECHAMENTO, e ali a saída
      // nunca chegava: a view achatava a recusa rica num `except ValueError`, e
      // aqui o catch nem procurava por ela. O operador lia um toast que sumia,
      // com a venda travada e o cliente na frente. Agora o painel abre com os
      // dois lados nomeados e as saídas de um toque.
      //
      // ⚠️ E o valor anunciado é o do campo CULPADO. Aqui a briga pode ser sobre
      // o e-mail ou o CPF DO COMPROVANTE, e a frase pegava o telefone do
      // carrinho antes do e-mail: numa recusa de e-mail o painel dizia
      // "(43) 99999-0000 é de Bia" — um telefone numa briga de e-mail.
      if (failure?.code === "tab_revision_conflict" || failure?.code === "tab_revision_required") {
        holdTab(error);
        unsaved.value = true;
        checkoutMode.value = false;
      }
      if (failure?.code === "customer_conflict") {
        const decision = conflictDecision({
          field: failure.field,
          candidates: failure.candidates,
          typed: conflictSource(decisionFieldFromServer(failure.field)).typed,
          typedField: conflictSource(decisionFieldFromServer(failure.field)).typedField,
        });
        if (decision) {
          customerDecision.value = decision;
          // A venda ficou pendurada nesta recusa: resolvido o conflito, ela
          // retoma sozinha em vez de esperar um segundo "Concluir".
          pendingSaleAfterDecision.value = true;
          interruptedSaleTotalQ = review.value?.total_q ?? null;
          customerFocusNonce.value += 1;
          return;
        }
      }
      if (failure?.code === "manager_approval_invalid" || failure?.code === "manager_approval_required") {
        // Aprovação recusada: a assinatura já foi gasta na tentativa; o diálogo
        // reabre com a mensagem, em vez de o CTA reenviar credencial errada.
        forgetManagerApproval();
        managerApprovalError.value = failure.recovery || failure.message || "Confira o gerente e digite o PIN de novo.";
      } else if (failure?.focus === "customer") {
        // Recusa que se resolve identificando o cliente (ex.: agendado sem
        // cliente): o toast diz o porquê e a tela abre a identificação.
        serverError.value = failure.recovery || failure.message || "Identifique o cliente para validar a venda.";
        customerFocusNonce.value += 1;
      } else if (failure?.order_created && failure.order_ref) {
        serverError.value = [failure.message || `Venda ${failure.order_ref} criada.`, failure.recovery].filter(Boolean).join(" ");
      } else if (closeOutcomeUncertain.value && closeRecheckAvailable.value && !serverSaidSomething(error)) {
        // Sem frase do servidor, o aviso da trava já diz o que houve e leva o
        // "Conferir agora": o toast repetiria o fato com outra instrução.
        serverError.value = "";
      } else {
        // O motivo e a saída (`message` + `recovery`): só com o motivo, a encomenda acima do
        // que a Produção propõe dizia que não dava e não dizia o que fazer.
        serverError.value = [
          httpErrorMessage(error, "Não foi possível confirmar o resultado da venda. Mantenha esta tentativa e confira o pedido antes de reenviar."),
          failure?.recovery,
        ].filter(Boolean).join(" ");
      }
    } finally {
      busy.value = false;
    }
  }

  /**
   * O que acontece depois que a venda FECHOU (no servidor, ou guardada na fila sem
   * conexão): congela o recibo e o troco, monta a tela de resultado, abre a gaveta
   * do dinheiro e zera o carrinho. Sem conexão não há o que pollar nem reler.
   */
  async function completeSale(
    response: Partial<POSCloseSaleResponse>,
    orderRef: string,
    offline?: { capturedAt: string; id: string },
  ) {
    // Toda venda concluída consome o fato da gaveta (a conferência da resposta perdida o consome ao confirmar o pedido);
    // a próxima venda sem liberação manda `not_checked`, nunca o fato desta.
    drawerLock.clearGate();
      // COBRANÇA NA ENTREGA/RETIRADA: o dinheiro ainda não entrou. O troco
      // calculado é o que o entregador vai separar, não o que sai da gaveta.
      const paidOnDelivery = cart.paymentCollection === "on_delivery";
      // Freeze a receipt snapshot before the cart resets (spec §D3): the
        // printed receipt is a record of what was sold, not live state.
        const receipt: PosReceiptSnapshot = {
          orderRef,
          tabDisplay: cart.tabDisplay,
          customerName: cart.customerName,
          // O preço que o SERVIDOR cobrou em cada linha, nunca o desconto
          // recalculado aqui: as linhas do papel somam o total.
          items: cart.items.map(receiptItemFromCart),
          totalDisplay: review.value?.total_display || "",
          payments: cart.paymentTenders.map((tender) => ({
            method: tender.method,
            amount_q: tender.amount_q,
            // ONDE foi recebido viaja com a linha: é o que separa dinheiro na
            // gaveta de dinheiro que sai com o entregador.
            collection: tender.collection,
          })),
          fulfillmentLabel: pos.value?.fulfillment_options.find((option) => option.ref === cart.fulfillmentType)?.label || cart.fulfillmentType,
          printedAtMs: Date.now(),
          // O recibo do navegador imprime como o servidor (`receipt_escpos`):
          // "Dinheiro R$ 42 / Recebido R$ 100 / Troco R$ 58", e não a linha
          // como digitada. "Recebido" é medição — só viaja quando o operador
          // digitou (`tendered_q`, dinheiro sozinho no caixa).
          tenderedQ: paidOnDelivery ? 0 : (resolvePayment(cart.paymentTenders, paymentTotalQ.value).tenderedQ ?? 0),
          changeQ: paidOnDelivery ? 0 : Math.max(0, paymentChangeQ.value),
          paymentPending: paidOnDelivery,
          fiscalHandoffLine: receiptFiscalHandoffLine(resolveFiscalState(response)),
        };
        // Com entrega, o BAIRRO diz mais que a palavra "entrega" — é o que o
        // operador confere de relance e repete ao cliente.
        function orderFulfillmentLabel(): string {
          const base = receipt.fulfillmentLabel;
          if (cart.fulfillmentType !== "delivery") return base;
          const bairro = cart.deliveryNeighborhood.trim() || cart.deliveryAddressStructured?.neighborhood?.trim() || "";
          return bairro ? `${base} · ${bairro}` : base;
        }
        const proof = paymentProofView(response.payment);
        result.value = {
          salesMode: cart.salesMode,
          orderRef,
          nextUrl: offline ? "" : orderUrl(ordersUrl.value, orderRef),
          payment: proof,
          paymentDelivery: response.payment_delivery || null,
          receipt,
          // O botão da DANFE segue a REGRA fiscal, não o toggle: cartão e pix
          // emitem por forma de pagamento, sem o operador marcar nada.
          fiscalExpected: !!response.fiscal_expected,
          // Onde a nota está: dito pelo close; sem `fiscal_state`, deriva.
          fiscalState: resolveFiscalState(response),
          // Troco congelado AGORA — o resetCart logo abaixo apaga os tenders e
          // o troco computado voltaria a zero. Uma fonte só: a tela de
          // resultado do operador e a tela do cliente leem daqui.
          //
          // ⚠️ Na cobrança na entrega/retirada o troco é ZERO aqui: a tela
          // anunciava "TROCO R$ 58 · Confira o troco" e travava Enter e
          // auto-avanço por um dinheiro que ainda não tinha entrado. O que o
          // entregador leva vai em `courierChangeQ`, informativo.
          changeQ: paidOnDelivery ? 0 : Math.max(0, paymentChangeQ.value),
          courierChangeQ: paidOnDelivery ? Math.max(0, paymentChangeQ.value) : 0,
          // Congelado pelo mesmo motivo do troco: o `resetCart` logo abaixo
          // apaga os canais, e a nota autoriza depois — segundos ou minutos.
          wantsPrintedInvoice: cart.receiptChannels.includes("print"),
          // ENCOMENDA: a leitura de volta ("Retirada · sáb, 10:00 às 10:30")
          // congela aqui pelo mesmo motivo do troco — o `resetCart` apaga a
          // data, a janela e o bairro, e a tela de resultado precisa deles.
          fulfillmentLabel: cart.salesMode === "order" ? orderFulfillmentLabel() : "",
          scheduleLabel: cart.salesMode === "order"
            ? scheduleLabel(cart.deliveryDate, deliveryWindowLabel.value, scheduleToday.value)
            : "",
          ...(offline ? { offline: { capturedAt: offline.capturedAt, id: offline.id } } : {}),
        };
        // PIX pendente → polla até confirmar; outros métodos já saem resolvidos.
        // A venda nova não derruba as anteriores: um Pix ainda aberto segue na
        // lista e no acompanhamento de fundo até resolver.
        if (proof?.isPix && proof?.hasProof) {
          trackPendingPix(orderRef, response.payment?.expires_at);
          startPixPolling(orderRef);
        } else {
          stopPixPolling();
          pixStatus.value = "idle";
          pixOrderRef.value = "";
          if (proof?.isLink && response.payment_delivery
            && ["queued", "sending"].includes(response.payment_delivery.status)) {
            startDeliveryPolling(orderRef);
          }
        }
        if (result.value) invoicePaperDue(result.value);
        // Entrou dinheiro na gaveta → ela precisa abrir para sair troco. Lido
        // do snapshot congelado, não do cart, que a linha abaixo já zerou.
        // Sem await: a venda terminou, e a tela não espera o spooler.
        // SÓ o dinheiro que entrou NA GAVETA a faz abrir — ver `cashLandedInDrawer`.
        //
        // No TABLET (o agente do Balcão não está nesta máquina) ela NUNCA abre
        // sozinha: o atendente ainda está na mesa. A venda vira o cartão
        // "Dinheiro da comanda · leve ao Balcão", e ele toca "Abrir gaveta do
        // Balcão" na frente da gaveta (`useDrawerOpening`, pulso pelo relay).
        if (cashLandedInDrawer(receipt.payments)) {
          void drawerOpening.afterCashSale(
            { orderRef, tabDisplay: receipt.tabDisplay || "", changeQ: Math.max(0, result.value?.changeQ ?? 0) },
            drawer.opensOnCashSale.value,
          );
        }
        resetCart();
        if (offline) return;
        try {
          await refresh();
        } catch {
          // `ok + order_ref` já confirmou o fechamento. Refresh é só leitura:
          // sua falha não desfaz pedido, recibo nem pagamento, e não pode cair
          // no catch do close como se o resultado da venda fosse desconhecido.
          toast.warning(`Pedido ${orderRef} registrado. A atualização do balcão falhou; os dados podem estar desatualizados. Não repita esta venda.`);
        }
  }

  /**
   * Fecha a venda SEM CONEXÃO: guarda na fila local o mesmo `close_sale` que iria
   * ao servidor (mesma chave, mesmo total da tela, mais a hora da cobrança) e
   * segue para a tela de resultado. A fila envia sozinha quando a rede voltar.
   */
  async function closeOffline() {
    const blockers = currentOfflineBlockers();
    if (blockers.length) {
      serverError.value = blockers[0] || "";
      return;
    }
    const shown = review.value;
    if (!shown) return;
    busy.value = true;
    result.value = null;
    try {
      const capturedAt = new Date().toISOString();
      const pricesAtIso = shown.offline?.prices_at || pricesAt.value;
      const body: Record<string, unknown> = {
        ...withDrawerGate(withExpectedTotal(buildCurrentIntent(), shown.total_q)),
        offline_captured_at: capturedAt,
        offline_prices_at: pricesAtIso,
      };
      const id = String(body.client_request_id || newClientRequestId());
      body.client_request_id = id;
      try {
        await offlineSales.enqueue({
          id,
          capturedAt,
          pricesAt: pricesAtIso,
          body,
          totalQ: shown.total_q,
          itemCount: cart.items.reduce((sum, item) => sum + lineUnits(item), 0),
          paymentLabel: offlinePaymentLabel(cart.paymentTenders.map((tender) => tender.method)),
          status: "pending",
          attempts: 0,
        });
      } catch {
        serverError.value = "A venda não foi guardada neste dispositivo e não está registrada. Tente validar de novo.";
        return;
      }
      await completeSale({ ok: true, order_ref: offlineSaleLabel(id), fiscal_expected: false }, offlineSaleLabel(id), { capturedAt, id });
    } finally {
      busy.value = false;
    }
  }

  /** A comanda que o assistente da encomenda abriu e que segue sem item nenhum. */
  function isAbandonedOrderTab(): boolean {
    // Cliente já escolhido é trabalho feito: a comanda não é abandonada.
    return Boolean(cart.tabSessionKey) && !cart.localTab && cart.salesMode === "order" && !cart.items.length
      && !cart.customerRef && !cart.customerName.trim() && !cart.customerPhone.trim();
  }

  /** A comanda que esta estação pôs em uso e que segue sem item nem cliente. */
  function isAbandonedCreatedTab(): boolean {
    return Boolean(createdHereSessionKey) && cart.tabSessionKey === createdHereSessionKey && !cart.localTab
      && !cart.items.length && !cart.customerRef && !cart.customerName.trim() && !cart.customerPhone.trim();
  }

  /**
   * Sair da venda com a comanda ainda vazia LIBERA a comanda: a encomenda nova e
   * toda comanda que ESTA estação pôs em uso (Próxima livre, Nova venda, número
   * digitado ou cartão livre do quadro). Antes ela ficava "Em uso" com 0 itens, a
   * próxima pegava outra e o quadro enchia de comandas vazias (beta test de
   * 05/11/2026, PDV2-13; a de balcão no #2443). A comanda que já estava em uso
   * quando o operador a abriu é de quem a abriu e fica. Sem item não há nada a
   * perder; se o servidor recusar (outra estação mexeu nela), a comanda segue no
   * quadro como estava.
   */
  async function releaseAbandonedTab(options: { resetAfter?: boolean } = {}) {
    if (!isAbandonedOrderTab() && !isAbandonedCreatedTab()) return;
    const sessionKey = cart.tabSessionKey;
    const path = concreteActionHref(
      actions.value,
      "clear_tab",
      "/api/v1/backstage/pos/tabs/{session_key}/clear/",
      { session_key: sessionKey },
    );
    try {
      await action.call(path, { method: "DELETE", body: { expected_revision: cart.expectedRevision } });
      // Ainda na tela (voltou ao quadro): a venda esquece a comanda liberada e o
      // quadro relê, para ela aparecer Livre. Se o operador já abriu outra no
      // caminho, a venda dele fica como está.
      if (options.resetAfter && cart.tabSessionKey === sessionKey && showTabs.value) {
        resetCart();
        await refreshTabs();
      }
    } catch {
      // silêncio-deliberado: quem saiu da tela não está mais aqui para ler, e a
      // comanda vazia segue no quadro como estava (nada se perde).
    }
  }

  async function clearCurrentTab() {
    if (!cart.tabSessionKey) {
      resetCart();
      return;
    }
    serverError.value = "";
    busy.value = true;
    try {
      const path = concreteActionHref(
        actions.value,
        "clear_tab",
        "/api/v1/backstage/pos/tabs/{session_key}/clear/",
        { session_key: cart.tabSessionKey },
      );
      await action.call(path, { method: "DELETE", body: { expected_revision: cart.expectedRevision } });
      resetCart();
      await refresh();
    } catch (error) {
      serverError.value = `${httpErrorMessage(error, "A comanda não foi liberada.")} Ela segue aberta, com os itens. Tente de novo.`;
    } finally {
      busy.value = false;
    }
  }

  function newClientRequestId(): string {
    // `randomUUID` só existe em contexto seguro (HTTPS ou localhost); o
    // `getRandomValues` existe em qualquer um. `Math.random` não entra: a chave e
    // o dono do marcador andam junto da assinatura do gerente (CodeQL
    // js/insecure-randomness, WP-E1).
    const random = globalThis.crypto.randomUUID?.()
      || Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
    return `pos:${random}`;
  }

  async function openMoveDialog() {
    if (!hasOpenTab.value || !cart.items.length) return;
    // O diálogo abre JÁ, com spinner interno — os dois round-trips (persist +
    // reload, para que o servidor conheça as linhas que o move vai endereçar)
    // rodam por baixo. Antes eles vinham ANTES do diálogo e o botão parecia
    // morto por um segundo.
    serverError.value = "";
    moveDialogOpen.value = true;
    movePreparing.value = true;
    busy.value = true;
    try {
      await persistTab();
      await reloadCurrentTab();
    } catch (error) {
      moveDialogOpen.value = false;
      serverError.value = `${httpErrorMessage(error, "A comanda não ficou pronta para mover itens.")} Nada foi movido. Tente de novo.`;
    } finally {
      movePreparing.value = false;
      busy.value = false;
    }
  }

  async function submitMove(payload: {
    mode: "split" | "transfer";
    lineIds: string[];
    toTabRef?: string;
    toSessionKey?: string;
    seatingSpotRef?: string;
    closeSource?: boolean;
  }) {
    if (!cart.tabSessionKey) return;
    serverError.value = "";
    busy.value = true;
    try {
      const body: Record<string, unknown> = {
        from_session_key: cart.tabSessionKey,
        expected_revision: cart.expectedRevision,
        line_ids: payload.lineIds,
      };
      if (payload.toTabRef) body.to_tab_ref = payload.toTabRef;
      if (payload.toSessionKey) body.to_session_key = payload.toSessionKey;
      if (payload.seatingSpotRef) body.seating_spot_ref = payload.seatingSpotRef;
      const targetRef = payload.toTabRef || otherOpenTabs.value.find(tab => tab.session_key === payload.toSessionKey)?.ref;
      if (targetRef) {
        try {
          const target = await action.call<POSTabPayload>(concreteActionHref(actions.value, "read_tab",
            "/api/v1/backstage/pos/tabs/{tab_ref}/open/", { tab_ref: targetRef }), { method: "GET" });
          if (payload.toSessionKey && target.session_key !== payload.toSessionKey) throw new Error("A comanda de destino mudou.");
          body.target_revision = target.revision;
        } catch (error) {
          if (payload.toSessionKey || httpErrorCode(error) !== "tab_closed") throw error;
        }
      }
      if (payload.closeSource) body.close_source_when_empty = true;
      const response = await action.call<{ source_closed: boolean; source: POSTabPayload | null }>(
        actionHref(actions.value, "move_tab_lines", "/api/v1/backstage/pos/tabs/move-lines/"),
        { body },
      );
      moveDialogOpen.value = false;
      const sourceRef = cart.tabRef;
      const sourceTitle = tabTitleView(cart.tabDisplay, "").title;
      const sourceDiscounted = saleIsDiscounted();
      if (response.source_closed || !response.source) {
        const left = keepPendingLines([], cart.items, savedLines, newLineId).items;
        const { discountType, discountValue, discountReason, couponCode } = cart;
        resetCart();
        if (left.length) {
          // Lançado durante a transferência: a comanda não ficou vazia, então reabre com o item.
          // Se ela não abrir (outra estação a ocupou), o item segue na mão e o quadro pergunta onde entra.
          // O desconto da venda era desta comanda, e ela continua.
          Object.assign(cart, { items: left, discountType, discountValue, discountReason, couponCode });
          busy.value = false;
          await openTab(sourceRef, { preserveDraft: true });
          scheduleAutosave();
          return;
        }
      } else {
        await setFromTabPayload(response.source, { keepPending: true });
      }
      await refresh();
      // A ORIGEM QUE FICOU VAZIA FOI LIBERADA SOZINHA (dono, T2=1, 13/10/2026): a frase diz
      // isso e o Desfazer reabre a comanda (vazia), para quem ainda vai lançar nela.
      if (response.source_closed && sourceRef) {
        toast.info(sourceReleasedMessage(sourceTitle, sourceDiscounted), {
          action: { label: "Desfazer", onClick: () => { void openTab(sourceRef); } },
        });
      }
    } catch (error) {
      // A saída que o servidor escreveu vale mais que o "tente de novo" genérico.
      const recovery = (httpError(error).data as { error?: { recovery?: string } } | null)?.error?.recovery;
      serverError.value = `${httpErrorMessage(error, "Os itens não foram movidos.")} ${recovery || "Eles seguem na comanda de origem. Tente de novo."}`;
    } finally {
      busy.value = false;
    }
  }

  // Persiste a comanda e devolve, das linhas escolhidas, as que ESTÃO no estado
  // pedido depois do round-trip. A identidade é do cliente e o servidor a
  // preserva, então o persist+reload não existe mais para "renovar ids" — ele
  // existe para que o servidor conheça a linha antes de despachá-la, e para que
  // o `fired` que decide o filtro venha da Projection, nunca da tela.
  async function lineIdsInState(lineIds: string[], firedState: "fired" | "unfired"): Promise<string[]> {
    await persistTab(true);
    await reloadCurrentTab();
    const wantFired = firedState === "fired";
    return cart.items
      .filter((item) => lineIds.includes(item.line_id) && Boolean(item.fired) === wantFired)
      .map((item) => item.line_id);
  }

  /**
   * A comanda do toque (DEV-2026-1396, #5460). Enviar à cozinha, desfazer o envio,
   * cancelar na cozinha e renomear mandam a comanda ao servidor e recebem a comanda de
   * volta. A resposta chega depois: se no caminho a Caixa voltou ao quadro ou abriu
   * outra comanda, ela não tira a pessoa de onde ela foi, e nada sai em nome da comanda
   * que está na tela. Quem reabre a comanda do toque a relê do servidor (`open_tab`).
   * O Desfazer da remoção também é da comanda do toque (DEV-2026-1405).
   */
  function tabOfTheTap() {
    const sessionKey = cart.tabSessionKey;
    return {
      sessionKey,
      tabRef: cart.tabRef,
      /** Como a Caixa chama a comanda. */
      label: cart.tabDisplay || cart.tabRef,
      /** A Caixa ainda está nesta comanda (não abriu outra no caminho). */
      current: () => cart.tabSessionKey === sessionKey,
      /** A comanda devolvida só se aplica se ainda é a que está na mão. */
      apply: async (payload: POSTabPayload | null | undefined) => {
        if (payload && cart.tabSessionKey === sessionKey) await setFromTabPayload(payload, { keepPending: true });
      },
    };
  }

  /** `leftTab`: quem chamou diz, ele mesmo, o que ficou para trás se a Caixa abriu outra comanda no caminho. */
  async function fireTab(selectedLineIds?: string[], leftTab?: () => false) {
    if (orderSetupPending.value) return false;
    if (!cart.tabSessionKey) return false;
    serverError.value = "";
    firing.value = true;
    // A comanda do toque. O envio vale para ela e para nenhuma outra (DEV-2026-1396).
    const tap = tabOfTheTap();
    try {
      const body: Record<string, unknown> = { client_request_id: newClientRequestId() };
      if (selectedLineIds && selectedLineIds.length) {
        // Multi-select (spec §2.2): fire exactly the chosen lines.
        body.line_ids = await lineIdsInState(selectedLineIds, "unfired");
      } else {
        // Delta fire: persist on-screen items so the server fires exactly what the
        // operator sees, then fire all unfired lines (no line_ids = the delta).
        await persistTab(true);
      }
      // Gravar a conta leva um instante: se nele a Caixa abriu outra comanda, o envio
      // não sai, nem para a do toque com a versão da outra, nem para a outra. Ela sabe
      // qual não foi e como mandar.
      if (!tap.current()) {
        if (leftTab) return leftTab();
        toast.warning(`A comanda ${tap.label} não foi para a cozinha`, {
          description: "Você abriu outra comanda antes de o envio sair. Abra a comanda e toque em Enviar à cozinha de novo.",
          action: { label: `Abrir a comanda ${tap.label}`, onClick: () => { void openTab(tap.tabRef); } },
        });
        return false;
      }
      if (Array.isArray(body.line_ids) && !body.line_ids.length) return false;
      body.session_key = tap.sessionKey;
      body.expected_revision = cart.expectedRevision;
      const response = await action.call<{ tab: POSTabPayload | null }>(
        actionHref(actions.value, "fire_tab", "/api/v1/backstage/pos/tabs/fire/"),
        { body },
      );
      await tap.apply(response.tab);
      await refresh();
      return true;
    } catch (error) {
      // Encomenda ainda não paga (`preorder_unpaid`): não é falha, é a política da
      // casa (encomenda cobra antes). O aviso diz por quê e leva ao Pagamento.
      const refusal = fireRefusalView((httpError(error).data as { error?: { code?: string; message?: string; recovery?: string } } | null)?.error);
      if (refusal) {
        toast.warning(refusal.title, {
          description: refusal.description,
          action: { label: refusal.action.label, onClick: () => { void prepareCheckout(); } },
        });
        return false;
      }
      // "a comanda recusa o envio repetido" é fato, não conforto: o envio que deu
      // certo muda a revisão da comanda, e o `expected_revision` desta chamada
      // recusa a segunda com `tab_revision_conflict` (api/pos_concurrency.py).
      // Se a Caixa já abriu outra comanda, o aviso do topo não é desta: a frase fica a de sempre.
      const heldHere = refusedByVersion(error) && tap.current();
      if (heldHere) holdTab(error);
      serverError.value = heldHere
        ? `Os itens não foram enviados à cozinha. ${TAB_CONFLICT_WAY_OUT}`
        : `${httpErrorMessage(error, "Os itens não foram enviados à cozinha.")} Eles seguem na comanda. Tente de novo: a comanda recusa o envio repetido.`;
      return false;
    } finally {
      firing.value = false;
    }
  }

  /** Desfaz o envio das linhas na comanda do toque; nunca em nome de outra. */
  async function unfireLineIds(ids: string[], tap = tabOfTheTap()) {
    if (!tap.sessionKey || !ids.length || !tap.current()) return false;
    const response = await action.call<{ tab: POSTabPayload | null }>(
      actionHref(actions.value, "unfire_tab", "/api/v1/backstage/pos/tabs/unfire/"),
      { body: { session_key: tap.sessionKey, expected_revision: cart.expectedRevision, line_ids: ids } },
    );
    await tap.apply(response.tab);
    await refresh();
    return true;
  }

  /**
   * LINHA JÁ NA COZINHA QUE SAIU OU DIMINUIU NA CONTA (decisão do dono, 10/10/2026):
   * cancela na cozinha pelo caminho canônico, o mesmo "cancelar envio" (`unfire_tab`).
   * Primeiro grava a conta (o servidor passa a ter a quantidade nova, ou não ter a
   * linha), depois pede o cancelamento: a linha inteira, ou só `units` dela
   * (`quantities`, o servidor cancela a diferença e a linha segue enviada). Devolve se
   * a cozinha recebeu; quem chamou diz isso em palavra.
   */
  async function cancelLinesInKitchen(entries: Array<{ lineId: string; units?: number }>): Promise<boolean> {
    const targets = entries.filter((entry) => entry.lineId);
    if (!cart.tabSessionKey || !targets.length) return false;
    serverError.value = "";
    firing.value = true;
    const tap = tabOfTheTap();
    try {
      await persistTab(true);
      // Abriu outra comanda enquanto a conta gravava: o cancelamento não sai em nome
      // dela; quem chamou diz que a cozinha não recebeu e manda avisar de voz.
      if (!tap.current()) return false;
      const quantities = Object.fromEntries(
        targets.filter((entry) => entry.units && entry.units > 0).map((entry) => [entry.lineId, entry.units]),
      );
      const response = await action.call<{ tab: POSTabPayload | null }>(
        actionHref(actions.value, "unfire_tab", "/api/v1/backstage/pos/tabs/unfire/"),
        {
          body: {
            session_key: tap.sessionKey,
            expected_revision: cart.expectedRevision,
            line_ids: targets.map((entry) => entry.lineId),
            ...(Object.keys(quantities).length ? { quantities } : {}),
          },
        },
      );
      await tap.apply(response.tab);
      await refresh();
      return true;
    } catch (error) {
      serverError.value = `${httpErrorMessage(error, "A cozinha não recebeu o cancelamento.")} Avise a cozinha de voz.`;
      return false;
    } finally {
      firing.value = false;
    }
  }

  async function unfireTab(lineId: string) {
    if (!cart.tabSessionKey || !lineId) return;
    serverError.value = "";
    firing.value = true;
    try {
      await unfireLineIds([lineId]);
    } catch (error) {
      serverError.value = `${httpErrorMessage(error, "O envio à cozinha não foi cancelado.")} A cozinha segue com o pedido. Tente de novo ou avise a cozinha.`;
    } finally {
      firing.value = false;
    }
  }

  // Multi-select unfire (spec §2.2): das linhas escolhidas, cancela o envio das
  // que a Projection confirma como disparadas.
  async function unfireSelected(selectedLineIds: string[]) {
    if (!cart.tabSessionKey || !selectedLineIds.length) return false;
    serverError.value = "";
    firing.value = true;
    const tap = tabOfTheTap();
    try {
      const ids = await lineIdsInState(selectedLineIds, "fired");
      if (!ids.length) return false;
      return await unfireLineIds(ids, tap);
    } catch (error) {
      serverError.value = `${httpErrorMessage(error, "O envio à cozinha não foi cancelado.")} A cozinha segue com o pedido. Tente de novo ou avise a cozinha.`;
      return false;
    } finally {
      firing.value = false;
    }
  }

  /** "Reenviar com a observação" (#5472): cancelar na cozinha e enviar de novo, os dois na comanda do toque. Se
   *  no caminho a Caixa abriu outra, nada sai em nome dela: o aviso diz em que pé a linha ficou e abre a do toque. */
  async function resendLine(lineId: string): Promise<boolean> {
    const tap = tabOfTheTap();
    const left = (cancelled: boolean): false => {
      toast.warning(cancelled ? `A linha da comanda ${tap.label} não voltou para a cozinha` : `A observação da comanda ${tap.label} não foi para a cozinha`, {
        description: cancelled
          ? "A cozinha cancelou a linha, e você abriu outra comanda antes de ela sair de novo. Abra a comanda e toque em Enviar à cozinha."
          : "Você abriu outra comanda antes de o reenvio sair. A cozinha segue com a linha como estava. Abra a comanda e toque em Reenviar com a observação de novo.",
        action: { label: `Abrir a comanda ${tap.label}`, onClick: () => { void openTab(tap.tabRef); } },
      });
      return false;
    };
    const cancelled = await unfireSelected([lineId]);
    return tap.current() ? cancelled && fireTab([lineId], () => left(true)) : left(cancelled);
  }

  /** `seatingSpotRef`: a mesa do Salão tocada no renomear (vínculo opcional);
   *  "" desfaz o vínculo; ausente não mexe nele. */
  async function renameTab(newTabRef: string, seatingSpotRef?: string) {
    if (!cart.tabSessionKey || !newTabRef) return;
    serverError.value = "";
    renamingTab.value = true;
    const tap = tabOfTheTap();
    try {
      const response = await action.call<{ tab: POSTabPayload | null }>(
        actionHref(actions.value, "rename_tab", "/api/v1/backstage/pos/tabs/rename/"),
        {
          body: {
            session_key: tap.sessionKey,
            expected_revision: cart.expectedRevision,
            new_tab_ref: newTabRef,
            ...(seatingSpotRef === undefined ? {} : { seating_spot_ref: seatingSpotRef }),
          },
        },
      );
      await tap.apply(response.tab);
      await refresh();
    } catch (error) {
      serverError.value = `${httpErrorMessage(error, "A comanda não foi renomeada.")} Ela segue com o nome anterior. Tente de novo.`;
    } finally {
      renamingTab.value = false;
    }
  }

  function openCancelSaleDialog() {
    cancelSaleError.value = "";
    cancelSaleReason.value = "";
    cancelSaleDialogOpen.value = true;
  }

  async function cancelRecentSale(managerUsername: string, managerPin: string) {
    return cancelarComAprovacao({ username: managerUsername, pin: managerPin });
  }

  /** Mesma exceção auditada, autorizada pelo crachá em vez do PIN. */
  async function cancelRecentSaleWithBadge(badge: string) {
    return cancelarComAprovacao({ badge });
  }

  async function cancelarComAprovacao(aprovacao: Record<string, string>) {
    if (!result.value) return;
    serverError.value = "";
    cancelSaleError.value = "";
    cancellingSale.value = true;
    try {
      const orderRef = result.value.orderRef;
      const reason = cancelSaleReason.value.trim();
      if (!cancelSaleAttempt || cancelSaleAttempt.orderRef !== orderRef || cancelSaleAttempt.reason !== reason) {
        cancelSaleAttempt = { orderRef, reason, id: newClientRequestId() };
      }
      const response = await action.call<{ card_machine_refund?: CardMachineRefundDue | null }>(
        actionHref(actions.value, "cancel_recent_sale", "/api/v1/backstage/pos/sale/recent/cancel/"),
        {
          body: {
            order_ref: orderRef,
            manager_approval: aprovacao,
            client_request_id: cancelSaleAttempt.id,
            ...(reason ? { reason } : {}),
          },
        },
      );
      cancelSaleAttempt = null;
      result.value = null;
      cancelSaleReason.value = "";
      cancelSaleDialogOpen.value = false;
      // A venda cancelada não deixa polling nem chip para trás.
      forgetPendingPix(orderRef);
      if (pixOrderRef.value === orderRef) {
        stopPixPolling();
        pixStatus.value = "idle";
      }
      // Confirmação como toast padrão de sucesso — o banner fixo de antes nunca
      // expirava e ficava na tela até a próxima venda.
      // Venda paga na maquininha: cancelar não devolve o dinheiro ao cartão. A
      // tela diz o estorno a fazer AGORA, com o cliente na frente; a pendência
      // fica no Caixa até o "Estornei na maquininha".
      const notice = cancelledSaleNotice(response?.card_machine_refund, "O pedido foi cancelado dentro da janela do operador.");
      toast[notice.tone](notice.title, { description: notice.description, duration: notice.duration });
      await refresh();
    } catch (error) {
      // QUALQUER falha fica inline no diálogo (aberto): um toast passageiro com o
      // diálogo fechando lê como sucesso — o operador clicava no link de um pedido
      // que continuava vivo. O PIN é limpo pelo próprio diálogo quando há erro.
      const failure = (httpError(error).data as { error?: { code?: string; message?: string; recovery?: string } } | null)?.error;
      cancelSaleError.value =
        cancelSaleRefusalText(failure)
        || `${httpErrorMessage(error, "A venda não foi cancelada.")} Ela continua válida. Tente de novo; se a janela do operador já fechou, cancele pelo Gestor de pedidos.`;
    } finally {
      cancellingSale.value = false;
    }
  }

  // ── O total da VENDA, antes de abrir o pagamento ─────────────────────────
  // Regra do dono (09/10): total que ainda pode mudar não aparece como
  // definitivo. O botão do Pagamento e a folha da mesa mostravam a soma local
  // do carrinho, que não sabe do desconto automático, da taxa de entrega nem do
  // desconto manual que o servidor descarta. A fonte é a MESMA do pagamento: a
  // revisão do servidor, aqui pedida em silêncio (sem `busy`, sem toast, sem
  // mexer no `clientRequestId` do carrinho) a cada mudança que pode mexer no
  // total. Enquanto ela não volta, a tela diz "Calculando…" e nenhum número.
  const saleReview = ref<POSSaleReviewProjection | null>(null);
  const saleReviewFailed = ref(false);
  /** A edição de encomenda tem a prévia própria (no "Salvar alterações"): ali a
   *  revisão de venda não é pedida, e a tela não mostra total. */
  const saleTotalPaused = ref(false);
  let saleReviewTimer: ReturnType<typeof setTimeout> | null = null;
  let saleReviewSeq = 0;
  // A conexão também mexe no total: o número confirmado pelo servidor não vale para
  // a venda feita sem rede (ela cobra a soma da TELA, `localReview`), e ao voltar a
  // rede o servidor confirma de novo. Sem isto, o total revisado antes da queda
  // ficava "confirmado" sem conexão até o carrinho mudar.
  const online = useOnline();
  const saleTotalKey = computed(() => JSON.stringify([
    online.value,
    checkoutMode.value,
    saleTotalPaused.value,
    linesWithoutServerPrices(cart.items),
    cart.salesMode,
    cart.fulfillmentConfirmed,
    cart.fulfillmentType,
    cart.deliveryAddress,
    cart.deliveryAddressStructured,
    cart.deliveryStreetNumber,
    cart.deliveryNeighborhood,
    cart.deliveryDate,
    cart.deliveryTimeSlot,
    cart.deliveryFeeOverrideInput,
    cart.deliveryFeeOverride,
    cart.discountType,
    cart.discountValue,
    cart.customerRef,
    cart.tabRef,
  ]));
  function scheduleSaleReview() {
    saleReviewSeq += 1;
    saleReview.value = null;
    saleReviewFailed.value = false;
    if (saleReviewTimer) clearTimeout(saleReviewTimer);
    saleReviewTimer = null;
    if (checkoutMode.value || saleTotalPaused.value || !cart.items.length) return;
    const seq = saleReviewSeq;
    saleReviewTimer = setTimeout(() => {
      saleReviewTimer = null;
      void runSaleReview(seq);
    }, 450);
  }
  async function runSaleReview(seq: number) {
    if (offlineNow()) {
      saleReview.value = localReview();
      return;
    }
    try {
      const response = await action.call<POSSaleReviewResponse>(
        actionHref(actions.value, "review_sale", "/api/v1/backstage/pos/sale/review/"),
        { body: buildPosSaleIntent(currentIntentState(), checkoutContract.value?.intent_version) },
      );
      // Resposta de um carrinho que já mudou: descartada.
      if (seq !== saleReviewSeq) return;
      saleReview.value = response.review;
      // A revisão diz o que cada linha cobra (o desconto do grupo do cliente, a
      // Xepa, o desconto manual decidido pelo motor): o selo entra na linha
      // junto com o total. Com comanda, ela responde pelas linhas com desconto
      // manual; as outras, o eco do salvar.
      acceptLinePrices(response.review.line_prices);
      if (!hasOpenTab.value) releasePendingPrices();
    } catch {
      // Sem toast: quem diz o motivo é o Pagamento, que revisa de novo ao abrir
      // e oferece "Tentar de novo". Aqui a tela só não mostra número.
      if (seq !== saleReviewSeq) return;
      if (!hasOpenTab.value) releasePendingPrices();
      if (offlineNow()) {
        saleReview.value = localReview();
        return;
      }
      saleReviewFailed.value = true;
    }
  }
  watch(saleTotalKey, () => scheduleSaleReview(), { immediate: true });
  /** O total que a tela de venda mostra: do servidor, ou o estado sem número. */
  const saleTotal = computed(() => saleTotalView({
    checkoutMode: checkoutMode.value,
    checkoutReview: review.value,
    checkoutReviewFailed: reviewFailed.value,
    saleReview: saleReview.value,
    saleReviewFailed: saleReviewFailed.value,
    paused: saleTotalPaused.value,
    hasItems: cart.items.length > 0,
  }));

  onScopeDispose(() => {
    stopPixPolling();
    stopBackgroundPix();
    stopDeliveryPolling();
    if (autoReviewTimer) clearTimeout(autoReviewTimer);
    autoReviewTimer = null;
    if (saleReviewTimer) clearTimeout(saleReviewTimer);
    saleReviewTimer = null;
    if (discountPreviewTimer) clearTimeout(discountPreviewTimer);
    discountPreviewTimer = null;
  });

  return {
    orderSetupPending,
    orderSetupIssue,
    completeOrderSetup,
    holdOrderSetup,
    setSalesMode,
    openNewOrder,
    releaseAbandonedTab,
    openNextSale,
    openNextFreeTab,
    // draft + flags
    cart,
    tabInput,
    busy,
    drawerLock,
    drawerOpening,
    saving,
    pixStatus,
    unsaved,
    tabConflict,
    reloadConflictingTab,
    firing,
    renamingTab,
    cancellingSale,
    cancelSaleReason,
    cancelSaleDialogOpen,
    cancelSaleError,
    lookupBusy,
    serverError,
    managerApprovalError,
    managerApproved,
    managerApprovedBy,
    managerCheckBusy,
    checkManagerApproval,
    gridProducts,
    customerFocusNonce,
    result,
    closeOutcomeUncertain,
    closeGuardPending,
    closeGuardNotice: computed(() => closeGuardNotice({
      blocked: closeOutcomeUncertain.value,
      inFlightHere: closeInFlight.value,
      pending: closeGuardPending.value,
      heldElsewhere: closeGuardHeldElsewhere.value,
      browserFailure: closeGuardFailureMessage.value,
      // "Confira no Gestor" sem link é menção, não ação: o aviso leva à fila.
      ordersUrl: ordersUrl.value,
      replayable: closeRecheckAvailable.value,
      chargeNotCreatedOrderRef: chargeNotCreatedOrderRef.value,
      notCreatedArtifact: notCreatedArtifact.value,
      committedSale: committedSale.value,
    })),
    payAnotherWay,
    payAnotherWayBusy,
    restoreUncertainClose,
    acknowledgeUncertainClose,
    recheckUncertainClose,
    closeRecheckBusy,
    closeRecheckApproval,
    closeRecheckApprovalError,
    dismissCloseRecheckApproval,
    pendingPixOrderRefs,
    reopenablePixOrderRefs: computed(() => pendingPixOrderRefs.value.filter((ref) => parkedPixResults.value.has(ref))),
    reopenPendingPix,
    restorePendingPix,
    checkoutMode,
    showTabs,
    moveDialogOpen,
    movePreparing,
    review,
    reviewFailed,
    reviewFailureReason,
    couponRefusal,
    applyCoupon,
    removeCoupon,
    totalStatus,
    saleReview,
    saleTotal,
    saleBlockedReason,
    saleTotalPaused,
    customerLookup,
    tabDialogOpen,
    tabDialogReason,
    selectedTenderIndex,
    // derived
    checkoutContract,
    canFireTab,
    canRenameTab,
    tabManipulation,
    canCancelRecentSale,
    saleCorrection,
    tabMaxLength,
    tabPlaceholder,
    tabDisallowedChars,
    tabZeroPadTo,
    tabDraftTargetStates,
    tabRequiredForCart,
    tabRequiredForSave,
    addressAutocomplete,
    totalDisplay,
    itemCount,
    hasOpenTab,
    inSaleView,
    hasDraftWithoutTab,
    canUseCart,
    paymentTotalQ,
    paymentRemainingQ,
    paymentChangeQ,
    paymentCovered,
    // entrega — o que o servidor respondeu, para a tela PERGUNTAR em vez de pedir
    deliveryFeeQ,
    deliveryFeeSource,
    deliveryFeeWaiver,
    deliveryFeeStatus,
    deliveryDistanceKm,
    deliverySlots,
    deliverySlotsPending,
    availablePaymentCollections,
    canonicalDeliverySlots,
    deliveryWindowLabel,
    deliveryDateEffective,
    scheduleToday,
    planBySku,
    scheduleAvailableDates,
    scheduleBottleneckName,
    scheduleReadyAt,
    scheduleFailed,
    scheduleMaxDate,
    refreshSchedule: fetchSchedule,
    selectedTenderMethod,
    splitCount,
    splitPaidCount,
    splitNextShareQ,
    splitNote,
    setSplitCount,
    tabDialogTitle,
    tabDialogDescription,
    sortedTabs,
    otherOpenTabs,
    suggestedNewTabRef,
    // commands / handlers
    goToTabs,
    addTender,
    removeTender,
    selectTender,
    tenderDigit,
    tenderComma,
    tenderBackspace,
    tenderClear,
    tenderAdd,
    tenderExact,
    productQty,
    weighedPrompt,
    addWeighedProduct,
    optionsPrompt,
    addOptionsProduct,
    cancelProductQuestion,
    lineQty,
    addProduct,
    setQty,
    addLineLike,
    cancelLinesInKitchen,
    restoreItem,
    setLineNotes,
    setLineDiscount,
    discountPreview,
    discountPreviewMs,
    previewLineDiscount,
    sanitizeTabRef,
    requestTabAssociation,
    openTab,
    openTabFromDialog,
    applySavedAddress,
    clearDeliveryAddress,
    restoreDeliveryAddress,
    canRestoreDeliveryAddress,
    chooseFulfillment,
    lookupCustomer,
    resolveCustomer,
    customerDecision,
    confirmCustomerDecision,
    cancelCustomerDecision,
    // As saídas que faltavam: a lista de candidatos, unificar os dois
    // cadastros, e liberar o contato preso num cadastro desativado.
    pickConflictCandidate,
    mergeConflictCustomers,
    customerMergeBusy,
    releaseConflictContact,
    customerReleaseBusy,
    customerSearchResults,
    customerSearchBusy,
    customerSearchError,
    customerResolvedNew,
    pendingCustomerPrefs,
    applyCustomerPreference,
    searchCustomers,
    selectCustomerResult,
    clearCustomer,
    applyCustomerFavorite,
    repeatCustomerLastOrder,
    saveTab,
    prepareCheckout,
    reviewCheckout,
    submitSale,
    offlineSalesOpen,
    dismissResult,
    markFiscalState,
    invoicePapersDue,
    resendingLink,
    sendPaymentNotice,
    resendPaymentLink,
    onExternalSaleCancelled,
    clearCurrentTab,
    loadPreparedTab,
    editIntent,
    openMoveDialog,
    submitMove,
    fireTab,
    unfireTab,
    confirmPixTenders,
    unfireSelected,
    resendLine,
    renameTab,
    openCancelSaleDialog,
    cancelRecentSale,
    cancelRecentSaleWithBadge,
  };
}
