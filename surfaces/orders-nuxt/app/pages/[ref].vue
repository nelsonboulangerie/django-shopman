<script setup lang="ts">
import { useAlertDismissals } from "../../../operator-kit/app/composables/useAlertDismissals";
import OrderIFoodNegotiations from "~/components/OrderIFoodNegotiations.vue";
import ActionList from "~/components/ActionList.vue";
import OrderIFoodSummary from "~/components/OrderIFoodSummary.vue";
import OrderNotificationReceipts from "~/components/OrderNotificationReceipts.vue";
import OrderDetailPending from "~/components/OrderDetailPending.vue";
import { useGestorAccess } from "~/composables/useGestorAccess";
import { orderDetailDenial } from "~/presentation/gestorSections";
import { danfeLine } from "~/presentation/danfe";
// Detalhe do pedido no GESTOR. As seções (resumo, cliente, nota fiscal, itens,
// observação, nota da cozinha, histórico) são do `OperatorOrderDetail` do kit — a
// MESMA tela do detalhe da encomenda no PDV (decisão do dono, 28/09/2026). Aqui
// fica só o que é do Gestor: a faixa "O que falta neste pedido" (acima do kit), a barra
// de ações do fluxo, o iFood, o entregador, o
// editor da nota da cozinha e os diálogos. Lê a projeção no contexto "orders"
// (useOrderDetail); as ações vão pelo proxy do Django e a leitura se refaz.
import {
  appendTag,
  cardAuthorizationNotice,
  changeBackSuggestionQ,
  confirmationRemainingLabel,
  ifoodAcceptNotice,
  lucideIcon,
  onRoadLine,
  realtimeIndicator,
  splitRef,
  statusTone,
  undoLine,
} from "~/presentation/board";
import { moneyInput } from "../../../operator-kit/app/presentation/custody";
import type { ManagerAction } from "../../../operator-kit/app/presentation/managerAuth";
import { onMounted, onBeforeUnmount } from "vue";
import { settledRefresh } from "~/utils/settledRefresh";
import type { Action } from "~/generated/ordersContract";
import { ORDERS_HISTORY_TRAIL, ORDERS_QUEUE_TRAIL } from "~/presentation/orderTrails";
import { COURIER_CALL_HASH } from "~/presentation/courier";
import { COURIER_DIFFERENT_HASH } from "~/presentation/courierBack";
import { PROMISE_HASH } from "~/presentation/preorderList";
import { RESOLVE } from "~/presentation/orderPromise";
import { CANCEL_HASH, RESOLVE_HASH, parseNotifyHash, type NoticePick } from "~/presentation/promiseResolution";
import {
  pendingFocusKey,
  PROMISE_PENDING_KEY,
  REFUND_RETRY,
  refundRetrySentence,
  refundRetryToast,
} from "~/presentation/orderPending";
import { contactRequestNotice } from "~/presentation/contactRequest";
import { REFUND, refundToast } from "~/presentation/orderRefund";
import { ifoodChatNotice } from "~/presentation/ifoodWidget";
import { orderTicketMenuItem, stationPrints } from "~/presentation/orderTicket";
import { provideOrderTicketPrinter } from "~/composables/useOrderTicketPrint";
import { retentionNoPrinterReason, retentionReceiptMenuItem } from "~/presentation/retentionReceipt";
import { useRetentionReceiptPrint } from "~/composables/useRetentionReceiptPrint";
import { alertActions } from "../../../operator-kit/app/utils/alertActions";
import { formatClock } from "../../../operator-kit/app/presentation/clock";

definePageMeta({ key: (route) => route.path });
const route = useRoute();
const { location: queueLocation } = useOrdersContext();
// Quem abriu o pedido pelo Histórico volta para o Histórico, com o mesmo recorte.
const historyLocation = useState<{
  path: string;
  query: Record<string, string>;
} | null>("orders-history-location", () => null);
const fromHistory = computed(
  () => route.query?.from === "history" && Boolean(historyLocation.value),
);
const backLocation = computed(
  () => (fromHistory.value && historyLocation.value) || queueLocation.value,
);
const orderRef = computed(() => String(route.params.ref || ""));
// A trilha da lista de origem (`OperatorRecordNav`): a fila e o histórico gravam a
// ordem que mostram; o pedido anda dentro da que trouxe a pessoa, e o próximo pedido
// mantém o caminho de volta (`from=history`).
const recordTrailKey = computed(() =>
  fromHistory.value ? ORDERS_HISTORY_TRAIL : ORDERS_QUEUE_TRAIL,
);
function recordLocation(ref_: string) {
  return {
    path: `/${encodeURIComponent(ref_)}`,
    query: fromHistory.value ? { from: "history" } : {},
  };
}

const {
  readMetadata,
  order,
  deviceAgent,
  pending,
  error,
  forbidden,
  notFound,
  refresh,
  printDanfe,
  danfePrinting,
  busy,
  mutationError,
  confirm,
  advance,
  reject,
  cancel,
  returnOrder,
  markNotPickedUp,
  retryRefund,
  refundOrder,
  settleCash,
  equipmentBack,
  courierBack,
  undoHandoff,
  undoReady,
  requeueFiscal,
  retryIFoodAccept,
  resendPaymentLink,
  notifyCustomer,
  saveNotes,
  addComment,
  courierDispatchAgain,
  courierReminderDismiss,
  resolveContactRequest,
  courierCancel,
  courierCustody,
  courierQuote,
  managerChallenge,
  authorize,
  dismissManagerChallenge,
} = useOrderDetail(orderRef.value);

// Chamar entregador abre o MESMO sheet das Entregas (`CourierCallSheet`, #2876), com
// quem a casa sugere levar junto já marcado. Vindo do lembrete do cartão
// (`#courier-call`), a página abre já com o sheet.
const courierCall = useOrderCourierCall({ onCalled: () => refresh() });
const courierSheet = courierCall.sheet;
let courierArmed = false;
watch(
  () => Boolean(order.value?.courier?.can_dispatch),
  (can) => {
    if (!can || courierArmed || route.hash !== COURIER_CALL_HASH) return;
    courierArmed = true;
    void courierCall.open(order.value?.ref ?? orderRef.value);
  },
  { immediate: true },
);

// "O que falta neste pedido" (WP-G05): a faixa só aponta; o gesto é o que a página já
// tem. Cancelar a cobrança que venceu abre com o motivo marcado, como no cartão.
function onPendingAction(ref_: string) {
  if (ref_ === "requeue-fiscal") void requeueFiscal();
  else if (ref_ === "resend-payment-link") void resendPaymentLink();
  else if (ref_ === "print-danfe") void printDanfe();
  else if (ref_ === REFUND_RETRY) void submitRefundRetry();
  else if (ref_ === RESOLVE) resolveOpen.value = true;
  else if (ref_ === "cancel")
    void openDialog("cancel", {
      reasonKey: order.value?.payment_lapsed ? PAYMENT_NOT_CONFIRMED : "",
    });
}
// "Resolver" a promessa em risco (WP-G08): o botão mora na linha da promessa, na faixa
// "O que falta neste pedido", e abre o diálogo das escolhas. Tirar o item grava dali e
// o pedido é relido; cancelar o pedido inteiro abre o cancelar de sempre, com o motivo
// e o dinheiro.
const resolveOpen = ref(false);
// "Avisar o cliente" (WP-G07): pelo ⋯ do pedido, um diálogo com os três avisos. A
// recusa do envio fica escrita no diálogo, que segue aberto com a escolha marcada.
const noticeOpen = ref(false);
const noticeFailure = ref("");
// O aviso e os itens que abrem marcados quando o pedido chega do "Resolver" (WP-G08);
// pelo menu, nada vem marcado.
const noticePick = ref<NoticePick>({ kind: "", lines: [] });
const noticeAction = computed(() => projectedAction("customer-notice"));
function openNotice(pick: NoticePick = { kind: "", lines: [] }) {
  menuOpen.value = false;
  noticeFailure.value = "";
  noticePick.value = pick;
  noticeOpen.value = true;
}
function notifyFromResolve(_ref: string, pick: NoticePick) {
  openNotice(pick);
}
async function onSendNotice(inputs: Record<string, unknown>) {
  noticeFailure.value = "";
  if (await notifyCustomer(inputs)) noticeOpen.value = false;
  else noticeFailure.value = mutationError.value;
}
function cancelFromResolve() {
  void openDialog("cancel");
}
// A DANFE no ⋯ do pedido (P1-14): imprimir e reimprimir, o mesmo gesto do cartão.
const danfe = computed(() => (order.value ? danfeLine(order.value) : null));
// Quem só expede abre o pedido pelo sino: a recusa diz por quê e onde ele conduz o
// pedido (P1-20).
const { expeditesOnly, landingPath } = useGestorAccess();
const denial = computed(() =>
  orderDetailDenial(code.value.code, {
    expeditesOnly: expeditesOnly.value,
    landingPath: landingPath.value,
  }),
);
// A conta não abre este pedido: o cabeçalho não fala de conexão nem oferece o menu de um
// pedido que a pessoa não pode ler. "Sem conexão" em vermelho, ali, era mentira: a rede
// respondeu, quem não abre é a conta (visto na prévia do WP-G05).
const accessDenied = computed(() => forbidden.value && !order.value);

// Ouvidoria: o cliente avaliou mal e pediu para falar com o responsável. O caso fica
// aberto no pedido até alguém marcar "Resolvido", com uma frase do que foi feito.
const contactResolveOpen = ref(false);
async function onResolveContact(choice: { reason: string }) {
  if (await resolveContactRequest(choice.reason)) contactResolveOpen.value = false;
}

// A Via Pedido (P2-19): o mesmo papel do PDV, pela impressora desta estação.
const ticketPrinter = provideOrderTicketPrinter(deviceAgent);

// O recibo do valor retido (#3538): sai sozinho no fim do "Não retirado" e o menu
// reimprime. O cliente tem o mesmo recibo no link do pedido.
const retentionPrinter = useRetentionReceiptPrint(deviceAgent);

// Realtime: SSE push (filtrado a este pedido) + poll de 30s + wake-on-visibility.
// Mantém o painel da corrida (entregador/status) vivo sem F5.
// O push espera a rajada assentar: uma leitura por rajada, não uma por evento (GES-17).
// Conta que não abre o detalhe (403 de permissão): reler não concede nada, e o servidor
// não precisa receber a mesma recusa a cada evento ou a cada 30 s.
const pushRefresh = settledRefresh(() => (forbidden.value ? undefined : refresh()));
onBeforeUnmount(() => pushRefresh.cancel());
const { realtime } = useOrderEvents(orderRef.value, pushRefresh);

