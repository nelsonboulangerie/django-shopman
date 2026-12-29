<script setup lang="ts">
import type { ManagerAction } from "../../../../operator-kit/app/presentation/managerAuth";
import type { OperatorHeaderAction } from "../../../../operator-kit/app/presentation/pageHeader";
import { screenNoAction, type OperatorScreenAlert } from "../../../../operator-kit/app/presentation/screenState";
import type { OperatorActionBarAction } from "../../../../operator-kit/app/presentation/actionBar";
// ANTESALA do PDV (benchmark Odoo POS): a tela de SESSÃO antes da venda. O
// operador abre o caixa (fundo de troco), registra sangria/suprimento e
// fecha o turno (contagem cega) aqui — não mais num diálogo espremido dentro da
// tela de venda. Sem turno aberto, a tela de venda redireciona para cá (com
// `?open=1`, e o diálogo de abertura já nasce aberto); com turno, o card
// "Continuar vendendo" leva de volta. BLIND: a antesala nunca mostra o valor
// esperado da gaveta — a conferência (esperado vs contado) fica na retaguarda.
// O fechamento do DIA (sobras/perdas) entra em `/session/closing`.
//
// TUDO É CARD (pedido do dono, 25/09/2026): cada opção da tela é um card que
// abre — um diálogo aqui mesmo, ou a página do fechamento/relatório. A
// organização (quais cards, em que ordem, com que destaque) é pura, em
// `presentation/cash`; a página só abre o que o card nomeia.
import { toast } from "vue-sonner";
import { formatBRL } from "~/utils/posIntent";

import {
  amountEcho,
  amountInputError,
  amountToQ,
  attentionCount,
  attentionTiles,
  canRegisterMovement,
  canRequestChange,
  canSubmitCashAmount,
  cashOpenReturnTarget,
  changeDenominations,
  changeRequestSummary,
  endOfDayTiles,
  formatAmountInput,
  formatOpenedAt,
  formatRequestedAt,
  movementLabel,
  movementReasons,
  offlineReviewClosingNotice,
  offlineReviewLine,
  openShiftTile,
  sessionActionTiles,
  sessionScreenState,
  stationDevicesNotice,
  // A gaveta tem qualquer cédula: contar abertura e fechamento pela lista do
  // troco (sem R$ 50, 100 e 200) deixava dinheiro sem onde ser contado (beta 07/11).
  DRAWER_DENOMINATIONS,
  FLOAT_CORRECTION_REASONS,
  emptyNoncashCount,
  noncashCountError,
} from "~/presentation/cash";
import type { SessionTile } from "~/presentation/cash";
import {
  cashFailureActionIcon,
  cashFailureActionLabel,
  type CashGesture,
  type ManagerApproval,
  type ShownFloat,
} from "~/composables/usePosCashSession";
import type { DayClosingResponse } from "~/types/closing";
import { staleShiftAlert } from "~/presentation/staleShift";

useHead({ title: "Caixa" });
// O ao vivo discreto do cabeçalho: estado do push e hora da última leitura.
const liveStatus = usePosLiveStatus();

const action = usePosAction();
const { pos, shift, actions, station, pending, refresh } = await usePosTerminal();

const OPERATOR_PERM = "cashman.operate_pos";
const { operator: activeOperator } = useOperatorLock(OPERATOR_PERM);

const {
  busy,
  movementKinds,
  managerChallenge,
  cashFailure,
  cashFailures,
  dismissCashFailure,
  openCashShift,
  recordedFloatQ,
  recordedCorrection,
  correctCashFloat,
  closeCashShift,
  closePendencies,
  offlineReviewSales,
  offlineSales,
  registerCashMovement,
  canOpenDrawer,
  drawerUnavailableReason,
  drawerProbing,
  openDrawerWithoutSale,
  probeDrawer,
  pendingChangeRequests,
  pendingCashRefunds,
  refundCash,
  pendingCardMachineRefunds,
  recordCardMachineRefund,
  accountBalances,
  settleAccount,
  requestChange,
  serveChangeRequest,
  cancelChangeRequest,
  receiptLedgerAlerts,
} = usePosCashSession({ pos, actions, refresh, action });

// O botão que resolve, dentro do aviso de falha (regra do dono, 20/11): cada gesto
// guarda aqui como se repete, com os mesmos dados da tentativa que falhou. Um
// registro POR GESTO, nunca "o último": o aviso de um diálogo não pode repetir o
// gesto de outro que rodou no meio tempo.
const retries: Partial<Record<CashGesture | `${CashGesture}:${string}`, () => void>> = {}; // com ":pedido" na devolução e no estorno
function remember(gesture: keyof typeof retries, again: () => void) {
  retries[gesture] = again;
}
function retryCashGesture(gesture: keyof typeof retries) {
  retries[gesture]?.();
}
// A fila de vendas sem conexão barrou o fechamento (#2952): a saída do aviso
// envia a fila, ou abre a lista quando o servidor já recusou alguma venda.
const offlineSalesOpen = ref(false);
function resolveCloseFailure() {
  if (cashFailure.value?.resolution === "send_offline_sales") {
    void offlineSales.flush();
    return;
  }
  if (cashFailure.value?.resolution === "review_offline_sales") {
    offlineSalesOpen.value = true;
    return;
  }
  retryCashGesture("close_shift");
}

// Entrada do FECHAMENTO DO DIA (contagem cega de sobras): o gate é da API
// (`backstage.perform_closing`) — sondagem leve; 401/403 = card não aparece.
const { data: dayClosingData } = useFetch<DayClosingResponse>(
  "/api/v1/backstage/closing/",
  { key: "day-closing-entry", credentials: "include", lazy: true, server: false },
);
const dayClosing = computed(() => dayClosingData.value?.closing ?? null);

const screen = computed(() => {
  if (!pos.value) return "closed";
  return sessionScreenState(pos.value.cash_runtime, pos.value.has_open_cash_session);
});
const cashRuntime = computed(() => pos.value?.cash_runtime ?? null);
// Ausente vale `false`: contrato mudo não abre porta de dinheiro.
const canAuditCash = computed(() => cashRuntime.value?.can_audit_cash === true);
// Vários dispositivos neste balcão (D-007): diz quantos e se o caixa já abriu.
const sharedStationNotice = computed(() => stationDevicesNotice(cashRuntime.value));

// Cada ato é um CARD, e o formulário (ou a lista) mora num diálogo que nasce
// recolhido. Ver o formulário é uma escolha, e a escolha é o que separa "abri a
// gaveta porque precisei" de "abri porque estava ali" — dois campos de dinheiro
// abertos o turno inteiro eram ruído em 99% das visitas e um toque errado no 1%
// restante. Nada some: cada um abre a um toque, e o card diz o que vai
// acontecer antes de o formulário aparecer.
const openShiftDialogOpen = ref(false);
const refundsDialogOpen = ref(false);
const cardMachineDialogOpen = ref(false);
const changeRequestsDialogOpen = ref(false);
const accountsDialogOpen = ref(false);
const changeDialogOpen = ref(false);
const movementDialogOpen = ref(false);
const drawerDialogOpen = ref(false);
const closingDialogOpen = ref(false);
// A capability é a FONTE dos motivos de movimento e das denominações do troco.
// Repetir as listas em TypeScript seria assinar uma divergência para o dia em
// que uma moeda saísse de circulação.
const cashManagement = computed(() => pos.value?.checkout?.capabilities?.cash_management ?? null);
const openedAtDisplay = computed(() => formatOpenedAt(cashRuntime.value?.opened_at));
const salesCount = computed(() => shift.value?.count ?? 0);

// "Precisa de você": o que pede uma pessoa agora, contado para o cabeçalho.
// Zero = o bloco não existe; a antesala sem pendência é só status e ações.
const attention = computed(() => attentionCount({
  pendingCashRefunds: pendingCashRefunds.value,
  pendingCardMachineRefunds: pendingCardMachineRefunds.value,
  pendingChangeRequests: pendingChangeRequests.value,
  accountBalances: accountBalances.value,
}));

// Os cards de cada seção — as listas são puras; a página só abre o diálogo (ou
// navega) que o card nomeia.
const needsYouTiles = computed(() => attentionTiles({
  pendingCashRefunds: pendingCashRefunds.value,
  pendingCardMachineRefunds: pendingCardMachineRefunds.value,
  pendingChangeRequests: pendingChangeRequests.value,
  accountBalances: accountBalances.value,
}));
const actionTiles = computed(() => sessionActionTiles({
  movementKinds: movementKinds.value,
  canOpenDrawer: canOpenDrawer.value,
  drawerUnavailableReason: drawerUnavailableReason.value,
}));
const endOfDay = computed(() => endOfDayTiles({
  shiftOpen: screen.value === "open",
  canCloseShift: pos.value?.can_close_day === true,
  justClosedShift: justClosedShift.value,
  canAuditCash: canAuditCash.value,
  atCounter: station?.value?.ready !== false,
  dayClosing: dayClosing.value,
}));
// Fim de dia EM CURSO: acabou de fechar o caixa e o dia está por fechar. Aí o
// próximo passo sobe para o topo e o "Abrir caixa" deixa de ser o destaque.
const endOfDayInProgress = computed(() => endOfDay.value.some((t) => t.badge === "Próximo passo"));
const shiftTile = computed<SessionTile>(() => (screen.value === "closed"
  ? openShiftTile({
    floatSuggestionDisplay: floatSuggestionDisplay.value,
    endOfDayInProgress: endOfDayInProgress.value,
  })
  : {
    key: "continue_selling",
    icon: "lucide:shopping-basket",
    label: "Continuar vendendo",
    // ⚠️ `shift.count` conta o DIA INTEIRO do canal PDV: os dois balcões, os
    // turnos já fechados e o que o colega vendeu antes de você assumir. Ao
    // lado de "Aberto em" ele se lia como a contagem deste turno — e numa loja
    // de duas gavetas o operador nunca fechava com ela. O par honesto seria
    // "vendas neste turno" pelo `sales_count` da leitura X; enquanto ele não
    // sobe até aqui, a linha diz de quem é o número.
    description: `${openedAtDisplay.value ? `Turno aberto em ${openedAtDisplay.value}` : "Turno aberto"} · ${salesCount.value} ${salesCount.value === 1 ? "venda" : "vendas"} hoje na loja`,
    disabled: false,
    tone: "primary",
  }));

