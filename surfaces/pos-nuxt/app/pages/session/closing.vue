<script setup lang="ts">
// FECHAMENTO DO DIA na antesala (WP-ADM-2): a contagem cega de sobras/perdas
// sai do Admin/Unfold para o ritual de fim de dia do PDV, ao lado do fechar
// caixa. Mesma projection e mesmo service da retaguarda (GET/POST
// /api/v1/backstage/closing/), gate `backstage.perform_closing` (Gerente).
// Rótulo visível de sobra aproveitável = "Ontem".
//
// ⚠️ A TELA TEM DOIS MOMENTOS, e a ordem é a regra:
//
//   ANTES da contagem — só o que se conta e o que IMPEDE fechar.
//   DEPOIS de registrada — o quadro do dia inteiro.
//
// A tela nasceu em paridade com o Admin e mostrava "Produção do dia"
// (planejado/feito/perda por SKU) e "Discrepâncias" (disponível por SKU) ACIMA
// dos campos de contagem. Isso é o gabarito em cima da prova: feito menos
// vendido é a resposta que o operador deveria descobrir contando. Uma contagem
// com o número na tela não é cega, é confirmação — e o fechamento às cegas
// existe justamente para pegar o que a conta não pega.
//
// Produção pendente é a exceção parcial, porque é BLOQUEIO: ordem aberta tem
// que ser resolvida antes de encerrar. Antes da contagem ela aparece como
// aviso e contagem de ordens, sem SKU e sem quantidade; a tabela inteira volta
// depois.
//
// ⚠️ SÓ SE CONTA O QUE A CASA PRODUZ (decisão do dono, 25/09/2026). A lista
// vem filtrada do servidor (ficha ativa); revenda não entra, porque não vence
// de um dia para o outro e o estoque dela anda pela venda e pelo recebimento.
//
// A contagem é um corredor: ordem do NOME (é o que está na etiqueta), Enter
// leva ao próximo campo, o progresso diz quanto falta, e o gesto de cada passo
// fica fora da rolagem — contar trinta itens não pode terminar numa rolagem à
// procura do botão. Fase 2 (onda do PDV): no celular o gesto é a ação na base do kit
// (`OperatorActionBar`, em fluxo, irmã da região que rola); na mesa ele sobe para o
// cabeçalho, que não rola. As confirmações são o diálogo da casa (`useConfirm`).
import type { OperatorActionBarAction } from "../../../../operator-kit/app/presentation/actionBar";
import { WRAP_TEXT } from "../../../../operator-kit/app/presentation/wrapText";
import {
  allQuantitiesFilled,
  buildQuantitiesPayload,
  closingBadge,
  closingCountOrder,
  closingCountSummary,
  closingDayChoices,
  closingDayNotice,
  closingDayQuestionLine,
  closingDayShort,
  closingOtherDrawerNotice,
  closingReviewLabel,
  closingSteps,
  countedItems,
  firstUnfilledItemName,
  pendingStatusDisplay,
  piecesLabel,
  sanitizeQtyInput,
  shiftReviewHeading,
  countCorrectionView,
  noncashCorrectionView,
  noncashCountFromReview,
  noncashReviewLine,
} from "~/presentation/closing";
import { oldestPendingDate, orderUrl, productionGridUrl, productionWorkOrderUrl } from "~/presentation/crossAppLinks";
import type { ClosingDayOption, ClosingItemProjection, ClosingPendingProduction, ClosingShiftCashReview } from "~/types/closing";
import {
  DRAWER_DENOMINATIONS,
  closeShiftDevicesWarning,
  emptyNoncashCount,
  formatAmountInput,
  noncashCountBody,
  noncashCountError,
  offlineReviewClosingNotice,
  offlineReviewLine,
  shiftOpenedLine,
} from "~/presentation/cash";
import {
  cashFailureActionIcon,
  cashFailureActionLabel,
  type ManagerApproval,
} from "~/composables/usePosCashSession";
import { toast } from "vue-sonner";

useHead({ title: "Fim do dia" });
// O dia escolhido (#6091) mora no endereço, e a página renasce a cada dia: contagem,
// rascunho e passo são de um dia só, e recarregar não perde a escolha.
definePageMeta({ key: (route) => `closing:${String(route.query.day ?? "")}` });
const chosenDay = String(useRoute().query.day ?? "");

const action = usePosAction();
const runtimeConfig = useRuntimeConfig();
// Celular (abaixo de `md`): o kit desce o `#actions` para uma linha própria. No
// corredor a única ação dali é o "Sair" (o gesto do passo está na base), e uma linha
// inteira para um botão empurrava a contagem para baixo: o "Sair" sobe para a linha
// do título (`#phone-actions`) e o `#actions` não é declarado.
const { belowMd: phoneHeader } = useScreen();
const productionUrl = computed(() => String(runtimeConfig.public.productionUrl || ""));
// O pedido no Gestor, para quem quer ver antes de assinar (#2684).
const ordersUrl = computed(() => String(runtimeConfig.public.ordersUrl || ""));
// Sair do PDV para a Produção é troca de APP: instalado, o destino tem janela
// própria. Quem decide `target`/`rel` é o kit, nunca um `_blank` na mão.
const { attrsFor } = useOperatorAppLink();
// UMA ordem: a tabela mostra o `ref`, e o link leva ATÉ ele (data + busca).
function workOrderHref(row: ClosingPendingProduction): string {
  return productionWorkOrderUrl(productionUrl.value, row);
}

// A projection do PDV entra só pelo `can_audit_cash`: o próximo passo do fim
// de dia (o relatório) é porta que bate na cara de quem não audita, e a tela
// não oferece porta que vai bater.
const { pos, actions, refresh: refreshPos } = await usePosTerminal();
const canAuditCash = computed(() => pos.value?.cash_runtime?.can_audit_cash === true);

const {
  closing,
  pending,
  accessDenied,
  refresh,
  submitting,
  submit,
  productionBlock,
  resolvingNotPickedUp,
  resolveNotPickedUp,
  readyChallenge,
  releaseChallenge,
  answering,
  answerEpisode,
  correctingCount,
  countChallenge,
  countCorrectionError,
  correctCount,
} = await useDayClosing({ action, day: chosenDay });

// Qual dia fechar: só pergunta quando um dia que abriu ficou sem fechamento. A
// pergunta é da primeira leitura: a tela que atravessa a meia-noite não a abre sozinha.
const dayOptions = computed(() => closing.value?.days_to_close ?? []);
const firstOptions = ref<ClosingDayOption[] | null>(null);
watch(closing, (loaded) => { firstOptions.value ??= loaded ? (loaded.days_to_close ?? []) : null; }, { immediate: true });
const choosingDay = computed(() => !chosenDay && (firstOptions.value?.length ?? 0) > 1);
// Hoje de verdade, em ISO: a tela pode estar num dia que passou.
const realToday = computed(() => dayOptions.value.at(-1)?.date ?? closing.value?.today ?? "");
// O dia mexe só no caixa que abriu nele: o de outro dia não se conta nem se fecha aqui.
// Compara a data ISO inteira ("28/12" existe todo ano).
const otherDrawerDay = computed(() => {
  const runtime = pos.value?.cash_runtime;
  const day = runtime?.has_open_shift && closing.value ? (runtime.opened_at ?? "").slice(0, 10) : "";
  return day === closing.value?.today ? "" : day;
});
const dayNotice = computed(() => {
  const closed = Boolean(closing.value?.already_closed);
  if (reviewing.value && !justClosedDay.value) return "";
  const day = closingDayNotice(dayOptions.value, closing.value?.today ?? "", closed);
  return [day, closed ? "" : closingOtherDrawerNotice(otherDrawerDay.value, realToday.value)].filter(Boolean).join(" ");
});
// O dono lê a conferência do último dia fechado nesta mesma tela; só ele recebe o dia.
const reviewDay = computed(() => closing.value?.last_closed_day ?? "");
const reviewing = computed(() => chosenDay !== "" && chosenDay === reviewDay.value);
// "Voltar" leva à tela de onde o dono veio: a escolha do dia, hoje ou outro dia a fechar.
const cameFrom = String(useRoute().query.from ?? "");
const reviewLink = computed(() => {
  const path = "/session/closing";
  if (reviewing.value) {
    const back = dayOptions.value.some(({ date }) => date === cameFrom) ? cameFrom : "";
    const toToday = back ? back === realToday.value : dayOptions.value.length < 2;
    return { icon: "i-lucide-arrow-left", label: toToday ? "Voltar para hoje" : "Voltar", to: back ? { path, query: { day: back } } : path };
  }
  if (!reviewDay.value || reviewDay.value === closing.value?.today) return null;
  const query = { day: reviewDay.value, ...(chosenDay && { from: chosenDay }) };
  return { icon: "i-lucide-search-check", label: closingReviewLabel(reviewDay.value, realToday.value), to: { path, query } };
});
// O dia que passou não é "hoje": os textos da tela dizem de que dia falam.
const pastDay = computed(() => chosenDay !== "" && chosenDay !== dayOptions.value.at(-1)?.date);
// Endereço guardado de um dia que não se fecha mais: a tela volta à de hoje.
if (chosenDay && closing.value && !reviewing.value && !dayOptions.value.some((option) => option.date === chosenDay)) {
  await navigateTo("/session/closing", { replace: true });
}

const dayProduction = computed(() => closing.value?.production_lines ?? []);

// A grade da Produção no dia do bloqueio mais VELHO. A grade abre em hoje por
// padrão e ordem atrasada é de ontem: sem a data, "Abrir a Produção" entregaria
// uma grade sem nada para resolver.
const productionGrid = computed(() =>
  productionGridUrl(
    productionUrl.value,
    oldestPendingDate(closing.value?.pending_production ?? []),
  ),
);

// A ordem da tela (pelo nome) é a ordem de TUDO: da lista, do Enter e da dica
// que acusa o item que falta — a dica na ordem do servidor apontava um item
// lá embaixo enquanto o de cima estava vazio.
const countItems = computed(() => closingCountOrder(closing.value?.items ?? []));

// O que já foi contado sobrevive ao "Sair" (beta 05/11, PDV-04): o botão promete
// "o que já foi contado fica na tela até você voltar", e o estado local da página
// morria ao desmontar. Mora no estado do app (`useState`), por dia e por balcão,
// e só se limpa quando o passo é selado.
const closingStateKey = `pos-closing:${closing.value?.today || ""}:${pos.value?.terminal_ref || ""}`;
const closingState = (name: string) => `${closingStateKey}:${name}`;