// Próximo foco (F4 do laudo do Gestor): o aviso com prazo ("Responder") e o link da
// Fila chegam com `#ifood-negotiations`. Abrir o pedido não basta: a página vai até a
// resposta e o foco de teclado fica na decisão. O bloco só existe depois da leitura,
// por isso a chave nasce quando as negociações chegam. É chegada com destino, não
// primeira pintura: mesmo que o navegador já tenha rolado pelo `#`, o teclado vai para
// a decisão (o `reveal` explícito; a fonte reativa pularia o foco com o bloco à vista).
const IFOOD_NEGOTIATIONS = "ifood-negotiations";
// O aviso "o aceite não chegou ao iFood" chega com `#ifood-accept`: o foco vai ao
// Tentar de novo, com o prazo do iFood à vista.
const IFOOD_ACCEPT = "ifood-accept";
// A lista de Encomendas e o aviso do painel chegam com `#promise` (WP-G08): a página
// vai à linha da promessa em risco, na faixa "O que falta neste pedido", com o teclado
// no primeiro gesto dela ("Resolver"). O "Cancelar o pedido inteiro" do diálogo do
// painel chega com `#cancel` e abre o cancelar (mais abaixo); se o pedido não pode mais
// ser cancelado, a página vai à mesma linha, onde o "Resolver" diz o que ainda dá.
const focusKey = computed(() => {
  if (
    route.hash === `#${IFOOD_NEGOTIATIONS}` &&
    order.value?.ifood_negotiations?.length
  )
    return IFOOD_NEGOTIATIONS;
  if (route.hash === `#${IFOOD_ACCEPT}` && order.value?.ifood_accept_failed)
    return IFOOD_ACCEPT;
  const toPromise =
    route.hash === PROMISE_HASH ||
    (route.hash === CANCEL_HASH && order.value?.can_cancel === false);
  if (
    toPromise &&
    order.value?.pending?.some((item) => item.key === PROMISE_PENDING_KEY)
  )
    return pendingFocusKey(PROMISE_PENDING_KEY);
  return null;
});
const { reveal } = useNextFocus();
watch(
  focusKey,
  (key, previous) => {
    if (key && key !== previous) reveal(key);
  },
  { immediate: true, flush: "post" },
);

// O rascunho do comentário mora aqui (o aviso de texto não salvo é da página);
// o campo é do `OperatorOrderDetail`, que só o mostra com a ação `comment`.
const comment = ref("");
async function submitComment(note: string) {
  const ok = await addComment(note);
  if (ok) comment.value = "";
}

const code = computed(() => splitRef(orderRef.value));

// O detalhe mantém o operador no Gestor: a ficha 360 agora também edita o cadastro.
const customerHref = computed(() =>
  order.value?.customer_ref
    ? `/customers/${encodeURIComponent(order.value.customer_ref)}`
    : "",
);

// kitchen-note editor (seeded from the projection; saved by "Salvar nota" or along
// with Aceitar/Avançar, see `flushKitchenNote`). The note:
// preset tags one-tap-appended + free text — is shown on the KDS ticket.
const projectedAction = (ref_: string) =>
  order.value?.actions?.find((action) => action.ref === ref_);
// O avanço que a tela mostra como botão. "Marcar pronto" com a Cozinha
// trabalhando vem como ``priority: "menu"``: o pronto chega sozinho quando ela
// conclui, e o gesto à mão mora no menu do pedido (⋯), não na barra.
// O mesmo vale para o "Adiantar" da encomenda que ainda espera a hora da Cozinha
// (WP-G02, ``priority: "secondary"``): o gesto existe, à vista, mas não é o do momento.
const advanceAction = computed(() => {
  const action = projectedAction("advance");
  return action && action.priority === "primary" ? action : undefined;
});
const menuAdvance = computed(() => {
  const action = projectedAction("advance");
  return action && action.priority !== "primary" ? action : undefined;
});
const menuOpen = ref(false);
async function onMenuAdvance() {
  menuOpen.value = false;
  if (await flushKitchenNote()) advance();
}
// "O sistema fez · desfazer": a mesma linha do card.
const nowMs = useNowTick();
const undo = computed(() =>
  order.value ? undoLine(order.value, nowMs.value) : null,
);
function onUndo() {
  if (undo.value?.action === "undo_handoff") undoHandoff();
  else undoReady();
}
// A saída tocada, ainda na janela: o Desfazer ocupa o lugar do botão que a fez (o
// primário do cabeçalho na mesa, a ação na base no celular), com o fundo que esvazia.
const handoffUndo = computed(() =>
  undo.value?.kind === "handoff" && undo.value.canUndo ? undo.value : null,
);

// Pedido encerrado (ou quem não pode gerenciar): a nota da cozinha fica só de
// leitura. O servidor desliga a ação `notes`; o editor sai junto, para a tela não
// prometer "Aparece no ticket da cozinha" num ticket que já não existe.
const notesEditable = computed(() => projectedAction("notes")?.enabled === true);
const notes = ref("");
const notesBase = ref("");
const notesRevision = ref("");
const notesDirty = computed(() => notes.value !== notesBase.value);
const notesConflict = computed(
  () =>
    notesDirty.value && (order.value?.kitchen_note || "") !== notesBase.value,
);
function acceptLatestNotesBase() {
  notesBase.value = order.value?.kitchen_note || "";
  notesRevision.value = order.value?.revisions?.kitchen_note || "";
}
function useLatestNotes() {
  acceptLatestNotesBase();
  notes.value = notesBase.value;
}
watch(
  order,
  (o) => {
    if (o && !notesDirty.value) {
      notes.value = o.kitchen_note || "";
      notesBase.value = notes.value;
      notesRevision.value = o.revisions?.kitchen_note || "";
    }
  },
  { immediate: true },
);
async function saveKitchenNote() {
  const submitted = notes.value;
  if (await saveNotes(submitted, notesRevision.value)) {
    notesBase.value = submitted;
    if (notes.value === submitted && !error.value) {
      notes.value = order.value?.kitchen_note || "";
      notesBase.value = notes.value;
    }
    if (!error.value)
      notesRevision.value = order.value?.revisions?.kitchen_note || "";
  }
}
// A nota da cozinha vai JUNTO com o gesto do momento (beta 06/11): o atalho
// "Bem assado" só preenchia o rascunho, o operador tocava Aceitar sem ver o
// "Salvar nota" e o ticket da Cozinha saía sem ela. Rascunho pendente se grava
// ANTES do Aceitar/Avançar; se a gravação falha (ou a nota mudou por outra mão),
// o gesto para ali e o aviso fica no bloco, com o texto preservado.
async function flushKitchenNote(): Promise<boolean> {
  if (!notesDirty.value || !notesEditable.value) return true;
  if (notesConflict.value) {
    useSonner.error(
      "A nota da cozinha mudou enquanto você escrevia. Escolha qual texto fica antes de seguir.",
    );
    return false;
  }
  await saveKitchenNote();
  return !notesDirty.value;
}
const reasonDirty = ref(false);
const negotiationDirty = ref(false);
const hasUnsavedText = computed(
  () =>
    notesDirty.value ||
    Boolean(comment.value.trim()) ||
    reasonDirty.value ||
    negotiationDirty.value,
);
// Session-only drafts: leaving requires an explicit discard while text is dirty.
const confirmDiscard = useConfirm();