function selectTile(tile: SessionTile) {
  if (tile.disabled) return;
  const key = tile.key;
  if (key === "open_shift") openShiftDialogOpen.value = true;
  else if (key === "continue_selling") void goToSaleBoard();
  else if (key === "attention:refunds") refundsDialogOpen.value = true;
  else if (key === "attention:card_machine") cardMachineDialogOpen.value = true;
  else if (key === "attention:change") changeRequestsDialogOpen.value = true;
  else if (key === "attention:accounts") accountsDialogOpen.value = true;
  else if (key === "request_change") changeDialogOpen.value = true;
  else if (key.startsWith("movement:")) openMovement(tile.kind || "");
  else if (key === "open_drawer") drawerDialogOpen.value = true;
  else if (key === "close_shift") closingDialogOpen.value = true;
  else if (key === "day_closing") void goToDayClosing();
  else if (key === "cash_report") void goToCashReport();
}

// Devolução e estorno: a recusa abre o diálogo dela, segura-o com a lista vazia e só sai quando a pessoa fecha ou resolve.
function keepRefusalInDialog(gesture: CashGesture, open: Ref<boolean>, pending: Ref<readonly unknown[]>) {
  const refused = computed(() => cashFailures.value.filter((failure) => failure.gesture === gesture));
  watch(() => refused.value.length, (n) => { if (n) open.value = true; });
  watch(() => !pending.value.length && !refused.value.length, (done) => { if (done) open.value = false; });
  watch(open, (isOpen) => { if (!isOpen) refused.value.forEach((failure) => dismissCashFailure(failure)); });
  return refused;
}

// A lista de pendência que zerou fecha o próprio diálogo: resolvida a última
// devolução, ficar olhando uma lista vazia é pedir um toque a mais para nada.
const refundRefusals = keepRefusalInDialog("refund_cash", refundsDialogOpen, pendingCashRefunds);
const cardMachineRefusals = keepRefusalInDialog("card_machine_refund", cardMachineDialogOpen, pendingCardMachineRefunds);
watch(() => pendingChangeRequests.value.length, (n) => { if (!n) changeRequestsDialogOpen.value = false; });
watch(() => accountBalances.value.length, (n) => { if (!n) accountsDialogOpen.value = false; });

// O campo de valor nasce focado ao abrir o diálogo: tocar o tile já foi a
// decisão, digitar é o próximo gesto. O foco padrão do diálogo cairia no
// primeiro botão (o tipo, ou uma denominação), e a mão precisaria de um
// segundo alvo.
function focusOnOpen(event: Event, field: { inputRef: HTMLInputElement | null } | null) {
  event.preventDefault();
  void nextTick(() => field?.inputRef?.focus());
}
const changeAmountField = useTemplateRef<{ inputRef: HTMLInputElement | null }>("changeAmountField");
const openingAmountField = useTemplateRef<{ inputRef: HTMLInputElement | null }>("openingAmountField");
const floatAmountField = useTemplateRef<{ inputRef: HTMLInputElement | null }>("floatAmountField");
const closingAmountField = useTemplateRef<{ inputRef: HTMLInputElement | null }>("closingAmountField");

// O conteúdo de cada diálogo leva a marca `data-session-dialog` (o teste e o PIN do
// gerente a procuram) e, onde há campo de valor, o foco inicial nele. O `content` do
// `NuxtModal` tipa só as props do reka; atributo `data-*` chega ao elemento como attr
// (o mesmo caminho do `OperatorManagerAuth`). O campo é lido na hora do foco, nunca
// no desenho: antes de o diálogo abrir, a referência ao campo ainda é nula.
const focusFields = {
  opening: openingAmountField,
  float: floatAmountField,
  change: changeAmountField,
  movement: () => movementAmountField.value,
  closing: closingAmountField,
};
function dialogContent(key: string, focus?: keyof typeof focusFields) {
  const content: Record<string, unknown> = { "data-session-dialog": key };
  if (focus) {
    const field = focusFields[focus];
    content.onOpenAutoFocus = (event: Event) =>
      focusOnOpen(event, typeof field === "function" ? field() : field.value);
  }
  return content as Record<string, string>;
}

// ABERTURA GUIADA (pedido do dono): a antesala conduz. Quem chega pela venda
// sem turno (`?open=1`) já cai no diálogo, com o campo de valor focado; o
// placeholder sugere o fundo de troco que o GESTOR configurou no terminal, e
// Enter abre e segue para a venda. A sugestão é config fixa
// (`cash_runtime.default_float_q`) — nunca o contado de turnos, que vazaria o
// regime de contagem cega.
const openingAmount = ref("");
const openingError = computed(() => amountInputError(openingAmount.value));
const canOpen = computed(() => canSubmitCashAmount(openingAmount.value));
const floatSuggestionQ = computed(() => cashRuntime.value?.default_float_q || 0);
const floatSuggestionDisplay = computed(() => cashRuntime.value?.default_float_display || "");
const openingPlaceholder = computed(
  () => (floatSuggestionQ.value > 0 ? formatAmountInput(floatSuggestionQ.value) : "0,00"),
);
// A sugestão preenche a um toque, mas nunca sozinha: abrir o caixa com um
// número que ninguém digitou nem tocou seria default disfarçado de resposta.
function useFloatSuggestion() {
  if (floatSuggestionQ.value > 0) openingAmount.value = formatAmountInput(floatSuggestionQ.value);
}
// Contador por denominação (opcional) — o mesmo da contagem do fechamento.
const openingCounter = ref(false);
const route = useRoute();
onMounted(() => {
  if (route.query.open === "1" && screen.value === "closed") openShiftDialogOpen.value = true;
  // O passo 1 do Fim do dia (`?close=1`) cai direto na contagem cega da gaveta.
  if (route.query.close === "1" && screen.value === "open") closingDialogOpen.value = true;
});

async function submitOpen() {
  const floatQ = amountToQ(openingAmount.value);
  if (floatQ === null) return;
  const ok = await openCashShift(openingAmount.value);
  if (ok) {
    // O toast repete o VALOR do livro: é a última chance de pegar um dígito errado
    // antes de ele virar diferença no fechamento.
    const recordedQ = recordedFloatQ.value ?? floatQ;
    if (recordedQ === floatQ) {
      toast.success(`Caixa aberto · fundo R$ ${formatAmountInput(floatQ)}`);
    } else {
      toast.warning(
        `O caixa já estava aberto, com fundo de R$ ${formatAmountInput(recordedQ)}. Os R$ ${formatAmountInput(floatQ)} digitados aqui não entraram. Se a gaveta tiver outro valor, registre uma entrada ou saída de caixa.`,
        { duration: Infinity, action: { label: "Ver o caixa", onClick: () => void navigateTo("/session") } },
      );
    }
    openShiftDialogOpen.value = false;
    await navigateTo(cashOpenReturnTarget(route.query.next));
  }
}

// A volta para a venda leva ao que o operador veio fazer quando a venda o
// mandou para cá (`?next=`, ex.: Nova encomenda ou Refazer); sem destino, a venda.
async function goToSaleBoard() {
  await navigateTo(cashOpenReturnTarget(route.query.next));
}

async function goToCashReport() {
  await navigateTo("/session/report");
}

async function goToDayClosing() {
  await navigateTo("/session/closing");
}

// A Tela do cliente abre pela barra lateral do shell (`usePosShell`), a mesma peça
// em toda tela; a antessala não tem botão próprio para ela.

// "Atualizar" no ⋯ da barra do topo, como em toda tela da suíte.
const headerActions = computed<OperatorHeaderAction[]>(() => [
  { label: "Atualizar", icon: "i-lucide-refresh-cw", disabled: pending.value, onSelect: () => void refresh() },
]);
const screenSize = useScreen();
// Quem opera este caixa: na mesa, à direita do cabeçalho; no celular, o topo do ⋮.
const terminalLine = computed(() => {
  if (!pos.value) return "";
  const who = screen.value === "open" ? activeOperator.value?.name || cashRuntime.value?.operator_username || "" : "";
  return who ? `${pos.value.terminal_label || "Terminal"}, ${who}` : pos.value.terminal_label || "Terminal";
});
// Um grupo só: no ⋮ do kit, grupo feito só de rótulos não aparece.
const compactOptions = computed(() => [
  { label: terminalLine.value, icon: "i-lucide-monitor", type: "label" as const },
  ...headerActions.value.map(({ priority: _p, ...action }) => action),
]);

// Os avisos da tela moram no cabeçalho (`alerts` do kit): fecham no X e voltam enquanto
// a causa durar. O id leva a causa, para o aviso voltar quando ela muda.
const sessionAlerts = computed<OperatorScreenAlert[]>(() => {
  const alerts: OperatorScreenAlert[] = [];
  if (floatNotice.value) alerts.push({ id: `float:${floatNotice.value}`, color: "info", title: floatNotice.value });
  if (screen.value === "closed" && justClosedShift.value) {
    alerts.push({
      id: "shift-closed",
      color: "success",
      icon: "i-lucide-circle-check",
      title: "Caixa fechado. A contagem ficou registrada no turno; a conferência é da retaguarda.",
    });
  }
  // A gaveta de outro dia ainda aberta: quem fecha conta e fecha aqui; quem não fecha sabe a quem chamar.
  const staleShift = staleShiftAlert(cashRuntime.value, {
    canCloseShift: pos.value?.can_close_day === true,
    onClose: () => { closingDialogOpen.value = true; },
  });
  if (staleShift) alerts.push(staleShift);
  // O resultado do papel que não chegou ao livro (#5652): o aviso deriva do estado do reenvio.
  alerts.push(...receiptLedgerAlerts.value);
  if (sharedStationNotice.value) {
    alerts.push({
      id: `shared-station:${sharedStationNotice.value}`,
      color: "warning",
      icon: "i-lucide-monitor-smartphone",
      title: sharedStationNotice.value,
      description: "Abrir ou fechar o caixa aqui vale para todos os dispositivos da gaveta.",
      noAction: screenNoAction("a informação é do balcão; o turno muda quando alguém abre ou fecha o caixa"),
    });
  }
  return alerts;
});

// A ação do momento na base do celular e do tablet (`OperatorActionBar`): o mesmo
// card do topo (abrir o caixa ou continuar vendendo), com a linha que ele escreve.
const shiftBar = computed<OperatorActionBarAction>(() => ({
  label: shiftTile.value.label,
  icon: shiftTile.value.icon.replace(/^lucide:/, "i-lucide-"),
  onSelect: () => selectTile(shiftTile.value),
}));