// Contagem cega: um input por SKU, começa VAZIO (contar de verdade, não
// aceitar default). O CTA só arma quando toda linha tem um número.
const quantities = useState<Record<string, string>>(closingState("quantities"), () => ({})).value;
// O insumo da casa vencido fora da vitrine (massa, creme): conta-se à parte, porque é em
// grama e o SKU pode estar também na vitrine. A regra do campo é a mesma.
const expiredMaterials = computed<ClosingItemProjection[]>(() =>
  closingCountOrder((closing.value?.expired_materials ?? []).map((row) => ({ ...row, classification: "expired" }))),
);
const expiredUnit = computed(() => new Map((closing.value?.expired_materials ?? []).map((row) => [row.sku, row.unit])));
const expiredOutcome = computed(() => new Map((closing.value?.expired_materials ?? []).map((row) => [row.sku, row.outcome])));
const expiredQuantities = useState<Record<string, string>>(closingState("expired"), () => ({})).value;
// Recarregar a página também não apaga a contagem (#6319): fica no dispositivo até o dia fechar.
useClosingCountDraft({
  day: computed(() => closing.value?.today ?? ""),
  closed: computed(() => Boolean(closing.value?.already_closed)),
  terminalRef: pos.value?.terminal_ref || "",
  quantities,
  expired: expiredQuantities,
});
const canSubmit = computed(() => {
  if (!closing.value || closing.value.already_closed) return false;
  const groups = [[countItems.value, quantities], [expiredMaterials.value, expiredQuantities]] as const;
  // Sem nada a contar (vendeu tudo, feriado), o dia fecha do mesmo jeito.
  return groups.every(([items, inputs]) => !items.length || allQuantitiesFilled(items, inputs));
});
function clearCounts() {
  for (const inputs of [quantities, expiredQuantities]) for (const key of Object.keys(inputs)) inputs[key] = "";
}
// A dica acusa O ITEM que falta, não "todos": um "1,5" colado deixava a tela
// aparentemente preenchida e a dica mandava procurar sem dizer onde.
const unfilledItemName = computed(
  () => firstUnfilledItemName(countItems.value, quantities) || firstUnfilledItemName(expiredMaterials.value, expiredQuantities),
);

// O sinal negativo permanece visível para ser corrigido, nunca vira positivo.
function setQuantity(sku: string, raw: string) {
  quantities[sku] = sanitizeQtyInput(raw);
}

const countedTotal = computed(
  () => countedItems(countItems.value, quantities) + countedItems(expiredMaterials.value, expiredQuantities),
);
const countTotal = computed(() => countItems.value.length + expiredMaterials.value.length);
const nothingLine = computed(() => {
  if (!closing.value?.already_closed) return "Nada a contar: não há item da casa na vitrine nem insumo vencido. Siga para fechar o dia.";
  return closing.value.nothing_to_count ? "O dia fechou sem nada a contar." : "Nada produzido na casa em estoque para contar.";
});

// Enter leva ao PRÓXIMO campo; no último, ao gesto de revisar. Contar é
// olhar a vitrine e digitar — a mão não deveria ir ao mouse entre um e outro.
// O gesto mora em dois lugares (cabeçalho na mesa, base no celular) e o CSS mostra
// um só: o foco vai para o que está na tela.
const countList = useTemplateRef<HTMLElement>("countList");
function focusNextCount(index: number) {
  const inputs = countList.value?.querySelectorAll<HTMLInputElement>("input[data-count-input]") ?? [];
  const next = inputs[index + 1];
  if (next) {
    next.focus();
    next.select();
    return;
  }
  const targets = [
    ...document.querySelectorAll<HTMLElement>("[data-closing-review], [data-closing-bar] [data-operator-action-bar-action]"),
  ];
  (targets.find((el) => el.offsetParent !== null) ?? targets[0])?.focus();
}

// Fim de dia encadeado: registrado o fechamento, a tela oferece o próximo
// passo em vez de voltar sozinha ao começo do corredor. Os caminhos de volta
// são links (`to`): sem espera para declarar.
const justClosedDay = ref(false);
const confirm = useConfirm();

// ── O corredor da v4 (`fim-do-dia.jpg`): 1 Fechar caixa · 2 Contar a vitrine · 3 Fechar
// o dia. O passo 1 é a contagem cega da gaveta DENTRO do corredor, com o mesmo
// contador por cédula da Sessão de caixa (`PosDenominationCounter`, desenho do
// corredor) e o mesmo fechamento de turno (`closeCashShift`). Os passos 2 e 3:
// contar a vitrine, revisar o resumo (em peças, nunca em reais) e selar.
const cashOpen = computed<boolean | null>(() => {
  const runtime = pos.value?.cash_runtime;
  return runtime ? Boolean(runtime.has_open_shift && !otherDrawerDay.value) : null;
});
const savedStep = useState<"cash" | "count" | "day">(closingState("step"), () => (cashOpen.value ? "cash" : "count"));
// O passo do caixa só existe com o caixa aberto. Fechado por outro caminho (a Sessão de
// caixa, outro dispositivo, a resposta que não chegou), o corredor segue para a contagem
// em vez de ficar sem nenhum passo na tela.
const step = computed({
  get: () => (savedStep.value === "cash" && !cashOpen.value ? "count" : savedStep.value),
  set: (next) => { savedStep.value = next; },
});

// PASSO 1: a contagem cega da gaveta. Nada de esperado, nem antes nem depois (o
// veredito da conferência fica com o gerente: decisão do dono). O selo ecoa o número.
// A falha do fechamento mora no passo, junto da contagem (`cashFailure`, WP-E6):
// o `closeCashShift` não abre toast para ela, e sem o aviso aqui o caixa não
// fechava e a tela ficava muda (#2726).
const {
  busy: cashBusy,
  closeCashShift,
  closePendencies,
  cashFailure,
  dismissCashFailure,
  managerChallenge,
  offlineReviewSales,
  offlineSales,
} = usePosCashSession({ pos, actions, refresh: refreshPos, action });
// A comanda pendente abre no PDV pela query `?tab=<ref>`; o fim do dia sai da frente.
function openClosePendency(ref: string) {
  void navigateTo({ path: "/", query: { tab: ref } });
}
const drawerMode = useState<"denominations" | "total">(closingState("drawer-mode"), () => "denominations");
// O contador guarda as cédulas no mesmo estado do app, por modo.
const drawerCounterKey = computed(() => closingState(`drawer:${drawerMode.value}`));
const drawerQ = ref(0);
const drawerFilled = ref(0);
const drawerTotal = ref(0);
const drawerNote = ref("");
const drawerNoteOpen = ref(false);
// O cartão e o Pix da venda mista, às cegas como a gaveta (#5257).
const drawerNoncash = ref(emptyNoncashCount());
const drawerNoncashError = computed(() => noncashCountError(drawerNoncash.value));
const denominations = DRAWER_DENOMINATIONS;
const drawerDisplay = computed(() => `R$ ${formatAmountInput(drawerQ.value).replace(/\B(?=(\d{3})+(?!\d))/g, ".")}`);
const drawerMissing = computed(() => Math.max(0, drawerTotal.value - drawerFilled.value));
const drawerShift = computed(() => {
  const runtime = pos.value?.cash_runtime;
  return shiftOpenedLine({
    terminalLabel: runtime?.terminal_label || pos.value?.terminal_label || "",
    openedAt: runtime?.opened_at,
    openedBy: runtime?.opened_by_username,
  });
});
const drawerModes = [
  { label: "Por cédula", value: "denominations" },
  { label: "Só o total", value: "total" },
];
watch(drawerMode, () => {
  drawerQ.value = 0;
});
function clearDrawerState() {
  clearNuxtState([closingState("drawer:denominations"), closingState("drawer:total"), closingState("drawer-mode")].flatMap(
    (key) => [key, `${key}:counts`, `${key}:total`, `${key}:touched`],
  ));
}
// O selo ecoa o número antes de fechar: é a última leitura antes de ele virar a única
// palavra do operador no livro.
// A recusa da fila sem conexão e o desafio do gerente têm a MESMA contagem: o
// reenvio da assinatura não pode pedir para contar de novo (#2952, #2953).
const closeAuthOpen = ref(false);
const closeAuthError = computed(() =>
  managerChallenge.value?.code === "manager_approval_invalid" ? managerChallenge.value.message : "",
);
watch(managerChallenge, (challenge) => { if (challenge) closeAuthOpen.value = true; });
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
  void confirmDrawer();
}
async function closeDrawer(managerApproval: ManagerApproval | null = null): Promise<boolean> {
  // Valor ilegível no cartão ou no Pix não sai por nenhum caminho (barra, nova tentativa, gerente).
  if (drawerNoncashError.value) return false;
  const counted = drawerDisplay.value;
  const closed = await closeCashShift({
    amount: formatAmountInput(drawerQ.value),
    notes: drawerNote.value.trim(),
    managerApproval,
    noncash: drawerNoncash.value,
  });
  if (closed) {
    drawerNoncash.value = emptyNoncashCount();
    // A confirmação do que aconteceu (beta 05/11, PDV-20): o passo mudar não diz.
    toast.success(`Caixa fechado com ${counted} contados.`);
    clearDrawerState();
    step.value = "count";
    managerChallenge.value = null;
    closeAuthOpen.value = false;
  }
  return closed;
}
async function authorizeClose(approval: ManagerApproval) {
  closeAuthOpen.value = false;
  await closeDrawer(approval);
}
async function confirmDrawer() {
  // Gaveta vazia é legítima (o dinheiro já saiu numa sangria), mas "nada contado" e
  // "confirmei sem contar" têm a mesma cara: o zero pede a pergunta com o nome dele,
  // em vez de passar pelo mesmo "Fechar o caixa com R$ 0,00 contados?" de sempre.
  const empty = drawerQ.value === 0;
  const ok = await confirm({
    tone: "primary",
    title: empty ? "Confirmar gaveta vazia?" : `Fechar o caixa com ${drawerDisplay.value} contados?`,
    description: empty
      ? "Nenhum valor foi contado: o turno encerra com R$ 0,00 na gaveta. Se ainda há dinheiro nela, volte e conte."
      : ["O turno encerra aqui. A contagem fica registrada no turno; a conferência é da retaguarda.", closeShiftDevicesWarning(pos.value?.cash_runtime)].filter(Boolean).join(" "),
    confirmLabel: empty ? "Fechar com a gaveta vazia" : "Fechar o caixa",
    cancelLabel: "Voltar à contagem",
  });
  if (!ok) return;
  await closeDrawer();
}
const steps = computed(() =>
  closingSteps({
    cashOpen: cashOpen.value,
    counted: countedTotal.value,
    total: countTotal.value,
    step: step.value,
    dayClosed: Boolean(closing.value?.already_closed),
  }),
);
// Os passos no stepper do kit: o rótulo, o estado em palavras e o feito.
const stepperItems = computed(() =>
  steps.value.map((item) => ({ title: item.label, description: item.detail, done: item.state === "done" })),
);
const stepperIndex = computed(() => Math.max(0, steps.value.findIndex((item) => item.key === step.value)));
// A régua de etapas é o stepper do kit: em 375 px as três etapas cabem (só o número) e
// a etapa atual se diz por extenso logo abaixo, sem rolar a régua (#3352).
const summary = computed(() => closingCountSummary(countItems.value, quantities));
// "Maior sobra: Baguette (8) · Ver tudo" (v4 passo 3): sai das contagens, em peças.
const biggestLeftover = computed(() => {
  let best: { name: string; qty: number } | null = null;
  for (const item of countItems.value) {
    const qty = Number.parseInt(String(quantities[item.sku] ?? ""), 10);
    if (Number.isFinite(qty) && qty > 0 && (!best || qty > best.qty)) best = { name: item.name, qty };
  }
  return best;
});
const hourlyShape = computed(() => closing.value?.hourly_shape ?? null);
// Os turnos fechados hoje e o que o livro de cada um mostra (WP-E11).
const cashReview = computed(() => closing.value?.cash_review ?? []);