// "Chamar de novo": a frase da confirmação vem do servidor (a Action), uma só.
const confirmDispatchAgain = useConfirm();
// A cotação diz que está cotando, e a falha vira aviso no painel do entregador.
const quoting = ref(false);
const quoteError = ref("");
async function onCourierQuote() {
  if (quoting.value) return;
  quoting.value = true;
  quoteError.value = "";
  try {
    if (!(await courierQuote()))
      quoteError.value =
        mutationError.value || "Tente de novo em instantes.";
  } finally {
    quoting.value = false;
  }
}
async function onCourierDispatchAgain() {
  const action = order.value?.actions?.find(
    (item) => item.ref === "courier-dispatch-again",
  );
  const description = String(
    (action?.confirmation as { description?: string } | undefined)
      ?.description || "",
  );
  const go = await confirmDispatchAgain({
    tone: "primary",
    title: "Chamar o entregador de novo?",
    description,
    confirmLabel: "Chamar de novo",
    cancelLabel: "Voltar",
  });
  if (go) await courierDispatchAgain();
}
onBeforeRouteLeave(() => {
  if (!hasUnsavedText.value) return true;
  return confirmDiscard({
    title: "Sair sem salvar o texto deste pedido?",
    description:
      "O que você digitou neste pedido e ainda não salvou se perde: observação para a cozinha, comentário, motivo ou resposta ao iFood.",
    confirmLabel: "Descartar e sair",
  });
});
function beforeUnload(event: BeforeUnloadEvent) {
  if (!hasUnsavedText.value) return;
  event.preventDefault();
  event.returnValue = "";
}
onMounted(() => window.addEventListener("beforeunload", beforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", beforeUnload));
// Store-configured kitchen-note tags (Admin/Unfold). One tap appends the tag to the
// note, preserving the free text; already-present tags aren't duplicated.
const noteTags = computed(() => order.value?.kitchen_note_tags ?? []);
function applyNoteTag(tag: string) {
  notes.value = appendTag(notes.value, tag);
}

// reject + cancel + settle dialogs. Reject/cancel share OrderReasonDialog: one canonical
// reason list (`cancel_reasons`) in every channel; on iFood orders the server already
// left out the reasons iFood does not offer, and maps the reason to iFood's code.
const dialog = ref<
  | ""
  | "reject"
  | "cancel"
  | "settle"
  | "dispatch"
  | "courier-back"
  | "courier-different"
  | "return"
  | "no-show"
  | "refund"
>("");
// O motivo já marcado quando a tela sabe o porquê: cancelar o Pix vencido abre com
// "Pagamento não confirmado" (o operador ainda pode trocar).
const PAYMENT_NOT_CONFIRMED = "payment_not_confirmed";
const cancelInitialKey = ref("");
const cashDrafts = useOrderCashDrafts();
const settlementDraft = computed(
  () =>
    cashDrafts.settlements.value[orderRef.value] ?? {
      amount: "",
      changeBack: order.value?.change_back_pending
        ? moneyInput(changeBackSuggestionQ(order.value))
        : "",
      equipmentBack: false,
      revision: String(settleAction.value?.payload_schema.base_revision || ""),
      custody: String(settleAction.value?.confirmation.description || ""),
    },
);
const dispatchDraft = computed(
  () =>
    cashDrafts.dispatches.value[orderRef.value] ?? {
      amount: moneyInput(order.value?.change_out_suggested_q ?? 0),
      equipment: [] as string[],
    },
);
const amount = computed({
  get: () => settlementDraft.value.amount,
  set: (v: string) => {
    settlementDraft.value.amount = v;
  },
});
const settleAction = computed(() =>
  order.value?.actions.find((action) => action.ref === "settle-delivery-cash"),
);
const settleRevision = computed(() => settlementDraft.value.revision);
const settleCustody = computed(() => settlementDraft.value.custody);
const settleChanged = computed(
  () =>
    settleRevision.value !==
    String(settleAction.value?.payload_schema.base_revision || ""),
);
function reviewSettleCustody() {
  settlementDraft.value.revision = String(
    settleAction.value?.payload_schema.base_revision || "",
  );
  settlementDraft.value.custody = String(
    settleAction.value?.confirmation.description || "",
  );
}
// troco da entrega: o que voltou (acerto) e o que o entregador leva (despacho)
const changeBack = computed({
  get: () => settlementDraft.value.changeBack,
  set: (v: string) => {
    settlementDraft.value.changeBack = v;
  },
});
const changeOut = computed({
  get: () => dispatchDraft.value.amount,
  set: (v: string) => {
    dispatchDraft.value.amount = v;
  },
});
const asksChangeBack = computed(() =>
  Boolean(order.value?.change_back_pending),
);
// Pronto + delivery + a loja sugere troco: o despacho pergunta antes de avançar
// (o servidor recusa com 409 se ninguém disser quanto saiu).
const dispatchAsksChange = computed(
  () =>
    order.value?.status === "ready" &&
    (order.value?.change_out_suggested_q ?? 0) > 0,
);
// ...ou o canal deixa levar a maquininha: o despacho oferece.
const dispatchAsks = computed(
  () =>
    dispatchAsksChange.value ||
    (order.value?.status === "ready" &&
      (order.value?.equipment_options.length ?? 0) > 0),
);
const dispatchEquipment = computed({
  get: () => dispatchDraft.value.equipment,
  set: (v: string[]) => {
    dispatchDraft.value.equipment = v;
  },
});
const dispatchEquipmentOptions = computed(() =>
  (order.value?.equipment_options ?? []).map((option) => ({
    value: option.ref,
    label: option.label,
    hint: option.reason || undefined,
    disabled: option.enabled === false,
  })),
);
const settleEquipmentBack = computed({
  get: () => settlementDraft.value.equipmentBack,
  set: (v: boolean) => {
    settlementDraft.value.equipmentBack = v;
  },
});
const asksEquipmentBack = computed(() =>
  Boolean(order.value?.equipment_back_pending),
);
function updateDispatchEquipment(next: string[]) {
  const added = next.find((ref_) => !dispatchEquipment.value.includes(ref_));
  dispatchEquipment.value = added?.startsWith("card_machine:")
    ? [...next.filter((ref_) => !ref_.startsWith("card_machine:")), added]
    : next;
}
// The canonical reject/cancel reasons (one list, in the backend).
const cancelReasons = computed(() => order.value?.cancel_reasons ?? []);

async function openDialog(
  kind: "reject" | "cancel" | "settle" | "dispatch",
  options: { reasonKey?: string } = {},
) {
  cancelInitialKey.value = kind === "cancel" ? (options.reasonKey ?? "") : "";
  if (kind === "settle")
    cashDrafts.settlement(orderRef.value, settlementDraft.value);
  if (kind === "dispatch")
    cashDrafts.dispatch(orderRef.value, dispatchDraft.value);
  dialog.value = kind;
}

// OrderReasonDialog emits the chosen reason key + the internal note; we route to the
// right action, then reconcile.
async function submitReason(payload: { reasonKey: string; internalNote: string }) {
  let ok = false;
  if (dialog.value === "reject") ok = await reject(payload);
  else if (dialog.value === "cancel") ok = await cancel(payload);
  if (ok) dialog.value = "";
}

// Cancelar pedido PAGO pede segunda assinatura. O diálogo é o MESMO do PDV
// (`OperatorManagerAuth`, no operator-kit): mesma lista, mesmo teclado, mesmo
// crachá. Antes disto o gerente lia "Falha na ação" e não tinha onde assinar.
//
// ⚠️ Fecha o diálogo do MOTIVO também. `submitReason` só fecha `if (ok)`, e o
// desafio devolve `false` de propósito — o motivo precisa sobreviver por baixo
// da assinatura. Só que, com o cancelamento já feito, ninguém o fechava: o
// gerente assinava, o pedido cancelava, e a tela voltava a mostrar "Cancelar
// pedido" com o Confirmar aceso sobre um pedido JÁ cancelado. Achado na prova
// de navegador — nenhum teste de componente ou de composable alcança este
// estado, porque `dialog` é estado da PÁGINA.
// Devolução: o diálogo diz o valor e o destino do dinheiro; o PIN vem depois, no
// mesmo `OperatorManagerAuth`, com a mesma frase (`returnMoneySentence`).
const RETURNABLE_STATUSES = new Set(["delivered", "completed"]);
const returnMoneySentence = ref("");
async function submitReturn(payload: {
  items: { line_id: string; qty: string }[];
  reason: string;
  contract: Action;
  moneySentence: string;
}) {
  returnMoneySentence.value = payload.moneySentence;
  if (await returnOrder(payload, payload.contract)) {
    dialog.value = "";
    useSonner.success("Devolução registrada.");
  }
}

// Não retirado (WP-G11): a porta existe quando o servidor manda a ação `no-show`
// no detalhe (pedido pronto, de retirada, fora do iFood); a tela não repete a
// régua. O diálogo lê a prévia e confirma com a ação DELA; o PIN vem depois, no
// mesmo `OperatorManagerAuth`, com a frase do dinheiro do servidor.
const noShowAction = computed(() => projectedAction("no-show"));
const noShowMoneySentence = ref("");
async function submitNoShow(payload: { contract: Action; moneySentence: string }) {
  noShowMoneySentence.value = payload.moneySentence;
  if (await markNotPickedUp(payload.contract)) onNoShowDone();
}
async function onNoShowDone() {
  dialog.value = "";
  useSonner.success("Pedido encerrado como não retirado.");
  // Ficou dinheiro com a loja: o recibo sai agora, na impressora desta estação.
  await refresh();
  const done = order.value;
  if (!done?.retention_receipt_printable || done.retention_receipt_printed) return;
  if (stationPrints(deviceAgent.value)) await retentionPrinter.print(done.ref);
  else useSonner.info(`O recibo do valor retido não saiu aqui. ${retentionNoPrinterReason(deviceAgent.value)}`);
}

// Tentar o estorno de novo (WP-G13): o botão mora na linha "Estorno não saiu" da faixa.
// Não há diálogo próprio: o valor é do servidor, e o gerente o lê no MESMO
// `OperatorManagerAuth`. `true` do gesto diz que a tentativa foi gravada; se o dinheiro
// voltou, quem diz é o pedido relido. A recusa do meio de pagamento não vira aviso
// solto: o servidor a escreve na própria linha (`failure`).
const refundRetrying = ref(false);
async function submitRefundRetry() {
  refundRetrying.value = true;
  try {
    if (await retryRefund()) onRefundRetryDone();
  } finally {
    refundRetrying.value = false;
  }
}
function onRefundRetryDone() {
  const told = refundRetryToast(order.value?.cancelled_money, order.value?.pending);
  if (told) useSonner.success(told);
}

// Estornar UM pedido (#2727, item 5): a exceção financeira do Gerente. A porta só
// existe quando o servidor manda a ação `refund` (quem tem a permissão, pedido com
// cobrança online paga). O diálogo lê a prévia (os valores DESTA cobrança), e o
// recibo diz se o dinheiro voltou; a recusa do meio de pagamento vira o aviso, e a
// tentativa fica na linha do tempo do pedido.
const refundAction = computed(() => projectedAction(REFUND));
async function submitRefund(payload: { contract: Action; amountQ: number; intentRef?: string }) {
  const receipt = await refundOrder(payload.contract, payload.amountQ, payload.intentRef);
  if (!receipt) return;
  dialog.value = "";
  const told = refundToast(receipt);
  if (told?.tone === "success") useSonner.success(told.text);
  else if (told) useSonner.error(told.text);
}

// O ato que o gerente assina e a frase que ele lê, pelo gesto que pediu a assinatura.
const managerAuthAction = computed<ManagerAction>(() => {
  if (managerChallenge.value?.action === "return") return "order_return";
  if (managerChallenge.value?.action === "courier-back") return "order_return";
  if (managerChallenge.value?.action === "no-show") return "order_no_show";
  if (managerChallenge.value?.action === REFUND_RETRY) return "refund_retry";
  return "cancel_order";
});
const managerAuthDetail = computed(() => {
  if (managerChallenge.value?.action === "return") return returnMoneySentence.value;
  if (managerChallenge.value?.action === "courier-back") return "A sacola voltou e a venda não entra no caixa.";
  if (managerChallenge.value?.action === "no-show") return noShowMoneySentence.value;
  if (managerChallenge.value?.action === REFUND_RETRY)
    return refundRetrySentence(
      order.value?.cancelled_money,
      order.value?.actions?.find((item) => item.ref === REFUND_RETRY),
    );
  return order.value?.cancel_money_effect || "";
});
// A espera longa que o gerente não vê: o gesto fala com o meio de pagamento.
const managerAuthBusyText = computed(() => {
  if (managerAuthAction.value === "refund_retry")
    return "Pedindo o estorno ao meio de pagamento. Leva alguns segundos.";
  if (managerAuthAction.value === "cancel_order" && order.value?.cancel_waits_for_gateway)
    return "Cancelando e falando com o meio de pagamento. Leva alguns segundos.";
  return "";
});

async function signed(approval: Record<string, string>) {
  // O desafio some quando a assinatura vale: o gesto assinado se lê antes.
  const signedAction = managerChallenge.value?.action;
  refundRetrying.value = signedAction === REFUND_RETRY;
  try {
    if (!(await authorize(approval))) return;
  } finally {
    refundRetrying.value = false;
  }
  if (signedAction === "no-show") onNoShowDone();
  else if (signedAction === REFUND_RETRY) onRefundRetryDone();
  else dialog.value = "";
}
async function signWithPin(username: string, pin: string) {
  await signed({ username, pin });
}
async function signWithBadge(badge: string) {
  await signed({ badge });
}

async function submitSettle() {
  const back = asksChangeBack.value
    ? changeBack.value.trim() || "0"
    : undefined;
  const ok = await settleCash(
    amount.value.trim(),
    back,
    asksEquipmentBack.value && settleEquipmentBack.value,
    settleRevision.value,
  );
  if (ok) {
    cashDrafts.clear("settlement", orderRef.value);
    dialog.value = "";
  }
}

async function onCourierBack(different?: Record<string, unknown>) {
  if (await courierBack(different)) dialog.value = "";
}
// Voltou diferente: a pergunta por pedido, quando há pagamento na porta.
const courierDifferent = computed(() => Boolean(order.value?.courier_return_stops?.length));
function onCourierBackDifferent() {
  dialog.value = courierDifferent.value ? "courier-different" : "";
}
watch(
  () => route.hash === COURIER_DIFFERENT_HASH && courierDifferent.value,
  (arrive) => {
    if (arrive && !dialog.value) dialog.value = "courier-different";
  },
  { immediate: true },
);

async function onAdvance() {
  if (!(await flushKitchenNote())) return;
  if (dispatchAsks.value) openDialog("dispatch");
  else advance();
}

async function submitDispatch(value: string | null) {
  const changeOut = dispatchAsksChange.value
    ? (value ?? "").trim() || "0"
    : undefined;
  const ok = await advance(changeOut, dispatchEquipment.value);
  if (ok) {
    cashDrafts.clear("dispatch", orderRef.value);
    dialog.value = "";
  }
}

// Estação travada pelo servidor: não é "pedido não encontrado".
const { denied: stationLocked } = useStationLock();
// Conferência das sacolas (P1-13): no detalhe, toda sacola bipada é conferida
// contra ESTE pedido; a de outro pedido é o aviso forte.
const volumeCheck = useVolumeCheck({
  fixedRef: () => orderRef.value,
  enabled: () => !stationLocked.value,
  onChecked: () => refresh(),
});

// ── O cabeçalho de uma linha e o gesto do momento (G14/G15) ─────────────────
// A régua da suíte (`useScreen` do kit): mesa no servidor e na hidratação, a largura
// real depois. Por isso a barra do topo, o estado escrito e a ação na base decidem pelo
// CSS (`md:hidden`/`max-md:hidden`), não por ela: o celular já nasce no layout do
// celular. Ela fica só no que é comportamento: a direção da gaveta (aberta depois de
// montar) e a posição do dispositivo (`useOutsideStore`).
const { belowMd: isPhone } = useScreen();
// "Marcar como entregue" ao lado de "Entregador voltou": a alternativa ao primário.
const courierBackAdvance = computed(() =>
  primary.value?.key === "courier-back" ? advanceAction.value : undefined,
);
function menuDo(fn: () => unknown) {
  menuOpen.value = false;
  void fn();
}
const detailMenuItems = computed(() => [
  {
    label: "Atualizar",
    icon: "i-lucide-refresh-cw",
    loading: pending.value,
    "data-action": "refresh",
    onSelect: () => refresh(),
  },
  // No celular o avanço secundário mora aqui; do `md` para cima ele é botão à vista no
  // cabeçalho (dono, 14/11/2026: o que é útil não fica escondido com espaço de sobra).
  ...(menuAdvance.value && isPhone.value
    ? [
        {
          label: menuAdvance.value.label,
          description:
            "O pronto vem sozinho quando a Cozinha conclui. Use para a estação sem tela.",
          icon: "i-lucide-check",
          "data-action": "advance",
          disabled: busy.value || !menuAdvance.value.enabled,
          title: menuAdvance.value.reason || undefined,
          onSelect: onMenuAdvance,
        },
      ]
    : []),
  ...(order.value
    ? [
        {
          ...orderTicketMenuItem(deviceAgent.value, {
            printing: ticketPrinter.isPrinting(order.value.ref),
          }),
          "data-action": "order-ticket",
          onSelect: () => menuDo(() => ticketPrinter.print(orderRef.value)),
        },
      ]
    : []),
  ...(order.value?.retention_receipt_printable
    ? [
        {
          ...retentionReceiptMenuItem(deviceAgent.value, {
            printing: retentionPrinter.printing.value,
            printed: order.value.retention_receipt_printed,
          }),
          "data-action": "retention-receipt",
          onSelect: () => menuDo(async () => {
            await retentionPrinter.print(orderRef.value);
            await refresh();
          }),
        },
      ]
    : []),
  ...(courierBackAdvance.value && isPhone.value
    ? [
        {
          label: courierBackAdvance.value.label,
          // O que saiu pode ser só o troco, só a maquininha ou o dinheiro a
          // receber: a frase vale para qualquer combinação.
          description: "O que saiu com o entregador continua em aberto.",
          icon: "i-lucide-check",
          "data-action": "advance",
          disabled: busy.value || !courierBackAdvance.value.enabled,
          title: courierBackAdvance.value.reason || undefined,
          onSelect: () => menuDo(onAdvance),
        },
      ]
    : []),
  ...(order.value?.can_settle_delivery_cash && primary.value?.key !== "settle"
    ? [
        {
          label:
            order.value.fulfillment_type === "pickup"
              ? "Receber na retirada"
              : "Acertar entrega",
          icon: "i-lucide-banknote",
          "data-action": "settle",
          disabled: busy.value || !settleAction.value?.enabled,
          title: settleAction.value?.reason || undefined,
          onSelect: () => menuDo(() => openDialog("settle")),
        },
      ]
    : []),
  ...(order.value?.equipment_back_pending
    ? [
        {
          label: "Maquininha voltou",
          icon: "i-lucide-smartphone-nfc",
          "data-action": "equipment-back",
          disabled: busy.value || !projectedAction("equipment-back")?.enabled,
          title: projectedAction("equipment-back")?.reason || undefined,
          onSelect: () => menuDo(equipmentBack),
        },
      ]
    : []),
  ...(order.value?.fiscal_status === "failed"
    ? [
        {
          label: "Reprocessar NFC-e",
          icon: "i-lucide-file-text",
          "data-action": "requeue-fiscal",
          disabled: busy.value || !projectedAction("requeue-fiscal")?.enabled,
          title: projectedAction("requeue-fiscal")?.reason || undefined,
          onSelect: () => menuDo(requeueFiscal),
        },
      ]
    : []),
  ...(danfe.value
    ? [
        {
          label:
            danfePrinting.value || danfe.value.sending
              ? "Imprimindo…"
              : danfe.value.action,
          description: danfe.value.status,
          icon: "i-lucide-printer",
          "data-action": "print-danfe",
          disabled: danfePrinting.value || danfe.value.sending,
          onSelect: () => menuDo(printDanfe),
        },
      ]
    : []),
  ...(noticeAction.value
    ? [
        {
          label: "Avisar o cliente",
          description: noticeAction.value.enabled
            ? "Vai atrasar, faltou um item ou precisamos remarcar."
            : noticeAction.value.reason,
          icon: "i-lucide-message-circle-warning",
          "data-action": "customer-notice",
          disabled: busy.value || !noticeAction.value.enabled,
          onSelect: () => openNotice(),
        },
      ]
    : []),
  ...(order.value?.can_resend_payment_link
    ? [
        {
          label: "Reenviar link de pagamento",
          icon: "i-lucide-send",
          "data-action": "resend-payment-link",
          disabled: busy.value,
          onSelect: () => menuDo(resendPaymentLink),
        },
      ]
    : []),
  // Devolução depois da venda (WP-G12): pedido entregue ou concluído, fora do
  // iFood (lá o reembolso é do portal deles). A régua inteira é da prévia do
  // servidor, que o diálogo lê ao abrir; aqui só se decide se a porta aparece.
  ...(order.value &&
  RETURNABLE_STATUSES.has(order.value.status) &&
  order.value.channel_ref !== "ifood"
    ? [
        {
          label: "Registrar devolução (pede gerente)",
          icon: "i-lucide-undo-2",
          "data-action": "return",
          disabled: busy.value,
          onSelect: () => menuDo(() => (dialog.value = "return")),
        },
      ]
    : []),
  // Não retirado (WP-G11): o servidor decide se a porta existe (a ação `no-show`
  // do detalhe) e se já pode ser tocada. Antes da hora ela fica no lugar,
  // desabilitada, dizendo a partir de quando.
  ...(noShowAction.value
    ? [
        {
          label: "Não retirado (pede gerente)",
          description:
            (!noShowAction.value.enabled && noShowAction.value.reason) || undefined,
          icon: "i-lucide-package-x",
          "data-action": "no-show",
          disabled: busy.value || !noShowAction.value.enabled,
          title: noShowAction.value.reason || undefined,
          onSelect: () => menuDo(() => (dialog.value = "no-show")),
        },
      ]
    : []),
  // Estornar (#2727, item 5): só a quem tem a permissão, e o servidor diz se já pode.
  ...(refundAction.value
    ? [
        {
          label: "Estornar",
          description:
            (!refundAction.value.enabled && refundAction.value.reason) || undefined,
          icon: "i-lucide-rotate-ccw",
          "data-action": "refund",
          color: "error" as const,
          disabled: busy.value || !refundAction.value.enabled,
          title: refundAction.value.reason || undefined,
          onSelect: () => menuDo(() => (dialog.value = "refund")),
        },
      ]
    : []),
  ...(order.value?.can_cancel
    ? [
        {
          label: order.value.cancel_requires_approval
            ? "Cancelar pedido (pede gerente)"
            : "Cancelar pedido",
          icon: "i-lucide-ban",
          "data-action": "cancel",
          color: "error" as const,
          disabled: busy.value,
          onSelect: () => menuDo(() => openDialog("cancel")),
        },
      ]
    : []),
]);
const rejectAction = computed(() => projectedAction("reject"));
/** A ação primária do pedido agora: aceitar, o próximo passo do fluxo ou o acerto. O
 *  servidor decide se vale; travada, ela continua no lugar dizendo por quê. */
const primary = computed(() => {
  const o = order.value;
  if (!o) return null;
  const confirmAction = projectedAction("confirm");
  if (confirmAction)
    return {
      key: "confirm" as const,
      label: "Aceitar",
      icon: "lucide:check",
      enabled: confirmAction.enabled,
      reason: confirmAction.reason,
    };
  // Na rua com troco ou maquininha: o gesto do momento é o MESMO do cartão,
  // "Entregador voltou", que fecha a saída inteira. "Marcar como entregue" fecha só a
  // metade e fica no menu, com o aviso do que continua em aberto.
  const back = projectedAction("courier-back");
  if (back)
    return {
      key: "courier-back" as const,
      label: back.label,
      icon: "lucide:undo-2",
      enabled: back.enabled,
      reason: back.reason,
    };
  const advance = advanceAction.value;
  if (advance) {
    return advance.enabled
      ? {
          key: "advance" as const,
          label: advance.label,
          icon: "lucide:arrow-right",
          enabled: true,
          reason: "",
        }
      : {
          // Travado, o botão continua com o nome do gesto: o motivo é um fato só e
          // mora na faixa "O que falta neste pedido" (P1-16, P2-26).
          key: "advance" as const,
          label: advance.label,
          icon: "lucide:lock",
          enabled: false,
          reason: advance.reason,
        };
  }
  if (o.can_settle_delivery_cash) {
    return {
      key: "settle" as const,
      label:
        o.fulfillment_type === "pickup"
          ? "Receber na retirada"
          : "Acertar entrega",
      icon: "lucide:banknote",
      enabled: Boolean(settleAction.value?.enabled),
      reason: settleAction.value?.reason || "",
    };
  }
  return null;
});
// A base do celular: a ação primária e o "Recusar" como dados do `OperatorActionBar`.
const rejectThumb = computed(() =>
  rejectAction.value
    ? {
        label: "Recusar",
        disabled: busy.value || !rejectAction.value.enabled,
        onSelect: () => openDialog("reject"),
      }
    : undefined,
);
const thumbAction = computed(() => {
  const h = handoffUndo.value;
  // A saída tocada: a MESMA ação na base, só com o texto trocado e o prazo.
  if (h)
    return {
      label: "Desfazer",
      icon: "i-lucide-undo-2",
      ariaLabel: `Desfazer: ${h.label}`,
      disabled: busy.value,
      timed: { until: h.untilIso, since: h.sinceIso || undefined },
      onSelect: onUndo,
    };
  const p = primary.value;
  // Sem ação primária, o "Recusar" é a ação do momento.
  if (!p) return rejectThumb.value ?? null;
  return {
    label: p.label,
    icon: p.icon.replace("lucide:", "i-lucide-"),
    disabled: busy.value || !p.enabled,
    reason: p.enabled ? "" : p.reason,
    onSelect: runPrimary,
  };
});
// O estado escrito que vale em toda largura (as pílulas de pagamento são só do celular).
// O chat do cliente iFood (DEV-2026-019): o widget sobe na casca (app.vue); o
// detalhe só diz onde ele está, ou que não carregou.
const ifoodWidget = useIFoodWidget();
const ifoodChat = computed(() =>
  ifoodChatNotice(ifoodWidget.state.value, order.value?.channel_ref === "ifood"),
);
// No detalhe de um pedido iFood o botão do iFood aparece sempre, mesmo depois da
// entrega: o cliente também escreve depois (DEV-2026-023).
watch(
  () => order.value?.channel_ref === "ifood",
  (isIFood) => ifoodWidget.setViewingIFoodOrder(isIFood),
  { immediate: true },
);
onBeforeUnmount(() => ifoodWidget.setViewingIFoodOrder(false));
// O aceite que não chegou ao iFood (P1-3): o fato, o prazo dele contando e o reenvio.
const acceptNotice = computed(() =>
  order.value ? ifoodAcceptNotice(order.value, nowMs.value) : null,
);
// O que saiu com o entregador, a mesma linha do cartão (troco e maquininha): sem
// ela, o detalhe oferecia fechar a entrega sem mostrar o que ainda está na rua.
const custodyLines = computed(() => {
  const o = order.value;
  if (!o || !["dispatched", "delivered"].includes(o.status)) return [];
  return [
    { key: "change", icon: "lucide:coins", text: o.change_label },
    {
      key: "equipment",
      icon: o.equipment_label ? "lucide:smartphone-nfc" : "lucide:bike",
      text: onRoadLine(o),
    },
  ].filter((line) => line.text);
});
// Pix ou link vencido: o avanço não destrava mais sozinho. O próximo passo vem
// pronto na faixa "O que falta": cancelar com o motivo já marcado.
const cancelUnpaid = computed(() =>
  Boolean(order.value?.payment_lapsed && order.value?.can_cancel),
);
function openCancelUnpaid() {
  void openDialog("cancel", { reasonKey: PAYMENT_NOT_CONFIRMED });
}
// O cartão da Fila chega com `#cancel-unpaid`: o diálogo abre com o motivo marcado.
const CANCEL_UNPAID_HASH = "#cancel-unpaid";
watch(
  () => route.hash === CANCEL_UNPAID_HASH && cancelUnpaid.value,
  (arrive) => {
    if (arrive && !dialog.value) openCancelUnpaid();
  },
  { immediate: true },
);
// O "Avisar o cliente" do diálogo "Resolver" do painel chega com `#notify=...`: o
// diálogo do G07, com o aviso e os itens em risco marcados.
watch(
  () => (noticeAction.value?.enabled ? parseNotifyHash(route.hash) : null),
  (pick) => {
    if (pick && !noticeOpen.value) openNotice(pick);
  },
  { immediate: true },
);
// O "Resolver no Gestor" das Encomendas do PDV chega com `#resolve`: o diálogo das
// escolhas abre, se a promessa ainda está em risco e a pessoa pode resolver.
watch(
  () =>
    route.hash === RESOLVE_HASH &&
    order.value?.promise?.state === "at_risk" &&
    Boolean(order.value?.promise?.actions?.some((action) => action.ref === RESOLVE && action.enabled)),
  (arrive) => {
    if (arrive && !resolveOpen.value) resolveOpen.value = true;
  },
  { immediate: true },
);
// O "Cancelar o pedido inteiro" do diálogo "Resolver" do painel chega com `#cancel`
// (WP-G08): o MESMO diálogo do menu do pedido, com o motivo por escolher e a régua do
// gerente.
watch(
  () => route.hash === CANCEL_HASH && Boolean(order.value?.can_cancel),
  (arrive) => {
    if (arrive && !dialog.value) void openDialog("cancel");
  },
  { immediate: true },
);
// O trinco do avanço (o pagamento que falta, o dia da encomenda, o lote) é linha da
// faixa "O que falta neste pedido", escrito em toda largura; aqui fica o que é do
// momento: o aceite do iFood, o prazo, o desfazer e o que saiu com o entregador.
const stateInEveryWidth = computed(() =>
  Boolean(
    custodyLines.value.length ||
    acceptNotice.value ||
    deadlineText.value ||
      undo.value,
  ),
);
const BACK_VARIANTS = [
  { icon: "i-lucide-arrow-left", class: "md:hidden" },
  { icon: "i-lucide-chevron-left", class: "max-md:hidden" },
] as const;
const thumbReject = computed(() => (primary.value ? rejectThumb.value : undefined));
async function runPrimary() {
  const p = primary.value;
  if (!p?.enabled || busy.value) return;
  if (p.key === "confirm") {
    if (await flushKitchenNote()) confirm();
  }
  else if (p.key === "advance") onAdvance();
  else if (p.key === "courier-back") dialog.value = "courier-back";
  else openDialog("settle");
}
// O ao vivo do cabeçalho: a hora da última leitura útil e o estado do empurrão (SSE).
const liveTone = computed(() =>
  error.value
    ? "off"
    : realtime.value === "live"
      ? "live"
      : realtime.value === "connecting"
        ? "late"
        : "calm",
);
const liveLabel = computed(() => realtimeIndicator(realtime.value).label);
const liveShortLabel = computed(() =>
  error.value ? "" : realtimeIndicator(realtime.value).shortLabel,
);
const liveDetail = computed(() => realtimeIndicator(realtime.value).title);
// A hora sai do relógio do navegador (fuso de quem opera), nunca do servidor no SSR.
const clockReady = ref(false);
onMounted(() => {
  clockReady.value = true;
});
const readClock = computed(() => {
  const at = clockReady.value ? readMetadata?.value?.generated_at : "";
  return at
    ? formatClock(new Date(at))
    : "";
});
const channelIcon = computed(
  () => `lucide:${lucideIcon(order.value?.channel_icon || "")}`,
);
const statusColor = (status: string) => {
  const tone = statusTone(status);
  return tone === "danger" ? "error" : tone;
};
// "Confirma sozinho em 4:32 se ninguém recusar." — o prazo do pedido novo, no relógio.
const deadlineText = computed(() => {
  const o = order.value;
  if (!o?.confirmation_deadline_iso) return null;
  const left = confirmationRemainingLabel(
    o.confirmation_deadline_iso,
    nowMs.value,
  );
  if (!left || left === "0:00") return null;
  // Aceito aqui e sem o aceite lá: quem cancela é o iFood, e o aviso do aceite
  // (abaixo) já conta o mesmo prazo com o gesto ao lado.
  if (o.ifood_accept_failed) return null;
  return o.confirmation_action === "cancel"
    ? { before: "Cancela sozinho em", left, after: "se ninguém aceitar." }
    : { before: "Confirma sozinho em", left, after: "se ninguém recusar." };
});
// Cartão autorizado esperando aceite: o prazo da reserva e os dois gestos (P1-4).
// Os avisos do topo do pedido fecham (X) e voltam no próximo carregamento, ou antes quando
// a causa muda (a chave leva a grandeza): a regra do kit (`useAlertDismissals`).
const notices = useAlertDismissals();
const contactKey = computed(() => `contact:${order.value?.contact_request?.requested_at_display ?? ""}`);
const contactNotice = computed(() =>
  order.value?.contact_request ? contactRequestNotice(order.value.contact_request) : null,
);
const cardAuthKey = computed(() => `card-auth:${cardAuth.value?.title ?? ""}`);
const cardAuth = computed(() =>
  cardAuthorizationNotice(
    order.value?.card_authorization_expires_iso,
    nowMs.value,
  ),
);
const cardAuthActions = computed(() => {
  const notice = cardAuth.value;
  if (!notice || notice.expired) return [];
  const p = primary.value;
  return [
    p?.key === "confirm" && {
      label: "Aceitar",
      icon: "i-lucide-check",
      disabled: busy.value || !p.enabled,
      onClick: () => runPrimary(),
      ...{ "data-card-authorization-accept": "" },
    },
    rejectAction.value && {
      label: "Recusar",
      icon: "i-lucide-x",
      disabled: busy.value || !rejectAction.value.enabled,
      onClick: () => openDialog("reject"),
      ...{ "data-card-authorization-reject": "" },
    },
  ];
});
// Bilhete de volta: quem veio de outro app (`?back=<url>&back_label=<texto>`) volta para
// onde estava. Só endereço http(s); sem os dois parâmetros, nada aparece.
const returnTicket = computed(() => {
  const query = route.query ?? {};
  const href = typeof query.back === "string" ? query.back : "";
  const label =
    typeof query.back_label === "string" ? query.back_label.trim() : "";
  return href && label && /^https?:\/\//.test(href) ? { href, label } : null;
});
// Fora da loja (G18): com o consentimento, a posição do dispositivo decide o resumo.
const outside = useOutsideStore(
  () => order.value?.store_location ?? null,
  isPhone,
);
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col" data-compact-page data-probe-screen="order">
    <!-- Cabeçalho de UMA linha (G14, prévia v3 `depois-gestor-detalhe`):
         ‹ Pedidos | Pedido S84 · estado · ao vivo | bilhete de volta | ⋯ | a ação primária.
         No celular (v3 `depois-gestor-celular` (c)): ← U68 · iFood · ⋯, e o gesto desce
         para o polegar. -->
    <OperatorCompactBar :title="`Pedido ${code.code}`" search-button-label="Buscar na suíte">
      <template #lead>
        <NuxtButton
          :to="backLocation"
          icon="i-lucide-arrow-left"
          color="neutral"
          variant="ghost"
          square
          class="size-11 shrink-0 justify-center"
          :aria-label="fromHistory ? 'Voltar para o histórico' : 'Voltar para os pedidos'"
          data-compact-back
        />
      </template>
      <template #identity>
        <div class="flex min-w-0 items-center gap-1" data-compact-record>
          <div class="min-w-0 flex-1">
            <p class="flex min-w-0 items-center gap-1.5">
              <!-- O código nunca cede a largura: a 375 ele sumia inteiro, atrás do estado. -->
              <span class="shrink-0 text-lg font-semibold leading-tight text-highlighted">{{ code.code }}</span>
              <NuxtBadge v-if="order?.status_label" :color="statusColor(order.status)" :label="order.status_label" class="shrink-0" />
              <NuxtBadge v-if="order?.ifood_logistics_label" color="info" icon="i-lucide-bike" :label="order.ifood_logistics_label" class="min-w-0 truncate" data-detail-ifood-logistics />
            </p>
            <p v-if="order" class="flex min-w-0 items-center gap-1 text-xs text-muted">
              <Icon :name="channelIcon" class="size-3.5 shrink-0" /><span class="truncate">{{ order.channel_name || order.channel_ref }}</span>
            </p>
          </div>
          <!-- No celular o contador ("7 de 11") sai de vista e as setas ficam: a largura
               vai para o código, o estado e o canal, que cortavam ("Loj…"). O grupo
               segue dizendo a posição ao leitor de tela. -->
          <OperatorRecordNav v-if="!returnTicket" class="max-sm:[&_[data-operator-record-count]]:hidden" :trail="recordTrailKey" :current="orderRef" :to="recordLocation" previous-label="Pedido anterior" next-label="Próximo pedido" />
        </div>
      </template>
      <!-- O ⋮ do pedido no canto, depois do sino, como em toda a suíte. -->
      <template #more>
        <NuxtButton
          icon="i-lucide-ellipsis-vertical"
          color="neutral"
          variant="ghost"
          square
          class="size-11 shrink-0 justify-center"
          aria-label="Mais ações do pedido"
          :aria-expanded="menuOpen"
          data-action="menu-phone"
          @click="menuOpen = !menuOpen"
        />
      </template>
    </OperatorCompactBar>
    <OperatorPageHeader
      :title="`Pedido ${code.code}`"
      :phone-title="code.code"
      actions-from="md"
    >
      <template #lead>
        <!-- A seta do celular e a do desktop, escolhidas pelo CSS. -->
        <NuxtButton
          v-for="variant in BACK_VARIANTS"
          :key="variant.icon"
          :class="variant.class"
          :to="backLocation"
          :icon="variant.icon"
          color="neutral"
          variant="ghost"
          square
          :aria-label="
            fromHistory ? 'Voltar para o histórico' : 'Voltar para os pedidos'
          "
          data-detail-back
        />
      </template>
      <template #status>
        <!-- Celular e desktop pelo CSS (não pela largura lida no JS): o servidor desenha
             o mesmo que o navegador vai mostrar. -->
        <span
          v-if="order"
          class="inline-flex min-w-0 items-center gap-1 op-micro text-muted-foreground md:hidden"
          data-detail-channel
        >
          <Icon :name="channelIcon" class="size-4 shrink-0" />{{
            order.channel_name || order.channel_ref
          }}
        </span>
        <NuxtBadge
          v-if="order?.status_label"
          :color="statusColor(order.status)"
          :label="order.status_label"
          data-detail-status
        />
        <!-- Pedido com entregador do iFood: onde está o entregador, ao lado do status. -->
        <NuxtBadge
          v-if="order?.ifood_logistics_label"
          color="info"
          icon="i-lucide-bike"
          :label="order.ifood_logistics_label"
          data-detail-ifood-logistics
        />
        <!-- A encomenda do dia que espera a hora da Cozinha: a mesma frase do cartão. -->
        <NuxtBadge
          v-if="order?.kitchen_release_label"
          color="neutral"
          icon="i-lucide-chef-hat"
          :label="order.kitchen_release_label"
          data-detail-kitchen-wait
        />
        <!-- `min-w-0`: sem ele o invólucro segura a largura do rótulo completo e o
             selo não encolhe (cortava "Atualiza sozinho a cada" a 800 px). -->
        <span v-if="!accessDenied" class="hidden min-w-0 md:inline-flex">
          <OperatorLiveStatus
            :tone="liveTone"
            :time="readClock"
            :label="error ? 'Atualização falhou' : liveLabel"
            :short-label="liveShortLabel"
            :detail="liveDetail"
          />
        </span>
        <!-- Anterior e próximo DENTRO da lista de onde a pessoa veio (fase 2, K5):
             a fila ou o histórico, com o recorte. Quem chegou por outro app (bilhete de
             volta) não veio de lista nenhuma: sem par. -->
        <OperatorRecordNav
          v-if="!returnTicket"
          class="ms-auto"
          :trail="recordTrailKey"
          :current="orderRef"
          :to="recordLocation"
          previous-label="Pedido anterior"
          next-label="Próximo pedido"
        />
      </template>
      <!-- Abaixo de `md` o cabeçalho é a linha do chão (`OperatorCompactBar`, acima), com
           o ⋯ do pedido; o `#actions` vale daqui para cima. -->
      <template #actions>
        <!-- bilhete de volta: quem veio de outro app volta para onde estava -->
        <NuxtButton
          v-if="returnTicket"
          :to="returnTicket.href"
          icon="i-lucide-corner-up-left"
          :label="returnTicket.label"
          color="error"
          data-detail-return
        />
        <NuxtButton
          v-if="!accessDenied"
          icon="i-lucide-ellipsis-vertical"
          label="Mais ações do pedido"
          color="neutral"
          variant="outline"
          aria-haspopup="dialog"
          :aria-expanded="menuOpen"
          data-action="menu"
          @click="menuOpen = !menuOpen"
        />
        <!-- O avanço que não é o gesto do momento (o pronto com a Cozinha ou o iFood
             conduzindo; o entregue ao lado do "Entregador voltou"): à vista, secundário. -->
        <NuxtButton
          v-if="menuAdvance"
          type="button"
          :icon="menuAdvance.priority === 'secondary' ? 'i-lucide-arrow-right' : 'i-lucide-check'"
          :label="menuAdvance.label"
          color="neutral"
          variant="outline"
          :disabled="busy || !menuAdvance.enabled"
          :title="menuAdvance.reason || undefined"
          data-action="advance-secondary"
          @click="onMenuAdvance"
        />
        <NuxtButton
          v-else-if="courierBackAdvance"
          type="button"
          icon="i-lucide-check"
          :label="courierBackAdvance.label"
          color="neutral"
          variant="outline"
          :disabled="busy || !courierBackAdvance.enabled"
          :title="
            courierBackAdvance.reason ||
            'O que saiu com o entregador continua em aberto.'
          "
          data-action="advance-secondary"
          @click="onAdvance"
        />
        <NuxtButton
          v-if="rejectAction"
          type="button"
          label="Recusar"
          color="error"
          variant="outline"
          :disabled="busy || !rejectAction.enabled"
          data-action="reject"
          @click="openDialog('reject')"
        />
        <!-- A saída tocada: o Desfazer mora no MESMO botão (dono, 09/10/2026), o
             primário da barra, com o fundo que esvazia atrás do texto. -->
        <OperatorTimedButton
          v-if="handoffUndo"
          :until="handoffUndo.untilIso"
          :since="handoffUndo.sinceIso || undefined"
          label="Desfazer"
          icon="i-lucide-undo-2"
          :disabled="busy"
          :loading="busy"
          data-undo-button
          @click="onUndo()"
        />
        <NuxtButton
          v-else-if="primary"
          type="button"
          :icon="primary.icon.replace('lucide:', 'i-lucide-')"
          :label="primary.label"
          :disabled="busy || !primary.enabled"
          :title="primary.reason || undefined"
          :data-action="
            primary.key === 'advance' && !primary.enabled
              ? 'advance-blocked'
              : primary.key
          "
          @click="runPrimary"
        />
      </template>
    </OperatorPageHeader>

    <!-- ⋯ do pedido: atualizar e os gestos que não são o do momento -->
    <NuxtDrawer
      :open="menuOpen"
      :direction="isPhone ? 'bottom' : 'right'"
      title="Ações do pedido"
      description="Atualização e ações auxiliares deste pedido."
      data-detail-menu
      @update:open="(value) => (menuOpen = value)"
    >
      <template #body>
        <ReadFreshness :metadata="readMetadata" :failed="Boolean(error)" />
        <ActionList :items="detailMenuItems" aria-label="Ações do pedido" />
        <NuxtAlert
          v-if="!order?.can_cancel && order?.cancel_block_label"
          color="info"
          variant="subtle"
          :title="order.cancel_block_label"
          data-cancel-block
        />
      </template>
    </NuxtDrawer>

    <div
      class="flex min-h-0 w-full flex-1 flex-col gap-4 overflow-auto p-4 *:shrink-0 sm:p-6"
    >
      <VolumeCheckBar
        :state="volumeCheck.state.value"
        fixed
        @dismiss-alarm="volumeCheck.dismissAlarm"
        @end="volumeCheck.end"
      />
      <!-- fora da loja: o detalhe mostra só o que pede decisão (G18) -->
      <NuxtAlert
        v-if="outside.askConsent.value && notices.isOpen('outside-consent')"
        v-bind="notices.closeProps"
        color="info"
        variant="subtle"
        icon="i-lucide-map-pin"
        title="Usar a localização deste dispositivo?"
        description="Fora da loja, o Gestor pode mostrar somente o que pede decisão."
        :actions="alertActions('info', [
          {
            label: 'Permitir',
            onClick: () => outside.allow(),
          },
          {
            label: 'Agora não',
            onClick: () => outside.decline(),
          },
        ])"
        data-outside-consent
        @update:open="notices.onOpen('outside-consent', $event)"
      />
      <NuxtAlert
        v-if="outside.away.value && notices.isOpen('outside-band')"
        v-bind="notices.closeProps"
        color="info"
        variant="subtle"
        icon="i-lucide-map-pin-off"
        title="Você está fora da loja"
        description="Mostrando somente o que pede decisão."
        :actions="alertActions('info', [
          {
            label: 'Ver tudo',
            onClick: () => outside.showAll(),
          },
        ])"
        data-outside-band
        @update:open="notices.onOpen('outside-band', $event)"
      />
      <NuxtAlert
        v-if="order?.contact_request && notices.isOpen(contactKey)"
        id="customer-contact"
        v-bind="notices.closeProps"
        color="warning"
        variant="subtle"
        icon="i-lucide-message-circle-heart"
        :description="contactNotice?.description"
        :actions="alertActions('warning', [
          // O aviso manda chamar o cliente: o botão já leva à conversa.
          !!order.customer_whatsapp_url && {
            label: 'Chamar no WhatsApp',
            icon: 'i-lucide-message-circle',
            to: order.customer_whatsapp_url,
            target: '_blank',
          },
          {
            label: 'Resolvido',
            onClick: () => { contactResolveOpen = true; },
          },
        ])"
        data-contact-request
        @update:open="notices.onOpen(contactKey, $event)"
      >
        <!-- As estrelas dizem a nota de relance; o texto continua para o leitor de tela.
             Glifo e não ícone: o modo CSS dos ícones é máscara, e máscara não preenche. -->
        <template #title>
          {{ contactNotice?.title }}
          <template v-if="contactNotice?.showsRating">
            <span class="ms-1 tracking-wider" aria-hidden="true">
              <span
                v-for="n in 5"
                :key="n"
                :class="n <= order.contact_request.rating ? 'text-warning' : 'text-muted opacity-50'"
              >★</span>
            </span>
            <span class="sr-only">: nota {{ order.contact_request.rating }} de 5</span>
          </template>
        </template>
      </NuxtAlert>
      <NuxtAlert
        v-if="order && cardAuth && notices.isOpen(cardAuthKey)"
        v-bind="notices.closeProps"
        :color="cardAuth.tone"
        variant="subtle"
        icon="i-lucide-credit-card"
        :title="cardAuth.title"
        :description="cardAuth.description"
        :actions="alertActions(cardAuth.tone, cardAuthActions)"
        data-card-authorization
        @update:open="notices.onOpen(cardAuthKey, $event)"
      />

      <div
        v-if="pending && !order"
        class="grid gap-3"
        aria-label="Carregando pedido"
      >
        <NuxtSkeleton class="h-24 w-full" />
        <NuxtSkeleton class="h-64 w-full" />
      </div>
      <!-- A conta não abre o detalhe (403 de permissão): quem só expede chega aqui pelo
           sino. A recusa diz por quê e devolve a pessoa ao lugar onde ela conduz o
           pedido, sem "tentar de novo" (P1-20). -->
      <div
        v-else-if="forbidden && !order"
        class="grid flex-1 place-items-center"
        data-order-forbidden
      >
        <OperatorScreenState
          state="forbidden"
          :title="denial.title"
          :description="denial.description"
        >
          <template #actions>
            <NuxtButton
              :label="denial.back.label"
              :to="denial.back.to"
              color="neutral"
              variant="outline"
            />
          </template>
        </OperatorScreenState>
      </div>
      <!-- `!stationLocked`: com a estação travada a leitura volta 403 e este aviso
         dizia "Pedido não encontrado", que é falso e assusta. Nesse estado quem
         fala é a identificação, que sobe por cima. -->
      <!-- O2: o botão Atualizar, no topo -->
      <NuxtAlert
        v-else-if="(error || !order) && !stationLocked"
        color="error"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        :title="
          !order && notFound
            ? 'Pedido não encontrado'
            : 'Não foi possível carregar o pedido'
        "
        :description="
          order
            ? 'Mantivemos a última leitura e seu rascunho; atualize antes de confirmar ações.'
            : notFound
              ? `Não existe pedido com o código ${orderRef}.`
              : 'A leitura falhou. Confira a conexão e toque em Atualizar, no menu do pedido.'
        "
        data-order-error
      />

      <!-- O que falta neste pedido: cada pendência com o gesto que resolve, acima do
           detalhe do kit (WP-G05). Some sozinha quando nada falta. -->
      <OrderDetailPending
        v-if="order"
        :pending="order.pending"
        :money="order.cancelled_money"
        :promise="order.promise"
        :busy="busy"
        :danfe-printing="danfePrinting"
        :refund-retrying="refundRetrying"
        @act="onPendingAction"
      />

      <OperatorOrderDetail
        v-if="order"
        v-model:comment="comment"
        :order="order"
        :busy="busy"
        :customer-href="customerHref"
        :show-status="false"
        :decision-only="outside.away.value"
        layout="split"
        @comment="submitComment"
      >
        <!-- iFood: o resumo do pagamento/operação; as negociações abertas vêm num
             card próprio logo abaixo do pedido (#after-summary). -->
        <template #summary>
          <OrderIFoodSummary
            :cancellation-notice="order.ifood_cancellation_notice"
            :payment-summary="order.ifood_payment_summary"
            :operation-summary="order.ifood_operation_summary"
          />
        </template>
        <template #after-summary>
          <OrderIFoodNegotiations
            v-if="order.ifood_negotiations?.length"
            :order-ref="order.ref"
            :negotiations="order.ifood_negotiations"
            @refresh="refresh"
            @dirty-change="negotiationDirty = $event"
          />
        </template>

        <!-- O estado do momento, escrito: no celular as pílulas e o prazo (v3 (c)); em todo
           tamanho, o "o sistema fez · desfazer". O bloqueio do avanço mora na faixa
           "O que falta neste pedido", acima. -->
        <template #actions>
          <section
            v-if="order.payment_method_label || stateInEveryWidth"
            class="flex flex-col gap-2.5"
            :class="stateInEveryWidth ? '' : 'md:hidden'"
            data-detail-state
          >
            <div
              v-if="order.payment_method_label"
              class="flex flex-wrap items-center gap-2 md:hidden"
              data-detail-pills
            >
              <!-- o estado já está no cabeçalho, em toda largura; aqui só o fato -->
              <NuxtBadge
                v-if="order.payment_method_label"
                color="neutral"
                :label="
                  order.payment_status_label
                    ? `${order.payment_method_label} · ${order.payment_status_label}`
                    : order.payment_method_label
                "
              />
            </div>
            <NuxtAlert
              v-if="acceptNotice"
              id="ifood-accept"
              data-focus-target="ifood-accept"
              color="error"
              variant="subtle"
              icon="i-lucide-send"
              :title="acceptNotice.title"
              :description="acceptNotice.description"
              :actions="
                alertActions('error', acceptNotice.action
                  ? [
                      Object.assign(
                        {
                          icon: 'i-lucide-refresh-cw',
                          label: acceptNotice.action.label,
                          disabled: busy || !acceptNotice.action.enabled,
                          onClick: () => retryIFoodAccept(),
                        },
                        {
                          title: acceptNotice.action.reason || undefined,
                          'data-ifood-accept-retry': '',
                          'data-focus-control': '',
                        },
                      ),
                    ]
                  : [])
              "
              data-ifood-accept
            />
            <!-- O2: sem gesto: o prazo corre sozinho; a saída está no pedido -->
            <NuxtAlert
              v-if="deadlineText"
              color="warning"
              variant="subtle"
              icon="i-lucide-timer"
              :description="`${deadlineText.before} ${deadlineText.left} ${deadlineText.after}`"
              data-detail-deadline
            />
            <NuxtAlert
              v-if="undo"
              color="success"
              variant="subtle"
              :icon="
                undo.kind === 'handoff' ? 'i-lucide-check' : 'i-lucide-sparkles'
              "
              :title="undo.label"
              :description="
                [undo.detail, undo.alreadyOut].filter(Boolean).join(' · ')
              "
              :actions="
                alertActions('success', undo.canUndo && undo.kind !== 'handoff'
                  ? [
                      {
                        label: 'Desfazer',
                        disabled: busy,
                        onClick: () => onUndo(),
                      },
                    ]
                  : [])
              "
              :data-undo="undo.kind"
            >
              <!-- A saída tocada: o aviso diz o fato; o Desfazer mora no botão que a
                   fez (o primário do cabeçalho, a ação na base no celular). -->
            </NuxtAlert>
            <ul
              v-if="custodyLines.length"
              class="flex flex-col gap-1 text-sm"
              data-detail-custody
            >
              <li
                v-for="line in custodyLines"
                :key="line.key"
                class="flex items-center gap-1.5"
                :data-detail-custody-line="line.key"
              >
                <Icon :name="line.icon" class="size-4 shrink-0" />
                <span>{{ line.text }}</span>
              </li>
            </ul>
          </section>
        </template>

        <template v-if="!outside.away.value" #after-profile>
          <!-- chat do cliente iFood: o widget do iFood mora no canto da tela (casca);
               aqui só se diz onde ele está, ou que não carregou (DEV-2026-019). -->
          <NuxtAlert
            v-if="ifoodChat"
            :color="ifoodChat.tone"
            variant="subtle"
            :icon="ifoodChat.icon"
            :title="ifoodChat.title"
            :description="ifoodChat.description"
            data-ifood-chat
            :data-ifood-chat-state="ifoodWidget.state.value"
          />
          <!-- corrida de entrega (logística externa) -->
          <OrderCourierPanel
            v-if="order.courier"
            :courier="order.courier"
            :cancel-action="
              order.actions.find((action) => action.ref === 'courier-cancel')
            "
            :quote-action="
              order.actions.find((action) => action.ref === 'courier-quote')
            "
            :dispatch-action="
              order.actions.find((action) => action.ref === 'courier-dispatch')
            "
            :busy="busy"
            :calling="courierCall.calling.value === order.ref"
            :dispatch-again-action="
              order.actions.find(
                (action) => action.ref === 'courier-dispatch-again',
              )
            "
            :quoting="quoting"
            :quote-error="quoteError"
            :custody-action="
              order.actions.find((action) => action.ref === 'courier-custody')
            "
            :equipment-options="order.equipment_options"
            @quote="onCourierQuote"
            @dismiss-quote-error="quoteError = ''"
            @call="courierCall.open(order.ref)"
            @dispatch-again="onCourierDispatchAgain"
            @cancel="courierCancel"
            @separate="courierCustody"
            @dismiss-reminder="courierReminderDismiss"
          />
          <!-- comprovante de entrega dos avisos ao cliente (D3) -->
          <OrderNotificationReceipts :receipts="order.notification_receipts" />
        </template>

        <!-- A nota da cozinha se EDITA no Gestor: o editor entra no lugar da leitura. -->
        <template v-if="!outside.away.value && notesEditable" #kitchen-note>
          <NuxtCard as="section">
            <div class="flex flex-col gap-2">
              <!-- one-tap tags (configuráveis no Admin) — anexam ao texto, sem duplicar -->
              <p v-if="noteTags.length" class="text-sm text-muted-foreground" data-kitchen-note-tags-scope>
                Acrescentar à nota:
              </p>
              <div v-if="noteTags.length" class="flex flex-wrap gap-1.5">
                <NuxtButton
                  v-for="(tag, i) in noteTags"
                  :key="i"
                  type="button"
                  icon="i-lucide-plus"
                  :label="tag"
                  color="neutral"
                  variant="outline"
                  @click="applyNoteTag(tag)"
                />
              </div>
              <NuxtFormField
                label="Nota para a cozinha"
                description="Aparece no ticket deste pedido, na tela da Cozinha."
              >
                <NuxtTextarea
                  id="order-notes"
                  v-model="notes"
                  class="w-full"
                  :rows="3"
                  placeholder="Escreva uma nota…"
                />
              </NuxtFormField>
              <NuxtAlert
                v-if="notesConflict"
                color="warning"
                variant="subtle"
                title="A nota mudou enquanto você escrevia"
                :description="`Seu texto foi preservado. A nota gravada é: ${order.kitchen_note || '(vazia)'}`"
                :actions="alertActions('warning', [
                  {
                    label: 'Manter meu texto',
                    onClick: () => acceptLatestNotesBase(),
                  },
                  {
                    label: 'Usar a nota gravada',
                    onClick: () => useLatestNotes(),
                  },
                ])"
              />
              <!-- O2: o próprio botão da ação, abaixo -->
              <NuxtAlert
                v-if="mutationError"
                color="error"
                variant="subtle"
                icon="i-lucide-triangle-alert"
                :description="mutationError"
              />
              <NuxtButton
                v-if="notesDirty || notesConflict"
                type="button"
                label="Salvar nota"
                :disabled="busy || !notesDirty || notesConflict"
                @click="saveKitchenNote"
              />
            </div>
          </NuxtCard>
        </template>
      </OperatorOrderDetail>
    </div>

    <!-- No celular, a ação do momento mora na base (`OperatorActionBar`, fase 2): em
         fluxo, irmã do conteúdo que rola, acima da barra inferior; o motivo aparece
         escrito quando ela não pode. -->
    <OperatorActionBar
      v-if="order && thumbAction"
      class="md:hidden"
      :action="thumbAction"
      :secondary="thumbReject"
      label="Ação do pedido"
      data-detail-thumb
    />

    <OperatorReasonDialog
      v-model:open="contactResolveOpen"
      title="Ouvidoria resolvida"
      description="Conte em uma frase o que foi feito. Fica no histórico do pedido; o cliente não lê."
      confirm-label="Marcar resolvido"
      reason-label="O que foi feito"
      placeholder="Ex.: falei com o cliente no WhatsApp, pedi desculpas e combinamos a troca."
      :maxlength="500"
      required
      :busy="busy"
      @confirm="onResolveContact"
    />
    <!-- reject / cancel: the canonical reason list for both -->
    <OrderReasonDialog
      :open="dialog === 'reject' || dialog === 'cancel'"
      :mode="dialog === 'cancel' ? 'cancel' : 'reject'"
      :marketplace="order?.channel_ref === 'ifood'"
      :cancel-reasons="cancelReasons"
      :initial-key="cancelInitialKey"
      :order="order"
      :money-effect="order?.cancel_money_effect || ''"
      :busy="busy"
      @dirty-change="reasonDirty = $event"
      @update:open="
        (v) => {
          if (!v) dialog = '';
        }
      "
      @confirm="submitReason"
    />

    <!-- "Resolver" a promessa em risco: as escolhas, a mensagem ao cliente e o que conclui -->
    <OrderCustomerNoticeDialog
      v-if="noticeAction"
      :open="noticeOpen"
      :order-ref="orderRef"
      :customer-name="order?.customer_name || ''"
      :busy="busy"
      :failure="noticeFailure"
      :initial-kind="noticePick.kind"
      :initial-lines="noticePick.lines"
      @update:open="(value: boolean) => (noticeOpen = value)"
      @send="onSendNotice"
    />
    <OrderPromiseResolveDialog
      :open="resolveOpen"
      :order-ref="orderRef"
      :managers="order?.managers || []"
      @update:open="(value: boolean) => (resolveOpen = value)"
      @changed="refresh()"
      @cancel="cancelFromResolve"
      @notify="notifyFromResolve"
    />

    <!-- devolução depois da venda: itens, quantidade, motivo e o valor que volta -->
    <OrderReturnDialog
      :open="dialog === 'return'"
      :order-ref="orderRef"
      :busy="busy"
      @update:open="
        (v) => {
          if (!v) dialog = '';
        }
      "
      @confirm="submitReturn"
    />

    <!-- não retirado: o destino de cada item, o dinheiro e o texto do cliente -->
    <OrderNoShowDialog
      :open="dialog === 'no-show'"
      :order-ref="orderRef"
      :busy="busy"
      @update:open="
        (v) => {
          if (!v) dialog = '';
        }
      "
      @confirm="submitNoShow"
    />

    <!-- estornar UM pedido: o pago, o disponível, o valor e a segunda confirmação -->
    <OrderRefundDialog
      :open="dialog === 'refund'"
      :order-ref="orderRef"
      :busy="busy"
      @update:open="
        (v) => {
          if (!v) dialog = '';
        }
      "
      @confirm="submitRefund"
    />

    <!-- entregador voltou: o MESMO diálogo da Fila (confere e fecha a saída inteira) -->
    <CourierBackDialog
      :card="dialog === 'courier-back' ? order : null"
      :busy="busy"
      @confirm="() => onCourierBack()"
      @different="onCourierBackDifferent"
      @close="dialog = ''"
    />
    <CourierDifferentDialog
      :open="dialog === 'courier-different'"
      :order="order"
      :busy="busy"
      @confirm="onCourierBack"
      @close="dialog = 'courier-back'"
    />

    <!-- settle delivery cash dialog -->
    <NuxtModal
      :open="dialog === 'settle'"
      :title="
        order?.fulfillment_type === 'pickup'
          ? 'Pagamento na retirada'
          : 'Acerto da entrega'
      "
      :description="
        order?.fulfillment_type === 'pickup'
          ? 'Confirme o recebimento antes de concluir e entregar o pedido ao cliente.'
          : 'Confirme após conferir o dinheiro e os comprovantes da maquininha.'
      "
      @update:open="
        (v) => {
          if (!v) dialog = '';
        }
      "
    >
      <template #body>
        <div class="grid gap-4">
          <p class="text-sm text-muted-foreground">{{ settleCustody }}</p>
          <NuxtAlert
            v-if="settleChanged"
            color="warning"
            variant="subtle"
            title="O pedido ou turno mudou"
            :description="`Confira o contexto atual: ${settleAction?.confirmation.description || ''}`"
            :actions="alertActions('warning', [
              {
                label: 'Conferir e manter os valores digitados',
                onClick: () => reviewSettleCustody(),
              },
            ])"
          />
          <NuxtFormField label="Valor recebido">
            <NuxtInput
              v-model="amount"
              class="w-full"
              type="text"
              inputmode="decimal"
              placeholder="Ex.: 15,00"
            />
          </NuxtFormField>
          <NuxtFormField
            v-if="asksChangeBack"
            :label="`${order?.change_label}. Quanto voltou?`"
            data-change-back
          >
            <NuxtInput
              v-model="changeBack"
              class="w-full"
              type="text"
              inputmode="decimal"
              placeholder="0,00"
              aria-label="Troco que voltou"
            />
          </NuxtFormField>
          <NuxtCheckbox
            v-if="asksEquipmentBack"
            v-model="settleEquipmentBack"
            :label="`${order?.equipment_label}. Voltou junto`"
            data-equipment-back
          />
        </div>
      </template>
      <template #footer>
        <NuxtButton
          label="Voltar"
          color="neutral"
          variant="outline"
          @click="dialog = ''"
        />
        <NuxtButton
          label="Confirmar"
          color="primary"
          :disabled="busy || settleChanged || !settleAction?.enabled"
          :loading="busy"
          @click="submitSettle"
        />
      </template>
    </NuxtModal>

    <!-- dispatch dialog: how much change leaves the drawer with the courier -->
    <NuxtModal
      :open="dialog === 'dispatch'"
      :title="
        dispatchAsksChange ? 'Troco para o entregador' : 'Saída para entrega'
      "
      :description="
        dispatchAsksChange
          ? `${order?.change_label}. O valor sai do seu turno de caixa e volta no acerto.`
          : 'O que sai com o entregador.'
      "
      data-dispatch-dialog
      @update:open="
        (v) => {
          if (!v) dialog = '';
        }
      "
    >
      <template #body>
        <div class="grid gap-4">
          <NuxtCheckboxGroup
            v-if="dispatchEquipmentOptions.length"
            :model-value="dispatchEquipment"
            :items="dispatchEquipmentOptions"
            variant="table"
            data-dispatch-equipment
            @update:model-value="updateDispatchEquipment"
          />
          <NuxtFormField
            v-if="dispatchAsksChange"
            label="Troco que o entregador leva"
          >
            <NuxtInput
              v-model="changeOut"
              class="w-full"
              type="text"
              inputmode="decimal"
              placeholder="Ex.: 20,00"
              aria-label="Troco que o entregador leva"
            />
          </NuxtFormField>
        </div>
      </template>
      <template #footer>
        <NuxtButton
          label="Voltar"
          color="neutral"
          variant="outline"
          @click="dialog = ''"
        />
        <NuxtButton
          v-if="dispatchAsksChange"
          label="Saiu sem troco"
          color="neutral"
          variant="outline"
          :disabled="busy"
          @click="submitDispatch('0')"
        />
        <NuxtButton
          :label="dispatchAsksChange ? 'Levou o troco' : 'Saiu para entrega'"
          color="primary"
          :disabled="busy"
          :loading="busy"
          @click="submitDispatch(changeOut)"
        />
      </template>
    </NuxtModal>

    <!-- Segunda assinatura: o mesmo diálogo canônico do PDV, com a MESMA lista de
         gerentes (``managers`` da projeção de detalhe, montada por
         ``pos._manager_cards``). Selecionar, não digitar: nome digitado erra, e o
         servidor resolve a assinatura por username. Lista vazia diz que não
         há outro gerente e deixa o crachá valendo; nunca vira campo de nome. -->
    <OperatorManagerAuth
      :open="!!managerChallenge"
      :action="managerAuthAction"
      :detail="managerAuthDetail"
      :managers="order?.managers || []"
      :busy="busy"
      :busy-text="managerAuthBusyText"
      :error="
        managerChallenge?.code === 'manager_approval_invalid'
          ? managerChallenge.message
          : ''
      "
      @update:open="
        (open: boolean) => {
          if (!open) dismissManagerChallenge();
        }
      "
      @authorize="signWithPin"
      @authorize-badge="signWithBadge"
    />

    <!-- Chamar entregador: o MESMO sheet das Entregas e do cartão Pronto (#2876). -->
    <CourierCallSheet
      v-bind="courierSheet"
      @close="courierCall.closeSheet"
      @confirm="courierCall.confirmSheet"
      @alone="courierCall.confirmAlone"
      @toggle="courierCall.toggleCompanion"
      @change="courierCall.setChange"
      @machine="courierCall.chooseMachine"
      @carrier="courierCall.chooseCarrier"
      @note="courierCall.setNote"
    />
  </main>
</template>