// Movimentos de gaveta: sangria (sai) / suprimento (entra).
//
// O motivo é obrigatório e vem em BOTÕES, como já acontece na abertura de gaveta
// ao lado. Motivo obrigatório só de digitar não sobrevive ao balcão: a fila anda,
// alguém escreve "sangria" no campo motivo, e a trilha fica com uma linha que
// repete o tipo e não conta nada. Com opções para tocar, o motivo responde o que
// a conferência vai perguntar depois — para onde o dinheiro foi.
const movementKind = ref("");
const movementAmount = ref("");
const movementError = computed(() => amountInputError(movementAmount.value));
// O valor por extenso, ao lado do campo: "5000" é R$ 5.000,00 e o operador lê isso
// antes de registrar (beta 05/11, PDV-01).
const movementEcho = computed(() => amountEcho(movementAmount.value));
// Escolher o tipo leva o foco direto ao valor: o toque no botão já respondeu a
// primeira pergunta, e a mão não deveria precisar de um segundo alvo.
const movementAmountField = useTemplateRef<{ inputRef: HTMLInputElement | null }>("movementAmountField");
// Escolhido e digitado são campos SEPARADOS, e um limpa o outro no ato: com um
// só, a tela mostraria dois motivos ao mesmo tempo e mandaria um deles calada.
const movementReasonPick = ref("");
const movementReasonOther = ref("");
const movementReasonOptions = computed(() => movementReasons(cashManagement.value, movementKind.value));
const movementReason = computed(() => movementReasonPick.value || movementReasonOther.value.trim());
// Na entrada o campo é "Observação (opcional)"; um "Motivo" dentro dele dizia o
// contrário do rótulo (beta 05/11, PDV-24 b).
const movementReasonPlaceholder = computed(() => {
  if (movementKind.value !== "sangria") return "Observação";
  return movementReasonOptions.value.length ? "Outro motivo" : "Motivo";
});
const canSubmitMovement = computed(
  () => canRegisterMovement(movementKind.value, movementAmount.value, movementReason.value),
);

// Trocar de tipo zera o motivo: "Cofre" faz sentido numa sangria e nenhum num
// suprimento. Motivo herdado do tipo anterior entraria na trilha como mentira.
function pickMovementKind(kind: string) {
  movementKind.value = kind;
  clearMovementReason();
  void nextTick(() => movementAmountField.value?.inputRef?.focus());
}

// Saída e entrada são o MESMO diálogo com o tipo pré-escolhido pelo tile; o
// seletor de tipo continua dentro, para trocar. O título acompanha o tipo.
function openMovement(kind: string) {
  pickMovementKind(kind);
  movementDialogOpen.value = true;
}
const movementDialogTitle = computed(() => movementLabel(movementKind.value));

function pickMovementReason(reason: string) {
  movementReasonPick.value = reason;
  movementReasonOther.value = "";
}

function clearMovementReason() {
  movementReasonPick.value = "";
  movementReasonOther.value = "";
}

// Digitar desfaz o botão escolhido. O caminho inverso já está em
// `pickMovementReason`, e o "se tem texto" evita que a limpeza programática de lá
// volte para desmarcar o botão que acabou de ser escolhido.
watch(movementReasonOther, (typed) => {
  if (typed) movementReasonPick.value = "";
});
// Retirada de gaveta e atendimento de pedido de troco precisam da segunda
// assinatura: o servidor recusa com `manager_approval_required`, o diálogo sobe
// e a MESMA ação é reenviada com o PIN. O `managerChallenge` reabre o diálogo
// quando o PIN vem errado.
//
// Um diálogo só para as duas ações, e uma intenção dizendo qual reenviar: com
// dois diálogos, o PIN digitado num poderia reenviar a ação do outro — e nesse
// caso a assinatura gravada seria de uma coisa que o gerente não autorizou.
type ManagerIntent =
  | { action: "movement" }
  | { action: "correct_float" }
  | { action: "serve_change"; ref: string }
  | { action: "refund_cash"; orderRef: string; amountQ: number }
  | { action: "card_machine_refund"; orderRef: string; amountQ: number }
  | { action: "settle_account" }
  | { action: "close_shift" };
const managerIntent = ref<ManagerIntent>({ action: "movement" });
const managerAuthOpen = ref(false);
watch(managerChallenge, (challenge) => { if (challenge) managerAuthOpen.value = true; });

// A copy mora em `presentation/managerAuth`; aqui só se escolhe QUAL ato é.
const managerAuthAction = computed<ManagerAction>(() => {
  if (managerIntent.value.action === "serve_change") return "serve_change";
  if (managerIntent.value.action === "refund_cash") return "refund_cash";
  if (managerIntent.value.action === "card_machine_refund") return "card_machine_refund";
  if (managerIntent.value.action === "settle_account") return "settle_account";
  if (managerIntent.value.action === "close_shift") return "close_shift_review";
  if (managerIntent.value.action === "correct_float") return "cash_float_correction";
  return "cash_out";
});

// O VALOR que o gerente assina, e o complemento do ato (beta 05/11, PDV-09). O
// diálogo dizia só "Sai dinheiro da gaveta.", e foi assim que um R$ 5.000,00
// digitado no lugar de R$ 50,00 passou pelo PIN.
const managerAuthAmountQ = computed<number | null>(() => {
  const intent = managerIntent.value;
  const runtime = cashRuntime.value;
  if (intent.action === "movement") return amountToQ(movementAmount.value);
  if (intent.action === "serve_change") {
    return runtime?.pending_change_requests?.find((row) => row.ref === intent.ref)?.amount_q ?? null;
  }
  // O que vai ao servidor, e não a linha relida: é o valor que a tela mostrou.
  if (intent.action === "refund_cash" || intent.action === "card_machine_refund") return intent.amountQ;
  if (intent.action === "settle_account") return amountToQ(settleAmount.value);
  return null;
});
const managerAuthDetail = computed(() => {
  if (managerIntent.value.action === "movement") return movementReason.value;
  if (managerIntent.value.action === "correct_float") return `O fundo passa ${floatChange.value}. Motivo: ${floatReason.value}.`;
  if (managerIntent.value.action === "settle_account") {
    return SETTLE_METHODS.find((m) => m.value === settleMethod.value)?.label ?? "";
  }
  return "";
});

function onManagerAuthorize(username: string, pin: string) {
  autorizar({ username, pin });
}

// O crachá é a MESMA autorização, por outra porta: o servidor resolve a pessoa
// pelo token, exige a mesma `cashman.adjust_shift` e grava a mesma assinatura em
// `Entry.approved_by`. É a hora em que o gerente mais aparece no balcão, e era
// justamente onde o crachá dele não valia.
function onManagerBadge(badge: string) {
  autorizar({ badge });
}

function autorizar(aprovacao: { username?: string; pin?: string; badge?: string }) {
  managerAuthOpen.value = false;
  const intent = managerIntent.value;
  if (intent.action === "serve_change") serveChange(intent.ref, aprovacao);
  else if (intent.action === "refund_cash") refundPending(intent.orderRef, intent.amountQ, aprovacao);
  else if (intent.action === "card_machine_refund") recordMachineRefund(intent.orderRef, intent.amountQ, aprovacao);
  else if (intent.action === "settle_account") void submitSettle(aprovacao);
  else if (intent.action === "close_shift") confirmClose(aprovacao);
  else if (intent.action === "correct_float") void submitFloatCorrection(aprovacao);
  else submitMovement(aprovacao);
}

// Corrigir o fundo (dono, 28/12/2026): só antes da primeira venda, e quem diz é o servidor.
// A venda sem conexão que ainda não subiu também é venda. Depois, o fundo fica e o botão sai.
const floatQ = computed(() => cashRuntime.value?.float_q ?? null);
const floatLock = computed(() => cashRuntime.value?.float_lock
  || (floatQ.value !== null && offlineSales.unsentCount.value ? "Já houve venda" : ""));
const floatDone = ref("");
const floatDialogOpen = ref(false);
const floatAmount = ref("");
const floatReason = ref("");
const floatNotice = ref("");
watch(() => cashRuntime.value?.shift_id, (shift) => { if (shift) floatNotice.value = floatDone.value = ""; }, { flush: "sync" });
// O turno e o fundo que esta correção mostra, lidos ao abrir e depois de uma recusa; sem leitura, nenhum.
const floatShown = ref<ShownFloat | null>(null);
function showCurrentFloat() {
  const { shift_id: shift, float_q: previous_q } = cashRuntime.value ?? {};
  floatShown.value = shift == null || previous_q == null ? null : { shift, previous_q };
  if (!pos.value || (floatShown.value && !floatLock.value)) return;
  floatDialogOpen.value = false;
  floatNotice.value = floatShown.value ? `${floatLock.value}: o fundo não muda mais.` : "O caixa foi fechado em outro dispositivo. O fundo não mudou.";
}
// Os centavos que o gerente vê são os que vão no pedido: uma leitura só do que se digitou.
const floatAmountQ = computed(() => amountToQ(floatAmount.value));
const floatChange = computed(() => floatShown.value ? `de ${formatBRL(floatShown.value.previous_q)} para ${formatBRL(floatAmountQ.value ?? 0)}` : "");
const floatError = computed(() => amountInputError(floatAmount.value));
const canCorrectFloat = computed(() => Boolean(floatReason.value && floatShown.value)
  && floatAmountQ.value !== null && floatAmountQ.value !== floatShown.value?.previous_q);
function openFloatCorrection() {
  floatAmount.value = floatReason.value = "";
  dismissCashFailure();
  floatDialogOpen.value = true;
  showCurrentFloat();
}
async function submitFloatCorrection(managerApproval: ManagerApproval | null = null) {
  if (!canCorrectFloat.value || floatAmountQ.value === null || !floatShown.value) return;
  managerIntent.value = { action: "correct_float" };
  remember("correct_float", () => void submitFloatCorrection());
  const ok = await correctCashFloat(floatAmountQ.value, floatReason.value, floatShown.value, managerApproval);
  if (cashFailure.value?.resolution === "review_amount") showCurrentFloat();
  const done = recordedCorrection.value;
  if (ok && done) {
    managerChallenge.value = null;
    managerAuthOpen.value = false;
    floatDialogOpen.value = false;
    floatDone.value = `Fundo corrigido de ${formatBRL(done.previous_q)} para ${formatBRL(done.float_q)}. ${done.reason}. Assinado pela gerência.`;
  }
}