// Corrigir a contagem de um caixa fechado (DEV-2026-1259): o valor recontado (nunca a
// diferença, que a gerência não vê), o motivo e o PIN de um gerente. O Core grava a
// correção apontando para a contagem; o veredito se refaz para quem audita.
const countShift = ref<ClosingShiftCashReview | null>(null);
// O mesmo gesto corrige a gaveta ou o cartão e o Pix (#5278): o que muda é o campo.
const countKind = ref<"drawer" | "noncash">("drawer");
const countNoncash = ref(emptyNoncashCount());
const countOpen = ref(false);
const countRaw = ref("");
const countReason = ref("");
const countAuthOpen = ref(false);
// A marca mora no DialogContent (prop oficial `content`), como no `OperatorManagerAuth`.
const countDialogContent = { "data-closing-count-correction": "" } as Record<string, string>;
const countView = computed(() => countKind.value === "noncash"
  ? noncashCorrectionView({
    rows: countShift.value?.noncash ?? [],
    count: countNoncash.value,
    reason: countReason.value,
  })
  : countCorrectionView({
    countedQ: countShift.value?.counted_q,
    raw: countRaw.value,
    reason: countReason.value,
  }));
const countAuthError = computed(() =>
  countChallenge.value?.code === "manager_approval_invalid" ? countChallenge.value.message : "",
);
watch(countChallenge, (challenge) => { if (challenge) countAuthOpen.value = true; });
function openCountCorrection(review: ClosingShiftCashReview, kind: "drawer" | "noncash" = "drawer") {
  countShift.value = review;
  countKind.value = kind;
  countNoncash.value = noncashCountFromReview(review.noncash ?? []);
  countRaw.value = "";
  countReason.value = "";
  countCorrectionError.value = "";
  // Um PIN recusado antes não contamina a correção nova.
  countChallenge.value = null;
  countOpen.value = true;
}
function askCountCorrection() {
  if (!countView.value.ready) return;
  countCorrectionError.value = "";
  countChallenge.value = null;
  countOpen.value = false;
  countAuthOpen.value = true;
}
async function authorizeCountCorrection(approval: { username?: string; pin?: string; badge?: string }) {
  const review = countShift.value;
  if (!review) return;
  countAuthOpen.value = false;
  const done = await correctCount({
    shift_id: review.shift_id,
    ...(countKind.value === "noncash"
      ? { noncash_count: noncashCountBody(countNoncash.value) }
      : { counted: countRaw.value.trim() }),
    reason: countReason.value.trim(),
    manager_approval: approval,
  });
  // A recusa do gesto (alguém corrigiu antes, motivo) volta ao diálogo com a frase do servidor.
  if (!done && !countChallenge.value) countOpen.value = true;
  if (done) countShift.value = null;
}
// Entrou item enquanto a tela estava no resumo: volta à contagem, onde ele aparece.
function backToCountIfNeeded() {
  if (closing.value && !closing.value.already_closed && !canSubmit.value) step.value = "count";
}
function goToReview() {
  if (!canSubmit.value) return;
  step.value = "day";
}
// O caixa ainda aberto volta ao passo 1 do próprio corredor (a mesma contagem cega).
function goToCloseCash() {
  step.value = "cash";
}

// "Explicar o dia estranho": uma escolha por episódio, mais o detalhe se quiser.
const episodeChoice = reactive<Record<number, string>>({});
const episodeNote = reactive<Record<number, string>>({});
async function sendEpisode(episodeId: number, kindRef: string) {
  episodeChoice[episodeId] = kindRef;
  await answerEpisode(episodeId, kindRef, (episodeNote[episodeId] || "").trim());
}

const liveStatus = usePosLiveStatus();
// O selo do app no cabeçalho do corredor (a cor do PDV, como no rail).
const appColor = String(
  (runtimeConfig.public.operatorPwa as { identity?: { color?: string } } | undefined)?.identity?.color || "var(--primary)",
);

// ── Produção aberta IMPEDE selar o dia (decisão do dono, 05/11/2026) ──────────
// O aviso dizia "conclua ou estorne antes de encerrar" e o selo passava assim mesmo
// (beta 05/11, PDV-06). Agora quem fecha resolve na Produção (concluir ou cancelar
// as ordens, um toque daqui) ou libera aqui mesmo: o porquê, e um gerente da lista
// com o PIN. O servidor recusa sem isso e grava quem, quando e por quê.
const pendingCount = computed(() => closing.value?.pending_production?.length ?? 0);
const pendingProductionLine = computed(() =>
  pendingCount.value === 1
    ? "Uma ordem de produção segue aberta."
    : `${pendingCount.value} ordens de produção seguem abertas.`,
);
// O que o gerente assina: a produção aberta E o selo do dia, que não reabre. A
// liberação vai direto ao fechamento, sem o "Fechar o dia?" do caminho comum; a
// consequência tem de estar escrita onde o PIN é digitado.
const releaseAuthDetail = computed(() => {
  const day = closing.value?.today_display || "";
  return `${pendingProductionLine.value} ${day ? `O dia ${day} fecha` : "O dia fecha"} e não reabre.`;
});
const managers = computed(() => pos.value?.managers ?? []);
const releaseOpen = ref(false);
// A marca mora no DialogContent (prop oficial `content`), como no `OperatorManagerAuth`.
const releaseDialogContent = { "data-closing-release": "" } as Record<string, string>;
const releaseReason = ref("");
const releaseAuthOpen = ref(false);
const releaseError = computed(() =>
  releaseChallenge.value?.code === "manager_approval_invalid" ? releaseChallenge.value.message : "",
);
// O servidor é quem sabe: se ele recusou por produção aberta que a tela não via
// (alguém abriu uma ordem agora), a liberação sobe do mesmo jeito.
watch(productionBlock, (message) => {
  if (message) releaseOpen.value = true;
});
watch(releaseChallenge, (challenge) => {
  if (challenge) releaseAuthOpen.value = true;
});
function askRelease() {
  if (!releaseReason.value.trim()) return;
  releaseOpen.value = false;
  releaseAuthOpen.value = true;
}
async function authorizeRelease(approval: { username?: string; pin?: string; badge?: string }) {
  if (!closing.value) return;
  releaseAuthOpen.value = false;
  const done = await submit(buildQuantitiesPayload(closing.value.items, quantities), {
    reason: releaseReason.value.trim(),
    manager_approval: approval,
  }, buildQuantitiesPayload(expiredMaterials.value, expiredQuantities));
  if (done) {
    clearCounts();
    releaseReason.value = "";
    justClosedDay.value = true;
  } else {
    backToCountIfNeeded();
  }
}

// ── Pedidos abertos: o fechamento AVISA e não trava (#2684, #3169) ──────────
// Decisão da coordenação em 22/11/2026, reversível (substitui o padrão da resposta 5
// do mapa do "Não retirado", de 17/11). Os prontos não retirados aparecem no topo
// com "Encerrar todos como não retirado", um atalho opcional assinado por um
// gerente; cada um também se resolve sozinho no Gestor. Os que não ficaram prontos
// aparecem com o caminho de cada um. Fechar o dia não depende de nenhum: o que
// ficar aberto aparece de novo no Gestor no dia seguinte.
const readyOrders = computed(() => closing.value?.pending_ready_orders ?? []);
// Dois blocos, cada frase contando só o que está embaixo dela (coordenação, 23/11): o
// atalho "Encerrar todos" fica com os que passaram do prazo, e os que ainda esperam a
// retirada (no prazo, ou com o Dono) vão para um bloco próprio, sem atalho.
const readyToResolve = computed(() => readyOrders.value.filter((row) => row.state === "resolve"));
const readyWaiting = computed(() => readyOrders.value.filter((row) => row.state !== "resolve"));
const readyLine = computed(() =>
  readyToResolve.value.length === 1
    ? "Um pedido pronto passou do prazo e não foi retirado."
    : `${readyToResolve.value.length} pedidos prontos passaram do prazo e não foram retirados.`,
);
const readyWaitingLine = computed(() =>
  readyWaiting.value.length === 1
    ? "Um pedido pronto ainda espera a retirada. Ele não impede fechar o dia."
    : `${readyWaiting.value.length} pedidos prontos ainda esperam a retirada. Nenhum impede fechar o dia.`,
);
const readyGroups = computed(() => [
  ...(readyToResolve.value.length ? [{ key: "resolve" as const, rows: readyToResolve.value }] : []),
  ...(readyWaiting.value.length ? [{ key: "waiting" as const, rows: readyWaiting.value }] : []),
]);
const READY_STATE_LABEL = { resolve: "Vira não retirado", in_time: "Ainda no prazo", owner: "Fica com o Dono" } as const;
function gestorOrderHref(ref: string): string {
  return ordersUrl.value ? orderUrl(ordersUrl.value, ref) : "";
}
function readyRelease(approval: { username?: string; pin?: string; badge?: string }) {
  if (!readyToResolve.value.length) return null;
  return {
    orders: readyToResolve.value.map((row) => ({ ref: row.ref, revision: row.revision })),
    manager_approval: approval,
  };
}
const readyAuthOpen = ref(false);
const readyAuthDetail = computed(() => {
  const them = readyToResolve.value.length === 1 ? "Ele é encerrado" : "Eles são encerrados";
  return `${readyLine.value} ${them} como não retirado, com o dinheiro como mostra a lista. O dia segue aberto.`;
});
const readyAuthError = computed(() => readyChallenge.value?.message ?? "");
watch(readyChallenge, (challenge) => {
  if (challenge) readyAuthOpen.value = true;
});
async function authorizeReady(approval: { username?: string; pin?: string; badge?: string }) {
  const release = readyRelease(approval);
  readyAuthOpen.value = false;
  if (release) await resolveNotPickedUp(release);
}

const openOrders = computed(() => closing.value?.pending_open_orders ?? []);
const openLine = computed(() =>
  openOrders.value.length === 1
    ? "Um pedido segue aberto e aparece de novo no Gestor amanhã."
    : `${openOrders.value.length} pedidos seguem abertos e aparecem de novo no Gestor amanhã.`,
);

