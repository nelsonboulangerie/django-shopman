<script setup lang="ts">
import { tabTitleView } from "~/presentation/tabTitle";
import { toast } from "vue-sonner";

import type { OperatorHeaderAction } from "../../../operator-kit/app/presentation/pageHeader";
import { screenNoAction, type OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";

import type { ManagerApproval } from "~/composables/usePosCashSession";
import { resolveAffordance } from "~/presentation/actions";
import { openShiftGate, requiresOpenShiftForSale } from "~/presentation/cash";
import { stationReadinessAlert } from "~/presentation/stationReadiness";
import { staleShiftAlert } from "~/presentation/staleShift";
import { agentAdminHref, drawerBlindAlert, drawerLockAlert, drawerLockState } from "~/presentation/terminalHealth";
import { ORDER_EDIT_CUSTOMER_LOCKED, ORDER_EDIT_LINE_ADJUSTMENTS_BLOCKED, orderEditTitle } from "~/presentation/orderEdit";
import { addressDisplayLine, draftFromDeliveryState } from "~/presentation/address";
import { wantsNewOrder } from "~/presentation/orderSetup";
import { chosenSavedAddressValue } from "~/presentation/savedAddress";
import { redoTabLabel } from "~/presentation/preorderActions";
import type { PreorderRedoResponse } from "~/types/preorders";
import type { PosSettingsResponse } from "~/types/settings";
import { rollStyle } from "~/presentation/printGeometry";
import { reportPaperOutcome } from "~/composables/usePosDanfePrint";
import { firstFittingWindow, scheduleChipTone, scheduledNeedsCustomer, scheduleLabel, selectedWindowConflict } from "~/presentation/schedule";
import { enterAdvances, pendingPixBadge, type ReceiptPaperState, saleResultBarTitle } from "~/presentation/saleResult";
import { POS_SHORTCUT_GROUPS, POS_SHORTCUTS_DESCRIPTION } from "~/presentation/shortcuts";
import { globalKeysBlocked } from "~/utils/keyboardGuard";
import { kitchenBoundSkus, kitchenRoutedSkus } from "~/presentation/kitchen";
import { overPlanSummary } from "~/presentation/payment";
// Tela de VENDA — wires the read-side (usePosTerminal) and write-side (usePosSale)
// composables to the three core screens (PosTabBoard / PosProductGrid /
// PosPaymentWorkspace). O chrome comum (login, lock, offline) vive no shell
// (app.vue); a sessão de caixa (abrir/fechar/movimentos) vive na antesala
// (`/session`) — sem turno aberto, esta página manda o operador pra lá.

// O ao vivo discreto da barra de contexto: estado do push e hora da última leitura.
const liveStatus = usePosLiveStatus();
// O aviso da cozinha que o shell recebe pelo SSE: a comanda aberta relê o estado dela.
const kitchenSignal = usePosKitchenSignal();
// Tablet em pé e celular (v4 `pos-tablet.jpg`): a grade é a tela e a comanda vira a
// folha de baixo. Do desktop (1024px) para cima ela segue como coluna. A régua é a do
// kit (`useScreen`, segura para o SSR): até a hidratação, mesa; depois, a largura real.
const { belowLg: ticketAsSheet } = useScreen();
// A COLUNA DA COMANDA (dono, 10/10): largura ajustável pela alça do Nuxt UI, em rem.
// O mínimo é o menor em que a grade de ações e o Pagamento cabem sem cortar; o
// máximo deixa a área de produtos com espaço para a barra da venda em 1280.
const TICKET_MIN_REM = 22;
const TICKET_DEFAULT_REM = 25;
const TICKET_MAX_REM = 32;


const apiPath = useApiPath();
const action = usePosAction();
const runtimeConfig = useRuntimeConfig();
// The Django admin (login) lives on its own operator host (api.<zona>), a different
// subdomain from the POS — so the DANFE link must be ABSOLUTE to that host, not
// relative to the POS origin.
const djangoOrigin = computed(() => String(runtimeConfig.public.djangoBaseUrl || ""));
// Gestor de Pedidos (orders-nuxt) — destino do link pós-venda "Abrir o pedido no Gestor".
const ordersUrl = computed(() => String(runtimeConfig.public.ordersUrl || ""));
// Link de um app de operador para OUTRO: instalado, o destino tem janela
// própria. Quem decide `target`/`rel` é o kit — nunca um `_blank` escrito à mão.
const { attrsFor: crossAppAttrs } = useOperatorAppLink();
const requestHeaders = import.meta.server ? useRequestHeaders(["cookie"]) : undefined;

const { pos, tabs, actions, station, pending, refresh, refreshTabs } = await usePosTerminal();
// Sem caixa vinculado a este dispositivo, o total e a cobrança param no servidor: a
// tela diz na chegada, com a porta para vincular (o mesmo assistente do primeiro uso).
const stationSetupRequest = useStationSetupRequest();

// MODO EDIÇÃO (WP-E6): `/?edit=<ref>` abre esta mesma tela como o editor da
// encomenda — carrinho, grade, F7 e F8 —, com "Salvar alterações" no lugar do
// pagamento. Editar não mexe na gaveta: não pede turno aberto.
const editRef = String(useRoute().query.edit || "").trim();
// CANCELAR E REFAZER (WP-E6): `/?redo=<ref>` abre a venda na comanda comum
// "Refazer <ref>", que o detalhe da encomenda já montou no servidor depois do
// cancelamento. Sem caixa aberto a antesala manda abrir o caixa antes, como em
// qualquer venda — a comanda espera no quadro.
const redoRef = String(useRoute().query.redo || "").trim();
// NOVA ENCOMENDA: `/?new=order` (o botão da seção Encomendas) abre a próxima
// comanda livre já no modo Encomendas, com o assistente na primeira etapa que
// falta. A venda que estava em andamento continua na comanda dela, no quadro.
const newOrder = wantsNewOrder(useRoute().query);
const router = useRouter();

// ANTESALA (benchmark Odoo): sem turno aberto não há venda — o operador cai no
// lobby de sessão para abrir o caixa. O gate lê o contrato da Projection.
if (
  pos.value
  && !editRef
  && requiresOpenShiftForSale(pos.value.checkout?.capabilities?.cash_management)
  && !pos.value.has_open_cash_session
) {
  // `open=1`: quem veio vender cai direto no diálogo de abertura, com o
  // campo do fundo de troco focado — um toque a menos no começo do dia.
  // `next`: o que ele veio fazer (Nova encomenda, Refazer) espera do outro
  // lado; aberto o caixa, a antesala volta para cá com a mesma query.
  await navigateTo(openShiftGate(useRoute().fullPath), { replace: true });
}

// Identidade do operador — mesmo estado compartilhado do shell (useFetch deduplicado).
const OPERATOR_PERM = "cashman.operate_pos";
const { operator: activeOperator, locked } = useOperatorLock(OPERATOR_PERM);

function notifyCustomerLocked(reason: string) {
  toast.info(reason);
}

// Write-side of the open sale: cart draft + every session command.
const {
  cart,
  orderSetupPending,
  orderSetupIssue,
  completeOrderSetup,
  holdOrderSetup,
  setSalesMode,
  openNewOrder,
  releaseAbandonedTab,
  leaveForDeliveries,
  openNextSale,
  openNextFreeTab,
  itemCount,
  tabInput,
  busy,
  saving,
  unsaved,
  tabConflict,
  reloadConflictingTab,
  firing,
  cancellingSale,
  cancelSaleReason,
  cancelSaleDialogOpen,
  cancelSaleError,
  lookupBusy,
  managerApprovalError,
  managerApproved,
  managerApprovedBy,
  managerCheckBusy,
  checkManagerApproval,
  gridProducts,
  customerFocusNonce,
  result,
  closeGuardNotice,
  restoreUncertainClose,
  acknowledgeUncertainClose,
  recheckUncertainClose,
  payAnotherWay,
  payAnotherWayBusy,
  closeRecheckBusy,
  closeRecheckApproval,
  closeRecheckApprovalError,
  dismissCloseRecheckApproval,
  pendingPixOrderRefs,
  reopenablePixOrderRefs,
  reopenPendingPix,
  restorePendingPix,
  pixStatus,
  checkoutMode,
  moveDialogOpen,
  movePreparing,
  review,
  customerLookup,
  tabDialogOpen,
  selectedTenderIndex,
  checkoutContract,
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
  addressAutocomplete,
  hasOpenTab,
  inSaleView,
  hasDraftWithoutTab,
  canUseCart,
  paymentTotalQ,
  paymentRemainingQ,
  paymentChangeQ,
  paymentCovered,
  deliveryFeeQ,
  deliveryFeeSource,
  deliveryFeeWaiver,
  deliveryFeeStatus,
  deliveryDistanceKm,
  deliverySlots,
  deliverySlotsPending,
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
  refreshSchedule,
  splitCount,
  splitPaidCount,
  splitNote,
  setSplitCount,
  selectedTenderMethod,
  tabDialogTitle,
  tabDialogDescription,
  sortedTabs,
  otherOpenTabs,
  suggestedNewTabRef,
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
  lineQty,
  addProduct,
  weighedPrompt,
  addWeighedProduct,
  cancelWeighedPrompt,
  optionsPrompt,
  addOptionsProduct,
  cancelOptionsPrompt,
  setQty,
  addLineLike,
  cancelLinesInKitchen,
  restoreItem,
  setLineNotes,
  setLineDiscount,
  discountPreview,
  previewLineDiscount,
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
  prepareCheckout,
  reviewCheckout,
  reviewFailed,
  reviewFailureReason,
  couponRefusal,
  applyCoupon,
  removeCoupon,
  saleReview,
  saleTotal,
  saleBlockedReason,
  saleTotalPaused,
  submitSale,
  offlineSalesOpen,
  dismissResult,
  markFiscalState,
  invoicePapersDue,
  resendingLink,
  sendPaymentNotice,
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
  drawerLock,
  drawerOpening,
} = usePosSale({
  pos, tabs, actions, refresh, refreshTabs, action, apiPath, requestHeaders, ordersUrl, kitchenSignal,
  // Venda com a trava desligada vira fato e alerta (DEV-2026-1486); a sonda nasce abaixo.
  drawerLockStatus: () => currentDrawerLockState(),
  testDrawer: () => void testDrawerLock(),
});

// `/?tab=<ref>`: a pendência do fechamento abre a comanda aqui; a URL volta limpa.
const pendingTabRef = String(useRoute().query.tab || "").trim();
onMounted(() => {
  if (!pendingTabRef) return;
  void openTab(pendingTabRef);
  void router.replace({ query: { ...useRoute().query, tab: undefined } });
});

// ── Editar a encomenda (WP-E6) ────────────────────────────────────────────
const orderEdit = usePosOrderEdit();
const {
  editing,
  orderRef: editOrderRef,
  preview: editPreview,
  reviewOpen: editReviewOpen,
  busy: editBusy,
  error: editError,
  needsPaymentMethod: editNeedsMethod,
  deliveryPaymentMethod: editPaymentMethod,
  needsTaxId: editNeedsTaxId,
  deliveryTaxId: editTaxId,
  managerChallenge: editChallenge,
} = orderEdit;
const editManagerOpen = ref(false);
// A edição de encomenda tem a prévia própria (no "Salvar alterações"): a
// revisão de venda fica parada e o botão não mostra total.
watch(editing, (on) => { saleTotalPaused.value = on; }, { immediate: true });

async function startOrderEdit(ref: string) {
  const tab = await orderEdit.start(ref);
  if (!tab) {
    toast.error(editError.value);
    await navigateTo(`/preorders/${encodeURIComponent(ref)}`, { replace: true });
    return;
  }
  await loadPreparedTab(tab);
}

/** Abre a comanda do refazer (idempotente: o servidor retoma a mesma) e limpa a URL. */
async function openRedoTab(ref: string) {
  try {
    const response = await action.call<PreorderRedoResponse>(
      `/api/v1/backstage/pos/preorders/${encodeURIComponent(ref)}/redo-tab/`,
      { body: {} },
    );
    // Abrir a venda nova é INICIAR uma venda: a trava da gaveta vale aqui.
    await drawerLock.guard(() => loadPreparedTab(response.tab));
    await refresh();
  } catch (err) {
    toast.error(`${httpErrorMessage(err, "Não deu para abrir a venda nova.")} Busque a comanda "${redoTabLabel(ref)}" no quadro.`);
  } finally {
    // Recarregar a página não pode montar a venda de novo.
    void router.replace({ path: "/", query: {} });
  }
}

/** Abre a encomenda nova e limpa a URL (recarregar não abre outra comanda). Aberta,
 *  o foco vai à etapa da vez do assistente ("Identificar cliente"), sem F6 nem Tab
 *  (#2824): a confirmação não devolve o foco ao quadro, que sai da tela. */
async function startNewOrder() {
  try {
    if (await openNewOrder()) focusOrderEntry();
  } finally {
    void router.replace({ path: "/", query: {} });
  }
}

/** F4 / "Salvar alterações": a prévia do servidor, antes de gravar. */
function saveOrderEdit() {
  if (!editing.value || !cart.items.length) return;
  void orderEdit.review(editIntent());
}

async function confirmOrderEdit(managerApproval: ManagerApproval | null = null) {
  // Encomenda paga que fica mais barata: o PIN sobe antes da ida ao servidor.
  if (editPreview.value?.requires_manager_approval && !managerApproval) {
    editManagerOpen.value = true;
    return;
  }
  const response = await orderEdit.confirm(editIntent(), managerApproval);
  if (!response) {
    editManagerOpen.value = Boolean(editChallenge.value);
    return;
  }
  editManagerOpen.value = false;
  const ref = editOrderRef.value;
  toast.success(response.changed ? `Encomenda ${ref} atualizada. O cliente foi avisado.` : "Nada mudou na encomenda.");
  await leaveOrderEdit(ref);
}

async function leaveOrderEdit(ref: string) {
  // A comanda virtual some; o pedido fica como o servidor gravou (ou como
  // estava, no descarte).
  await clearCurrentTab();
  orderEdit.reset();
  // Troca a edição pelo detalhe no histórico (a ida também trocou): ver `editOrder`.
  await navigateTo(`/preorders/${encodeURIComponent(ref)}`, { replace: true });
}

function discardOrderEdit() {
  void leaveOrderEdit(editOrderRef.value);
}

function clearOrDiscard() {
  if (editing.value) discardOrderEdit();
  else void clearCurrentTab();
}

const confirmCounterMode = ref(false);
// A TRAVA CONTRA COBRANÇA DUPLICADA no cabeçalho: o aviso (`alerts`) leva UMA ação,
// e ela abre a caixa com as três saídas (conferir Últimas vendas, procurar no Gestor,
// liberar a tentativa depois de conferir). Sem nada além de Últimas vendas para fazer
// (outra aba cobrando), a ação do aviso é ela mesma, sem caixa no meio.
const uncertainCloseRecoveryOpen = ref(false);
const uncertainCloseReviewed = ref(false);
const uncertainCloseRecoveryBusy = ref(false);
function openUncertainCloseRecovery() {
  uncertainCloseReviewed.value = false;
  uncertainCloseRecoveryOpen.value = true;
}
function checkRecentSalesFromGuard() {
  uncertainCloseRecoveryOpen.value = false;
  recentSalesOpen.value = true;
}
watch(closeGuardNotice, (notice) => {
  if (!notice) uncertainCloseRecoveryOpen.value = false;
});
// "Conferir agora": reenvia a mesma venda com a mesma chave. Resolveu, o aviso some
// sozinho; não resolveu, abre a caixa com a conferência manual.
async function recheckFromGuard() {
  const outcome = await recheckUncertainClose();
  if (outcome === "unknown") openUncertainCloseRecovery();
  // "approval": a venda pedia gerente e o PIN não ficou guardado (WP-E1). O
  // diálogo dele abre sozinho (`closeRecheckApproval`), com o valor da venda.
  if (outcome === "approval") uncertainCloseRecoveryOpen.value = false;
}
// PIN ou crachá (#2691): o mesmo carimbo, pela porta que o gerente usar.
async function recheckWithManager(approval: ManagerApproval) {
  const outcome = await recheckUncertainClose(approval);
  if (outcome === "resolved") dismissCloseRecheckApproval();
  if (outcome === "unknown") {
    dismissCloseRecheckApproval();
    openUncertainCloseRecovery();
  }
}
async function confirmUncertainCloseRecovery() {
  if (!uncertainCloseReviewed.value || uncertainCloseRecoveryBusy.value) return;
  uncertainCloseRecoveryBusy.value = true;
  try {
    if (await acknowledgeUncertainClose()) uncertainCloseRecoveryOpen.value = false;
    else uncertainCloseReviewed.value = false;
  } finally {
    uncertainCloseRecoveryBusy.value = false;
  }
}
function requestSalesMode(mode: "counter" | "order") {
  if (mode === (cart.salesMode || "counter")) return;
  if (editing.value) {
    toast.info("Na edição, a encomenda continua encomenda. Para vender no balcão, descarte as alterações.");
    return;
  }
  if (mode === "counter") { confirmCounterMode.value = true; return; }
  void setSalesMode(mode);
}
function convertToCounter() {
  confirmCounterMode.value = false;
  void setSalesMode("counter");
}

// Tela do cliente (segundo monitor): fontes lidas por getter; publicação e
// transformação vivem inteiras no <PosDisplayPublisher> (renderless). O troco
// congelado já viaja dentro do `result` (`changeQ`).
const displaySources = { pos: () => pos.value, items: () => cart.items, review: () => (checkoutMode.value ? review.value : saleReview.value), result: () => result.value, pixStatus: () => pixStatus.value, checkoutMode: () => checkoutMode.value };

// Auto-lock ciente do pagamento: o shell (app.vue) lê este sinal e ADIA o lock
// de ociosidade enquanto o checkout está aberto ou um PIX segue aguardando —
// travar no meio do pagamento derrubava o operador com o cliente na frente.
const paymentHold = useState("pos-payment-hold", () => false);
const pixBadge = computed(() => pendingPixBadge(pendingPixOrderRefs.value));
watchEffect(() => {
  paymentHold.value = checkoutMode.value || pixStatus.value === "polling";
});
onBeforeUnmount(() => {
  paymentHold.value = false;
  // A comanda nova que ficou sem item libera ao sair (PDV2-13).
  void releaseAbandonedTab();
});

// RECARREGAR SOZINHO para entrar na versão nova é uma pergunta mais larga do que
// travar a tela: o auto-lock só adia por pagamento em curso, mas um reload apaga
// qualquer rascunho. O PDV declara aqui, pelo nome, tudo que ele tem na mão — e o
// `usePwaAutoUpdate` do kit não aplica nada enquanto uma dessas razões estiver de
// pé. Balcão vazio (carrinho limpo, sem comanda, sem resultado na tela) é o único
// momento em que a troca é invisível para quem opera.
const { hold: holdReload } = useOperatorReloadHold();
watchEffect(() => {
  holdReload("sale_open", cart.items.length > 0 || unsaved.value);
  holdReload("tab_open", Boolean(cart.tabRef));
  holdReload("payment_open", checkoutMode.value || pixStatus.value === "polling");
  holdReload("sale_result", Boolean(result.value));
  holdReload("writing", busy.value || saving.value || firing.value || cancellingSale.value);
});
onBeforeUnmount(() => {
  for (const reason of ["sale_open", "tab_open", "payment_open", "sale_result", "writing"]) {
    holdReload(reason, false);
  }
});

// Kitchen handoff affordances (spec §2.5): the fire/unfire CTAs come from the
// Projection's Actions (label + enabled), never invented in the screen.
// Na edição de encomenda não há cozinha a disparar: o pedido já existe e a
// cozinha acompanha a edição pelo servidor.
const fireAction = computed(() => resolveAffordance(editing.value ? [] : actions.value, "fire_tab"));
const unfireAction = computed(() => resolveAffordance(actions.value, "unfire_tab"));

// Top context bar title (unified layout language, Arc 5): one band names the
// current work-area screen across Board / Sale / Payment.
const screenTitle = computed(() => {
  // A barra do topo não pode discordar da tela (cobrança recusada, Pix
  // pendente ou vencido): ela é a periferia da visão do operador, e deriva do
  // mesmo título da tela de resultado (`saleResultBarTitle`).
  if (result.value) return saleResultBarTitle(result.value.salesMode, result.value.payment, pixStatus.value, result.value.saleCancelled);
  if (checkoutMode.value) return cart.tabDisplay ? `Pagamento · #${cart.tabDisplay}` : "Pagamento";
  if (editing.value) return orderEditTitle(editOrderRef.value);
  if (inSaleView.value) return cart.tabDisplay || "Venda";
  return "Comandas";
});

// Últimas vendas: a nota autoriza DEPOIS da tela de confirmação passar; o
// painel é onde imprimir/reenviar/reprocessar moram, a qualquer hora do turno.
const recentSalesOpen = ref(false);

// Impressão pós-venda: o agente do balcão é o caminho primário (ESC/POS que o
// SERVIDOR compôs, na bobina), tanto para o recibo quanto para a DANFE — o
// mesmo transporte e leiaute das Últimas vendas, para o papel sair igual não
// importa de onde se imprime.
const agent = useCounterAgent(pos);
// A trava da gaveta DESLIGADA fala aqui, no cabeçalho da venda (DEV-2026-1483):
// a sonda do agente diz se a estação mediu a gaveta, e o aviso liga a trava num toque.
const { probe: agentProbe, check: recheckAgent } = useAgentHealth(pos);
const drawerCalibration = useDrawerCalibration({
  calibrate: agent.calibrate,
  openDrawer: async () => ({
    ok: await drawerOpening.open({ purpose: "no_sale", reason: "Medição da trava da gaveta" }),
    reason: drawerOpening.message.value,
  }),
  onArmed: () => void recheckAgent(),
});
// "Testar a gaveta": abre pelo sistema (entra no livro), e a prova pelo pulso confere o sensor.
async function testDrawerLock() {
  if (await drawerOpening.open({ purpose: "no_sale", reason: "Teste da trava da gaveta" })) return;
  toast.error(drawerOpening.message.value || "A gaveta não abriu. Chame o gerente.", { action: { label: "Tentar de novo", onClick: () => void testDrawerLock() } });
}
function currentDrawerLockState() {
  return drawerLockState(agentProbe.value, agent.canKick.value, pos.value?.agent_build || "");
}
// Onde baixar o agente novo, quando o do balcão está desatualizado (DEV-2026-1486).
const agentUpdateHref = computed(() => agentAdminHref(
  String(runtimeConfig.public.adminBaseUrl || ""),
  pos.value?.terminal_ref || "",
  Boolean(pos.value?.danfe_screen_allowed),
));
const printingReceipt = ref(false);
const printingDanfe = ref(false);
const { printOne: printOrderTicket, printingRef: printingOrderRef } = usePosOrderTickets(pos);

async function fetchPrintable(orderRef: string, endpoint: "receipt-escpos") {
  return await $fetch<{ payload_b64: string; title: string }>(
    apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(orderRef)}/${endpoint}/`),
    // POST: compor é emitir a via, e o servidor carimba a primeira.
    { method: "POST", credentials: "include" },
  );
}

// Onde está a Via Recibo de cada pedido: "impresso" só com o papel confirmado; sem
// confirmação, a linha da tela do pedido diz o gesto, com Imprimir de novo (#5638).
const receiptPapers = reactive<Record<string, ReceiptPaperState | null>>({});
const receiptPaper = computed(() => (result.value ? receiptPapers[result.value.orderRef] ?? null : null));

// Recibo da venda: agente primeiro; sem agente (ou com ele caído), o caminho é
// o D3 de sempre — window.print sobre o #pos-print-area — só que AVISADO. O
// fallback silencioso fazia o operador achar que a bobina imprimiu.
async function printReceipt() {
  if (!import.meta.client || !result.value) return;
  if (agent.canPrint.value) {
    printingReceipt.value = true;
    const orderRef = result.value.orderRef;
    try {
      const receipt = await fetchPrintable(orderRef, "receipt-escpos");
      const outcome = await agent.print(receipt.payload_b64, receipt.title);
      void reportPaperOutcome(apiPath, orderRef, "receipt", outcome);
      if (outcome.status === "printed") {
        receiptPapers[orderRef] = { confirmed: Boolean(outcome.confirmed) };
        return;
      }
      receiptPapers[orderRef] = null;
      // A causa do kit já termina em ponto ("…chame o gerente."): sem o ponto dobrado.
      const reason = (outcome.detail || "sem detalhe").replace(/[.!?]$/, "");
      toast.warning(`A impressora do balcão não respondeu: ${reason}. O recibo saiu pelo diálogo do navegador.`);
    } catch (error) {
      receiptPapers[orderRef] = null;
      toast.warning(`${httpErrorMessage(error, "O recibo para a bobina não ficou pronto.")} O recibo saiu pelo diálogo do navegador.`);
    } finally {
      printingReceipt.value = false;
    }
  }
  window.print();
}

// A DANFE na bobina: o MESMO caminho da encomenda entregue no balcão
// (`usePosDanfePrint`). A nota aberta na tela (host do Django) é a porta
// secundária: link só para quem o servidor diz que entra.
// O aviso do papel num lugar só: com a tela de resultado do pedido à vista, a linha;
// fora dela, o aviso. Saiu da tela com a falha sem ação: a falha vira o aviso sem prazo.
const danfePrint = usePosDanfePrint(pos, agent, { lineShows: (orderRef) => result.value?.orderRef === orderRef });
watch(
  () => result.value?.orderRef ?? "",
  (_shown, left) => {
    if (left) danfePrint.leftScreen(left);
  },
);
const danfeScreenUrl = danfePrint.screenUrl;
/** Onde está a DANFE da venda que a tela de resultado mostra. */
const danfePaper = computed(() => (result.value ? danfePrint.papers[result.value.orderRef] ?? null : null));

// IMPRESSÃO AUTOMÁTICA — o switch "Imprimir nota?" promete bobina sem clique, e
// esta é a parte que cumpre. Quem decide QUANDO a nota é devida é a venda
// (`invoicePapersDue`, um caminho só para todo fechamento, inclusive o Pix que
// confirma com a tela já fechada); aqui só se entrega cada pedido, uma vez, à
// espera da autorização (`usePosDanfePrint`, uma por pedido, que sobrevive à
// saída da tela de resultado). A espera nunca começa no `awaiting_payment`:
// insistir no 409 durante a espera do Pix esgotava as tentativas e mentia.
let papersHandedOver = 0;
watch(
  invoicePapersDue,
  (due) => {
    for (const orderRef of due.slice(papersHandedOver)) {
      void danfePrint.printWhenAuthorized(orderRef, { onAuthorized: () => markFiscalState(orderRef, "authorized") });
    }
    papersHandedOver = due.length;
  },
  { immediate: true },
);
onBeforeUnmount(danfePrint.stop);

async function printDanfe() {
  if (!import.meta.client || !result.value) return;
  const orderRef = result.value.orderRef;
  printingDanfe.value = true;
  try {
    // O mesmo fim da impressão automática: estado, relato e aviso com Imprimir de novo.
    await danfePrint.printNow(orderRef, { onAuthorized: () => markFiscalState(orderRef, "authorized") });
  } finally {
    printingDanfe.value = false;
  }
}

// Geometria do rolo: o terminal declara, o `@page` obedece. Vai no `<html>`
// porque as custom properties do print CSS moram no `:root` — e fica aqui, na
// tela que imprime, e não no shell, para a var existir exatamente onde o recibo
// existe. Terminal que não declara devolve "", e aí o default de 80mm do CSS
// manda (o default tem um dono só, que é o CSS).
useHead({ htmlAttrs: { style: computed(() => rollStyle(pos.value)) } });

// Keyboard and scanner (spec: F2 tab board, F3 product search, F4 checkout/review,
// F6 customer modal, Enter validates a covered checkout, Escape backs out of
// checkout, "/" focuses product search when not editing, "?" opens the help).
const tabBoardRef = ref<{ focus: () => void } | null>(null);
const productGridRef = ref<{ focusSearch: (seed?: string) => void } | null>(null);
const orderEntryRef = ref<{ focusCurrent: () => void; scheduleConfirmed: () => void; openCustomer: () => void } | null>(null);
function focusOrderEntry() {
  if (orderSetupPending.value) void nextTick(() => orderEntryRef.value?.focusCurrent());
}
const tabHeaderRef = ref<{ openCustomer: (seed?: string) => void; askRelease: () => void } | null>(null);
// QUEM IDENTIFICA O CLIENTE é quem é dono da pergunta na tela: no checkout, a tela de
// pagamento; na encomenda por combinar, o cartão do assistente (#2578: a busca sem
// moldura, nenhum diálogo por cima dele); fora disso, o diálogo do cabeçalho.
function openCustomerHere(seed?: string) {
  if (checkoutMode.value) paymentWorkspaceRef.value?.openCustomer();
  else if (orderSetupPending.value && !editing.value) orderEntryRef.value?.openCustomer();
  else tabHeaderRef.value?.openCustomer(seed);
}

// O Recebimento agora é perguntado na TELA DE VENDA (chip da barra e abertura da
// comanda), não só no checkout. O estado mora aqui porque as duas superfícies
// abrem a MESMA caixa — o checkout tem o seu próprio, para o F8 continuar
// funcionando lá dentro sem passar por cima desta.
const fulfillmentSheetOpen = ref(false);
// QUANDO — segunda caixa da barra, irmã de Cliente e Recebimento. Vive na tela
// de venda porque agendar acontece na ABERTURA do atendimento (o operador está no
// telefone), não no fim. O checkout abre a MESMA caixa.
const scheduleSheetOpen = ref(false);
// O "Quando" tem o seu próprio Confirmar: fechado, o assistente não pede outro
// Continuar na etapa da data (`scheduleConfirmed`). Ele pode ter sido aberto de
// dentro do Recebimento, e por isso a lembrança dura até os dois fecharem.
let scheduleSheetWasUsed = false;
watch([fulfillmentSheetOpen, scheduleSheetOpen], ([fulfillment, schedule]) => {
  if (schedule) scheduleSheetWasUsed = true;
  if (fulfillment || schedule) return;
  if (scheduleSheetWasUsed) orderEntryRef.value?.scheduleConfirmed();
  scheduleSheetWasUsed = false;
  focusOrderEntry();
});

// O chip da barra abre a caixa de quem é dono dela na tela atual: no checkout, a
// da tela de pagamento (mesmo componente, outro estado) — assim F8 e o chip
// nunca abrem duas caixas diferentes.
// NO BALCÃO o "Agora F7" é a porta para a encomenda: agendar É encomenda, então o
// gesto troca o modo e abre a mesma pergunta já no modo certo. Se a troca for
// recusada (edição de encomenda), nada abre. O recebimento do balcão são dois chips,
// "Consumir aqui" e "Para levar" (#3193, opção A do dono), e o F8 troca entre eles:
// a encomenda fica no seletor de modo.
// "vai à cozinha" na linha nova (v4): para onde o roteamento real mandaria cada
// produto (`kitchen_station` do catálogo, `services/kds.kitchen_routes_for_skus`).
// Na comanda, o "Enviar" manda TUDO que tem estação (`fire_lines` sem `prep_only`),
// então a linha e o Envio Auto/Manual leem o mapa inteiro.
const kitchenStations = computed<Record<string, string>>(() => kitchenRoutedSkus(pos.value?.products || []));
// Ao FINALIZAR é outra conta: na venda de balcão que o cliente leva agora, só o feito
// na hora vai; o pão de vitrine já está na mão dele (beta 05/11, PDV-09). É a régua
// de `order_helpers.is_counter_takeaway` (balcão e retirada).
const checkoutKitchenStations = computed<Record<string, string>>(() =>
  kitchenBoundSkus(pos.value?.products || [], {
    counter: (cart.salesMode || "counter") === "counter" && cart.fulfillmentType !== "delivery",
  }),
);
// Pix e Maquininha direto na folha (v4 tablet b): os meios que o PDV já tem,
// lidos da projeção; um meio que o canal não oferece não aparece.
const quickPayments = computed(() => {
  const methods = pos.value?.payment_methods || [];
  const out: Array<{ ref: string; label: string; icon: string; hint?: string; secondary?: boolean }> = [];
  if (methods.some((m) => m.ref === "pix")) out.push({ ref: "pix", label: "Pix", icon: "lucide:qr-code" });
  const card = methods.find((m) => m.ref === "credit") || methods.find((m) => m.ref === "card") || methods.find((m) => m.ref === "debit");
  if (card) out.push({ ref: card.ref, label: "Maquininha", icon: "lucide:credit-card" });
  // V6-CAIXA: o dinheiro recebido na mesa. A venda fecha aqui e vira o cartão
  // "Abrir gaveta do Balcão" (useDrawerOpening, pulso pelo relay); a gaveta nunca
  // abre sozinha longe do Balcão.
  if (methods.some((m) => m.ref === "cash")) {
    out.push({ ref: "cash", label: "Dinheiro", icon: "lucide:banknote", hint: "abre a gaveta do Balcão", secondary: true });
  }
  return out;
});
// Pagar pela folha: abre o Pagamento já com o meio escolhido lançado (a mesma
// tecla do checkout, `pressMethodKey`), sem o operador escolher de novo.
const QUICK_PAYMENT_KEYS: Record<string, string> = { pix: "P", credit: "C", card: "C", debit: "D", cash: "R" };
async function payOnSheet(method: string) {
  await prepareCheckout();
  if (!checkoutMode.value) return;
  await nextTick();
  const letter = QUICK_PAYMENT_KEYS[method];
  if (letter) paymentWorkspaceRef.value?.pressMethodKey(letter);
}
// ENVIO AUTOMÁTICO (opcional por estação, desligado por padrão; dono, plano §13
// item 3): a linha nova de uma estação com o interruptor ligado vai sozinha quando
// o operador sai da comanda ou ela fica parada. Nunca no meio do lançamento, nunca
// na encomenda (que espera a data) e nunca na edição.
const AUTO_FIRE_IDLE_MS = 90_000;
const autoFireSkus = computed(() => new Set((pos.value?.products || []).filter((p) => p.kitchen_auto_fire).map((p) => p.sku)));
const autoFireOn = computed(() => cart.items.some((item) => autoFireSkus.value.has(item.sku)));
async function autoFireLeftovers() {
  if (!hasOpenTab.value || editing.value || cart.salesMode === "order" || firing.value) return;
  if (!fireAction.value.present || !fireAction.value.enabled) return;
  const unfired = cart.items.filter((item) => !item.fired);
  const auto = unfired.filter((item) => autoFireSkus.value.has(item.sku)).map((item) => item.line_id);
  if (!auto.length) return;
  // Tudo o que falta é automático: o envio de sempre (grava e manda o delta).
  // Senão, só as linhas automáticas; as outras esperam o "Enviar à cozinha".
  await fireTab(auto.length === unfired.length ? undefined : auto);
}
// ENVIO: AUTO · MANUAL na comanda (dono, 13/10/2026): o controle do cabeçalho grava o
// mesmo interruptor de Ajustes › Envio à cozinha, nas estações desta comanda (a
// leitura dos Ajustes dá o `ref` de cada uma pelo nome), e relê o catálogo para a coluna
// e o relógio do envio automático acompanharem.
const autoFireBusy = ref(false);
async function changeAutoFire(on: boolean) {
  const names = new Set(cart.items.map((item) => kitchenStations.value[item.sku]).filter(Boolean));
  if (!names.size || autoFireBusy.value) return;
  autoFireBusy.value = true;
  try {
    const current = await action.call<PosSettingsResponse>("/api/v1/backstage/pos/settings/", { method: "GET" });
    const stations = current.kitchen_stations.filter((station) => names.has(station.name) && station.auto_fire !== on);
    for (const station of stations) {
      await action.call("/api/v1/backstage/pos/settings/", { body: { section: "kitchen_station", station_ref: station.ref, auto_fire: on } });
    }
    await refresh();
    const label = [...names].join(" e ");
    toast.success(on ? `${label}: Envio Auto.` : `${label}: Envio Manual.`);
  } catch (err) {
    toast.error(httpErrorMessage(err, "Não deu para mudar o envio. Tente de novo ou use Ajustes › Envio à cozinha."));
  } finally {
    autoFireBusy.value = false;
  }
}
let autoFireTimer: ReturnType<typeof setTimeout> | null = null;
// A coluna segura o relógio enquanto há rascunho aberto (desconto, observação) ou
// linhas marcadas: a linha não vai à cozinha no meio da observação sendo escrita.
const autoFireHeld = ref(false);
const autoFireSkuList = computed(() => [...autoFireSkus.value]);
watch(
  () => [cart.tabSessionKey, cart.items.map((item) => `${item.line_id}:${item.qty}:${item.fired ? 1 : 0}`).join("|"), autoFireHeld.value],
  () => {
    if (autoFireTimer) clearTimeout(autoFireTimer);
    autoFireTimer = null;
    if (!autoFireSkus.value.size || !inSaleView.value || autoFireHeld.value) return;
    autoFireTimer = setTimeout(() => { void autoFireLeftovers(); }, AUTO_FIRE_IDLE_MS);
  },
);
watch(inSaleView, (now, was) => {
  if (was && !now) void autoFireLeftovers();
});
onBeforeUnmount(() => { if (autoFireTimer) clearTimeout(autoFireTimer); });
function leaveCounterThen(next: () => void) {
  requestSalesMode("order");
  if (cart.salesMode === "order") next();
}
// NA ENCOMENDA AINDA POR COMBINAR, o chip respeita o funil (cliente, para quando,
// recebimento): quem pede o Recebimento sem cliente cai no cliente, e sem data
// cai no "Quando", que vem antes (decisão do dono, 19/11/2026, #2754).
function toggleCounterService() {
  cart.counterService = cart.counterService === "to_go" ? "here" : "to_go";
}
function openFulfillmentHere() {
  if (cart.salesMode === "counter") { toggleCounterService(); return; }
  if (orderSetupPending.value && orderSetupIssue.value === "customer") {
    openCustomerHere();
    return;
  }
  if (orderSetupPending.value && orderSetupIssue.value === "schedule") {
    openScheduleHere();
    return;
  }
  if (checkoutMode.value) paymentWorkspaceRef.value?.openFulfillment();
  else fulfillmentSheetOpen.value = true;
}
// ENTREGA identifica o cliente. Num pedido que sai da loja o telefone é praxe —
// é por ele que se liga quando o entregador não acha o portão —, e a faixa de
// preço do cadastro precisa valer ANTES de o primeiro item ser lançado, não
// depois. Só é oferecido: fechar o diálogo segue sendo uma resposta.
watch(fulfillmentSheetOpen, (open, wasOpen) => {
  if (open || !wasOpen) return;
  if (cart.fulfillmentType !== "delivery") return;
  if (cart.customerRef || cart.customerName.trim() || cart.customerPhone.trim()) return;
  void nextTick(() => openCustomerHere());
});
// AGENDADO também identifica o cliente — o servidor recusa encomenda anônima
// (é o contato se algo mudar até a data), então a pergunta vem já na agenda,
// não como surpresa no Validar. Mesmo desenho do irmão acima: só oferecido.
watch(scheduleSheetOpen, (open, wasOpen) => {
  if (open || !wasOpen) return;
  if (!customerRequiredForSchedule.value) return;
  if (cart.customerRef || cart.customerName.trim() || cart.customerPhone.trim()) return;
  void nextTick(() => openCustomerHere());
});
// O servidor recusou pedindo o CLIENTE (`focus: "customer"`): abre a
// identificação de quem é dona dela na tela atual — motivo sem caminho de um
// toque é beco sem saída (mesmo desvio de `openFulfillmentHere`).
watch(customerFocusNonce, () => {
  void nextTick(() => openCustomerHere());
});

// O chip da barra abre a caixa de quem é DONO dela na tela atual — no checkout, a
// da tela de pagamento. As duas estão montadas ao mesmo tempo; sem este desvio,
// o chip abriria a da tela de venda por cima do pagamento, e o "Quando" dentro do
// Recebimento abriria a outra. Duas caixas para a mesma pergunta na mesma tela é
// exatamente o que a barra de contexto veio desfazer (mesmo desvio de
// `openFulfillmentHere`).
function openScheduleHere() {
  if (cart.salesMode === "counter") { leaveCounterThen(openScheduleHere); return; }
  if (orderSetupPending.value && orderSetupIssue.value === "customer") {
    openCustomerHere();
    return;
  }
  // A grade do dia só é buscada quando alguém vai agendar de fato — a venda
  // dominante do balcão é para agora e não paga por essa pergunta.
  void refreshSchedule();
  if (checkoutMode.value) paymentWorkspaceRef.value?.openSchedule();
  else scheduleSheetOpen.value = true;
}
// O ASSISTENTE DA ENCOMENDA pergunta no próprio cartão (P2-8): o dia e o horário
// são o mesmo `PosSchedulePicker` do diálogo "Quando", com a mesma resposta da
// agenda, e retirada ou entrega é um toque na etapa (`chooseFulfillment`). Na
// entrega, o endereço padrão do cliente já vem marcado na lista da etapa do
// endereço; o endereço novo é o formulário de entrega no próprio cartão (#2578).
const deliveryAddressState = computed(() => ({
  route: cart.deliveryAddress,
  streetNumber: cart.deliveryStreetNumber,
  neighborhood: cart.deliveryNeighborhood,
  complement: cart.deliveryComplement,
  instructions: cart.deliveryInstructions,
  structured: cart.deliveryAddressStructured,
}));
const savedAddresses = computed(() => customerLookup.value?.saved_addresses || []);
/** Qual endereço do cadastro é o desta entrega ("" quando nenhum). */
const chosenSavedAddress = computed(() => chosenSavedAddressValue(savedAddresses.value, deliveryAddressState.value));
/** O endereço desta entrega numa linha ("" enquanto não há). */
const deliveryAddressSummary = computed(() =>
  (cart.deliveryAddress.trim() ? addressDisplayLine(draftFromDeliveryState(deliveryAddressState.value)) : ""));
// Tirar e devolver o endereço NO ASSISTENTE: o botão tocado some com o gesto, e o
// foco segue para a etapa (a lista de endereços, ou a busca do endereço novo).
function clearAddressInOrderEntry() {
  clearDeliveryAddress();
  focusOrderEntry();
}
function restoreAddressInOrderEntry() {
  restoreDeliveryAddress();
  focusOrderEntry();
}
const orderEntrySchedule = computed(() => ({
  today: scheduleToday.value,
  availableDates: scheduleAvailableDates.value,
  maxDate: scheduleMaxDate.value,
  windows: deliverySlots.value,
  bottleneckName: scheduleBottleneckName.value,
  readyAt: scheduleReadyAt.value,
  pending: deliverySlotsPending.value,
  failed: scheduleFailed.value,
}));
// O rótulo do terceiro chip. "Para hoje" é o padrão e é uma AFIRMAÇÃO, não um
// campo vazio: a esmagadora maioria das vendas é para agora, e a barra não pode
// parecer que falta preencher alguma coisa.
const scheduleChipLabel = computed(() => scheduleLabel(
  cart.deliveryDate,
  deliveryWindowLabel.value,
  scheduleToday.value,
));
const scheduleChipActive = computed(() => Boolean(cart.deliveryDate || cart.deliveryTimeSlot));
// ENCOMENDA ANÔNIMA — o servidor recusa (`customer_required_for_scheduled`), e o
// checkout trava o Validar por isso. A barra é quem tem o botão que resolve, e
// portanto é ela que chama: o chip pulsa. A REGRA é a mesma do bloqueio do CTA
// porque as duas chamam a mesma função — um dono só, em `presentation/schedule`.
const customerRequiredForSchedule = computed(() => scheduledNeedsCustomer({
  deliveryDate: cart.deliveryDate,
  deliveryTimeSlot: cart.deliveryTimeSlot,
  fulfillmentType: cart.fulfillmentType,
  today: scheduleToday.value,
  customerName: cart.customerName,
  customerPhone: cart.customerPhone,
  customerRef: cart.customerRef,
}));
// A escolha que virou impossível SOZINHA (o operador marcou 09:00 e só depois
// lançou a baguete). O chip é onde ele olha de relance; sem isto ele só
// descobria num 422 seco no Finalizar, com o cliente já tendo ouvido o horário.
const scheduleChipConflict = computed(
  () => scheduleChipTone(deliverySlots.value, cart.deliveryTimeSlot) === "conflict",
);
const scheduleConflictReason = computed(
  () => selectedWindowConflict(deliverySlots.value, cart.deliveryTimeSlot),
);

// O rótulo do chip: com entrega, o BAIRRO diz mais que a palavra "entrega" — é o
// que o operador confere de relance quando o cliente muda de ideia no meio.
const fulfillmentChipLabel = computed(() => {
  if (!cart.fulfillmentConfirmed) return "Entrega ou retirada?";
  const base = pos.value?.fulfillment_options.find((o) => o.ref === cart.fulfillmentType)?.label
    || (cart.fulfillmentType === "delivery" ? "Entrega" : "Retirada");
  if (cart.fulfillmentType !== "delivery") return base;
  const bairro = cart.deliveryNeighborhood.trim() || cart.deliveryAddressStructured?.neighborhood?.trim() || "";
  return bairro ? `${base} · ${bairro}` : base;
});

// A BARRA DO TOPO da venda é a da suíte (`OperatorPageHeader`, fase 2): o título da
// tela, o ao vivo e os estados da venda na segunda linha, e as ações como dados no ⋯
// "Mais ações" (no celular, Últimas vendas ganha a vaga de ícone). A barra da venda
// (cliente F6, quando F7, recebimento F8) é a carta branca do PDV: ocupa o lugar da
// toolbar enquanto a comanda está aberta (`#below`).
const saleHeaderTitle = computed(() => (inSaleView.value && !checkoutMode.value && !editing.value && !result.value ? "Venda" : screenTitle.value));
const saleOpen = computed(() => inSaleView.value && !checkoutMode.value && !result.value);
const headerActions = computed<OperatorHeaderAction[]>(() => {
  const list: OperatorHeaderAction[] = [];
  if (saleOpen.value && hasOpenTab.value) {
    if (!editing.value) {
      const toOrder = (cart.salesMode || "counter") === "counter";
      list.push({
        label: toOrder ? "Mudar para encomenda" : "Mudar para balcão",
        icon: toOrder ? "i-lucide-calendar-clock" : "i-lucide-store",
        disabled: busy.value,
        onSelect: () => requestSalesMode(toOrder ? "order" : "counter"),
      });
    }
    // Na ordem da barra e das teclas: quando (F7), depois recebimento (F8).
    list.push(
      {
        label: cart.salesMode === "order" ? `Quando: ${scheduleChipLabel.value}` : "Agendar (vira encomenda)",
        icon: "i-lucide-clock",
        kbds: ["F7"],
        onSelect: () => openScheduleHere(),
      },
      cart.salesMode === "order"
        ? {
            label: `Recebimento: ${fulfillmentChipLabel.value}`,
            icon: "i-lucide-store",
            kbds: ["F8"],
            onSelect: () => openFulfillmentHere(),
          }
        : {
            // O balcão troca entre os dois (#3193): o item diz para onde vai.
            label: cart.counterService === "to_go" ? "Cliente vai consumir aqui" : "Cliente vai levar",
            icon: cart.counterService === "to_go" ? "i-lucide-utensils" : "i-lucide-shopping-bag",
            kbds: ["F8"],
            onSelect: () => toggleCounterService(),
          },
    );
  }
  list.push({ label: "Últimas vendas", icon: "i-lucide-history", priority: 1, onSelect: () => { recentSalesOpen.value = true; } });
  list.push({ label: "Atualizar", icon: "i-lucide-refresh-cw", disabled: pending.value, onSelect: () => void refresh() });
  // "Liberar comanda" mora no "Comanda ⋯" do cabeçalho da coluna (uma porta por gesto).
  return list;
});
// A linha do chão no celular: as MESMAS ações do ⋯ do cabeçalho, no ⋮ dela.
const compactOptions = computed(() => headerActions.value.map(({ priority: _p, ...action }) => action));
// A VENDA SEM CONEXÃO: a fila de vendas guardadas e a lista que o aviso abre.
const offlineSales = usePosOfflineSales({ saleEnabled: () => pos.value?.offline_sale_enabled === true });

// Avisos da tela no lugar da suíte (`alerts` do cabeçalho), cada um com a saída.
const screenAlerts = computed<OperatorScreenAlert[]>(() => {
  const list: OperatorScreenAlert[] = [];
  const guard = closeGuardNotice.value;
  if (guard?.canPayAnotherWay && guard.exits) {
    // O Pix da venda (ou o link da encomenda) não nasceu: nada foi cobrado. As duas
    // saídas no próprio aviso, e enquanto uma espera o servidor, as duas esperam.
    const exits = guard.exits;
    const pending = closeRecheckBusy.value || payAnotherWayBusy.value;
    const anotherWay = {
      label: payAnotherWayBusy.value ? exits.releasing : exits.release,
      loading: payAnotherWayBusy.value,
      disabled: pending,
      onSelect: (event: Event) => { event.preventDefault(); void payAnotherWay(); },
    };
    list.push({
      id: "close-guard",
      color: "warning",
      icon: exits.icon,
      title: guard.title,
      description: guard.body,
      action: guard.canRecheck
        ? {
            label: closeRecheckBusy.value ? exits.regenerating : exits.regenerate,
            loading: closeRecheckBusy.value,
            disabled: pending,
            onSelect: (event: Event) => { event.preventDefault(); void recheckFromGuard(); },
          }
        : anotherWay,
      ...(guard.canRecheck ? { secondaryAction: anotherWay } : {}),
    });
  } else if (guard) {
    const hasExits = Boolean(guard.link || guard.canRelease);
    list.push({
      id: "close-guard",
      color: "error",
      title: guard.title,
      description: guard.body,
      action: guard.canRecheck
        ? { label: closeRecheckBusy.value ? "Conferindo…" : "Conferir agora", onSelect: () => void recheckFromGuard() }
        : hasExits
          ? { label: "Conferir a venda", onSelect: () => openUncertainCloseRecovery() }
          : { label: "Conferir últimas vendas", onSelect: () => { recentSalesOpen.value = true; } },
    });
  }
  // A comanda que mudou em outro dispositivo PRENDE a venda: Pagamento e Enviar recusam
  // até a pessoa atualizar. Atrás da trava ela ficava em "e mais 1 aviso", com o botão
  // que resolve escondido (ensaio de 27/12/2026, DEV-2026-1752).
  if (inSaleView.value && tabConflict.value) {
    list.push({
      id: "tab-conflict",
      color: "warning",
      title: "A comanda mudou em outro dispositivo.",
      description: "Confira antes de salvar. Atualizar descarta as suas alterações.",
      action: { label: "Descartar minhas alterações e atualizar", onSelect: () => { if (!busy.value) void reloadConflictingTab(); } },
    });
  }
  // A trava da gaveta logo depois da cobrança dupla: o cabeçalho mostra UM aviso, e
  // atrás dos outros ela virava um "+1" que o dono nunca viu (DEV-2026-1493).
  const drawerOff = drawerLockAlert(agentProbe.value, {
    canKick: agent.canKick.value,
    expectedBuild: pos.value?.agent_build || "",
    updateHref: agentUpdateHref.value,
    onArm: drawerCalibration.start,
    onRecheck: () => void recheckAgent(),
  });
  if (drawerOff) list.push(drawerOff);
  // A trava ARMADA que não está agindo (sensor sem resposta, ou não viu o pulso): o
  // aviso fica até a prova voltar (DEV-2026-1526).
  const drawerBlind = drawerBlindAlert(drawerLock.blind.value, {
    onRecheck: () => void drawerLock.recheck(),
    onTest: () => void testDrawerLock(),
  });
  if (drawerBlind) list.push(drawerBlind);
  // `station?`: as telas de teste que simulam o terminal não trazem a leitura nova.
  const stationAlert = stationReadinessAlert(station?.value, stationSetupRequest.request);
  if (stationAlert) list.push(stationAlert);
  // A gaveta de outro dia ainda aberta: a venda segue, mas os dias não se misturam em silêncio.
  const staleShift = staleShiftAlert(pos.value?.cash_runtime, { canCloseShift: pos.value?.can_close_day === true });
  if (staleShift) list.push(staleShift);
  // Depois da trava contra cobrança dupla, que é a mais grave.
  const offline = offlineSales.alert.value;
  if (offline) {
    const icon = offline.color === "warning" ? "i-lucide-wifi-off" : undefined;
    const base = {
      id: "offline-sales",
      icon,
      title: offline.title,
      description: offline.description,
    };
    if (offline.actionLabel)
      list.push({
        ...base,
        color: offline.color,
        action: { label: offline.actionLabel, onSelect: () => { offlineSalesOpen.value = true; } },
      });
    else if (offline.color === "warning" || offline.color === "error")
      list.push({
        ...base,
        color: offline.color,
        noAction: screenNoAction("a fila de vendas guardadas se resolve quando a conexão voltar"),
      });
    else list.push({ ...base, color: offline.color });
  }
  // O horário escolhido deixou de caber quando um item entrou (PDV2-09): o aviso
  // diz na hora, com o primeiro horário que cabe a um toque. Antes, só o chip
  // ficava vermelho e o motivo aparecia no Pagamento.
  if (inSaleView.value && !checkoutMode.value && scheduleConflictReason.value) {
    const fit = firstFittingWindow(deliverySlots.value, cart.deliveryTimeSlot);
    list.push({
      id: "schedule-conflict",
      color: "warning",
      title: scheduleConflictReason.value,
      action: fit
        ? { label: `Mudar para ${fit.label}`, onSelect: () => { cart.deliveryTimeSlot = fit.ref; } }
        : { label: "Escolher outro dia", onSelect: () => openScheduleHere() },
    });
  }
  if (inSaleView.value && editing.value) {
    list.push({
      id: "order-edit",
      color: "info",
      title: orderEditTitle(editOrderRef.value),
      description: "As mudanças valem para a encomenda depois de salvar.",
      action: { label: "Descartar alterações", onSelect: () => { if (!busy.value && !editBusy.value) discardOrderEdit(); } },
    });
  }
  return list;
});

// "Comandas" na barra lateral (ou na barra inferior) com a venda na tela: a rota já
// é esta, então o shell pede e a tela volta ao quadro (`usePosShell`).
const boardRequest = usePosBoardRequest();
watch(boardRequest, () => {
  if (editing.value) return; // a edição sai por Salvar ou Descartar, nunca pelo quadro
  checkoutMode.value = false;
  goToTabs();
});
// "Entregas" com a venda na tela: grava a comanda antes de abrir a tela do Gestor.
usePosDeliveriesExit({ editing, leaveSale: leaveForDeliveries });
const paymentWorkspaceRef = ref<{
  validate: () => void;
  openCustomer: () => void;
  openFulfillment: () => void;
  openSchedule: () => void;
  openDiscount: () => void;
  openSplit: () => void;
  pressMethodKey: (letter: string) => boolean;
  pressExact: () => boolean;
  pressReceiptKey: (letter: string) => boolean;
  toggleCpfOnInvoice: () => boolean;
} | null>(null);
// A ajuda de atalhos é a do kit (V6-KIT): "Atalhos" no pé do rail e "?"; o PDV entrega
// o dicionário das teclas dele.
const { open: shortcutsHelpOpen } = useOperatorShortcuts();
provideOperatorShortcuts(POS_SHORTCUT_GROUPS, POS_SHORTCUTS_DESCRIPTION);
// Transferir a partir do modo seleção da comanda (v4): o diálogo nasce com as linhas
// marcadas, pelo botão ou pelo F10 que ele anuncia. Sem marcas, o F10 abre vazio.
const movePreselected = ref<string[]>([]);
const cartPanelRef = ref<{ fireSelection: () => boolean; moveSelection: () => boolean } | null>(null);
function openMoveWith(lineIds?: string[]) {
  movePreselected.value = lineIds ?? [];
  void openMoveDialog();
}
async function gotoTabInput() {
  checkoutMode.value = false;
  await nextTick();
  tabBoardRef.value?.focus();
}

// Sai da tela de resultado direto para a GRADE da próxima comanda livre, com o
// foco na busca de produto (WP-E8, D5): o CTA "Nova venda", o F2 e o Enter da
// venda passam todos por aqui (PIX pendente vira chip no composable). Sem comanda
// livre, ou com a gaveta pedindo conferência, cai no quadro, como antes.
async function startNextSale() {
  if (await openNextSale()) {
    await nextTick();
    productGridRef.value?.focusSearch();
    return;
  }
  await nextTick();
  tabBoardRef.value?.focus();
}

// Sai da tela de resultado para o QUADRO: o "Voltar às comandas" da encomenda (e o
// F2 dela) e o fim da contagem. Nenhum dos dois abre comanda.
async function leaveResultToTabs() {
  dismissResult();
  await nextTick();
  tabBoardRef.value?.focus();
}

// "Nova encomenda" na tela de resultado da encomenda (P2-31): a próxima
// comanda livre já no modo Encomendas, o mesmo gesto da seção Encomendas.
async function startNextOrder() {
  dismissResult();
  if (await openNewOrder()) focusOrderEntry();
}

// "Ver a nota" na tela de resultado: só para quem o servidor deixa.
const resultDanfeScreenUrl = computed(() =>
  result.value && pos.value?.danfe_screen_allowed && djangoOrigin.value
    ? danfeScreenUrl(result.value.orderRef)
    : "",
);

async function gotoProductSearch() {
  if (!canUseCart.value) return;
  checkoutMode.value = false;
  await nextTick();
  productGridRef.value?.focusSearch();
}

function onGlobalKeydown(event: KeyboardEvent) {
  if (locked.value || !pos.value) return;
  // Terminal travado ou diálogo aberto: NENHUM atalho global age. A página
  // continua montada sob o overlay de identificação e sob qualquer diálogo —
  // sem a guarda, o crachá (token com dígitos) e o PIN do gerente digitados ali
  // alimentavam o numpad de tender, e Esc/F2/F3/F4 agiam por baixo do modal
  // (Esc fechava o diálogo E derrubava o checkout).
  if (globalKeysBlocked()) return;
  const target = event.target as HTMLElement | null;
  const isEditing = !!target
    && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);

  // TELA DE RESULTADO: F2 avança sempre (gesto explícito); Enter só quando não
  // há troco pendente de confirmação nem PIX aguardando (o Enter que validou a
  // venda não pode engolir a tela do troco). Os demais atalhos não agem — a
  // tela por baixo (board) não é o que o operador vê.
  if (result.value) {
    if (event.key === "F2") {
      event.preventDefault();
      // Na encomenda o F2 é o "Voltar às comandas" da tela; na venda, "Nova venda".
      if (result.value.salesMode === "order") leaveResultToTabs();
      else startNextSale();
      return;
    }
    if (
      event.key === "Enter" && !isEditing
      && enterAdvances({ changeQ: result.value.changeQ, payment: result.value.payment, pixStatus: pixStatus.value, salesMode: result.value.salesMode })
    ) {
      event.preventDefault();
      startNextSale();
      return;
    }
    if (event.key === "?" && !isEditing) {
      event.preventDefault();
      shortcutsHelpOpen.value = true;
    }
    return;
  }

  // On the payment screen, the physical keyboard drives the value numpad of the
  // SELECTED tender (like the order screen's numpad): digits type, comma/period
  // enters centavos, Backspace trims. Requires a form already chosen.
  if (checkoutMode.value && !isEditing && !event.metaKey && !event.ctrlKey && !event.altKey && selectedTenderIndex.value >= 0) {
    if (event.key >= "0" && event.key <= "9") {
      event.preventDefault();
      tenderDigit(event.key);
      return;
    }
    if (event.key === "," || event.key === "." || event.key === "Decimal") {
      event.preventDefault();
      tenderComma();
      return;
    }
    if (event.key === "Backspace") {
      event.preventDefault();
      tenderBackspace();
      return;
    }
    // "=" é o Exato do teclado físico: a linha selecionada assume o que as
    // outras deixam devendo (total coberto, troco zero) — o mesmo botão da tela,
    // pela mesma porta: com a revisão do total em trânsito, ele espera.
    if (event.key === "=") {
      event.preventDefault();
      paymentWorkspaceRef.value?.pressExact();
      return;
    }
  }

  // LETRA no checkout = forma de pagamento (D/P/C, derivadas do contrato). É o
  // gesto de TODA venda e era o único do checkout que ainda exigia o mouse. As
  // letras estão livres aqui: o search-as-you-type é da tela de VENDA, e sob
  // campo de texto o `isEditing` acima já cala tudo isto.
  if (
    checkoutMode.value && !isEditing
    && !event.metaKey && !event.ctrlKey && !event.altKey
    && /^[a-zA-Z]$/.test(event.key)
  ) {
    const letra = event.key.toUpperCase();
    if (paymentWorkspaceRef.value?.pressMethodKey(letra)) {
      event.preventDefault();
      return;
    }
    // F (CPF na nota), I (impressa) e M (e-mail) — as três perguntas da seção
    // Nota fiscal, pela letra. Vêm DEPOIS das formas de pagamento de propósito:
    // lançar dinheiro é o gesto de toda venda. E nenhuma forma pode tomar estas
    // três letras: `methodShortcuts` as reserva, para que cadastrar um "Fiado"
    // não roube o F em silêncio.
    if (letra === "F" && paymentWorkspaceRef.value?.toggleCpfOnInvoice()) {
      event.preventDefault();
      return;
    }
    if (paymentWorkspaceRef.value?.pressReceiptKey(letra)) {
      event.preventDefault();
      return;
    }
  }

  // Search-as-you-type (Odoo): na tela de venda, uma LETRA digitada fora de
  // input começa a busca de produto com aquele caractere (dígitos seguem
  // editando a linha ativa — comportamento do numpad do carrinho).
  if (
    inSaleView.value && !checkoutMode.value && !isEditing
    && !event.metaKey && !event.ctrlKey && !event.altKey
    && event.key.length === 1 && /\p{L}/u.test(event.key)
  ) {
    event.preventDefault();
    productGridRef.value?.focusSearch(event.key);
    return;
  }

  switch (event.key) {
    case "Escape":
      // ⚠️ DENTRO DE UM CAMPO, Esc SAI DO CAMPO — não da tela.
      //
      // As letras de atalho são desligadas enquanto se digita, e têm que ser:
      // sem isso, escrever "cliente@email.com" ligaria e desligaria coisas pelo
      // caminho. Mas o operador que entra no CPF ficava PRESO ali, porque o
      // gesto instintivo de sair (Esc) derrubava o checkout inteiro — perder o
      // pagamento por querer apertar "I" é caro demais para um reflexo.
      // Agora Esc tira o foco do campo e a tela continua de pé; o Esc seguinte,
      // já fora do campo, é que volta para a venda.
      if (isEditing) {
        event.preventDefault();
        (event.target as HTMLElement | null)?.blur();
        return;
      }
      if (checkoutMode.value) {
        event.preventDefault();
        checkoutMode.value = false;
      }
      return;
    case "F2":
      event.preventDefault();
      if (editing.value) return; // a edição sai por Salvar ou Descartar, nunca pelo quadro
      gotoTabInput();
      return;
    case "F3":
      event.preventDefault();
      gotoProductSearch();
      return;
    case "F4":
      event.preventDefault();
      if (editing.value) saveOrderEdit();
      else if (checkoutMode.value) reviewCheckout();
      else if (cart.items.length) prepareCheckout();
      return;
    case "F6":
      event.preventDefault();
      if (checkoutMode.value || inSaleView.value) openCustomerHere();
      return;
    // ── F6·F7·F8 — OS TRÊS FATOS DO PEDIDO, na ordem dos chips da barra ──
    //
    // Quem compra · quando quer · como recebe. É a ordem do funil da encomenda
    // (decisão do dono, 19/11/2026, #2754: "pra quando" vem em segundo, porque
    // diz respeito à disponibilidade), é a ordem em que os três aparecem no topo
    // da tela, e a tecla acompanha a POSIÇÃO: F6 cliente, F7 quando, F8
    // recebimento. Pré-go-live, ninguém decorou nada, e o dicionário (tecla `?`)
    // é quem ensina.
    //
    // Os três valem na VENDA também: são fatos decididos na abertura do
    // atendimento, revistos de relance daí em diante — não são assunto do
    // checkout.
    case "F7":
      if (!inSaleView.value) return;
      event.preventDefault();
      openScheduleHere();
      return;
    case "F8":
      if (!inSaleView.value) return;
      event.preventDefault();
      openFulfillmentHere();
      return;
    // ── F9·F10 — AS DUAS AÇÕES DA TELA EM QUE SE ESTÁ ───────────────────
    //
    // Na comanda: mandar para a cozinha e transferir linhas. No pagamento: os
    // dois Ajustes da conta — desconto e dividir a conta —, que são o par de
    // botões vizinhos na tela, agindo sobre o VALOR. As duas telas nunca
    // coexistem, e o par sempre significa a mesma coisa: "as duas ações daqui".
    // Foi a saída possível: de F2 a F8 está tudo tomado, F5 é reload, F11 é
    // tela-cheia (que o quiosque usa) e F12 abre o DevTools antes de a página
    // ver a tecla. O que a seção Nota fiscal pergunta anda pelas letras F·I·M.
    case "F9":
      event.preventDefault();
      if (checkoutMode.value) paymentWorkspaceRef.value?.openDiscount();
      // Com linhas marcadas, envia SÓ as marcadas (o botão diz "Enviar 3 marcadas").
      else if (inSaleView.value && cart.items.length && !editing.value && !cartPanelRef.value?.fireSelection()) fireTab();
      return;
    case "F10":
      event.preventDefault();
      if (checkoutMode.value) paymentWorkspaceRef.value?.openSplit();
      // Com linhas marcadas, o diálogo nasce com elas (a tecla anunciada no Transferir).
      else if (inSaleView.value && cart.items.length && !editing.value && !cartPanelRef.value?.moveSelection()) openMoveWith();
      return;
    case "Enter":
      // Total coberto + review fresca → Enter valida, pelo MESMO caminho do
      // clique (inclusive a porta da autorização gerencial). Review velha ou
      // total descoberto seguem no F4/no botão — Enter nunca finaliza no escuro.
      if (checkoutMode.value && !isEditing && review.value && paymentCovered.value && !busy.value) {
        event.preventDefault();
        paymentWorkspaceRef.value?.validate();
      }
      return;
    case "?":
      if (!isEditing) {
        event.preventDefault();
        shortcutsHelpOpen.value = true;
      }
      return;
    case "/":
      if (!isEditing) {
        event.preventDefault();
        gotoProductSearch();
      }
  }
}

function restoreUncertainCloseFromStorage() {
  void restoreUncertainClose();
}
onMounted(() => {
  if (editRef) void startOrderEdit(editRef);
  else if (redoRef) void openRedoTab(redoRef);
  else if (newOrder) void startNewOrder();
  void restoreUncertainClose();
  restorePendingPix();
  window.addEventListener("storage", restoreUncertainCloseFromStorage);
  window.addEventListener("keydown", onGlobalKeydown);
});
onBeforeUnmount(() => {
  window.removeEventListener("storage", restoreUncertainCloseFromStorage);
  window.removeEventListener("keydown", onGlobalKeydown);
});
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col" data-pos-sale-screen data-compact-page>
    <!-- A COMANDA OCUPA A ALTURA INTEIRA (dono, 10/10, exceção do PDV): na mesa, a
         coluna da direita vai de cima a baixo como a barra lateral, e o cabeçalho, a
         barra da venda e os filtros moram só na largura entre as duas. Abaixo do `lg`
         a comanda é a folha de baixo e o cabeçalho volta a ser a primeira faixa. -->
    <!-- A coluna da comanda é a `OperatorSideColumn` do kit (DashboardSidebar do Nuxt
         UI do lado direito): largura AJUSTÁVEL pela alça da primitiva, mínimo e máximo
         em rem, gravada no cookie `pos-sale-sidebar-ticket`; dois cliques voltam ao
         padrão. Abaixo do `lg` a comanda é a folha de baixo, sem coluna. -->
    <OperatorSideColumn
      storage-key="pos-sale"
      column-id="ticket"
      :docked="!ticketAsSheet"
      :min-size="TICKET_MIN_REM"
      :max-size="TICKET_MAX_REM"
      :default-size="TICKET_DEFAULT_REM"
      :column-attrs="{ 'data-pos-ticket-column': true }"
      data-pos-sale-layout
    >
    <div class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden" data-pos-work-column>
      <!-- No celular, a linha do chão (modelo de navegação): o selo troca de seção, e na
           venda o voltar toma o lugar dele. "Não salvo" e o Pix seguem à vista na linha,
           nunca dentro do ⋮. A barra da venda e os avisos são os do cabeçalho abaixo. -->
      <PosCompactBar
        v-if="pos"
        :title="saleHeaderTitle"
        search-button-label="Buscar pedido, cliente, produto ou tela"
        :options="compactOptions"
      >
        <template v-if="inSaleView && !editing && !result" #lead>
          <NuxtButton
            color="neutral"
            variant="ghost"
            icon="i-lucide-arrow-left"
            square
            class="size-11 shrink-0 justify-center"
            :aria-label="checkoutMode ? 'Voltar à comanda' : 'Voltar para comandas'"
            data-compact-back
            @click="checkoutMode ? (checkoutMode = false) : goToTabs()"
          />
        </template>
        <template v-if="inSaleView || editing || result || pixBadge" #identity>
          <div class="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 leading-tight" data-compact-identity-sale>
            <span
              v-if="inSaleView || editing || result"
              class="min-w-0 truncate font-semibold"
              :class="(inSaleView && !checkoutMode && unsaved) || pixBadge ? 'sr-only' : ''"
            >{{ checkoutMode ? "Pagamento" : saleHeaderTitle }}</span>
            <NuxtBadge
              v-if="inSaleView && !checkoutMode && unsaved"
              color="warning"
              icon="i-lucide-cloud-off"
              label="Não salvo"
              role="status"
              :title="tabConflict ? 'A comanda mudou em outro dispositivo. Confira antes de salvar.' : 'A comanda não foi salva. Tentando de novo.'"
              data-compact-unsaved
            />
            <PosPendingPixBadge
              v-if="pixBadge"
              :badge="pixBadge"
              :reopenable="reopenablePixOrderRefs"
              data-compact-pix
              @reopen="reopenPendingPix"
            />
          </div>
        </template>
      </PosCompactBar>
      <OperatorPageHeader
        v-if="pos"
        :title="saleHeaderTitle"
        :actions="headerActions"
        :actions-label="saleOpen ? 'Mais ações da comanda' : 'Mais ações'"
        :alerts="screenAlerts"
        data-pos-context-header
      >
        <!-- A busca da suíte na Venda: o campo e o `/` são do produto (F3), então a suíte
             abre no Ctrl K, num diálogo, sem um segundo campo na tela. -->
        <template #search>
          <OperatorSuiteSearch variant="hotkey" placeholder="Buscar pedido, cliente, produto ou tela" />
        </template>
        <template v-if="inSaleView && !editing && !result" #lead>
          <NuxtButton
            color="neutral"
            variant="ghost"
            icon="i-lucide-arrow-left"
            square
            :aria-label="checkoutMode ? 'Voltar à comanda' : 'Voltar para comandas'"
            :title="checkoutMode ? 'Voltar à comanda' : 'Voltar para comandas'"
            data-pos-back
            @click="checkoutMode ? (checkoutMode = false) : goToTabs()"
          />
        </template>
        <template #status>
          <OperatorLiveStatus
            v-if="liveStatus.view.value"
            :tone="liveStatus.view.value.tone"
            :time="liveStatus.time.value"
            :label="liveStatus.view.value.label"
            :short-label="liveStatus.view.value.shortLabel"
            :detail="liveStatus.view.value.detail"
          />
          <NuxtBadge
            v-if="inSaleView && !checkoutMode && unsaved"
            color="warning"
            icon="i-lucide-cloud-off"
            label="Não salvo"
            role="status"
            :title="tabConflict ? 'A comanda mudou em outro dispositivo. Confira antes de salvar.' : 'A comanda não foi salva. Tentando de novo.'"
            data-pos-unsaved
          />
          <!-- PIX abertos fora da tela de resultado (um ou vários, e também depois de
               recarregar): o selo segue, com o acompanhamento por baixo até cada um
               resolver ou expirar (aí vira aviso passageiro). -->
          <PosPendingPixBadge
            v-if="pixBadge"
            :badge="pixBadge"
            :reopenable="reopenablePixOrderRefs"
            data-pos-pix-pending
            @reopen="reopenPendingPix"
          />
        </template>
        <!-- A BARRA DA VENDA (carta branca do PDV, WP-FASE2 §7): cliente, recebimento e
             quando, os fatos do PEDIDO, no lugar da toolbar enquanto a comanda está aberta,
             e seguem durante o checkout (só leitura). -->
        <template v-if="inSaleView && !result" #below>
          <!-- `@container`: os chips da barra trocam rótulo por ícone (e somem as teclas)
               pela largura DESTA barra, não da janela: ela mora entre a barra lateral
               e a comanda, e a largura dela muda com as duas. -->
          <div class="@container flex min-h-12 items-center gap-2 overflow-x-auto border-b border-default px-3 py-1.5 no-scrollbar" data-pos-sale-bar>
            <PosTabHeader
              ref="tabHeaderRef"
              v-model:customer-name="cart.customerName"
              v-model:customer-phone="cart.customerPhone"
              v-model:customer-tax-id="cart.customerTaxId"
              v-model:customer-email="cart.customerEmail"
              class="min-w-0 flex-1"
              :tab-display="cart.tabDisplay"
              :tab-number="cart.tabNumber"
              :opened-at="cart.tabOpenedAt"
              :transferred-from="cart.tabTransferredFrom"
              :seating-spots="pos.seating_spots || []"
              :seating-spot-ref="cart.tabSeatingSpot"
              :occupied-spot-refs="tabs.filter((tab) => tab.seating_spot_ref && tab.ref !== cart.tabRef).map((tab) => tab.seating_spot_ref!)"
              :sales-mode="cart.salesMode"
              :has-open-tab="hasOpenTab"
              :can-rename="canRenameTab"
              :customer-lookup="customerLookup"
              :lookup-busy="lookupBusy"
              :search-results="customerSearchResults"
              :search-busy="customerSearchBusy"
              :search-error="customerSearchError"
              :customer-resolved-new="customerResolvedNew"
              :new-customer-prefs="pendingCustomerPrefs"
              :customer-decision="customerDecision"
              :customer-merge-busy="customerMergeBusy"
              :customer-release-busy="customerReleaseBusy"
              :read-only="checkoutMode"
              :tab-max-length="tabMaxLength"
              :tab-disallowed-chars="tabDisallowedChars"
              :fulfillment-type="cart.fulfillmentType"
              :counter-service="cart.counterService"
              :fulfillment-label="fulfillmentChipLabel"
              :schedule-label="scheduleChipLabel"
              :scheduled="scheduleChipActive"
              :has-fired-items="cart.items.some((item) => item.fired)"
              :customer-required="customerRequiredForSchedule"
              :customer-locked-reason="editing ? ORDER_EDIT_CUSTOMER_LOCKED : undefined"
              :customer-inline="orderSetupPending && !editing"
              :hide-title="editing"
              :hide-sales-modes="editing"
              :schedule-conflict="scheduleChipConflict"
              :schedule-conflict-reason="scheduleConflictReason"
              :loading="busy"
              @sales-mode-change="requestSalesMode"
              @customer-closed="focusOrderEntry"
              @customer-locked="notifyCustomerLocked"
              @rename="(ref: string, spot?: string) => { if (!editing) void renameTab(ref, spot); }"
              @clear="clearOrDiscard"
              @clear-customer="clearCustomer"
              @lookup-customer="lookupCustomer"
              @resolve-customer="(done) => { void resolveCustomer().then(done) }"
              @decision-confirm="confirmCustomerDecision"
              @decision-cancel="cancelCustomerDecision"
              @decision-merge="mergeConflictCustomers"
              @decision-release="releaseConflictContact"
              @decision-pick="pickConflictCandidate"
              @search="searchCustomers"
              @select-result="selectCustomerResult"
              @apply-customer-favorite="applyCustomerFavorite"
              @apply-preference="applyCustomerPreference"
              @repeat-customer-last-order="repeatCustomerLastOrder"
              @open-fulfillment="openFulfillmentHere"
              @counter-service-change="cart.counterService = $event"
              @open-schedule="openScheduleHere"
              @open-customer="openCustomerHere()"
            />
          </div>
        </template>
      </OperatorPageHeader>

      <!-- Abaixo do desktop a comanda é a folha de baixo: a grade ganha o respiro dela. -->
      <div class="flex min-h-0 w-full flex-1 flex-col gap-3 px-3 pt-2.5 pb-3 max-md:overflow-x-clip max-md:overflow-y-auto md:overflow-hidden">
      <!-- O dinheiro das vendas do tablet que ainda não chegou à gaveta: o
           cartão segue de pé depois da "Nova venda", até o atendente abrir a
           gaveta do Balcão na frente dela (pos-tablet-fluxo.jpg, passo 3). -->
      <div v-if="!result && drawerOpening.pendingCash.value.length" class="grid gap-2" data-pending-cash>
        <PosDrawerPulseCard
          v-for="pending in drawerOpening.pendingCash.value"
          :key="pending.orderRef"
          compact
          :pending="pending"
          :terminal-label="drawerOpening.terminalLabel.value"
          :state="drawerOpening.openingRef.value === pending.orderRef ? drawerOpening.state.value : 'idle'"
          :message="drawerOpening.openingRef.value === pending.orderRef ? drawerOpening.message.value : ''"
          :relay-warning="drawerOpening.relay.value?.online ? '' : drawerOpening.relay.value?.reason"
          @open="drawerOpening.open({ purpose: 'sale', orderRef: pending.orderRef })"
          @dismiss="drawerOpening.dismissPendingCash(pending.orderRef)"
        />
      </div>
      <div class="flex-1 md:min-h-0 md:overflow-hidden">
      <!-- TELA DE RESULTADO — substitui o banner de antes: tela cheia no fluxo
           de venda, com o troco congelado como herói e "Nova venda" dominante. -->
      <div v-if="result" class="h-full md:overflow-y-auto">
        <PosSaleResult
          :result="result"
          :pix-status="pixStatus"
          :can-cancel="canCancelRecentSale"
          :danfe-screen-url="resultDanfeScreenUrl"
          :printing-receipt="printingReceipt"
          :printing-danfe="printingDanfe"
          :danfe-paper="danfePaper"
          :receipt-paper="receiptPaper"
          :resending-link="resendingLink"
          :printing-ticket="Boolean(printingOrderRef)"
          @new-sale="startNextSale"
          @to-tabs="leaveResultToTabs"
          @new-order="startNextOrder"
          @print-ticket="printOrderTicket(result.orderRef)"
          @print-receipt="printReceipt"
          @print-danfe="printDanfe"
          @cancel-sale="openCancelSaleDialog"
          @payment-notice="sendPaymentNotice"
        >
          <template #drawer>
            <PosDrawerPulseCard
              v-for="pending in drawerOpening.pendingCash.value.filter((item) => item.orderRef === result?.orderRef)"
              :key="pending.orderRef"
              :pending="pending"
              :terminal-label="drawerOpening.terminalLabel.value"
              :state="drawerOpening.openingRef.value === pending.orderRef ? drawerOpening.state.value : 'idle'"
              :message="drawerOpening.openingRef.value === pending.orderRef ? drawerOpening.message.value : ''"
              :relay-warning="drawerOpening.relay.value?.online ? '' : drawerOpening.relay.value?.reason"
              @open="drawerOpening.open({ purpose: 'sale', orderRef: pending.orderRef })"
              @dismiss="drawerOpening.dismissPendingCash(pending.orderRef)"
            />
          </template>
        </PosSaleResult>
      </div>

      <div v-else-if="checkoutMode" class="h-full md:overflow-y-auto">
      <PosPaymentWorkspace
        ref="paymentWorkspaceRef"
        :kitchen-stations="checkoutKitchenStations"
        :can-fire-now="hasOpenTab && fireAction.present && fireAction.enabled"
        @fire-now="fireTab()"
        :sales-mode="cart.salesMode"
        v-model:discount-type="cart.discountType"
        v-model:discount-value="cart.discountValue"
        v-model:discount-reason="cart.discountReason"
        :coupon-code="cart.couponCode"
        :coupon-refusal="couponRefusal"
        @apply-coupon="applyCoupon"
        @remove-coupon="removeCoupon"
        :manager-approved="managerApproved"
        :manager-approved-by="managerApprovedBy"
        :manager-approval-error="managerApprovalError"
        :manager-check-busy="managerCheckBusy"
        @check-manager="(approval, done) => { void checkManagerApproval(approval).then(done) }"
        @manager-auth-dismissed="managerApprovalError = ''"
        :fulfillment-type="cart.fulfillmentType"
        v-model:fulfillment-confirmed="cart.fulfillmentConfirmed"
        v-model:payment-collection="cart.paymentCollection"
        v-model:customer-name="cart.customerName"
        v-model:customer-phone="cart.customerPhone"
        v-model:customer-tax-id="cart.customerTaxId"
        v-model:invoice-tax-id="cart.invoiceTaxId"
        v-model:wants-cpf-on-invoice="cart.wantsCpfOnInvoice"
        v-model:customer-email="cart.customerEmail"
        v-model:delivery-address="cart.deliveryAddress"
        v-model:delivery-address-structured="cart.deliveryAddressStructured"
        v-model:delivery-street-number="cart.deliveryStreetNumber"
        v-model:delivery-neighborhood="cart.deliveryNeighborhood"
        v-model:delivery-complement="cart.deliveryComplement"
        v-model:delivery-instructions="cart.deliveryInstructions"
        v-model:delivery-date="cart.deliveryDate"
        v-model:delivery-time-slot="cart.deliveryTimeSlot"
        v-model:delivery-fee-override-input="cart.deliveryFeeOverrideInput"
        v-model:delivery-fee-override="cart.deliveryFeeOverride"
        :delivery-fee-q="deliveryFeeQ"
        :delivery-fee-source="deliveryFeeSource"
        :delivery-distance-km="deliveryDistanceKm"
        :can-restore-address="canRestoreDeliveryAddress"
        :delivery-slots="deliverySlots"
        :canonical-delivery-slots="canonicalDeliverySlots"
        :delivery-slots-pending="deliverySlotsPending"
        :delivery-date-effective="deliveryDateEffective"
        v-model:change-for-input="cart.changeForInput"
        v-model:order-notes="cart.orderNotes"
        v-model:receipt-channels="cart.receiptChannels"
        v-model:receipt-email="cart.receiptEmail"
        v-model:save-receipt-contact="cart.saveReceiptContact"
        v-model:save-receipt-tax-id="cart.saveReceiptTaxId"
        v-model:confirm-receipt-tax-id="cart.confirmReceiptTaxId"
        :schedule-today="scheduleToday"
        :schedule-available-dates="scheduleAvailableDates"
        :schedule-bottleneck-name="scheduleBottleneckName"
        :schedule-ready-at="scheduleReadyAt"
        :schedule-failed="scheduleFailed"
        :schedule-max-date="scheduleMaxDate"
        :split-count="splitCount"
        :split-paid-count="splitPaidCount"
        :split-note="splitNote"
        :managers="pos?.managers || []"
        :operator-name="activeOperator?.name || ''"
        :tab-display="cart.tabDisplay"
        :items="cart.items"
        :has-open-tab="hasOpenTab"
        :fulfillment-options="pos?.fulfillment_options || []"
        :payment-methods="pos?.payment_methods || []"
        :payment-constraints="pos?.payment_constraints || {}"
        :payment-collections="pos?.payment_collections || []"
        :checkout-contract="checkoutContract"
        :address-autocomplete="addressAutocomplete"
        :customer-ref="cart.customerRef"
        :customer-lookup="customerLookup"
        :search-results="customerSearchResults"
        :search-busy="customerSearchBusy"
        :search-error="customerSearchError"
        :customer-resolved-new="customerResolvedNew"
        :new-customer-prefs="pendingCustomerPrefs"
        :customer-decision="customerDecision"
        :customer-merge-busy="customerMergeBusy"
        :customer-release-busy="customerReleaseBusy"
        :review="review"
        :discount-types="checkoutContract?.discount_types || []"
        :discount-reasons="checkoutContract?.discount_reasons || []"
        :payment-tenders="cart.paymentTenders"
        :selected-tender-index="selectedTenderIndex"
        :selected-tender-method="selectedTenderMethod"
        :payment-total-q="paymentTotalQ"
        :payment-remaining-q="paymentRemainingQ"
        :payment-change-q="paymentChangeQ"
        :payment-covered="paymentCovered"
        :loading="busy"
        :lookup-busy="lookupBusy"
        :review-failed="reviewFailed"
        :sale-blocked-reason="saleBlockedReason"
        :review-failure-reason="reviewFailureReason"
        @back="checkoutMode = false"
        @submit="submitSale"
        @confirm-pix="confirmPixTenders"
        @add-tender="addTender"
        @remove-tender="removeTender"
        @select-tender="selectTender"
        @set-split-count="setSplitCount"
        @tender-digit="tenderDigit"
        @tender-comma="tenderComma"
        @tender-backspace="tenderBackspace"
        @tender-clear="tenderClear"
        @tender-add="tenderAdd"
        @tender-exact="tenderExact"
        @lookup-customer="lookupCustomer"
        @resolve-customer="(done) => { void resolveCustomer().then(done) }"
        @decision-confirm="confirmCustomerDecision"
        @decision-cancel="cancelCustomerDecision"
        @decision-merge="mergeConflictCustomers"
        @decision-release="releaseConflictContact"
        @decision-pick="pickConflictCandidate"
        @search="searchCustomers"
        @select-result="selectCustomerResult"
        @clear-customer="clearCustomer"
        @apply-customer-favorite="applyCustomerFavorite"
        @apply-preference="applyCustomerPreference"
        @repeat-customer-last-order="repeatCustomerLastOrder"
        @update:fulfillment-type="chooseFulfillment"
        @pick-saved-address="applySavedAddress"
        @clear-address="clearDeliveryAddress"
        @restore-address="restoreDeliveryAddress"
      />
      </div>

      <div v-else class="h-full min-h-0">
        <!-- TABS VIEW — a tela de Comandas/Tabs é a PRIMEIRA (benchmark Odoo: tabs/mesas antes do pedido) -->
        <!-- `pos` nulo = ainda não sabemos o que existe (carregando, ou leitura
             negada). Mostrar o quadro nesse estado afirmaria "nenhuma comanda"
             sobre uma pergunta que nem foi respondida — e um balcão com comandas
             abertas leria isso como perda de dados. -->
        <PosStoreNetworkNotice v-if="!inSaleView && pos" class="mb-3" />
        <PosTabBoard
          v-if="!inSaleView && pos"
          ref="tabBoardRef"
          v-model="tabInput"
          :tabs="tabs"
          :selected-tab-ref="cart.tabRef"
          :has-draft="hasDraftWithoutTab"
          :busy="busy"
          :max-length="tabMaxLength"
          :placeholder="tabPlaceholder"
          :disallowed-chars="tabDisallowedChars"
          :zero-pad-to="tabZeroPadTo"
          @open="openTab"
          @open-next-free="openNextFreeTab"
          @request-association="requestTabAssociation('start')"
        />
        <!-- Leitura ainda sem resposta: um aviso calmo, nunca um quadro vazio que
             finge saber.
             `!locked` porque antes do destravamento por PIN toda leitura volta
             403 `station_locked`, e este aviso desenhava wifi-off com "Não foi
             possível ler as comandas agora" — ou seja, mandava chamar suporte de
             rede na abertura de todo turno e a cada auto-lock. Não é falha de
             rede: é "você ainda não se identificou", e quem diz isso é a
             identificação que sobe por cima. -->
        <div v-else-if="!inSaleView && !locked" class="grid place-items-center p-8" data-tabs-unavailable>
          <p class="flex items-center gap-2 rounded-md border border-dashed px-4 py-6 text-sm text-muted-foreground">
            <Icon :name="pending ? 'line-md:loading-loop' : 'lucide:wifi-off'" class="size-4 shrink-0" />
            {{ pending ? "Carregando as comandas…" : "Não foi possível ler as comandas agora." }}
          </p>
        </div>

        <!-- SALE VIEW · product grid (the ticket/comanda is a full-height sibling
             of the work column, so it reaches the top edge like the rail) -->
        <PosOrderEntry
          ref="orderEntryRef"
          v-else-if="inSaleView && orderSetupPending"
          :issue="orderSetupIssue"
          :delivery="cart.fulfillmentConfirmed && cart.fulfillmentType === 'delivery'"
          :item-count="itemCount"
          :schedule-label="scheduleChipLabel"
          :schedule-window="deliveryWindowLabel"
          :loading="busy"
          :fulfillment-options="pos?.fulfillment_options || []"
          :chosen-fulfillment="cart.fulfillmentConfirmed ? cart.fulfillmentType : ''"
          v-model:schedule-date="cart.deliveryDate"
          v-model:schedule-time-slot="cart.deliveryTimeSlot"
          :schedule="orderEntrySchedule"
          :saved-addresses="savedAddresses"
          :chosen-address="chosenSavedAddress"
          :address-summary="deliveryAddressSummary"
          :can-restore-address="canRestoreDeliveryAddress"
          @pick-fulfillment="chooseFulfillment"
          @pick-address="applySavedAddress"
          @clear-address="clearAddressInOrderEntry"
          @restore-address="restoreAddressInOrderEntry"
          @schedule="refreshSchedule"
          @complete="completeOrderSetup"
        >
          <!-- A etapa Cliente: a busca do cabeçalho, sem a moldura do diálogo (#2578).
               A decisão do documento da nota é do fechamento, nunca desta etapa. -->
          <template #customer="{ active, bind, open, concludeTarget }">
            <PosCustomerModal
              :ref="bind"
              v-model:customer-name="cart.customerName"
              v-model:customer-phone="cart.customerPhone"
              v-model:customer-tax-id="cart.customerTaxId"
              v-model:customer-email="cart.customerEmail"
              inline
              :open="active"
              :conclude-target="concludeTarget"
              :customer-lookup="customerLookup"
              :search-results="customerSearchResults"
              :search-busy="customerSearchBusy"
              :search-error="customerSearchError"
              :lookup-busy="lookupBusy"
              :resolved-new="customerResolvedNew"
              :new-customer-prefs="pendingCustomerPrefs"
              :customer-decision="customerDecision?.kind === 'receipt_identity' ? null : customerDecision"
              :customer-merge-busy="customerMergeBusy"
              :customer-release-busy="customerReleaseBusy"
              @update:open="open"
              @search="searchCustomers"
              @select-result="selectCustomerResult"
              @clear="clearCustomer"
              @resolve-customer="(done) => { void resolveCustomer().then(done) }"
              @decision-confirm="confirmCustomerDecision"
              @decision-cancel="cancelCustomerDecision"
              @decision-merge="mergeConflictCustomers"
              @decision-release="releaseConflictContact"
              @decision-pick="pickConflictCandidate"
              @apply-customer-favorite="applyCustomerFavorite"
              @repeat-customer-last-order="repeatCustomerLastOrder"
              @apply-preference="applyCustomerPreference"
            />
          </template>
          <!-- A etapa Endereço: o endereço novo é o formulário do Recebimento, sem a
               moldura do diálogo (#2578): busca por CEP, campos, mapa e taxa. -->
          <template #address="{ active, bind, open }">
            <PosFulfillmentModal
              :ref="bind"
              v-model:delivery-address="cart.deliveryAddress"
              v-model:delivery-address-structured="cart.deliveryAddressStructured"
              v-model:delivery-street-number="cart.deliveryStreetNumber"
              v-model:delivery-neighborhood="cart.deliveryNeighborhood"
              v-model:delivery-complement="cart.deliveryComplement"
              v-model:delivery-instructions="cart.deliveryInstructions"
              v-model:delivery-fee-override="cart.deliveryFeeOverride"
              v-model:delivery-fee-override-input="cart.deliveryFeeOverrideInput"
              inline
              :open="active"
              :fulfillment-type="cart.fulfillmentType"
              :fulfillment-confirmed="cart.fulfillmentConfirmed"
              :fulfillment-options="pos?.fulfillment_options || []"
              :saved-addresses="savedAddresses"
              :address-autocomplete="addressAutocomplete"
              :schedule-label="scheduleChipLabel"
              :order-notes="cart.orderNotes"
              :delivery-fee-q="deliveryFeeQ"
              :delivery-fee-source="deliveryFeeSource"
              :delivery-fee-waiver="deliveryFeeWaiver"
              :delivery-fee-status="deliveryFeeStatus"
              :delivery-distance-km="deliveryDistanceKm"
              :can-restore-address="canRestoreDeliveryAddress"
              @update:open="open"
              @update:delivery-address="holdOrderSetup"
              @clear-address="clearAddressInOrderEntry"
              @restore-address="restoreAddressInOrderEntry"
            />
          </template>
        </PosOrderEntry>
        <PosProductGrid
          v-else
          ref="productGridRef"
          :products="gridProducts"
          :collections="pos?.collections || []"
          :favorite-refs="pos?.favorite_collection_refs || []"
          :cart-items="cart.items"
          :pending="pending"
          :tabs="tabs"
          :current-tab-ref="cart.tabRef"
          :customer-search="!editing"
          :scale-label="pos?.scale_label"
          @add="addProduct"
          @open-tab="openTab"
          @find-customer="(query: string) => tabHeaderRef?.openCustomer(query)"
        />
      </div>
      </div>
      </div>
    </div>

    <!-- COMANDA: na mesa, a coluna inteira da direita (de cima a baixo, como o rail),
         com a largura ajustável; abaixo do `lg` é a folha de baixo (o próprio
         `PosCartPanel` em modo folha), sem coluna. -->
    <template v-if="pos && inSaleView && !checkoutMode && !orderSetupPending" #column>
        <div class="flex min-h-0 flex-1 flex-col md:overflow-hidden">
            <PosCartPanel
              ref="cartPanelRef"
              :sheet="ticketAsSheet"
              :tab-title="hasOpenTab ? tabTitleView(cart.tabDisplay, cart.tabNumber).title : ''"
              :kitchen-stations="kitchenStations"
              :quick-payments="quickPayments"
              :auto-fire="autoFireOn"
              :auto-fire-skus="autoFireSkuList"
              :auto-fire-busy="autoFireBusy"
              :plan-by-sku="planBySku"
              :plan-date="cart.deliveryDate"
              :offline="offlineSales.isOnline.value === false"
              :sale-blocked-reason="saleBlockedReason"
              :items="cart.items"
              :total="saleTotal"
              :requires-tab="tabRequiredForCart"
              :has-open-tab="hasOpenTab"
              :loading="busy"
              :saving="saving"
              :fire-action="fireAction"
              :unfire-action="unfireAction"
              :firing="firing"
              :discount-reasons="checkoutContract?.discount_reasons || []"
              :discount-preview="discountPreview"
              :line-adjustments-blocked-reason="editing ? ORDER_EDIT_LINE_ADJUSTMENTS_BLOCKED : undefined"
              :primary-label="editing ? 'Salvar alterações' : undefined"
              :primary-icon="editing ? 'lucide:save' : undefined"
              :hide-move="editing"
              @increment="(lineId) => setQty(lineId, lineQty(lineId) + 1)"
              @decrement="(lineId) => setQty(lineId, lineQty(lineId) - 1)"
              @remove="(lineId) => setQty(lineId, 0)"
              @restore="restoreItem"
              @set-qty="(lineId, qty) => setQty(lineId, qty)"
              @set-notes="setLineNotes"
              @set-discount="setLineDiscount"
              @preview-discount="previewLineDiscount"
              @prepare="editing ? saveOrderEdit() : prepareCheckout()"
              @move="openMoveWith"
              @add-like="(lineId, qty, done) => done(addLineLike(lineId, qty))"
              @resend="resendLine"
              @cancel-in-kitchen="(entries, done) => cancelLinesInKitchen(entries).then(done)"
              @release="tabHeaderRef?.askRelease()"
              @auto-fire-hold="(held) => { autoFireHeld = held; }"
              @fire="fireTab"
              @pay="payOnSheet"
              @auto-fire-change="changeAutoFire"
              @unfire="unfireTab"
              @fire-lines="(ids, complete) => fireTab(ids).then(complete)"
              @unfire-lines="(ids, complete) => unfireSelected(ids).then(complete)"
              @request-tab="requestTabAssociation('start')"
            />
        </div>
    </template>

    </OperatorSideColumn>

    <!-- RECEBIMENTO na tela de venda. É fato do PEDIDO, não do pagamento:
         entrega acrescenta taxa e depende de endereço, e perguntar isso só no
         checkout faz o total dar um pulo na última tela. Mesma caixa que o
         checkout abre — o operador não reaprende nada. -->
    <PosFulfillmentModal
      v-model:open="fulfillmentSheetOpen"
      v-model:fulfillment-confirmed="cart.fulfillmentConfirmed"
      v-model:delivery-address="cart.deliveryAddress"
      v-model:delivery-address-structured="cart.deliveryAddressStructured"
      v-model:delivery-street-number="cart.deliveryStreetNumber"
      v-model:delivery-neighborhood="cart.deliveryNeighborhood"
      v-model:delivery-complement="cart.deliveryComplement"
      v-model:delivery-instructions="cart.deliveryInstructions"
      v-model:delivery-fee-override="cart.deliveryFeeOverride"
      v-model:delivery-fee-override-input="cart.deliveryFeeOverrideInput"
      v-model:order-notes="cart.orderNotes"
      :fulfillment-type="cart.fulfillmentType"
      :fulfillment-options="pos?.fulfillment_options || []"
      :saved-addresses="savedAddresses"
      :address-autocomplete="addressAutocomplete"
      :schedule-label="scheduleChipLabel"
      :delivery-fee-q="deliveryFeeQ"
      :delivery-fee-source="deliveryFeeSource"
      :delivery-fee-waiver="deliveryFeeWaiver"
      :delivery-fee-status="deliveryFeeStatus"
      :delivery-distance-km="deliveryDistanceKm"
      :can-restore-address="canRestoreDeliveryAddress"
      @update:fulfillment-type="chooseFulfillment"
      @pick-saved-address="applySavedAddress"
      @clear-address="clearDeliveryAddress"
      @restore-address="restoreDeliveryAddress"
      @open-schedule="openScheduleHere"
    />

    <!-- QUANDO — data e janela, para retirada E entrega. Extraído do formulário
         de entrega, onde a retirada agendada era literalmente impossível. -->
    <PosScheduleModal
      :sales-mode="cart.salesMode"
      v-model:open="scheduleSheetOpen"
      v-model:delivery-date="cart.deliveryDate"
      v-model:delivery-time-slot="cart.deliveryTimeSlot"
      :today="scheduleToday"
      :fulfillment-type="cart.fulfillmentConfirmed ? cart.fulfillmentType : undefined"
      :delivery-date-effective="deliveryDateEffective"
      :available-dates="scheduleAvailableDates"
      :windows="deliverySlots"
      :bottleneck-name="scheduleBottleneckName"
      :ready-at="scheduleReadyAt"
      :pending="deliverySlotsPending"
      :failed="scheduleFailed"
      :max-date="scheduleMaxDate"
    />

    <NuxtModal
      v-model:open="confirmCounterMode"
      title="Converter para atendimento de balcão?"
      description="A entrega, o agendamento e a cobrança na entrega serão removidos. Os itens e o cliente continuam neste atendimento."
      :ui="{ content: 'sm:max-w-md' }"
      data-pos-counter-mode
    >
      <template #footer>
        <div class="flex w-full flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <NuxtButton color="neutral" variant="outline" label="Continuar encomenda" @click="confirmCounterMode = false" />
          <NuxtButton color="primary" label="Converter para balcão" :disabled="busy" @click="convertToCounter" />
        </div>
      </template>
    </NuxtModal>

    <!-- A venda que ficou sem resposta (a trava contra cobrança duplicada): as três
         saídas do aviso do cabeçalho numa caixa só. Conferir vem antes de liberar;
         liberar pede a declaração explícita de quem conferiu. -->
    <NuxtModal
      v-model:open="uncertainCloseRecoveryOpen"
      :title="closeGuardNotice?.title || 'Conferir a venda'"
      :description="closeGuardNotice?.body"
      :ui="{ content: 'sm:max-w-md' }"
      data-close-guard-dialog
    >
      <template #body>
        <div class="grid gap-3">
          <div class="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
            <NuxtButton
              v-if="closeGuardNotice?.canRecheck"
              color="neutral"
              variant="outline"
              icon="i-lucide-refresh-cw"
              :label="closeRecheckBusy ? 'Conferindo…' : 'Conferir agora'"
              :disabled="closeRecheckBusy"
              data-close-guard-recheck
              @click="recheckFromGuard"
            />
            <NuxtButton
              color="neutral"
              variant="outline"
              icon="i-lucide-history"
              label="Conferir últimas vendas"
              data-close-guard-recent
              @click="checkRecentSalesFromGuard"
            />
            <!-- O corpo dizia "confira no Gestor" e não levava. Leva: à fila quando o que
                 está em dúvida é se o pedido nasceu; ao pedido quando o servidor o deu. -->
            <NuxtButton
              v-if="closeGuardNotice?.link"
              color="neutral"
              variant="outline"
              icon="i-lucide-external-link"
              :label="closeGuardNotice.link.label"
              :href="closeGuardNotice.link.href"
              v-bind="crossAppAttrs(closeGuardNotice.link.href)"
              data-close-guard-orders-link
            />
          </div>
          <label v-if="closeGuardNotice?.canRelease" class="flex cursor-pointer items-center gap-3 rounded-md border border-default p-3 text-sm" data-close-guard-reviewed>
            <UiSwitch v-model="uncertainCloseReviewed" />
            <span>Conferi o pedido e o pagamento e sei se esta venda precisa ser tentada novamente.</span>
          </label>
        </div>
      </template>
      <template #footer>
        <div class="flex w-full flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <NuxtButton color="neutral" variant="outline" label="Voltar e conferir" @click="uncertainCloseRecoveryOpen = false" />
          <NuxtButton
            v-if="closeGuardNotice?.canRelease"
            color="primary"
            :label="uncertainCloseRecoveryBusy ? 'Verificando…' : 'Liberar tentativa'"
            :disabled="!uncertainCloseReviewed || uncertainCloseRecoveryBusy"
            data-close-guard-release
            @click="confirmUncertainCloseRecovery"
          />
        </div>
      </template>
    </NuxtModal>

    <PosTabPickerDialog
      v-model:open="tabDialogOpen"
      v-model="tabInput"
      :tabs="sortedTabs"
      :busy="busy || saving"
      :has-draft="hasDraftWithoutTab"
      :allowed-target-states="tabDraftTargetStates"
      :title="tabDialogTitle"
      :description="tabDialogDescription"
      :max-length="tabMaxLength"
      :placeholder="tabPlaceholder"
      :disallowed-chars="tabDisallowedChars"
      @confirm="openTabFromDialog"
      @select="openTabFromDialog"
    />

    <!-- A trava da gaveta: só aparece quando o sensor DISSE que está aberta.
         A saída normal não é botão nenhum — a tela sonda o sensor e sai sozinha
         quando a gaveta fecha. Fechar o diálogo desiste da venda que esperava; o
         PIN do gerente é a EXCEÇÃO (gaveta emperrada, sensor morto) e vai para o
         livro marcado como tal. -->
    <PosDrawerCalibrationDialog
      v-model:open="drawerCalibration.open.value"
      :state="drawerCalibration.state.value"
      :message="drawerCalibration.message.value"
      @measure="drawerCalibration.measure"
    />
    <PosDrawerLockDialog
      :open="drawerLock.open.value"
      :sensor-lost="drawerLock.sensorLost.value"
      :busy="drawerLock.busy.value"
      @update:open="(value) => { if (!value) drawerLock.dismiss(); }"
      @manager="drawerLock.askManager"
    />
    <OperatorManagerAuth
      :open="drawerLock.managerOpen.value"
      action="drawer_unlock"
      :operator-name="activeOperator?.name || ''"
      :managers="pos?.managers || []"
      :busy="drawerLock.busy.value"
      :error="drawerLock.managerError.value"
      @update:open="(value) => { if (!value) drawerLock.backToLock(); }"
      @authorize="drawerLock.unlock"
      @authorize-badge="drawerLock.unlockWithBadge"
    />

    <!-- A conferência da venda sem resposta que pedia gerente: o PIN não ficou
         guardado (WP-E1), e o reenvio sai com o gerente assinando de novo. -->
    <OperatorManagerAuth
      :open="closeRecheckApproval !== null"
      action="sale_approval"
      :threshold-q="closeRecheckApproval?.threshold_q || 0"
      :discount-q="closeRecheckApproval?.discount_q || 0"
      :reasons="closeRecheckApproval?.reasons || []"
      :house-account-limit="closeRecheckApproval?.house_account_limit"
      :operator-name="activeOperator?.name || ''"
      :managers="pos?.managers || []"
      :busy="closeRecheckBusy"
      :error="closeRecheckApprovalError"
      data-close-guard-manager
      @update:open="(value) => { if (!value) dismissCloseRecheckApproval(); }"
      @authorize="(username: string, pin: string) => recheckWithManager({ username, pin })"
      @authorize-badge="(badge: string) => recheckWithManager({ badge })"
    >
      <!-- Encomenda acima do plano: os dois números, como no Pagamento (WP-E2). -->
      <template v-if="closeRecheckApproval?.over_plan?.length" #context>
        <div class="grid gap-1 rounded-md border border-warning/50 bg-warning/10 px-3 py-2" data-over-plan-context>
          <p class="text-sm font-semibold text-foreground">A encomenda passa do plano</p>
          <p v-for="line in closeRecheckApproval.over_plan" :key="line.sku" class="text-sm text-foreground tabular-nums">
            {{ overPlanSummary([line]) }}
          </p>
        </div>
      </template>
    </OperatorManagerAuth>

    <PosOfflineSalesDialog
      v-model:open="offlineSalesOpen"
      :online="offlineSales.isOnline.value !== false"
      :sales="offlineSales.sales.value"
      :sending="offlineSales.sending.value"
      :durable="offlineSales.durable.value"
      :sale-enabled="pos?.offline_sale_enabled === true"
      @send-now="offlineSales.flush()"
      @retry="(id: string) => offlineSales.retry(id)"
      @send-with-server-total="(id: string) => offlineSales.sendWithServerTotal(id)"
    />

    <PosCancelSaleDialog
      v-model:open="cancelSaleDialogOpen"
      v-model:reason="cancelSaleReason"
      :order-ref="result?.orderRef || ''"
      :noun="result?.salesMode === 'order' ? 'encomenda' : 'venda'"
      :total-display="result?.receipt?.totalDisplay || ''"
      :max-age-minutes="saleCorrection?.max_age_minutes || 0"
      :busy="cancellingSale"
      :error="cancelSaleError"
      :managers="pos?.managers"
      :operator-name="activeOperator?.name || ''"
      @confirm="cancelRecentSale"
      @confirm-badge="cancelRecentSaleWithBadge"
    />

    <!-- Venda por peso: o tile do queijo fracionado pede a etiqueta. -->
    <PosWeighedEntryDialog
      :product="weighedPrompt"
      :weight-entry-enabled="Boolean(pos?.weighed_weight_entry)"
      @confirm="addWeighedProduct"
      @cancel="cancelWeighedPrompt"
    />

    <!-- Escolhas no produto: sabor obrigatório, adicionais com preço. -->
    <PosProductOptionsDialog
      :product="optionsPrompt"
      @confirm="addOptionsProduct"
      @cancel="cancelOptionsPrompt"
    />

    <PosMoveLinesDialog
      v-model:open="moveDialogOpen"
      :tab-display="cart.tabDisplay"
      :source-session-key="cart.tabSessionKey"
      :source-spot-ref="cart.tabSeatingSpot"
      :seating-spots="pos?.seating_spots || []"
      :items="cart.items"
      :suggested-new-tab-ref="suggestedNewTabRef"
      :preselected="movePreselected"
      :other-tabs="otherOpenTabs"
      :capability="tabManipulation"
      :busy="busy"
      :preparing="movePreparing"
      @submit="submitMove"
    />

    <!-- D3 print surface: hidden on screen, the only thing printed in @media print.
         Vai para o `body` por Teleport de propósito — como irmão do app, o print
         CSS esconde o resto com `display: none` e a impressão pagina pelo recibo.
         Aninhado aqui dentro, só dava para escondê-lo com `visibility`, que mantém
         os boxes e fazia sair papel em branco depois do recibo. -->
    <Teleport to="body">
      <div v-if="result" id="pos-print-area">
        <PosReceipt
          :receipt="result.receipt"
          :terminal-label="pos?.terminal_label || 'Ponto de venda'"
          :payment-methods="pos?.payment_methods || []"
        />
      </div>
    </Teleport>
    <PosRecentSales v-model:open="recentSalesOpen" :pos="pos" :operator-name="activeOperator?.name || ''" @cancelled="onExternalSaleCancelled" />
    <!-- EDIÇÃO DA ENCOMENDA: a prévia do servidor antes de gravar, e o PIN do
         gerente quando a encomenda paga fica mais barata. -->
    <PosOrderEditReview
      v-if="editing"
      v-model:delivery-payment-method="editPaymentMethod"
      v-model:delivery-tax-id="editTaxId"
      :open="editReviewOpen"
      :order-ref="editOrderRef"
      :preview="editPreview"
      :busy="editBusy"
      :error="editError"
      :needs-payment-method="editNeedsMethod"
      :needs-tax-id="editNeedsTaxId"
      @update:open="(isOpen: boolean) => { if (!isOpen) orderEdit.closeReview(); }"
      @retry="saveOrderEdit"
      @confirm="confirmOrderEdit()"
    />
    <OperatorManagerAuth
      v-if="editing"
      :open="editManagerOpen"
      action="order_edit_refund"
      :amount-q="editPreview?.settlement?.amount_q ?? null"
      :operator-name="activeOperator?.name || ''"
      :managers="pos?.managers || []"
      :busy="editBusy"
      :error="editChallenge?.code === 'manager_approval_invalid' ? editChallenge.message : ''"
      @update:open="(isOpen: boolean) => { editManagerOpen = isOpen; }"
      @authorize="(username: string, pin: string) => confirmOrderEdit({ username, pin })"
      @authorize-badge="(badge: string) => confirmOrderEdit({ badge })"
    />
    <PosDisplayPublisher :sources="displaySources" />
  </main>
</template>