// Cancelar não é devolver: a venda cancelada (pelo gestor, de noite) deixa o
// dinheiro pendente até alguém com a gaveta aberta entregar. O PIN é do gerente
// porque dinheiro sai da gaveta, como na sangria.
async function refundPending(orderRef: string, amountQ: number, managerApproval: ManagerApproval | null = null) {
  managerIntent.value = { action: "refund_cash", orderRef, amountQ };
  remember(`refund_cash:${orderRef}`, () => void refundPending(orderRef, amountQ));
  const ok = await refundCash({ orderRef, amountQ, managerApproval });
  if (ok) {
    managerChallenge.value = null;
    managerAuthOpen.value = false;
  }
}

// Encomenda paga na maquininha que ficou mais barata: o operador estorna NA
// maquininha (o sistema não fala com ela) e registra aqui, com o PIN do gerente.
// O valor é o que a linha mostrou: o servidor grava esse, ou recusa se mudou.
async function recordMachineRefund(orderRef: string, amountQ: number, managerApproval: ManagerApproval | null = null) {
  managerIntent.value = { action: "card_machine_refund", orderRef, amountQ };
  remember(`card_machine_refund:${orderRef}`, () => void recordMachineRefund(orderRef, amountQ));
  const ok = await recordCardMachineRefund({ orderRef, amountQ, managerApproval });
  if (ok) {
    managerChallenge.value = null;
    managerAuthOpen.value = false;
  }
}

// Conta na casa: o cliente veio acertar. Valor + método; em dinheiro entra neste
// turno (a gaveta abre para guardar) e não pede PIN (suprimento também não). Pix,
// cartão e "outro" não passam pela gaveta: o servidor pede o gerente, e a recusa
// abre "Quem autoriza?" com o valor e a forma (beta 07/11).
const settleCustomerRef = ref<string | null>(null);
const settleAmount = ref("");
type SettleMethod = "cash" | "pix" | "credit" | "debit" | "external";
const settleMethod = ref<SettleMethod>("cash");
const SETTLE_METHODS: { label: string; value: SettleMethod }[] = [
  { label: "Dinheiro", value: "cash" },
  { label: "Pix", value: "pix" },
  { label: "Crédito", value: "credit" },
  { label: "Débito", value: "debit" },
  { label: "Outro", value: "external" },
];
function openSettle(customerRef: string, balanceQ: number) {
  settleCustomerRef.value = customerRef;
  settleAmount.value = (balanceQ / 100).toFixed(2).replace(".", ",");
  settleMethod.value = "cash";
}
async function submitSettle(managerApproval: ManagerApproval | null = null) {
  const customerRef = settleCustomerRef.value;
  if (!customerRef || !settleAmount.value.trim()) return;
  managerIntent.value = { action: "settle_account" };
  remember("settle_account", () => void submitSettle());
  const amount = settleAmount.value.trim();
  const method = SETTLE_METHODS.find((m) => m.value === settleMethod.value)?.label ?? "";
  const name = accountBalances.value.find((row) => row.customer_ref === customerRef)?.customer_name || "";
  const ok = await settleAccount({ customerRef, amount, method: settleMethod.value, managerApproval });
  if (ok) {
    managerChallenge.value = null;
    managerAuthOpen.value = false;
    settleCustomerRef.value = null;
    // A conta sumia da lista sem uma palavra: o operador não sabia se tinha dado.
    toast.success(`Acerto de R$ ${amount} recebido${name ? ` de ${name}` : ""}${method ? ` em ${method}` : ""}.`);
  }
}

async function submitMovement(managerApproval: ManagerApproval | null = null) {
  if (!canSubmitMovement.value) return;
  managerIntent.value = { action: "movement" };
  remember("movement", () => void submitMovement());
  // A confirmação com o valor ("R$ 50,00 entrou na gaveta.") é do
  // `registerCashMovement`, uma vez só: repetida aqui, o balcão via dois toasts
  // para um movimento (beta 05/11, PDV-10/11).
  const ok = await registerCashMovement({
    kind: movementKind.value,
    amount: movementAmount.value,
    reason: movementReason.value,
    managerApproval,
  });
  if (ok) {
    managerChallenge.value = null;
    managerAuthOpen.value = false;
    movementAmount.value = "";
    clearMovementReason();
    movementDialogOpen.value = false;
  }
}

// Pedido de troco: o operador pede, alguém traz, e a troca acontece aqui no
// balcão, entre duas pessoas. Ninguém sai carregando dinheiro até o cofre.
//
// ⚠️ Nada disto é movimento de caixa. A troca é net zero (saem R$ 50, entram
// 5×R$ 10) e o esperado do fechamento não pode sentir nada.
const changeAmount = ref("");
const changeNote = ref("");
// As denominações marcadas, em centavos. Ordem de clique não importa: o servidor
// devolve ordenado do maior para o menor, que é como se conta dinheiro.
const changeDenominationsPicked = ref<number[]>([]);
const changeDenominationOptions = computed(() => changeDenominations(cashManagement.value));
const canSubmitChange = computed(() => canRequestChange(changeAmount.value));

function toggleDenomination(q: number) {
  const atuais = changeDenominationsPicked.value;
  changeDenominationsPicked.value = atuais.includes(q)
    ? atuais.filter((v) => v !== q)
    : [...atuais, q];
}

async function submitChangeRequest() {
  if (!canSubmitChange.value) return;
  remember("request_change", () => void submitChangeRequest());
  const ok = await requestChange({
    amount: changeAmount.value,
    denominations: [...changeDenominationsPicked.value],
    note: changeNote.value,
  });
  if (ok) {
    changeAmount.value = "";
    changeDenominationsPicked.value = [];
    changeNote.value = "";
    changeDialogOpen.value = false;
  }
}

// O pedido que o operador tentou atender: o aviso da falha mora na linha DELE,
// não no pé da lista (com dois pedidos, "não foi atendido" sem dizer qual é
// pergunta).
const servingChangeRef = ref("");
async function serveChange(ref_: string, managerApproval: ManagerApproval | null = null) {
  managerIntent.value = { action: "serve_change", ref: ref_ };
  servingChangeRef.value = ref_;
  remember("serve_change", () => void serveChange(ref_));
  // A confirmação com o valor ("Troco de R$ 100,00 atendido.") é do
  // `serveChangeRequest`, uma vez só (beta 05/11, PDV-10).
  const ok = await serveChangeRequest({ ref: ref_, managerApproval });
  if (ok) {
    managerChallenge.value = null;
    managerAuthOpen.value = false;
  }
}

// Cancelar descarta um pedido que o balcão ainda espera: confirma antes, e a
// confirmação é POR pedido — um "sim" genérico com dois pendentes na tela
// cancelaria o errado.
const cancellingChangeRef = ref("");
async function confirmCancelChange(ref_: string) {
  remember("cancel_change", () => void confirmCancelChange(ref_));
  const ok = await cancelChangeRequest(ref_);
  if (ok) cancellingChangeRef.value = "";
}

// Abrir a gaveta sem venda. Um motivo é obrigatório porque este é o único dos
// quatro momentos que não deixa rastro sozinho — sem venda e sem movimento, a
// linha na trilha é tudo o que sobra. Os motivos comuns viram um toque; o
// digitado cobre o resto sem virar campo obrigatório no meio da fila.
const DRAWER_REASONS = ["Troco", "Conferência"] as const;
const drawerReason = ref("");
async function openDrawer(reason: string) {
  const chosen = reason.trim();
  if (!chosen) return;
  remember("open_drawer", () => void openDrawer(chosen));
  const ok = await openDrawerWithoutSale(chosen);
  if (ok) {
    drawerReason.value = "";
    drawerDialogOpen.value = false;
  }
}

// Teste de gaveta: a sonda só alcança a FILA do sistema. Se a gaveta está
// plugada na impressora, ou se abriu, quem confirma é o olho do operador.
const drawerProbeResult = ref<{ ok: boolean; message: string } | null>(null);
async function testDrawer() {
  drawerProbeResult.value = await probeDrawer();
  if (drawerProbeResult.value.ok) {
    remember("open_drawer", () => void testDrawer());
    await openDrawerWithoutSale("Teste de gaveta");
  }
}

// O fechamento avisa o estorno na maquininha ainda não registrado: o caixa
// fecha (nada disso está na gaveta), mas ninguém encerra o dia sem saber.
const cardMachineClosingNotice = computed(() => {
  const n = pendingCardMachineRefunds.value.length;
  return n === 1
    ? "1 estorno na maquininha ainda não foi registrado"
    : `${n} estornos na maquininha ainda não foram registrados`;
});
const cashRefundClosingNotice = computed(() => {
  const n = pendingCashRefunds.value.length;
  return n === 1
    ? "1 devolução em dinheiro ainda não foi feita"
    : `${n} devoluções em dinheiro ainda não foram feitas`;
});
function openCashRefundsFromClosing() {
  closingDialogOpen.value = false;
  refundsDialogOpen.value = true;
}
function openCardMachineFromClosing() {
  closingDialogOpen.value = false;
  cardMachineDialogOpen.value = true;
}