// O selo irreversível: a confirmação diz a consequência antes do toque.
async function confirmSubmit() {
  if (!closing.value || !canSubmit.value) return;
  if (closing.value.has_pending_production) {
    releaseOpen.value = true;
    return;
  }
  const day = closing.value.today_display;
  const ok = await confirm({
    title: `Fechar o dia ${day}?`,
    description: countTotal.value
      ? 'Sobras viram "Ontem" ou perda e a contagem é registrada. Não reabre: um fechamento por dia.'
      : "Fica registrado que não havia nada a contar. Não reabre: um fechamento por dia.",
    confirmLabel: `Fechar o dia ${day}`,
    cancelLabel: "Voltar ao resumo",
  });
  if (!ok || !closing.value) return;
  const done = await submit(
    buildQuantitiesPayload(closing.value.items, quantities),
    null,
    buildQuantitiesPayload(expiredMaterials.value, expiredQuantities),
  );
  if (done) {
    clearCounts();
    justClosedDay.value = true;
  } else {
    backToCountIfNeeded();
  }
}

// O gesto do passo, declarado como dados: a mesma ação na base do celular
// (`OperatorActionBar`) e no cabeçalho da mesa. `kind` dá a marca de cada passo.
type ClosingBar = { kind: "cash" | "count" | "day"; action: OperatorActionBarAction; secondary?: OperatorActionBarAction };
const bar = computed<ClosingBar | null>(() => {
  const current = closing.value;
  if (!current || accessDenied.value || choosingDay.value || current.already_closed) return null;
  if (step.value === "cash" && cashOpen.value) {
    return {
      kind: "cash",
      action: {
        label: `Contei ${drawerDisplay.value} · Confirmar`,
        // O curto que a ação declara (#3157): sem ele, no celular, o kit cai direto no ícone.
        shortLabel: "Confirmar",
        icon: "i-lucide-wallet",
        loading: cashBusy.value,
        disabled: cashBusy.value || Boolean(drawerNoncashError.value),
        onSelect: () => void confirmDrawer(),
      },
    };
  }
  if (step.value === "day") {
    return {
      kind: "day",
      action: {
        label: `Fechar o dia ${current.today_display}`,
        shortLabel: "Fechar o dia",
        icon: "i-lucide-lock",
        loading: submitting.value,
        disabled: !canSubmit.value || submitting.value,
        onSelect: () => void confirmSubmit(),
      },
      secondary: { label: "Vitrine", shortLabel: "Vitrine", icon: "i-lucide-arrow-left", onSelect: () => { step.value = "count"; } },
    };
  }
  const counted = countTotal.value
    ? `Contei ${piecesLabel(summary.value.keep + summary.value.loss + summary.value.mixed)}`
    : "Nada a contar";
  return {
    kind: "count",
    action: {
      label: `${counted} · Revisar e fechar o dia`,
      shortLabel: "Revisar e fechar",
      icon: "i-lucide-list-checks",
      disabled: !canSubmit.value || submitting.value,
      // A dica aponta o item, não "todos": procurar um campo vazio numa lista
      // aparentemente preenchida era a parte difícil.
      reason: unfilledItemName.value
        ? `Falta a contagem de ${unfilledItemName.value}.`
        : "Preencha a contagem de todos os itens para registrar.",
      onSelect: goToReview,
    },
  };
});
// A marca de teste e de foco de cada passo, no botão da mesa.
const BAR_MARK = { cash: "data-closing-cash-confirm", count: "data-closing-review", day: "data-closing-seal" } as const;
const barMark = computed(() => (bar.value ? { [BAR_MARK[bar.value.kind]]: "" } : {}));
const barReason = computed(() => {
  const action = bar.value?.action;
  return action?.disabled && action.reason ? action.reason : "";
});

// As tabelas do quadro do dia (depois da contagem), na tabela da suíte.
const NUM = { class: { th: "text-right", td: "text-right tabular-nums whitespace-nowrap" } };
const pendingColumns = [
  { id: "ref", header: "Ordem" },
  { accessorKey: "output_sku", header: "SKU" },
  { id: "status", header: "Status" },
  { accessorKey: "quantity", header: "Qtd", meta: NUM },
  { accessorKey: "target_date_display", header: "Alvo" },
];
const productionColumns = [
  { accessorKey: "name", header: "Produto" },
  { accessorKey: "planned", header: "Planejado", meta: NUM },
  { accessorKey: "finished", header: "Feito", meta: NUM },
  { accessorKey: "loss", header: "Perda", meta: NUM },
];
const preorderColumns = [
  { accessorKey: "date_display", header: "Data" },
  { accessorKey: "orders_count", header: "Pedidos", meta: NUM },
];
const discrepancyColumns = [
  { accessorKey: "sku", header: "SKU" },
  { accessorKey: "sold_qty", header: "Vendido", meta: NUM },
  { accessorKey: "available_qty", header: "Disponível", meta: NUM },
  { id: "deficit", header: "Déficit", meta: NUM },
];
</script>