// Fechar caixa (contagem cega) — destrutivo, exige confirmação explícita.
//
// O CTA só arma com um valor LEGÍVEL (zero incluso: gaveta esvaziada é
// contagem de verdade). Campo vazio virava "0" calado — o turno fechava com
// uma contagem que ninguém fez. E a confirmação ECOA o valor: é a última
// leitura antes de ele virar a única verdade do operador no livro.
const closingAmount = ref("");
const closingNotes = ref("");
// O cartão e o Pix da venda mista, às cegas como a gaveta (#5257).
const closingNoncash = ref(emptyNoncashCount());
const closingError = computed(() => amountInputError(closingAmount.value));
const canClose = computed(() => canSubmitCashAmount(closingAmount.value) && !noncashCountError(closingNoncash.value));
const closingEchoDisplay = computed(() => {
  const q = amountToQ(closingAmount.value);
  return q === null ? "" : formatAmountInput(q);
});
// Contador por denominação (opcional): qtd × cédula/moeda, soma ao vivo
// preenchendo o campo — para quem conta nota por nota.
const closingCounter = ref(false);
const confirmingClose = ref(false);
// Fechar o diálogo no meio da confirmação desarma a confirmação, e só ela: o
// valor contado e as observações ficam, para quem foi só espiar a gaveta
// não digitar tudo de novo — mas reabrir não pode cair direto no "Confirmar".
watch(closingDialogOpen, (open) => { if (!open) confirmingClose.value = false; });
// O fim de dia se ENCADEIA: fechado o caixa, a antesala oferece o próximo
// passo (fechamento do dia, se pendente e permitido) em vez de deixar o
// operador adivinhar que existem mais duas telas.
const justClosedShift = ref(false);
// Venda sem conexão "a conferir" (preço que o catálogo não explica): o fechamento
// lista cada item, e o servidor só fecha com o gerente. A recusa abre "Quem
// autoriza?" e a MESMA contagem é reenviada com a assinatura.
const offlineReviewNotice = computed(() => offlineReviewClosingNotice(offlineReviewSales.value));
// O pendurado do fechamento (WP-E11). A devolução em dinheiro tem aviso próprio
// logo abaixo, com o caminho para fazê-la; aqui ficam a comanda e o troco.
const closePendenciesShown = computed(() => closePendencies.value.filter((item) => item.kind !== "cash_refund"));
// A comanda pendente abre no PDV pela query `?tab=<ref>`; a antesala sai da frente.
function openClosePendency(ref: string) {
  void navigateTo({ path: "/", query: { tab: ref } });
}
// O valor contado, como o gerente o lê no diálogo da assinatura (P1-6).
const closingManagerAmount = computed(() => formatBRL(amountToQ(closingAmount.value) ?? 0));
async function confirmClose(managerApproval: ManagerApproval | null = null) {
  if (!canClose.value) return;
  managerIntent.value = { action: "close_shift" };
  remember("close_shift", () => void confirmClose());
  const ok = await closeCashShift({
    amount: closingAmount.value,
    notes: closingNotes.value,
    managerApproval,
    noncash: closingNoncash.value,
  });
  confirmingClose.value = false;
  if (ok) {
    managerChallenge.value = null;
    managerAuthOpen.value = false;
    closingAmount.value = "";
    closingNotes.value = "";
    closingNoncash.value = emptyNoncashCount();
    closingDialogOpen.value = false;
    closingCounter.value = false;
    justClosedShift.value = true;
  }
}