<template>
  <main class="flex h-dvh flex-col bg-background text-foreground" data-closing-corridor>
    <!-- FIM DO DIA (v4, `fim-do-dia.jpg`): um corredor só, de quem fecha. Cabeçalho com
         o título, o ao vivo e o terminal; os três passos no topo; a CONFERÊNCIA cega no
         meio, numa região que rola; o gesto de cada passo fora da rolagem. -->
    <!-- O cabeçalho da suíte (o mesmo `OperatorPageHeader` das outras telas), no papel
         de corredor: sem campo de busca, sem Avisos, sem navegação; a saída é o "Sair".
         ⚠️ O kit não tem a variante `task` do cabeçalho: o corredor é o cabeçalho comum
         com `:inbox="false"` e a busca só no atalho. -->
    <OperatorPageHeader title="Fim do dia" :inbox="false">
      <!-- A busca da suíte só no Ctrl K (e na lupa do celular): no corredor não há campo
           de busca na tela, e o "/" não tira a pessoa da contagem. -->
      <template #search>
        <OperatorSuiteSearch variant="hotkey" placeholder="Buscar pedido, cliente, produto ou tela" />
      </template>
      <template #lead>
        <span class="grid size-8 shrink-0 place-items-center rounded-md text-white" :style="{ background: appColor }" aria-hidden="true">
          <Icon name="lucide:shopping-basket" class="size-4" />
        </span>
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
        <span v-if="pos" class="text-xs text-muted-foreground">{{ pos.terminal_label }}<template v-if="closing && !choosingDay"> · {{ closing.today_display }}</template></span>
      </template>
      <template #phone-actions>
        <NuxtButton
          color="neutral"
          variant="outline"
          icon="i-lucide-x"
          label="Sair"
          to="/session"
          aria-label="Sair do fim do dia e voltar ao Caixa"
          title="Sair: o que já foi contado fica na tela até você voltar"
          data-closing-exit
        />
      </template>
      <template v-if="!phoneHeader" #actions>
        <NuxtBadge
          v-if="closing?.operator_display"
          color="neutral"
          icon="i-lucide-user-round"
          :label="closing.operator_display"
          class="max-sm:hidden"
          data-closing-operator
        />
        <NuxtButton
          class="max-md:hidden"
          color="neutral"
          variant="outline"
          icon="i-lucide-x"
          label="Sair"
          to="/session"
          aria-label="Sair do fim do dia e voltar ao Caixa"
          title="Sair: o que já foi contado fica na tela até você voltar"
          data-closing-exit
        />
        <!-- Na mesa, o gesto do passo mora aqui, no cabeçalho que não rola (a ação na
             base do kit só existe abaixo de `lg`). -->
        <NuxtButton
          v-if="bar?.secondary"
          class="max-lg:hidden"
          color="neutral"
          variant="outline"
          :icon="bar.secondary.icon"
          :label="bar.secondary.label"
          @click="bar.secondary.onSelect?.($event)"
        />
        <NuxtButton
          v-if="bar"
          class="max-lg:hidden"
          color="primary"
          :icon="bar.action.icon"
          :label="bar.action.label"
          :loading="bar.action.loading"
          :disabled="bar.action.disabled"
          v-bind="barMark"
          @click="bar.action.onSelect?.($event)"
        />
      </template>
    </OperatorPageHeader>

    <!-- Os três passos (o stepper do kit, só leitura): o estado, nunca valor. -->
    <div v-if="closing && !accessDenied && !choosingDay" class="shrink-0 border-b border-border bg-card px-4 py-3" data-closing-steps>
      <UiStepper :model-value="stepperIndex" :items="stepperItems" label="Passos do fim do dia" size="compact" disabled />
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto">
      <div class="mx-auto grid w-full max-w-3xl content-start gap-4 p-4 md:py-6">
        <!-- Sem permissão: fechamento é ritual do gerente. -->
        <OperatorScreenState
          v-if="accessDenied"
          state="empty"
          icon="i-lucide-lock"
          title="Fechamento é do gerente"
          description="Sua conta não tem permissão para realizar o fechamento do dia. Chame quem cuida do encerramento."
        >
          <template #actions>
            <NuxtButton color="neutral" variant="outline" icon="i-lucide-arrow-left" label="Voltar ao Caixa" to="/session" />
          </template>
        </OperatorScreenState>

        <!-- Só aparece com um dia esquecido; nos outros, a tela abre direto na contagem. -->
        <section v-else-if="closing && choosingDay" class="grid gap-4" data-closing-day-choice>
          <div class="grid gap-1">
            <h2 class="op-heading">Qual dia você vai fechar?</h2>
            <p class="op-body text-muted-foreground">{{ closingDayQuestionLine(dayOptions) }}</p>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <NuxtButton
              v-for="(choice, index) in closingDayChoices(dayOptions)"
              :key="choice.date"
              color="neutral"
              variant="outline"
              block
              class="min-h-26 justify-start px-5 py-4"
              :class="index === 0 ? 'ring-2 ring-primary' : ''"
              :to="{ path: '/session/closing', query: { day: choice.date } }"
              :aria-label="`${choice.badge}: ${choice.label}`"
              :data-closing-day="choice.date"
            >
              <span class="grid justify-items-start gap-1 text-left">
                <NuxtBadge
                  :color="choice.forgotten ? 'primary' : 'neutral'"
                  :label="choice.badge"
                />
                <span class="op-title">{{ choice.label }}</span>
              </span>
            </NuxtButton>
          </div>
          <NuxtButton v-if="reviewLink" v-bind="reviewLink" color="neutral" variant="ghost" class="justify-self-start" data-closing-review-day />
        </section>

        <template v-else-if="closing">
          <NuxtButton v-if="reviewLink" v-bind="reviewLink" color="neutral" variant="outline" block class="order-first" data-closing-review-day />
          <NuxtAlert
            v-if="closing.already_closed"
            class="order-first"
            color="success"
            variant="subtle"
            icon="i-lucide-circle-check"
            title="Dia fechado"
            :description="closing.existing_closing_display"
          />
          <NuxtAlert
            v-if="dayNotice"
            color="info"
            variant="subtle"
            icon="i-lucide-calendar-days"
            :title="closing.already_closed ? undefined : `Fechar o dia ${closingDayShort(closing.today, realToday)}`"
            :description="dayNotice"
            :actions="alertActions('info', closing.already_closed ? [] : [
              otherDrawerDay !== '' && pos?.cash_runtime?.opened_before_today === true && { label: `Fechar o caixa de ${closingDayShort(otherDrawerDay, realToday)}`, secondary: true, to: '/session?close=1' },
              chosenDay !== '' && { label: 'Trocar o dia', secondary: true, to: '/session/closing' },
            ])"
            data-closing-day-notice
          />

          <!-- Fim de dia encadeado: registrado o fechamento, o próximo passo vem
               até a mão. Relatório só para quem audita: porta que bateria na
               cara não é oferta. -->
          <NuxtCard v-if="justClosedDay && closing.already_closed">
            <div class="grid gap-3">
              <p class="op-body text-muted-foreground">
                Fechamento registrado. O quadro do dia está logo abaixo.
              </p>
              <div class="grid gap-2 sm:grid-cols-2">
                <NuxtButton
                  v-if="canAuditCash"
                  color="neutral"
                  variant="outline"
                  block
                  icon="i-lucide-receipt-text"
                  label="Ver relatório de caixa"
                  to="/session/report"
                />
                <NuxtButton
                  color="neutral"
                  variant="outline"
                  block
                  icon="i-lucide-arrow-left"
                  label="Voltar ao Caixa"
                  to="/session"
                />
              </div>
            </div>
          </NuxtCard>

          <!-- PASSO 1 (v4 `fim-do-dia.jpg` a): quanto tem na gaveta. Contagem cega por
               desenho: nenhum valor esperado na tela, nem depois. Por cédula ou só o
               total (os dois modos de hoje), uma linha ativa por vez, o numérico da
               tela e o selo que aponta e ecoa: "Contei R$ X · Confirmar". -->
          <section
            v-if="!closing.already_closed && step === 'cash' && cashOpen"
            class="grid gap-4"
            data-closing-cash-count
          >
            <div class="flex flex-wrap items-start gap-3">
              <div class="min-w-0 flex-1">
                <h2 class="op-heading">Quanto tem na gaveta?</h2>
                <p v-if="drawerShift" class="mt-1 op-micro text-muted-foreground">{{ drawerShift }}</p>
              </div>
              <NuxtTabs
                v-model="drawerMode"
                :items="drawerModes"
                :content="false"
                variant="pill"
                aria-label="Como contar"
                data-closing-drawer-mode
              />
            </div>
            <!-- O pendurado, pelo nome, antes de contar (WP-E11). -->
            <PosClosePendencies :pendencies="closePendencies" @open="openClosePendency" />
            <!-- Venda sem conexão a conferir: fecha com o gerente. O aviso vem
                 ANTES da contagem, para a assinatura não ser surpresa (#2953). -->
            <!-- O2: o próprio gesto do passo (contar e confirmar) -->
            <NuxtAlert
              v-if="offlineReviewSales.length"
              color="warning"
              variant="subtle"
              icon="i-lucide-scale"
              :title="offlineReviewClosingNotice(offlineReviewSales)"
              data-closing-offline-review
            >
              <template #description>
                <p>O preço cobrado não bate com o catálogo daquela hora. O fechamento vai pedir a autorização de um gerente.</p>
                <ul class="mt-2 grid gap-1">
                  <li
                    v-for="(sale, index) in offlineReviewSales"
                    :key="`${sale.order_ref}-${index}`"
                    class="tabular-nums"
                    data-closing-offline-review-line
                  >
                    {{ offlineReviewLine(sale) }}
                  </li>
                </ul>
              </template>
            </NuxtAlert>
            <p class="flex items-start gap-2 rounded-lg bg-secondary px-3 py-2 op-body text-muted-foreground">
              <Icon name="lucide:eye-off" class="mt-0.5 size-4 shrink-0" />
              <span>Contagem cega: o esperado não aparece, nem depois. Conte o que está na gaveta.</span>
            </p>
            <PosDenominationCounter
              :key="drawerMode"
              :state-key="drawerCounterKey"
              layout="corridor"
              :mode="drawerMode"
              :denominations="denominations"
              :disabled="cashBusy"
              @total-q="drawerQ = $event"
              @progress="(filled, total) => { drawerFilled = filled; drawerTotal = total; }"
              @note="drawerNoteOpen = true"
            />
            <!-- O campo (`outline`) pinta o tom da página: direto nela ele some. O grupo de
                 campos mora no cartão do kit (`NuxtCard` outline), como no diálogo. -->
            <NuxtCard v-if="drawerNoteOpen || drawerNote">
              <!-- O nome no rótulo, o exemplo no campo: inteiro também no celular. -->
              <NuxtFormField label="Observação da contagem">
                <NuxtInput
                  v-model="drawerNote"
                  size="xl"
                  class="w-full"
                  placeholder="Ex.: nota rasgada separada"
                  aria-label="Observação da contagem da gaveta"
                />
              </NuxtFormField>
            </NuxtCard>
            <p class="op-micro text-muted-foreground">
              <template v-if="drawerMode === 'denominations' && drawerMissing">Faltam {{ drawerMissing }} {{ drawerMissing === 1 ? "valor" : "valores" }}. Valor em branco conta como zero ao confirmar; o total se repete para você conferir.</template>
              <template v-else>O total se repete para você conferir antes de fechar.</template>
            </p>
            <NuxtCard>
              <PosNoncashCount v-model="drawerNoncash" :disabled="cashBusy" />
            </NuxtCard>
            <PosCashFailureNotice
              :failure="cashFailure"
              gesture="close_shift"
              :action-label="cashFailureActionLabel(cashFailure)"
              :action-icon="cashFailureActionIcon(cashFailure)"
              :busy="cashBusy"
              @action="resolveCloseFailure"
              @dismiss="dismissCashFailure"
            />
            <NuxtButton
              class="justify-self-start"
              color="neutral"
              variant="ghost"
              label="Contar a vitrine primeiro"
              data-closing-skip-cash
              @click="step = 'count'"
            />
          </section>

          <!-- BLOQUEIO, antes da contagem. Diz QUANTAS ordens faltam e para onde
               ir; não diz SKU nem quantidade, que é o que entregaria a resposta.
               A tabela completa aparece depois que a contagem é registrada. -->
          <NuxtAlert
            v-if="!closing.already_closed && closing.has_pending_production && step !== 'cash'"
            color="warning"
            variant="subtle"
            icon="i-lucide-triangle-alert"
            title="Produção em aberto"
          >
            <template #description>
              <span class="grid gap-1">
                <span>
                  {{ closing.pending_production.length === 1
                    ? "Uma ordem de produção ainda está aberta."
                    : `${closing.pending_production.length} ordens de produção ainda estão abertas.` }}
                  Conclua ou cancele na Produção antes de fechar o dia, ou libere o fechamento com a autorização de um gerente.
                </span>
                <!-- A contagem é CEGA: aqui o link não pode apontar para uma ordem,
                     porque a ordem carrega SKU. Leva à grade da Produção no dia do
                     bloqueio mais velho, e o rótulo promete só isso. -->
                <a
                  v-if="productionGrid"
                  class="font-semibold underline underline-offset-4"
                  :href="productionGrid"
                  v-bind="attrsFor(productionGrid)"
                  data-production-link
                >Abrir a Produção</a>
              </span>
            </template>
          </NuxtAlert>

          <!-- Produção pendente -->
          <section v-if="closing.already_closed && closing.has_pending_production" class="grid gap-2" aria-labelledby="pending-production-title">
            <div class="flex items-center gap-2">
              <h2 id="pending-production-title" class="op-title">Produção pendente</h2>
              <OperatorCountChip :count="closing.pending_production.length" />
            </div>
            <p class="text-sm text-muted-foreground">
              Ordens que seguiam abertas quando o dia foi encerrado. Elas ficaram registradas neste fechamento; toque na ordem para abri-la na Produção.
            </p>
            <OperatorTable
              :data="closing.pending_production"
              :columns="pendingColumns"
              :row-key="(row) => row.ref"
              caption="Ordens de produção pendentes no fechamento"
            >
              <!-- O `ref` na tela É o caminho: o link abre a Produção no dia
                   da ordem, já filtrada por ela. -->
              <template #ref-cell="{ row }">
                <a
                  v-if="workOrderHref(row.original)"
                  class="font-medium whitespace-nowrap underline underline-offset-4"
                  :href="workOrderHref(row.original)"
                  v-bind="attrsFor(workOrderHref(row.original))"
                  :aria-label="`Abrir a ordem ${row.original.ref} na Produção`"
                  data-work-order-link
                >{{ row.original.ref }}</a>
                <span v-else class="font-medium">{{ row.original.ref }}</span>
              </template>
              <template #status-cell="{ row }">
                <span :class="row.original.is_overdue ? 'text-error' : ''">{{ pendingStatusDisplay(row.original) }}</span>
              </template>
            </OperatorTable>
            <a
              v-if="productionGrid"
              class="text-sm font-medium underline underline-offset-4"
              :href="productionGrid"
              v-bind="attrsFor(productionGrid)"
              data-production-link
            >
              Abrir a Produção
            </a>
          </section>

          <NuxtAlert
            v-if="closing.cash_review_state === 'unreadable' && (closing.already_closed || step === 'day')"
            class="order-first"
            color="warning"
            variant="subtle"
            icon="i-lucide-triangle-alert"
            :description="`Não consegui ler a conferência de ${closingDayShort(closing.today, realToday)}. Tente de novo.`"
            :actions="alertActions('warning', [{ label: 'Tentar de novo', onClick: () => void refresh() }])"
            data-closing-cash-review-failed
          />
          <p v-if="reviewing && closing.cash_review_state === 'empty'" class="order-first op-body text-muted-foreground" data-closing-no-cash-review>Sem conferência de caixa nesse dia.</p>

          <!-- Produção do dia (pós-contagem: é a resposta da prova) -->
          <section v-if="closing.already_closed" class="grid gap-2" aria-labelledby="day-production-title">
            <h2 id="day-production-title" class="op-title">Produção do dia</h2>
            <p v-if="closing.production_unread" class="op-body" data-closing-production-unread>{{ closing.production_unread === 1 ? "1 linha gravada não pôde ser lida." : `${closing.production_unread} linhas gravadas não puderam ser lidas.` }}</p>
            <p v-if="!dayProduction.length && !closing.production_unread" class="text-sm text-muted-foreground">Sem produção registrada {{ pastDay ? "nesse dia" : "hoje" }}.</p>
            <OperatorTable
              v-else-if="dayProduction.length"
              :data="dayProduction"
              :columns="productionColumns"
              :row-key="(row) => row.recipe_ref"
              caption="Produção do dia"
            >
              <template #name-cell="{ row }">
                {{ row.original.name }}
                <span v-if="row.original.name !== row.original.sku" class="op-micro text-muted-foreground">{{ row.original.sku }}</span>
              </template>
            </OperatorTable>
          </section>

          <!-- Encomendas dos próximos dias -->
          <section v-if="closing.already_closed && closing.has_upcoming_preorders" class="grid gap-2" aria-labelledby="upcoming-title">
            <div class="flex items-center gap-2">
              <h2 id="upcoming-title" class="op-title">Encomendas para os próximos dias</h2>
              <OperatorCountChip :count="closing.upcoming_preorders.length" />
            </div>
            <p class="text-sm text-muted-foreground">
              Todas as encomendas confirmadas ou a confirmar com data depois {{ pastDay ? "desse dia" : "de hoje" }}, qualquer que seja o dia em que foram feitas. Saem do estoque na data combinada.
            </p>
            <OperatorTable
              :data="closing.upcoming_preorders"
              :columns="preorderColumns"
              :row-key="(row) => row.date"
              caption="Encomendas para os próximos dias"
            />
          </section>

          <!-- Discrepâncias -->
          <section v-if="closing.already_closed && closing.reconciliation_errors.length" class="grid gap-2" aria-labelledby="discrepancies-title">
            <h2 id="discrepancies-title" class="op-title text-error">Discrepâncias detectadas</h2>
            <OperatorTable
              :data="closing.reconciliation_errors"
              :columns="discrepancyColumns"
              :row-key="(row) => row.sku"
              caption="Discrepâncias entre vendido e disponível"
            >
              <template #deficit-cell="{ row }">
                <span class="text-error">{{ row.original.deficit_qty }}</span>
              </template>
            </OperatorTable>
          </section>

          <!-- PASSO 2: contar a vitrine (CONFERÊNCIA cega, por produto). -->
          <NuxtCard v-if="closing.already_closed || step === 'count'" data-closing-count>
            <div ref="countList" class="grid gap-3">
              <div class="flex items-baseline justify-between gap-2">
                <div>
                  <p class="op-eyebrow text-muted-foreground">Contagem final</p>
                  <h2 class="op-heading">O que sobrou na vitrine?</h2>
                </div>
                <span
                  v-if="countTotal && !closing.already_closed"
                  class="op-label tnum text-muted-foreground"
                  data-count-progress
                >{{ countedTotal }} de {{ countTotal }} contados</span>
              </div>
              <p class="flex items-start gap-2 rounded-lg bg-secondary px-3 py-2 op-body text-muted-foreground">
                <Icon name="lucide:eye-off" class="mt-0.5 size-4 shrink-0" />
                <span>Contagem cega: conte o que sobrou do que a casa produz (revenda não entra). Nada sobrou? Digite 0. O sistema trata destino e perdas.</span>
              </p>
              <p v-if="!countTotal" class="op-body text-muted-foreground" data-closing-nothing>{{ nothingLine }}</p>
              <!-- A coluna é a largura da lista (#3160): na trilha `auto` a grade crescia
                   até o nome inteiro (o `truncate` não quebra linha), e no celular a
                   linha passava da tela, cortada pelo cartão. -->
              <div v-else class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
                <div
                  v-for="(item, index) in countItems"
                  :key="item.sku"
                  class="flex items-center gap-3 rounded-lg px-3 py-2 transition"
                  :class="/^\d+$/.test((quantities[item.sku] ?? '').trim()) ? 'bg-elevated' : 'bg-muted/40'"
                >
                  <div class="min-w-0 flex-1">
                    <!-- O nome quebra linha, nunca corta (#3160): "Pain au C…" e "Pain de C…"
                         são a mesma linha para quem conta. No celular o selo desce para junto
                         do código, e o nome fica com a largura da linha. -->
                    <p class="op-title [overflow-wrap:anywhere] sm:truncate" :title="item.name">{{ item.name }}</p>
                    <p class="flex flex-wrap items-center gap-x-2 gap-y-1 op-micro font-mono text-muted-foreground">
                      {{ item.sku }}
                      <span
                        class="inline-flex h-6 shrink-0 items-center rounded-full border px-2 font-sans font-semibold sm:hidden"
                        :class="closingBadge(item.classification).css"
                        data-count-badge-phone
                      >{{ closingBadge(item.classification).label }}</span>
                    </p>
                    <p v-if="/[-−]/.test(quantities[item.sku] || '')" :id="`count-error-${item.sku}`" class="text-sm text-destructive" role="alert">
                      Informe zero ou uma quantidade inteira positiva.
                    </p>
                  </div>
                  <span
                    class="hidden h-6 shrink-0 items-center rounded-full border px-2 op-micro font-semibold sm:inline-flex"
                    :class="closingBadge(item.classification).css"
                  >
                    {{ closingBadge(item.classification).label }}
                  </span>
                  <!-- Entrada negativa fica visível e bloqueia a revisão. -->
                  <!-- Sem placeholder "0": um zero cinza parece contado, e a
                       contagem cega começa VAZIA. -->
                  <NuxtInput
                    :model-value="quantities[item.sku]"
                    size="xl"
                    inputmode="numeric"
                    enterkeyhint="next"
                    class="w-24 shrink-0"
                    :ui="{ base: 'text-right tabular-nums font-semibold' }"
                    :disabled="closing.already_closed || submitting"
                    :aria-label="`Sobras de ${item.name}`"
                    :aria-invalid="/[-−]/.test(quantities[item.sku] || '') ? true : undefined"
                    :aria-describedby="/[-−]/.test(quantities[item.sku] || '') ? `count-error-${item.sku}` : undefined"
                    data-count-input
                    @update:model-value="setQuantity(item.sku, String($event ?? ''))"
                    @keydown.enter.prevent="focusNextCount(index)"
                  />
                </div>
              </div>
              <!-- O insumo da casa vencido fora da vitrine: quem fecha confirma quanto foi
                   para o lixo. Só sai o que ele digita; 0 deixa como está e o dia fecha. -->
              <section v-if="expiredMaterials.length" class="grid grid-cols-[minmax(0,1fr)] gap-1.5" aria-labelledby="expired-materials-title" data-closing-expired-materials>
                <h3 id="expired-materials-title" class="op-title">Insumo da casa vencido, fora da vitrine</h3>
                <p v-if="!closing.already_closed" class="op-body text-muted-foreground">
                  Digite quanto venceu e foi para o lixo. Se não jogou fora ou está em dúvida, digite 0: o dia fecha e o saldo fica no estoque.
                </p>
                <div
                  v-for="(item, index) in expiredMaterials"
                  :key="item.sku"
                  class="flex items-center gap-3 rounded-lg bg-muted/40 px-3 py-2"
                >
                  <div class="min-w-0 flex-1">
                    <p class="op-title [overflow-wrap:anywhere]">{{ item.name }}</p>
                    <p class="op-micro text-muted-foreground">{{ closing.already_closed ? expiredOutcome.get(item.sku) : item.sku }}</p>
                    <p v-if="/[-−]/.test(expiredQuantities[item.sku] || '')" :id="`expired-error-${item.sku}`" class="text-sm text-destructive" role="alert">
                      Informe zero ou uma quantidade inteira positiva.
                    </p>
                  </div>
                  <template v-if="!closing.already_closed">
                    <NuxtInput
                      :model-value="expiredQuantities[item.sku]"
                      size="xl"
                      inputmode="numeric"
                      enterkeyhint="next"
                      class="w-28 shrink-0"
                      :ui="{ base: 'text-right tabular-nums font-semibold' }"
                      :disabled="submitting"
                      :aria-label="`Vencido de ${item.name}, em ${expiredUnit.get(item.sku)}`"
                      :aria-invalid="/[-−]/.test(expiredQuantities[item.sku] || '') ? true : undefined"
                      :aria-describedby="/[-−]/.test(expiredQuantities[item.sku] || '') ? `expired-error-${item.sku}` : undefined"
                      data-count-input
                      @update:model-value="expiredQuantities[item.sku] = sanitizeQtyInput(String($event ?? ''))"
                      @keydown.enter.prevent="focusNextCount(countItems.length + index)"
                    />
                    <span class="w-6 shrink-0 op-body text-muted-foreground" aria-hidden="true">{{ expiredUnit.get(item.sku) }}</span>
                  </template>
                </div>
              </section>
              <!-- Na mesa o gesto está no cabeçalho; o motivo de ele não poder ainda
                   fica escrito aqui, onde se conta. No celular quem diz é a base. -->
              <p
                v-if="bar?.kind === 'count' && barReason"
                class="op-micro text-muted-foreground max-lg:hidden"
                role="status"
                data-closing-count-reason
              >
                {{ barReason }}
              </p>
            </div>
          </NuxtCard>

          <!-- PASSO 3: o dia, depois de contado. Às cegas até o fim, para todos: peças,
               estados e a pergunta do dia estranho; nunca reais. -->
          <template v-if="!closing.already_closed && step === 'day'">
            <h2 class="op-heading" data-closing-day>O dia, depois de contado</h2>

            <!-- PEDIDOS ABERTOS, no topo do dia (#2684, #3169): avisos, nunca portão.
                 Cada linha com o valor DELA quando há dinheiro (nunca somado) e o
                 caminho no Gestor. Fechar o dia não depende de nenhum. -->
            <NuxtCard
              v-for="group in readyGroups"
              :key="group.key"
              v-bind="group.key === 'resolve' ? { 'data-closing-ready-orders': '' } : { 'data-closing-ready-waiting': '' }"
            >
              <div class="grid gap-3">
                <!-- No celular o atalho desce para uma linha própria: ao lado do texto, ele
                     espremia a frase em uma palavra por linha (prévia de 22/11, 375 px). -->
                <div class="flex flex-col gap-3 sm:flex-row sm:items-center">
                  <div class="flex min-w-0 flex-1 items-center gap-3">
                    <Icon
                      :name="group.key === 'resolve' ? 'lucide:triangle-alert' : 'lucide:info'"
                      class="size-5 shrink-0"
                      :class="group.key === 'resolve' ? 'text-warning' : 'text-muted-foreground'"
                    />
                    <p class="min-w-0 flex-1 op-body">
                      {{ group.key === "resolve"
                        ? `${readyLine} Encerre todos aqui, com um gerente, ou cada um no Gestor. Fechar o dia não depende disso.`
                        : readyWaitingLine }}
                    </p>
                  </div>
                  <NuxtButton
                    v-if="group.key === 'resolve'"
                    class="self-start sm:self-auto"
                    color="neutral"
                    variant="outline"
                    icon="i-lucide-package-x"
                    label="Encerrar todos como não retirado"
                    :loading="resolvingNotPickedUp"
                    data-closing-ready-resolve-all
                    @click="readyAuthOpen = true"
                  />
                </div>
                <ul
                  class="grid gap-1.5"
                  :aria-label="group.key === 'resolve' ? 'Pedidos prontos que passaram do prazo' : 'Pedidos prontos ainda esperando a retirada'"
                >
                  <li
                    v-for="row in group.rows"
                    :key="row.ref"
                    class="grid gap-1 rounded-lg border border-border bg-card px-3 py-2"
                    :data-closing-ready-order="row.state"
                  >
                    <span class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                      <span class="min-w-0 font-medium">
                        {{ row.ref }}<template v-if="row.customer_name"> · {{ row.customer_name }}</template>
                      </span>
                      <NuxtBadge
                        :color="row.state === 'resolve' ? 'warning' : 'neutral'"
                        :label="READY_STATE_LABEL[row.state]"
                      />
                    </span>
                    <span v-if="row.promised_display" class="op-micro text-muted-foreground">{{ row.promised_display }}</span>
                    <span class="op-micro">{{ row.state === "resolve" ? row.money_sentence : row.reason }}</span>
                    <a
                      v-if="gestorOrderHref(row.ref)"
                      class="justify-self-start op-micro font-semibold underline underline-offset-4"
                      :href="gestorOrderHref(row.ref)"
                      v-bind="attrsFor(gestorOrderHref(row.ref))"
                      :aria-label="`Abrir o pedido ${row.ref} no Gestor`"
                      data-closing-ready-order-link
                    >Abrir no Gestor</a>
                  </li>
                </ul>
              </div>
            </NuxtCard>

            <NuxtCard v-if="openOrders.length" data-closing-open-orders>
              <div class="grid gap-3">
                <div class="flex items-center gap-3">
                  <Icon name="lucide:info" class="size-5 shrink-0 text-muted-foreground" />
                  <p class="min-w-0 flex-1 op-body">
                    {{ openLine }} Fechar o dia não depende {{ openOrders.length === 1 ? "dele" : "deles" }}.
                  </p>
                </div>
                <ul class="grid gap-1.5" aria-label="Pedidos que seguem abertos">
                  <li
                    v-for="row in openOrders"
                    :key="row.ref"
                    class="grid gap-1 rounded-lg border border-border bg-card px-3 py-2"
                    :data-closing-open-order="row.path"
                  >
                    <span class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                      <span class="min-w-0 font-medium">
                        {{ row.ref }}<template v-if="row.customer_name"> · {{ row.customer_name }}</template>
                      </span>
                      <NuxtBadge color="neutral" :label="row.status_label" />
                    </span>
                    <span v-if="row.promised_display" class="op-micro text-muted-foreground">{{ row.promised_display }}</span>
                    <span class="op-micro">{{ row.path_sentence }}</span>
                    <a
                      v-if="gestorOrderHref(row.ref)"
                      class="justify-self-start op-micro font-semibold underline underline-offset-4"
                      :href="gestorOrderHref(row.ref)"
                      v-bind="attrsFor(gestorOrderHref(row.ref))"
                      :aria-label="`Abrir o pedido ${row.ref} no Gestor`"
                      data-closing-open-order-link
                    >Abrir no Gestor</a>
                  </li>
                </ul>
              </div>
            </NuxtCard>
          </template>
          <!-- Dia fechado: o servidor só manda a conferência ao dono, e ela vem logo abaixo de "Dia fechado". -->
          <template v-if="closing.already_closed ? cashReview.length : step === 'day'">
            <div class="grid gap-3 md:grid-cols-2" :class="{ 'order-first': closing.already_closed }">
              <NuxtCard v-if="!closing.already_closed" data-closing-cash>
                <div class="grid content-start gap-2">
                  <p class="flex items-center gap-1.5 op-eyebrow text-muted-foreground"><Icon name="lucide:wallet" class="size-3.5" />Caixa</p>
                  <div class="flex items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center rounded-full"
                      :class="cashOpen === false ? 'bg-success/15 text-success' : 'bg-warning/15 text-warning'"
                    >
                      <Icon :name="cashOpen === false ? 'lucide:circle-check' : 'lucide:clock'" class="size-5" />
                    </span>
                    <div>
                      <p class="op-title" :class="cashOpen === false ? 'text-success' : ''">{{ cashOpen === false ? "Caixa fechado" : "Caixa ainda aberto" }}</p>
                      <p class="op-micro text-muted-foreground">{{ cashOpen === false ? "contagem cega registrada no turno" : "feche antes ou depois: a contagem é a mesma" }}</p>
                    </div>
                  </div>
                  <p class="flex items-center gap-1.5 rounded-lg bg-secondary px-3 py-2 op-micro text-muted-foreground">
                    <Icon name="lucide:eye-off" class="size-3.5 shrink-0" />
                    Fechamento às cegas: valores só na auditoria
                  </p>
                  <NuxtButton v-if="cashOpen" color="neutral" variant="outline" label="Fechar caixa" @click="goToCloseCash" />
                </div>
              </NuxtCard>
              <!-- O que pode explicar diferença na gaveta (WP-E11): por turno fechado
                   hoje, o que o livro mediu, um registro por linha com o valor dele.
                   A diferença e o veredito do caixa vêm juntos, e só para quem a
                   loja deixa ver (padrão: só o dono, 30/11/2026); para a gerência o
                   servidor manda vazio: ela fecha às cegas e não confere. -->
              <NuxtCard v-if="cashReview.length" class="md:col-span-2" data-closing-cash-review>
                <div class="grid content-start gap-3">
                  <p class="flex items-center gap-1.5 op-eyebrow text-muted-foreground"><Icon name="lucide:search-check" class="size-3.5" />O que pode explicar diferença na gaveta</p>
                  <section
                    v-for="shiftReview in cashReview"
                    :key="shiftReview.shift_id"
                    class="grid gap-1.5"
                    :data-closing-cash-review-shift="shiftReview.shift_id"
                  >
                    <p class="op-body font-medium">{{ shiftReviewHeading(shiftReview) }}</p>
                    <p v-if="shiftReview.late_display" class="op-micro text-muted-foreground" data-closing-cash-late>{{ shiftReview.late_display }}</p>
                    <p v-if="shiftReview.difference_display" class="op-body tnum" data-closing-cash-difference>
                      Diferença: {{ shiftReview.difference_display }}<template v-if="shiftReview.verdict_display">.
                        <span
                          :class="shiftReview.verdict === 'outside' ? 'text-error' : 'text-success'"
                          :data-closing-cash-verdict="shiftReview.verdict"
                        >{{ shiftReview.verdict_display }}</span></template>
                    </p>
                    <ul v-if="shiftReview.causes.length" class="grid gap-1 op-body">
                      <li
                        v-for="(cause, index) in shiftReview.causes"
                        :key="`${cause.kind}-${index}`"
                        class="tnum"
                        :data-closing-cash-cause="cause.kind"
                      >
                        <span class="font-medium">{{ cause.label }}:</span> {{ cause.detail }}
                      </li>
                    </ul>
                    <p v-else class="op-micro text-muted-foreground">Nada no livro deste turno que costume explicar diferença.</p>
                    <p v-if="shiftReview.counted_display" class="op-body tnum" data-closing-cash-counted>
                      <template v-if="shiftReview.expected_display">Esperado: {{ shiftReview.expected_display }}. </template>Contado: {{ shiftReview.counted_display }}
                    </p>
                    <p v-if="shiftReview.correction_display" class="op-micro text-muted-foreground" data-closing-cash-correction>
                      {{ shiftReview.correction_display }}
                    </p>
                    <!-- Cartão e Pix da venda mista conferidos às cegas (#5257): quem fecha lê o
                         que digitou; esperado, diferença e veredito só para quem vê a diferença. -->
                    <p
                      v-for="row in shiftReview.noncash || []"
                      :key="row.method"
                      class="op-body tnum"
                      :data-closing-noncash="row.method"
                    >
                      {{ noncashReviewLine(row) }}<template v-if="row.verdict_display">.
                        <span
                          :class="row.verdict === 'outside' ? 'text-error' : 'text-success'"
                          :data-closing-noncash-verdict="row.verdict"
                        >{{ row.verdict_display }}</span></template>
                    </p>
                    <p
                      v-if="shiftReview.noncash_correction_display"
                      class="op-micro text-muted-foreground"
                      data-closing-noncash-correction
                    >
                      {{ shiftReview.noncash_correction_display }}
                    </p>
                    <div v-if="!closing.already_closed" class="flex flex-wrap gap-2">
                      <NuxtButton
                        v-if="typeof shiftReview.counted_q === 'number'"
                        color="neutral"
                        variant="outline"
                        icon="i-lucide-pencil"
                        label="Corrigir a contagem"
                        data-closing-cash-correct
                        @click="openCountCorrection(shiftReview)"
                      />
                      <NuxtButton
                        v-if="shiftReview.noncash?.length"
                        color="neutral"
                        variant="outline"
                        icon="i-lucide-pencil"
                        label="Corrigir o cartão e o Pix"
                        data-closing-noncash-correct
                        @click="openCountCorrection(shiftReview, 'noncash')"
                      />
                    </div>
                  </section>
                </div>
              </NuxtCard>
              <NuxtCard v-if="!closing.already_closed" data-closing-showcase>
                <div class="grid content-start gap-2">
                  <p class="flex items-center gap-1.5 op-eyebrow text-muted-foreground"><Icon name="lucide:store" class="size-3.5" />Vitrine</p>
                  <dl class="grid gap-1.5 op-body">
                    <div class="flex justify-between gap-2"><dt class="text-muted-foreground">Ficam para amanhã</dt><dd class="op-title tnum">{{ piecesLabel(summary.keep) }}</dd></div>
                    <div class="flex justify-between gap-2"><dt class="text-muted-foreground">Viram perda</dt><dd class="op-title tnum">{{ piecesLabel(summary.loss) }}</dd></div>
                    <div v-if="summary.mixed" class="flex justify-between gap-2"><dt class="text-muted-foreground">Lote misto (parte vence)</dt><dd class="op-title tnum">{{ piecesLabel(summary.mixed) }}</dd></div>
                    <div v-for="item in expiredMaterials" :key="item.sku" class="flex justify-between gap-2"><dt class="text-muted-foreground">{{ item.name }}, vencido</dt><dd class="op-title tnum">{{ expiredQuantities[item.sku] }} {{ expiredUnit.get(item.sku) }}</dd></div>
                  </dl>
                  <NuxtButton
                    v-if="biggestLeftover"
                    color="neutral"
                    variant="outline"
                    block
                    trailing-icon="i-lucide-chevron-right"
                    :label="`Maior sobra: ${biggestLeftover.name} (${biggestLeftover.qty}) · Ver tudo`"
                    :ui="{ label: `${WRAP_TEXT} text-left` }"
                    data-closing-biggest
                    @click="step = 'count'"
                  />
                  <NuxtButton
                    v-else
                    class="justify-self-start"
                    color="primary"
                    variant="ghost"
                    label="Voltar à contagem"
                    @click="step = 'count'"
                  />
                </div>
              </NuxtCard>
            </div>
          </template>
          <template v-if="!closing.already_closed && step === 'day'">
            <NuxtCard data-closing-production>
              <div class="flex items-center gap-3">
                <Icon
                  :name="closing.has_pending_production ? 'lucide:triangle-alert' : 'lucide:circle-check'"
                  class="size-5 shrink-0"
                  :class="closing.has_pending_production ? 'text-warning' : 'text-success'"
                />
                <p class="min-w-0 flex-1 op-body">
                  {{ closing.has_pending_production
                    ? `${pendingProductionLine} Fechar o dia pede a liberação de um gerente.`
                    : `Produção: todos os lotes ${pastDay ? "desse dia" : "de hoje"} fechados` }}
                </p>
                <NuxtButton
                  v-if="closing.has_pending_production"
                  color="neutral"
                  variant="outline"
                  label="Resolver"
                  icon="i-lucide-list-checks"
                  data-closing-production-resolve
                  @click="releaseOpen = true"
                />
              </div>
            </NuxtCard>


            <!-- EXPLICAR O DIA ESTRANHO: só aparece quando o sistema notou um sinal. A
                 resposta marca o dia (o plano e o B.I. não aprendem com ele). -->
            <NuxtCard
              v-for="episode in closing.pending_episodes || []"
              :key="episode.id"
              class="ring-2 ring-primary/60"
              data-closing-episode
            >
              <div class="grid gap-3">
                <div class="flex items-start gap-3">
                  <span class="grid size-10 shrink-0 place-items-center rounded-full bg-secondary text-primary">
                    <Icon name="lucide:trending-down" class="size-5" />
                  </span>
                  <div class="min-w-0">
                    <p class="op-eyebrow text-primary">Explicar o dia estranho</p>
                    <p class="op-title">{{ episode.signal }}. Aconteceu algo?</p>
                    <p class="op-micro text-muted-foreground tnum">
                      {{ hourlyShape?.drop_after ? `O movimento caiu depois das ${hourlyShape.drop_after}.` : episode.window_display }}
                    </p>
                  </div>
                </div>
                <PosHourlyShape v-if="hourlyShape" :shape="hourlyShape" />
                <div class="flex flex-wrap gap-2" role="group" :aria-label="`O que houve: ${episode.signal}`">
                  <NuxtButton
                    v-for="option in closing.episode_options || []"
                    :key="option.ref"
                    size="xl"
                    :color="episodeChoice[episode.id] === option.ref ? 'primary' : 'neutral'"
                    :variant="episodeChoice[episode.id] === option.ref ? 'soft' : 'outline'"
                    :icon="episodeChoice[episode.id] === option.ref ? 'i-lucide-check' : undefined"
                    :label="option.label"
                    :aria-pressed="episodeChoice[episode.id] === option.ref"
                    :title="option.hint || undefined"
                    :disabled="answering !== null"
                    @click="sendEpisode(episode.id, option.ref)"
                  />
                  <NuxtButton
                    size="xl"
                    color="neutral"
                    variant="ghost"
                    label="Não houve nada"
                    :disabled="answering !== null"
                    @click="sendEpisode(episode.id, '')"
                  />
                </div>
                <NuxtInput
                  v-model="episodeNote[episode.id]"
                  size="xl"
                  class="w-full"
                  placeholder="Detalhe, se quiser (ex.: temporal às 14h, rua alagada)"
                  :aria-label="`Detalhe do que houve: ${episode.signal}`"
                />
                <p class="flex items-start gap-1.5 op-micro text-muted-foreground">
                  <Icon name="lucide:chart-no-axes-column" class="mt-0.5 size-3.5 shrink-0" />
                  A resposta marca o dia: a projeção e a sugestão do plano não aprendem com um dia assim como se fosse normal.
                </p>
              </div>
            </NuxtCard>

            <!-- A consequência do selo, escrita antes do toque. -->
            <p class="op-micro text-muted-foreground">Não reabre: um fechamento por dia. Sobras entram como estoque de ontem, perdas saem pelo lote.</p>
          </template>
        </template>

        <OperatorScreenState v-else-if="pending" state="loading" what="o fechamento do dia" />
        <!-- Sem fechamento na resposta (erro ou leitura vazia): a tela diz que não veio e
             oferece tentar de novo. Antes ela ficava em branco, só com o cabeçalho. -->
        <OperatorScreenState v-else state="error" what="o fechamento do dia" @retry="refresh()" />
      </div>
    </div>

    <!-- No celular, o gesto do passo na base (`OperatorActionBar`), em fluxo depois da
         região que rola; na mesa ele está no cabeçalho. -->
    <OperatorActionBar
      v-if="bar"
      :action="bar.action"
      :secondary="bar.secondary"
      label="Gesto do fim do dia"
      :data-closing-bar="bar.kind"
    />

    <!-- Produção aberta: resolver na Produção (cada ordem, um toque) ou liberar com o
         gerente. Só aparece depois da contagem (passo 3), então a lista com o SKU já
         não entrega a resposta da vitrine. -->
    <NuxtModal
      v-model:open="releaseOpen"
      title="Produção aberta"
      :description="`${pendingProductionLine} Conclua ou cancele na Produção, ou libere o fechamento com a autorização de um gerente.`"
      :content="releaseDialogContent"
    >
      <template #body>
        <div class="grid gap-4">
          <ul v-if="closing?.pending_production?.length" class="grid gap-1.5" aria-label="Ordens de produção abertas">
            <li
              v-for="row in closing.pending_production"
              :key="row.ref"
              class="flex items-center justify-between gap-3 rounded-lg bg-secondary px-3 py-2"
              data-closing-release-order
            >
              <span class="min-w-0">
                <span class="block font-medium">{{ row.ref }}</span>
                <span class="block op-micro text-muted-foreground">{{ pendingStatusDisplay(row) }}</span>
              </span>
              <a
                v-if="workOrderHref(row)"
                class="shrink-0 font-semibold underline underline-offset-4"
                :href="workOrderHref(row)"
                v-bind="attrsFor(workOrderHref(row))"
                :aria-label="`Abrir a ordem ${row.ref} na Produção`"
              >Abrir na Produção</a>
            </li>
          </ul>
          <NuxtFormField label="Por que o dia fecha com produção aberta?" required>
            <NuxtTextarea
              v-model="releaseReason"
              class="w-full"
              :rows="2"
              :maxlength="200"
              placeholder="Ex.: o lote da noite segue no forno"
              data-closing-release-reason
            />
          </NuxtFormField>
        </div>
      </template>
      <template #footer>
        <div class="flex w-full flex-wrap justify-end gap-2">
          <NuxtButton color="neutral" variant="outline" label="Voltar" @click="releaseOpen = false" />
          <NuxtButton
            color="primary"
            icon="i-lucide-shield-check"
            label="Pedir autorização"
            :disabled="!releaseReason.trim() || submitting"
            data-closing-release-ask
            @click="askRelease"
          />
        </div>
      </template>
    </NuxtModal>

    <!-- Corrigir a contagem de um caixa fechado: quanto havia de fato e por quê. O
         gerente assina em seguida; a diferença nunca aparece aqui. -->
    <NuxtModal
      v-model:open="countOpen"
      :title="countKind === 'noncash' ? 'Corrigir o cartão e o Pix' : 'Corrigir a contagem'"
      :description="!countShift ? '' : countKind === 'noncash'
        ? `${shiftReviewHeading(countShift)}. Troque só o total que estava errado.`
        : `${shiftReviewHeading(countShift)}. Contado no fechamento: ${countShift.counted_display}.`"
      :content="countDialogContent"
    >
      <template #body>
        <div class="grid gap-4">
          <template v-if="countKind === 'noncash'">
            <PosNoncashCount v-model="countNoncash" :disabled="correctingCount" />
            <p
              v-if="(countView.error && !noncashCountError(countNoncash)) || countCorrectionError"
              class="op-micro text-error"
              role="alert"
              data-closing-noncash-correction-error
            >
              {{ countCorrectionError || countView.error }}
            </p>
          </template>
          <NuxtFormField v-else label="Quanto há de fato na gaveta?" required :error="countView.error || countCorrectionError || undefined">
            <NuxtInput
              v-model="countRaw"
              class="w-full"
              inputmode="decimal"
              placeholder="0,00"
              autocomplete="off"
              data-closing-count-amount
            />
          </NuxtFormField>
          <NuxtFormField label="Por que a contagem muda?" required>
            <NuxtTextarea
              v-model="countReason"
              class="w-full"
              :rows="2"
              :maxlength="200"
              :placeholder="countKind === 'noncash' ? 'Ex.: digitei 230 no lugar de 250 na segunda maquininha' : 'Ex.: nota de R$ 20 achada sob a gaveta'"
              data-closing-count-reason
            />
          </NuxtFormField>
        </div>
      </template>
      <template #footer>
        <div class="flex w-full flex-wrap justify-end gap-2">
          <NuxtButton color="neutral" variant="outline" label="Voltar" @click="countOpen = false" />
          <NuxtButton
            color="primary"
            icon="i-lucide-shield-check"
            label="Pedir autorização"
            :disabled="!countView.ready || correctingCount"
            data-closing-count-ask
            @click="askCountCorrection"
          />
        </div>
      </template>
    </NuxtModal>

    <OperatorManagerAuth
      v-model:open="countAuthOpen"
      action="cash_count_correction"
      :detail="countView.detail"
      :managers="managers"
      :busy="correctingCount"
      :error="countAuthError"
      @authorize="(username: string, pin: string) => authorizeCountCorrection({ username, pin })"
      @authorize-badge="(badge: string) => authorizeCountCorrection({ badge })"
    />

    <OperatorManagerAuth
      v-model:open="readyAuthOpen"
      action="day_closing_not_picked_up"
      :detail="readyAuthDetail"
      :managers="managers"
      :busy="resolvingNotPickedUp"
      :error="readyAuthError"
      @authorize="(username: string, pin: string) => authorizeReady({ username, pin })"
      @authorize-badge="(badge: string) => authorizeReady({ badge })"
    />

    <OperatorManagerAuth
      v-model:open="releaseAuthOpen"
      action="day_closing_production"
      :detail="releaseAuthDetail"
      :managers="managers"
      :busy="submitting"
      :error="releaseError"
      @authorize="(username: string, pin: string) => authorizeRelease({ username, pin })"
      @authorize-badge="(badge: string) => authorizeRelease({ badge })"
    />

    <!-- O gerente que assina o fechamento com venda sem conexão a conferir. A
         contagem já está na tela e é a MESMA que volta com a assinatura (#2953). -->
    <OperatorManagerAuth
      v-model:open="closeAuthOpen"
      action="close_shift_review"
      :amount-q="drawerQ"
      :operator-name="closing?.operator_display || ''"
      :managers="managers"
      :busy="cashBusy"
      :error="closeAuthError"
      @authorize="(username: string, pin: string) => authorizeClose({ username, pin })"
      @authorize-badge="(badge: string) => authorizeClose({ badge })"
    >
      <template #context>
        <div class="grid gap-2" data-closing-close-manager-context>
          <p class="text-base font-semibold text-highlighted">
            Fechar o caixa com <span class="tabular-nums">{{ drawerDisplay }}</span> contados
          </p>
          <ul v-if="offlineReviewSales.length" class="grid gap-1 text-sm text-muted-foreground">
            <li
              v-for="(sale, index) in offlineReviewSales"
              :key="`${sale.order_ref}-${index}`"
              class="tabular-nums"
              data-closing-close-manager-review-line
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