</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col" data-session-screen data-compact-page>
    <div class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
      <!-- Cabeçalho de uma linha da suíte (kit): título, ao vivo, e o terminal e quem
           opera à direita. -->
      <!-- No celular, a linha do chão (modelo de navegação): o selo troca de seção, e
           quem opera este caixa encabeça o ⋮. -->
      <PosCompactBar title="Caixa" :options="compactOptions" />
      <OperatorPageHeader
        title="Caixa"
        :actions="headerActions"
        actions-label="Mais ações do caixa"
        :alerts="sessionAlerts"
      >
        <template #status>
          <OperatorLiveStatus
            v-if="liveStatus.view.value"
            :tone="liveStatus.view.value.tone"
            :time="liveStatus.time.value"
            :label="liveStatus.view.value.label"
            :short-label="liveStatus.view.value.shortLabel"
            :detail="liveStatus.view.value.detail"
          />
        </template>
        <!-- No celular quem opera encabeça o ⋮ da linha do chão; aqui seria uma faixa a mais. -->
        <template v-if="pos && !screenSize.belowMd.value" #actions>
          <span class="min-w-0 op-label text-muted-foreground" data-session-terminal>{{ terminalLine }}</span>
        </template>
      </OperatorPageHeader>

      <div class="min-h-0 flex-1 overflow-y-auto">
        <!-- TUDO É CARD: quatro seções, cada uma uma grade de cards que abrem.
             A ordem é a do balcão — o gesto óbvio, o que pede gente, a gaveta,
             o fim do expediente — e o fim de dia EM CURSO (acabou de fechar o
             caixa, dia por fechar) sobe para o topo: `order-first`. As
             Encomendas não moram aqui: a porta delas é a barra lateral. -->
        <div class="mx-auto grid w-full max-w-2xl gap-6 p-4 md:py-8">

          <!-- CAIXA: fechado, abrir; aberto, continuar vendendo. O card É o
               gesto óbvio da tela, e por isso é o cheio. -->
          <section class="grid gap-3 max-lg:hidden" aria-labelledby="shift-title">
            <h2 id="shift-title" class="text-base font-semibold">Caixa</h2>
            <ul class="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <li class="col-span-2 sm:col-span-3">
                <PosSessionTile :tile="shiftTile" @select="selectTile" />
              </li>
            </ul>
          </section>

          <!-- PRECISA DE VOCÊ: só existe com pendência, um card por natureza,
               cada um com o SEU número. ⚠️ Sem crachá único: devolução em
               dinheiro (gaveta aberta, PIN de gerente), pedido de troco (alguém
               traz cédulas) e conta na casa (saldo que pode esperar a semana)
               são três urgências, e "4 pendências" decidia se o operador
               largava o balcão sem dizer para quê. -->
          <section
            v-if="screen === 'open' && attention"
            class="grid gap-3"
            data-needs-you
            aria-labelledby="needs-you-title"
          >
            <div class="flex items-center gap-2">
              <Icon name="lucide:bell-ring" class="size-4 text-warning" />
              <h2 id="needs-you-title" class="text-base font-semibold">Precisa de você</h2>
            </div>
            <ul class="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <li v-for="tile in needsYouTiles" :key="tile.key">
                <PosSessionTile :tile="tile" @select="selectTile" />
              </li>
            </ul>
          </section>

          <!-- GAVETA. ABRIR GAVETA É EXCEÇÃO: segue a um toque, com motivo e
               registro, mas não fica em exposição — é o buraco que a chave
               física deixava. Sem caminho de software o card DIZ por que, em
               vez de sumir. -->
          <section v-if="screen === 'open'" class="grid gap-3" aria-labelledby="drawer-actions-title">
            <h2 id="drawer-actions-title" class="text-base font-semibold">Gaveta</h2>
            <!-- O fundo digitado errado se corrige aqui, e só antes da primeira venda. -->
            <div v-if="floatQ !== null" class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-card p-4" data-float-correction>
              <div class="grid gap-0.5">
                <span class="text-sm text-muted-foreground">Fundo de troco</span>
                <span class="text-3xl font-bold tabular-nums">{{ formatBRL(floatQ) }}</span>
              </div>
              <NuxtButton v-if="!floatLock" size="xl" color="neutral" variant="outline" label="Corrigir fundo" @click="openFloatCorrection" />
              <p class="w-full text-sm text-muted-foreground">
                <template v-if="cashRuntime?.opened_by_name">Aberto por {{ cashRuntime.opened_by_name }}. </template>{{ floatLock ? `${floatLock}: o fundo não muda mais.` : "Nenhuma venda ainda." }}
              </p>
              <p v-if="floatDone" class="w-full text-sm font-semibold text-success" role="status">{{ floatDone }}</p>
            </div>
            <ul class="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <li v-for="tile in actionTiles" :key="tile.key">
                <PosSessionTile :tile="tile" @select="selectTile" />
              </li>
            </ul>
          </section>

          <!-- FIM DO EXPEDIENTE: fechar caixa → fechamento do dia → relatório.
               O relatório é de quem AUDITA (`cashman.audit_shift`), o
               fechamento do dia de quem a API deixou entrar; o servidor recusa
               por conta própria, isto só evita oferecer porta que vai bater na
               cara. -->
          <section
            v-if="endOfDay.length"
            class="grid gap-3"
            :class="endOfDayInProgress ? 'order-first' : ''"
            aria-labelledby="end-of-day-title"
          >
            <h2 id="end-of-day-title" class="text-base font-semibold">Fim do expediente</h2>
            <ul class="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <li v-for="tile in endOfDay" :key="tile.key">
                <PosSessionTile :tile="tile" @select="selectTile" />
              </li>
            </ul>
          </section>
          <MoreBelow />
        </div>
      </div>
      <!-- A ação do momento no polegar (abaixo de lg): abrir o caixa ou continuar
           vendendo. Na mesa ela é o card cheio do topo. -->
      <OperatorActionBar
        v-if="pos"
        :action="shiftBar"
        :context-label="shiftTile.description"
        label="Ação do caixa"
        data-session-shift-bar
      />
    </div>

    <!-- ── Diálogos, um por card ───────────────────────────────────────────
         O modal canônico da suíte (`NuxtModal`); a marca `data-session-dialog` e o
         foco inicial vão para o conteúdo pelo `content`. O PIN do gerente
         (`OperatorManagerAuth`, no fim) sobe por cima do diálogo aberto; o
         formulário digitado fica. -->

    <!-- Abrir caixa: o campo nasce focado e Enter abre — a antesala conduz, o
         operador só responde quanto tem na mão. -->
    <NuxtModal
      v-model:open="openShiftDialogOpen"
      title="Abrir caixa"
      description="Conte o dinheiro da gaveta e informe o fundo de troco."
      :content="dialogContent('open_shift', 'opening')"
    >
      <template #body>
        <div class="grid gap-3">
          <NuxtFormField label="Fundo de troco" :error="openingError || undefined">
            <NuxtInput
              ref="openingAmountField"
              v-model="openingAmount"
              size="xl"
              class="w-full"
              inputmode="decimal"
              :ui="{ base: 'text-right tabular-nums' }"
              :placeholder="openingPlaceholder"
              :aria-invalid="openingError ? 'true' : undefined"
              @keydown.enter="submitOpen"
            />
          </NuxtFormField>
          <!-- A sugestão preenche a UM toque, mas nunca sozinha: o botão diz o
               valor, e tocá-lo é o operador afirmando que é isso que tem na
               gaveta. -->
          <div class="flex flex-wrap gap-2">
            <NuxtButton
              v-if="floatSuggestionDisplay && !openingAmount"
              color="neutral"
              variant="outline"
              icon="i-lucide-check"
              :label="`Está certo: ${floatSuggestionDisplay}`"
              data-float-suggestion
              @click="useFloatSuggestion"
            />
            <NuxtButton
              v-if="!openingCounter"
              color="neutral"
              variant="ghost"
              icon="i-lucide-calculator"
              label="Contar por cédulas e moedas"
              @click="openingCounter = true"
            />
          </div>
          <PosDenominationCounter
            v-if="openingCounter"
            :denominations="DRAWER_DENOMINATIONS"
            :disabled="busy"
            @total-q="openingAmount = formatAmountInput($event)"
          />
          <PosCashFailureNotice :failure="cashFailure" gesture="open_shift" action-label="Tentar de novo" :busy="busy" @action="submitOpen" @dismiss="dismissCashFailure" />
        </div>
      </template>
      <template #footer>
        <NuxtButton
          size="xl"
          block
          icon="i-lucide-wallet"
          label="Abrir caixa e vender"
          :disabled="busy || !canOpen"
          :loading="busy"
          @click="submitOpen"
        />
      </template>
    </NuxtModal>

    <!-- Corrigir o fundo: o valor certo, o motivo, e o gerente assina por cima. -->
    <NuxtModal
      v-model:open="floatDialogOpen"
      title="Corrigir fundo"
      :description="floatShown ? `Conte a gaveta de novo. O caixa foi aberto com ${formatBRL(floatShown.previous_q)}.` : 'Não deu para reler o caixa. Atualize para ver o fundo de agora.'"
      :content="dialogContent('correct_float', 'float')"
    >
      <template #body>
        <div class="grid gap-3">
          <NuxtFormField label="Valor certo" :error="floatError || undefined" :help="amountEcho(floatAmount) || undefined">
            <NuxtInput
              ref="floatAmountField"
              v-model="floatAmount"
              size="xl"
              class="w-full"
              inputmode="decimal"
              placeholder="0,00"
              :ui="{ base: 'text-right tabular-nums' }"
              :aria-invalid="floatError ? 'true' : undefined"
            />
          </NuxtFormField>
          <div class="grid gap-1.5">
            <span id="float-reason-label" class="text-sm font-medium">Motivo</span>
            <div class="flex flex-wrap gap-2" role="group" aria-labelledby="float-reason-label">
              <NuxtButton
                v-for="reason in FLOAT_CORRECTION_REASONS" :key="reason" size="xl"
                :color="floatReason === reason ? 'primary' : 'neutral'"
                :variant="floatReason === reason ? 'solid' : 'outline'"
                :label="reason"
                :aria-pressed="floatReason === reason"
                @click="floatReason = reason"
              />
            </div>
          </div>
        </div>
      </template>
      <template #footer>
        <div class="grid w-full gap-3">
          <PosCashFailureNotice :failure="cashFailure" gesture="correct_float" :action-label="!floatShown ? 'Atualizar' : cashFailure?.resolution === 'review_amount' ? undefined : 'Tentar de novo'" :busy="busy || pending" @action="floatShown ? retryCashGesture('correct_float') : refresh().then(showCurrentFloat)" @dismiss="dismissCashFailure" />
          <NuxtButton size="xl" block label="Continuar" :disabled="busy || !canCorrectFloat" :loading="busy" @click="submitFloatCorrection()" />
          <NuxtButton size="xl" block color="neutral" variant="outline" label="Cancelar" :disabled="busy" @click="floatDialogOpen = false" />
        </div>
      </template>
    </NuxtModal>

    <!-- Devoluções em dinheiro. Cancelar não é devolver: o gestor cancela de
         noite e ninguém abriu gaveta; a devolução fica aqui até quem está com a
         gaveta aberta entregar as notas. Só então Payman e livro registram. -->
    <NuxtModal
      v-model:open="refundsDialogOpen"
      title="Devoluções em dinheiro"
      description="Entregue o dinheiro ao cliente e toque em Devolvi em dinheiro."
      :content="dialogContent('attention:refunds')"
    >
      <template #body>
        <div class="grid gap-3">
          <ul class="grid gap-2" aria-label="Devoluções em dinheiro pendentes">
            <li
              v-for="refund in pendingCashRefunds"
              :key="refund.order_ref"
              class="grid gap-2 rounded-md bg-elevated p-3"
            >
              <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span class="text-sm font-medium tabular-nums">{{ refund.amount_display }}</span>
                <span class="text-xs text-muted-foreground">
                  pedido {{ refund.order_ref }}<template v-if="refund.customer_name"> · {{ refund.customer_name }}</template><template v-if="refund.reason_label"> · {{ refund.reason_label }}</template>
                </span>
              </div>
              <NuxtButton
                block
                icon="i-lucide-hand-coins"
                label="Devolvi em dinheiro"
                :disabled="busy"
                @click="refundPending(refund.order_ref, refund.amount_q)"
              />
            </li>
          </ul>
          <PosCashFailureNotice v-for="failure in refundRefusals" :key="failure.orderRef" :failure="failure" gesture="refund_cash" :action-label="failure.resolution === 'review_amount' ? undefined : 'Tentar de novo'" :busy="busy" @action="retryCashGesture(`refund_cash:${failure.orderRef}`)" @dismiss="dismissCashFailure(failure)" />
          <p class="text-xs text-muted-foreground">
            O dinheiro sai desta gaveta e fica registrado no turno e no pedido, com quem devolveu e quando. Um gerente autoriza com o PIN.
          </p>
        </div>
      </template>
    </NuxtModal>

    <!-- Estornos na maquininha: venda paga na maquininha cancelada ou devolvida,
         ou encomenda que ficou mais barata. O estorno é feito NA maquininha, no
         cartão do cliente; aqui só se registra que saiu, e só então o livro marca
         estornado. -->
    <NuxtModal
      v-model:open="cardMachineDialogOpen"
      title="Estornos na maquininha"
      description="Faça o estorno na maquininha e toque em Estornei na maquininha."
      :content="dialogContent('attention:card_machine')"
    >
      <template #body>
        <div class="grid gap-3">
          <ul class="grid gap-2" aria-label="Estornos na maquininha pendentes">
            <li
              v-for="refund in pendingCardMachineRefunds"
              :key="refund.order_ref"
              class="grid gap-2 rounded-md bg-elevated p-3"
            >
              <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span class="text-sm font-medium tabular-nums">{{ refund.amount_display }} no {{ refund.method_label === "Pix" ? "Pix" : refund.method_label.toLowerCase() }}</span>
                <span class="text-xs text-muted-foreground">
                  pedido {{ refund.order_ref }}<template v-if="refund.customer_name"> · {{ refund.customer_name }}</template> · {{ (refund.reason_label || "Encomenda ficou mais barata").toLowerCase() }}
                </span>
              </div>
              <!-- Como achar a transação na maquininha (hora da aprovação, NSU). -->
              <p v-if="refund.lookup_display" class="text-xs text-muted-foreground tabular-nums" data-card-machine-lookup>
                {{ refund.lookup_display }}
              </p>
              <NuxtButton
                block
                icon="i-lucide-check"
                label="Estornei na maquininha"
                :disabled="busy"
                data-card-machine-refund
                @click="recordMachineRefund(refund.order_ref, refund.amount_q)"
              />
            </li>
          </ul>
          <!-- O valor mudou: repetir mandaria o velho; a saída é o botão da linha relida. -->
          <PosCashFailureNotice v-for="failure in cardMachineRefusals" :key="failure.orderRef" :failure="failure" gesture="card_machine_refund" :action-label="failure.resolution === 'review_amount' ? undefined : 'Tentar de novo'" :busy="busy" @action="retryCashGesture(`card_machine_refund:${failure.orderRef}`)" @dismiss="dismissCashFailure(failure)" />
          <p class="text-xs text-muted-foreground">
            Nada sai da gaveta. Um gerente autoriza com o PIN, e o estorno fica registrado no pedido com quem fez e quando.
          </p>
        </div>
      </template>
    </NuxtModal>

    <!-- Pedidos de troco à espera: é aqui que a troca acontece, entre duas
         pessoas no balcão. O PEDIR mora no card "Pedir troco", da Gaveta. -->
    <NuxtModal
      v-model:open="changeRequestsDialogOpen"
      title="Pedidos de troco"
      description="Chegou o troco? Atenda: o gerente autoriza aqui mesmo."
      :content="dialogContent('attention:change')"
    >
      <template #body>
        <ul class="grid gap-2" aria-label="Pedidos de troco pendentes">
          <li
            v-for="request in pendingChangeRequests"
            :key="request.ref"
            class="grid gap-2 rounded-md bg-elevated p-3"
          >
            <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span class="text-sm font-medium">{{ changeRequestSummary(request, cashManagement) }}</span>
              <span class="text-xs text-muted-foreground">
                {{ request.requested_by }}<template v-if="formatRequestedAt(request.requested_at)"> · {{ formatRequestedAt(request.requested_at) }}</template>
              </span>
            </div>
            <p v-if="request.note" class="text-xs text-muted-foreground">{{ request.note }}</p>

            <PosCashFailureNotice
              v-if="servingChangeRef === request.ref && cancellingChangeRef !== request.ref"
              :failure="cashFailure"
              gesture="serve_change"
              action-label="Tentar de novo"
              :busy="busy"
              @action="retryCashGesture('serve_change')"
              @dismiss="dismissCashFailure"
            />
            <div v-if="cancellingChangeRef !== request.ref" class="grid grid-cols-2 gap-2">
              <NuxtButton
                block
                icon="i-lucide-hand-coins"
                label="Atender"
                :disabled="busy"
                @click="serveChange(request.ref)"
              />
              <NuxtButton
                block
                color="neutral"
                variant="outline"
                label="Cancelar pedido"
                :disabled="busy"
                @click="cancellingChangeRef = request.ref"
              />
            </div>
            <div v-else class="grid gap-2 rounded-md bg-error/10 p-3">
              <p class="text-sm font-medium">Cancelar este pedido? Ninguém vai trazer o troco.</p>
              <PosCashFailureNotice
                :failure="cashFailure"
                gesture="cancel_change"
                action-label="Tentar de novo"
                :busy="busy"
                @action="retryCashGesture('cancel_change')"
                @dismiss="dismissCashFailure"
              />
              <div class="grid grid-cols-2 gap-2">
                <NuxtButton
                  block
                  color="neutral"
                  variant="outline"
                  label="Voltar"
                  :disabled="busy"
                  @click="cancellingChangeRef = ''"
                />
                <NuxtButton
                  block
                  color="error"
                  label="Cancelar o pedido"
                  :disabled="busy"
                  :loading="busy"
                  @click="confirmCancelChange(request.ref)"
                />
              </div>
            </div>
          </li>
        </ul>
      </template>
    </NuxtModal>

    <!-- Conta na casa: quem deve quanto, e o acerto. Em dinheiro entra neste
         turno (a gaveta abre para guardar); pix/cartão é atestado no balcão.
         Sem PIN: entrada não exige segunda assinatura. -->
    <NuxtModal
      v-model:open="accountsDialogOpen"
      title="Contas na casa"
      description="O cliente veio acertar? Toque em Receber acerto na conta certa."
      :content="dialogContent('attention:accounts')"
    >
      <template #body>
        <div data-house-accounts>
          <ul class="grid gap-2" aria-label="Contas na casa com saldo em aberto">
            <li
              v-for="account in accountBalances"
              :key="account.customer_ref"
              class="grid gap-2 rounded-md bg-elevated p-3"
            >
              <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span class="text-sm font-medium">{{ account.customer_name }}</span>
                <span class="text-sm tabular-nums">{{ account.balance_display }}</span>
                <span class="text-xs text-muted-foreground">
                  <!-- ⚠️ `account.intents` conta PaymentIntent, não
                       pedido: uma venda paga metade em dinheiro e metade
                       em conta gera um; duas idas à padaria podem virar
                       três. O relatório de caixa já separa "Vendas"
                       (order_ref distintos) de "Pagamentos" (intents) —
                       a palavra certa para este número já existia no
                       app, e não era esta. -->
                  {{ account.intents }} {{ account.intents === 1 ? "cobrança" : "cobranças" }} em aberto
                </span>
              </div>
              <template v-if="settleCustomerRef === account.customer_ref">
                <div class="grid gap-2 sm:grid-cols-[1fr_auto] sm:items-end">
                  <NuxtFormField label="Recebido">
                    <NuxtInput
                      v-model="settleAmount"
                      class="w-full"
                      inputmode="decimal"
                      placeholder="0,00"
                      :ui="{ base: 'text-right tabular-nums' }"
                      aria-label="Valor recebido no acerto"
                      @keydown.enter="submitSettle()"
                    />
                  </NuxtFormField>
                  <!-- Lista curta e fixa: `NuxtSelect`. -->
                  <NuxtFormField label="Como">
                    <NuxtSelect
                      v-model="settleMethod"
                      :items="SETTLE_METHODS"
                      class="w-full sm:w-36"
                      aria-label="Método do acerto"
                      data-settle-method
                    />
                  </NuxtFormField>
                </div>
                <div class="grid grid-cols-2 gap-2">
                  <NuxtButton
                    block
                    color="neutral"
                    variant="outline"
                    label="Cancelar"
                    :disabled="busy"
                    @click="settleCustomerRef = null"
                  />
                  <NuxtButton
                    block
                    icon="i-lucide-check"
                    label="Receber"
                    :disabled="busy || !settleAmount.trim()"
                    :loading="busy"
                    @click="submitSettle()"
                  />
                </div>
                <PosCashFailureNotice
                  :failure="cashFailure"
                  gesture="settle_account"
                  action-label="Tentar de novo"
                  :busy="busy"
                  @action="retryCashGesture('settle_account')"
                  @dismiss="dismissCashFailure"
                />
                <p class="text-xs text-muted-foreground">
                  O acerto é por venda inteira, da mais antiga para a mais nova; o que não couber fica em aberto.
                </p>
              </template>
              <NuxtButton
                v-else
                block
                icon="i-lucide-hand-coins"
                label="Receber acerto"
                :disabled="busy"
                @click="openSettle(account.customer_ref, account.balance_q)"
              />
            </li>
          </ul>
        </div>
      </template>
    </NuxtModal>

    <!-- Pedir troco: o dinheiro fica no balcão, o troco vem até ele.
         Antes o operador atravessava a loja até o cofre com dinheiro na
         mão; agora ele pede, alguém traz, e a troca acontece aqui, à
         vista das duas pessoas. Trocar não muda o total da gaveta. -->
    <NuxtModal
      v-model:open="changeDialogOpen"
      title="Pedido de troco"
      description="Peça o troco em vez de sair do balcão com dinheiro. Um gerente traz e autoriza aqui mesmo."
      :content="dialogContent('request_change', 'change')"
    >
      <template #body>
        <div class="grid gap-3">
          <!-- O VALOR primeiro, e exato. É a pergunta que quem vai ao cofre
               precisa respondida antes de sair andando. -->
          <NuxtFormField label="Quanto">
            <NuxtInput
              ref="changeAmountField"
              v-model="changeAmount"
              size="xl"
              class="w-full"
              inputmode="decimal"
              placeholder="0,00"
              :ui="{ base: 'text-right tabular-nums' }"
              @keydown.enter="submitChangeRequest"
            />
          </NuxtFormField>

          <!-- EM QUÊ. Cédula é retangular e verde, moeda é redonda e amarela,
               porque é assim que a mão reconhece no balcão sem parar para
               ler. Várias podem ser marcadas: "R$ 100 em notas de 5 e moedas
               de 0,50" é uma frase que se diz de verdade. Marcada é CHEIA
               (`solid`), desmarcada é só o contorno: sob a luz do balcão dois
               tons da mesma cor viram um só, cheio e vazio não.

               Nada aqui é obrigatório: "me traz R$ 100" já é um pedido
               inteiro, e o gerente resolve com o que houver no cofre. -->
          <div class="grid gap-1.5">
            <span id="change-denom-label" class="text-sm font-medium">
              Em quê <span class="font-normal text-muted-foreground">(opcional)</span>
            </span>
            <div class="flex flex-wrap gap-2" role="group" aria-labelledby="change-denom-label">
              <NuxtButton
                v-for="denom in changeDenominationOptions"
                :key="denom.q"
                size="xl"
                :color="denom.shape === 'note' ? 'success' : 'warning'"
                :variant="changeDenominationsPicked.includes(denom.q) ? 'solid' : 'outline'"
                :class="denom.shape === 'note' ? 'min-w-16 justify-center' : 'h-12 min-w-12 justify-center rounded-full px-2'"
                :label="denom.label"
                :aria-pressed="changeDenominationsPicked.includes(denom.q)"
                :aria-label="`${denom.shape === 'note' ? 'Nota' : 'Moeda'} de ${denom.label}`"
                :disabled="busy"
                :data-denomination-shape="denom.shape"
                @click="toggleDenomination(denom.q)"
              />
            </div>
          </div>

          <NuxtInput
            v-model="changeNote"
            class="w-full"
            aria-label="Observação do pedido"
            placeholder="Observação (opcional)"
            @keydown.enter="submitChangeRequest"
          />

          <!-- Honestidade: o registro é trilha e dado, não um recado
               entregue. Ninguém está de olho numa tela de alertas aqui. -->
          <p class="flex items-start gap-2 text-xs text-muted-foreground">
            <Icon name="lucide:megaphone" class="mt-0.5 size-4 shrink-0" />
            <span>O pedido fica registrado no turno. Avise em voz alta também.</span>
          </p>
        </div>
      </template>
      <template #footer>
        <div class="grid w-full gap-3">
          <PosCashFailureNotice
            :failure="cashFailure"
            gesture="request_change"
            action-label="Tentar de novo"
            :busy="busy"
            @action="retryCashGesture('request_change')"
            @dismiss="dismissCashFailure"
          />
          <NuxtButton
            size="xl"
            block
            label="Preciso de troco"
            :disabled="busy || !canSubmitChange"
            :loading="busy"
            @click="submitChangeRequest"
          />
        </div>
      </template>
    </NuxtModal>

    <!-- Movimento de caixa: saída (sangria) / entrada (suprimento). Um
         diálogo para os dois, com o tipo que o tile escolheu e o seletor
         dentro, para trocar. -->
    <NuxtModal
      v-model:open="movementDialogOpen"
      :title="movementDialogTitle"
      description="Movimento de caixa"
      :content="dialogContent('movement', 'movement')"
    >
      <template #body>
        <div class="grid gap-3">
          <div class="grid gap-1.5">
            <span id="movement-kind-label" class="text-sm font-medium">Tipo</span>
            <div class="grid grid-cols-2 gap-2" role="group" aria-labelledby="movement-kind-label">
              <NuxtButton
                v-for="kind in movementKinds"
                :key="kind"
                block
                :color="movementKind === kind ? 'primary' : 'neutral'"
                :variant="movementKind === kind ? 'solid' : 'outline'"
                :label="movementLabel(kind)"
                :aria-pressed="movementKind === kind"
                @click="pickMovementKind(kind)"
              />
            </div>
          </div>
          <NuxtFormField label="Valor" :error="movementError || undefined" :help="movementEcho ? `${movementEcho} ${movementKind === 'sangria' ? 'saem da' : 'entram na'} gaveta` : undefined">
            <NuxtInput
              ref="movementAmountField"
              v-model="movementAmount"
              size="xl"
              class="w-full"
              inputmode="decimal"
              placeholder="0,00"
              :ui="{ base: 'text-right tabular-nums' }"
              :aria-invalid="movementError ? 'true' : undefined"
            />
          </NuxtFormField>

          <!-- Motivo obrigatório, em botões. O digitado fica como saída para o
               que não estava previsto, e é o único caminho quando o tipo não
               tem opções conhecidas. -->
          <div v-if="movementKind" class="grid gap-1.5">
            <span id="movement-reason-label" class="text-sm font-medium">
              {{ movementKind === "sangria" ? "Motivo (obrigatório)" : "Observação (opcional)" }}
            </span>
            <div
              v-if="movementReasonOptions.length"
              class="grid grid-cols-2 gap-2"
              role="group"
              aria-labelledby="movement-reason-label"
            >
              <NuxtButton
                v-for="reason in movementReasonOptions"
                :key="reason"
                block
                :color="movementReasonPick === reason ? 'primary' : 'neutral'"
                :variant="movementReasonPick === reason ? 'solid' : 'outline'"
                :label="reason"
                :aria-pressed="movementReasonPick === reason"
                @click="pickMovementReason(reason)"
              />
            </div>
            <NuxtInput
              v-model="movementReasonOther"
              class="w-full"
              :aria-label="movementReasonPlaceholder"
              :placeholder="movementReasonPlaceholder"
            />
          </div>

          <p v-if="movementKind === 'sangria'" class="flex items-start gap-2 text-xs text-muted-foreground">
            <Icon name="lucide:shield-check" class="mt-0.5 size-4 shrink-0" />
            <span>Tirar dinheiro da gaveta precisa da autorização de um gerente.</span>
          </p>
        </div>
      </template>
      <template #footer>
        <div class="grid w-full gap-3">
          <PosCashFailureNotice :failure="cashFailure" gesture="movement" action-label="Tentar de novo" :busy="busy" @action="retryCashGesture('movement')" @dismiss="dismissCashFailure" />
          <NuxtButton
            size="xl"
            block
            label="Registrar movimento"
            :disabled="busy || !canSubmitMovement"
            :loading="busy"
            @click="submitMovement()"
          />
        </div>
      </template>
    </NuxtModal>

    <!-- Abrir a gaveta sem venda: motivo obrigatório, porque é o único
         dos quatro momentos que não deixa rastro sozinho. -->
    <NuxtModal
      v-model:open="drawerDialogOpen"
      title="Abrir gaveta"
      description="Abrir sem venda fica registrado no turno: quem abriu, quando e por quê."
      :content="dialogContent('open_drawer')"
    >
      <template #body>
        <div class="grid gap-3">
          <div class="grid grid-cols-2 gap-2">
            <NuxtButton
              v-for="reason in DRAWER_REASONS"
              :key="reason"
              block
              color="neutral"
              variant="outline"
              :label="reason"
              :disabled="busy"
              @click="openDrawer(reason)"
            />
          </div>
          <div class="grid grid-cols-[1fr_auto] gap-2">
            <NuxtInput v-model="drawerReason" class="w-full" placeholder="Outro motivo" aria-label="Outro motivo" @keydown.enter="openDrawer(drawerReason)" />
            <NuxtButton
              color="neutral"
              variant="outline"
              label="Abrir"
              :disabled="busy || !drawerReason.trim()"
              @click="openDrawer(drawerReason)"
            />
          </div>
          <PosCashFailureNotice
            :failure="cashFailure"
            gesture="open_drawer"
            action-label="Tentar de novo"
            :busy="busy"
            @action="retryCashGesture('open_drawer')"
            @dismiss="dismissCashFailure"
          />
          <div class="grid gap-2 border-t border-default pt-3">
            <!-- ⚠️ A sonda ABRE a gaveta e registra a abertura no turno
                 (`drawer_open`, motivo "Teste de gaveta"), como qualquer
                 abertura sem venda. "Testar" prometia gesto sem
                 consequência, e quem testava três vezes deixava três
                 aberturas no relatório do dia sem saber. -->
            <NuxtButton
              class="justify-self-start"
              color="neutral"
              variant="ghost"
              icon="i-lucide-stethoscope"
              label="Abrir para testar"
              :disabled="busy || drawerProbing"
              :loading="drawerProbing"
              @click="testDrawer"
            />
            <p class="text-xs text-muted-foreground">
              Abre a gaveta e fica registrado no turno, como qualquer abertura sem venda.
            </p>
            <p v-if="drawerProbeResult" class="text-xs" :class="drawerProbeResult.ok ? 'text-muted-foreground' : 'text-error'">
              <template v-if="drawerProbeResult.ok">
                {{ drawerProbeResult.message }} A gaveta abriu? Se não abriu, confira o cabo dela na impressora.
              </template>
              <template v-else>{{ drawerProbeResult.message }}</template>
            </p>
          </div>
        </div>
      </template>
    </NuxtModal>

    <!-- Fechar caixa (contagem cega) — destrutivo; a confirmação com o
         eco do valor continua aqui dentro. O aviso da contagem cega É a
         descrição do diálogo: o leitor de tela lê antes do campo, como o olho. -->
    <NuxtModal
      v-model:open="closingDialogOpen"
      title="Fechar caixa"
      description="Contagem cega: conte o dinheiro do caixa e informe o valor. A conferência fica na retaguarda."
      :content="dialogContent('close_shift', 'closing')"
    >
      <template #body>
        <div class="grid gap-3">
          <!-- O pendurado, pelo nome (WP-E11): comanda que foi à cozinha e não foi
               paga, troco pedido e não atendido. O servidor recusa fechar com item
               que esta tela ainda não mostrou. -->
          <PosClosePendencies :pendencies="closePendenciesShown" @open="openClosePendency" />
          <!-- Estorno na maquininha em aberto: não segura o fechamento (o
               estorno não mexe na gaveta), mas quem fecha o dia fica sabendo
               que um cliente ainda não recebeu o dinheiro de volta. -->
          <!-- Devolução em dinheiro em aberto: o dinheiro do cliente ainda está
               nesta gaveta, e a contagem vai incluí-lo. Avisa, não segura. -->
          <NuxtAlert
            v-if="pendingCashRefunds.length"
            color="warning"
            variant="subtle"
            icon="i-lucide-hand-coins"
            :title="cashRefundClosingNotice"
            description="Esse dinheiro ainda é do cliente e está na gaveta. Dá para fechar o caixa assim mesmo."
            orientation="vertical"
            :actions="alertActions('warning', [{ label: 'Ver devoluções', onClick: openCashRefundsFromClosing }])"
            data-close-shift-cash-refunds
          />
          <NuxtAlert
            v-if="pendingCardMachineRefunds.length"
            color="warning"
            variant="subtle"
            icon="i-lucide-credit-card"
            :title="cardMachineClosingNotice"
            description="O cliente só recebe o dinheiro de volta depois do estorno. Dá para fechar o caixa assim mesmo."
            orientation="vertical"
            :actions="alertActions('warning', [{ label: 'Ver estornos', onClick: openCardMachineFromClosing }])"
            data-close-shift-card-machine
          />
          <!-- Venda sem conexão a conferir: SEGURA o fechamento até o gerente
               autorizar. A lista é o que ele confere: item, cobrado, catálogo
               daquela hora e quem cobrou. -->
          <!-- O2: o próprio fechamento com autorização do gerente, abaixo -->
          <NuxtAlert
            v-if="offlineReviewSales.length"
            color="warning"
            variant="subtle"
            icon="i-lucide-scale"
            :title="offlineReviewNotice"
            orientation="vertical"
            data-close-shift-offline-review
          >
            <template #description>
              <p>O preço cobrado não bate com o catálogo daquela hora. O caixa fecha com a autorização do gerente.</p>
              <ul class="mt-2 grid gap-1">
                <li
                  v-for="(sale, index) in offlineReviewSales"
                  :key="`${sale.order_ref}-${index}`"
                  class="tabular-nums"
                  data-close-shift-offline-review-line
                >
                  {{ offlineReviewLine(sale) }}
                </li>
              </ul>
            </template>
          </NuxtAlert>
          <!-- Nasce focado: abrir o diálogo já foi a decisão, contar é o próximo gesto. -->
          <NuxtFormField label="Valor contado" :error="closingError || undefined">
            <NuxtInput
              ref="closingAmountField"
              v-model="closingAmount"
              size="xl"
              class="w-full"
              inputmode="decimal"
              placeholder="0,00"
              :ui="{ base: 'text-right tabular-nums' }"
              :aria-invalid="closingError ? 'true' : undefined"
            />
          </NuxtFormField>
          <NuxtButton
            v-if="!closingCounter"
            class="justify-self-start"
            color="neutral"
            variant="ghost"
            icon="i-lucide-calculator"
            label="Contar por cédulas e moedas"
            @click="closingCounter = true"
          />
          <PosDenominationCounter
            v-if="closingCounter"
            :denominations="DRAWER_DENOMINATIONS"
            :disabled="busy"
            @total-q="closingAmount = formatAmountInput($event)"
          />
          <PosNoncashCount v-model="closingNoncash" :disabled="busy" />
          <NuxtFormField label="Observações">
            <NuxtTextarea v-model="closingNotes" class="w-full" :rows="2" placeholder="Conferência, divergências" />
          </NuxtFormField>
        </div>
      </template>
      <template #footer>
        <!-- Só arma com um valor legível — vazio virava "0" calado, e o
             turno fechava com uma contagem que ninguém fez. ⚠️ Este botão NÃO
             fecha: ele arma a confirmação. O tile lá fora já se chama "Fechar
             caixa" (porta com nome do destino); repetir o verbo do ato aqui
             ensinava a apertar no automático. -->
        <div class="grid w-full gap-3">
          <PosCashFailureNotice
            :failure="cashFailure"
            gesture="close_shift"
            :action-label="cashFailureActionLabel(cashFailure)"
            :action-icon="cashFailureActionIcon(cashFailure)"
            :busy="busy"
            @action="resolveCloseFailure"
            @dismiss="dismissCashFailure"
          />
          <NuxtButton
            v-if="!confirmingClose"
            size="xl"
            block
            color="error"
            label="Conferir e fechar"
            :disabled="busy || !canClose"
            @click="confirmingClose = true"
          />
          <div v-else class="grid w-full gap-2 rounded-md bg-error/10 p-3" data-close-shift-confirm>
            <!-- O eco do valor: a última leitura antes de a contagem virar
                 a única palavra do operador no livro. -->
            <p class="text-sm font-medium">
              Confirmar fechamento do caixa? Contado: R$ {{ closingEchoDisplay }}. Esta ação encerra o turno.
            </p>
            <div class="grid grid-cols-2 gap-2">
              <NuxtButton block color="neutral" variant="outline" label="Cancelar" :disabled="busy" @click="confirmingClose = false" />
              <!-- O degrau que PRATICA o ato é o único que o diz. -->
              <NuxtButton block color="error" label="Fechar o caixa" :disabled="busy" :loading="busy" @click="confirmClose()" />
            </div>
          </div>
        </div>
      </template>
    </NuxtModal>

    <OperatorManagerAuth
      v-model:open="managerAuthOpen"
      :action="managerAuthAction"
      :amount-q="managerAuthAmountQ"
      :detail="managerAuthDetail"
      :operator-name="activeOperator?.name || ''"
      :managers="pos?.managers || []"
      :busy="busy"
      :error="managerChallenge?.code === 'manager_approval_invalid' ? managerChallenge.message : ''"
      @authorize="onManagerAuthorize"
      @authorize-badge="onManagerBadge"
    >
      <!-- Fechar com venda a conferir: o gerente assina o fechamento E as vendas
           que o catálogo não explica. O diálogo dizia só "Há venda sem conexão a
           conferir", e ele assinava sem ver o valor contado nem o que foi cobrado
           (P1-6). -->
      <template v-if="managerIntent.action === 'close_shift'" #context>
        <div class="grid gap-2" data-close-shift-manager-context>
          <p class="text-base font-semibold text-highlighted">
            Fechar o caixa com <span class="tabular-nums">{{ closingManagerAmount }}</span> contados
          </p>
          <ul v-if="offlineReviewSales.length" class="grid gap-1 text-sm text-muted-foreground">
            <li
              v-for="(sale, index) in offlineReviewSales"
              :key="`${sale.order_ref}-${index}`"
              class="tabular-nums"
              data-close-shift-manager-review-line
            >
              {{ offlineReviewLine(sale) }}
            </li>
          </ul>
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
  </main>
</template>
