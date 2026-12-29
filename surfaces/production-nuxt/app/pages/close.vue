<script setup lang="ts">
// Finalização = o lote fica pronto já classificado (ADR-017 §9 / QC-FORNADA §5):
// painel de LOTES em produção do dia (o lote traz forno, horário e previsto; é o
// previsto que finaliza o lote normal em poucos toques) e a tela de finalização com
// partição (QcCloseScreen). A revisão do gestor sobre o lote já finalizado mora na
// aba Qualidade (/quality). No formato das demais telas: ProductionHeader +
// rail; o miolo é o quiosque.
import type {
  QCOrderCardProjection,
  RecipeOptionProjection,
  ProductionShortageError,
} from "~/types/production";
import type { QcPartitionGroup } from "~/presentation/qc";
import {
  formatQtyUnit,
  isStale,
  matchLotCode,
  orderedLabel,
  orderedUnits,
  otherDayLotNotice,
  previousOpenTitle,
} from "~/presentation/production";
import { useProductionDay } from "~/composables/useProductionDay";
import {
  periodAnchor,
  periodOfDay,
  type PeriodSelection,
} from "../../../operator-kit/app/presentation/dates";
import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import {
  hasOpenDialogOutside,
  isEditableKeyboardTarget,
  isNativeActionTarget,
  productionContextKeysBlocked,
  resolveQuantityKeyboardShortcut,
} from "~/presentation/keyboard";
import { formatClock } from "../../../operator-kit/app/presentation/clock";
import { staleReadAlert } from "~/presentation/liveSeal";

// A trilha da lista de lotes em produção (`OperatorRecordNav` no lote).
const CLOSE_LOTS_TRAIL = "production-close-lots";

const route = useRoute();
const routeDate = typeof route.query.date === "string" ? route.query.date : "";
const gestureOpen = ref(false);
const {
  kiosk,
  selectedDate,
  pending,
  error,
  submitting,
  refresh,
  realtime,
  fallbackPollMs,
  finish,
  quickFinish,
} = useQcKiosk(routeDate, gestureOpen);

// Tolerante a dado velho: poll falhou com painel na tela = chip de degradação
// (dado velho visível > painel em branco). No quiosque isso importa dobrado:
// finalizar fornada com painel velho é finalizar a fornada errada.
const stale = computed(() =>
  isStale({ error: !!error.value, hasData: !!kiosk.value }),
);
// A primeira leitura falhou e não há painel nenhum: a tela diz o erro, com "Tentar
// de novo", em vez de ficar em branco (P1-18).
const offline = computed(() => !!error.value && !kiosk.value);

useHead({ title: "Finalização" });

const query = ref(typeof route.query.q === "string" ? route.query.q : "");
watch(
  () => route.query.q,
  (q) => {
    if (typeof q === "string") query.value = q;
  },
);
watch(
  () => route.query.date,
  (value) => {
    if (typeof value === "string") selectedDate.value = value;
  },
);

// ── Data: o "Período" do kit em Dia (Tipo 2). A fornada esquecida de ontem
// fecha por aqui, a um toque de ‹. Vazio é hoje (o servidor resolve), e o
// futuro não tem lote para fechar. "Hoje" vira à meia-noite (WP-F19): vazio segue
// o dia novo sozinho, quando não há lote na mão (`useQcKiosk`).
const { todayISO } = useProductionDay();
// O seletor mostra o dia da rota: o Planejamento de amanhã abre a Finalização do lote de
// amanhã, e o `max` de hoje o faria dizer "Hoje" (#3667). Não deixa ir além dele.
const pickerMax = computed(() =>
  [
    selectedDate.value,
    typeof route.query.date === "string" ? route.query.date : routeDate,
    todayISO.value,
  ].reduce((latest, day) => (day > latest ? day : latest)),
);
const period = computed<PeriodSelection>({
  get: () => periodOfDay("day", selectedDate.value, todayISO.value),
  set: (next) => {
    const day = periodAnchor(next, todayISO.value);
    selectedDate.value = day === todayISO.value ? "" : day;
  },
});
// O lote avulso (a exceção) mora no ⋯ do cabeçalho, fora de evidência.

// ── Navegação interna (painel ⇄ finalização) ─────────────────────────────────
// O lote escolhido mora na URL (`?lot=<pk>`, com o dia e a busca): o voltar do
// navegador volta ao painel, e o anterior e o próximo do lote são links de
// verdade. O lote avulso (receita sem previsto) não é registro: fica na tela.
const selectedOrder = ref<QCOrderCardProjection | null>(null);
const selectedRecipe = ref<RecipeOptionProjection | null>(null);
const recipePickerOpen = ref(false);

const routeLot = computed(() =>
  typeof route.query.lot === "string" ? route.query.lot : "",
);

function closeQuery(lot = ""): Record<string, string> {
  const next: Record<string, string> = {};
  if (selectedDate.value) next.date = selectedDate.value;
  const search = query.value.trim();
  if (search) next.q = search;
  if (lot) next.lot = lot;
  return next;
}
// A Produção abre no mesmo dia que a Finalização mostra.
function goToProduction() {
  return navigateTo({ path: "/", query: selectedDate.value ? { date: selectedDate.value } : {} });
}
function lotLocation(lot: string) {
  return { path: "/close", query: closeQuery(lot) };
}

// Andar para outro lote (o ‹ › do `OperatorRecordNav`, ou o atalho) troca a tela
// inteira: com quantidades ou motivos digitados, pergunta antes de descartar. O
// voltar já pergunta dentro da tela, e sair para o painel (lote vazio) não passa aqui.
const closeScreen = ref<{ confirmDiscardChanges: (action: "leave" | "switch") => Promise<boolean> } | null>(null);
onBeforeRouteUpdate(async (to) => {
  const target = typeof to.query.lot === "string" ? to.query.lot : "";
  if (!target || target === routeLot.value || !closeScreen.value?.confirmDiscardChanges) return true;
  return closeScreen.value.confirmDiscardChanges("switch");
});

const matches = (order: QCOrderCardProjection) => {
  const q = query.value.trim().toLowerCase();
  if (!q) return true;
  return (
    order.recipe_name.toLowerCase().includes(q) ||
    order.output_sku.toLowerCase().includes(q) ||
    order.ref.toLowerCase().includes(q)
  );
};
const openOrders = computed(() =>
  (kiosk.value?.orders ?? []).filter((o) => !o.closed && matches(o)),
);
// A próxima a vencer ganha moldura: a primeira em produção (started primeiro).
const nextPk = computed(() => openOrders.value[0]?.pk ?? null);

function projectedAction(ref: string) {
  return kiosk.value?.actions.find((action) => action.ref === ref);
}

function finishAvailable(order: QCOrderCardProjection): boolean {
  return projectedAction(`finish:${order.pk}`)?.enabled === true;
}

function quickRecipeAvailable(recipe: RecipeOptionProjection): boolean {
  return projectedAction(`quick_finish:${recipe.pk}`)?.enabled === true;
}

function ovenFactAvailable(order: QCOrderCardProjection): boolean {
  return Boolean(
    projectedAction(`oven_arm:${order.pk}`)?.enabled ||
    projectedAction(`oven_conclude:${order.pk}`)?.enabled,
  );
}

// A trilha: os lotes que o painel mostra e que se fecham daqui, na ordem dele e
// com a busca da pessoa. Gravada só com o painel na tela (no lote, ela é a lista
// de onde a pessoa veio).
const { remember: rememberLots } = useRecordTrail(CLOSE_LOTS_TRAIL);
const trailFrom = computed(() => {
  const search = new URLSearchParams(closeQuery()).toString();
  return search ? `/close?${search}` : "/close";
});
watch(
  () =>
    [
      openOrders.value
        .filter(finishAvailable)
        .map((order) => String(order.pk))
        .join("\n"),
      trailFrom.value,
      routeLot.value,
    ] as const,
  ([ids, from, lot]) => {
    if (lot) return;
    rememberLots(ids ? ids.split("\n") : [], { from, label: "Lotes para finalizar" });
  },
  { immediate: true },
);

// O forno do lote aparece sempre, pelo nome (v3 celular a: "Forno 2 · …"): é
// por ele que o forneiro acha a assadeira.

// O TOQUE EM FINALIZAR é o único gesto que declara "retirou do forno" (P1-10):
// quem pede para finalizar já tirou a assadeira. O ‹ › entre lotes, o link e o
// voltar do navegador só mostram o lote; ler nunca grava. Se a declaração não
// passa, a pessoa fica no painel e lê o porquê no cartão (P1-11), com o mesmo
// Finalizar para tentar de novo.
async function openOrder(order: QCOrderCardProjection) {
  if (!finishAvailable(order) || ovenFacts.isPending(order.pk)) return;
  if (projectedAction(`oven_conclude:${order.pk}`)?.enabled === true) {
    const recorded = await ovenFacts.concluded(
      order.pk,
      ovenFacts.currentRev(order.pk, order.rev),
    );
    // A recusa fica no cartão, onde o dedo está (`cardOvenError`); nada de
    // aviso no outro canto da tela.
    if (!recorded) return;
    // Retirou: o lembrete do forno deste dispositivo já cumpriu.
    oven.clear(ovenKey(order));
  }
  void navigateTo(lotLocation(String(order.pk)));
}


function openOffPlan(recipe: RecipeOptionProjection) {
  if (!quickRecipeAvailable(recipe)) return;
  recipePickerOpen.value = false;
  selectedRecipe.value = recipe;
  selectedOrder.value = null;
}

// ── Etiqueta do lote ────────────────────────────────────────────────────────
const scannerOpen = ref(false);
function onLotCode(code: string) {
  const order = matchLotCode(code, openOrders.value);
  if (!order) {
    useSonner.error("Nenhum lote em produção com este código nesta data.");
    return;
  }
  scannerOpen.value = false;
  openOrder(order);
}
function seenAtLabel(order: QCOrderCardProjection): string {
  const seenAt = oven.get(ovenKey(order))?.seenAt;
  if (!seenAt) return "";
  return formatClock(new Date(seenAt));
}

// Sair do lote substitui a entrada dele no histórico: o voltar do navegador não
// reabre um lote que a pessoa já deixou (ou fechou).
function leaveLot() {
  void navigateTo(lotLocation(""), { replace: true });
}

function backToBoard() {
  selectedOrder.value = null;
  selectedRecipe.value = null;
  shortage.value = null;
  attempt.value = null;
  if (routeLot.value) leaveLot();
}

// ── Finalização (com retry de force no shortage, como no restante do app) ────
const shortage = ref<ProductionShortageError | null>(null);
interface QcClosePayload {
  quantity: string;
  partition: QcPartitionGroup[];
  yield_deviation_confirmed: boolean;
  yield_deviation_reason: string;
  reason: string;
}
// A tentativa de fechar: o que a pessoa contou e tudo o que ela já confirmou sobre esta
// contagem. Toda confirmação vai junto em todo reenvio (o servidor pergunta uma coisa de
// cada vez e só fecha com todas), e some quando ela finaliza outra contagem ou sai do lote.
// Finalizar a mesma contagem de novo, depois de uma falha de rede, não pergunta outra vez.
interface QcCloseConfirmations {
  force?: boolean;
  reason?: string;
  overrideProof?: string;
  shortLotProof?: string;
  anotherDoughProof?: string;
}
const attempt = ref<{ payload: QcClosePayload; confirmed: QcCloseConfirmations } | null>(null);

function onConfirm(payload: QcClosePayload) {
  const last = attempt.value;
  const same = last !== null && JSON.stringify(last.payload) === JSON.stringify(payload);
  attempt.value = { payload, confirmed: same ? last.confirmed : {} };
  return sendAttempt();
}

/** O único reenvio: a resposta ao diálogo se junta às anteriores.
 *  · `overrideProof`: a falta de insumo, assinada com PIN;
 *  · `shortLotProof`: rendeu menos que o encomendado (decisão 1 do dono, 23/11/2026), e os
 *    pedidos descobertos vão para o Gestor;
 *  · `anotherDoughProof`: os insumos já tinham saído com um pão, e esta massa é outra. */
function confirmAndResend(confirmed: QcCloseConfirmations) {
  shortage.value = null;
  if (!attempt.value) return;
  attempt.value.confirmed = { ...attempt.value.confirmed, ...confirmed };
  return sendAttempt();
}

async function sendAttempt() {
  if (!attempt.value) return;
  const { payload, confirmed } = attempt.value;
  const { force = false, reason = "", overrideProof = "", shortLotProof = "", anotherDoughProof = "" } = confirmed;
  const closingOrder = selectedOrder.value;
  const result = closingOrder
    ? await finish(
        closingOrder.pk,
        ovenFacts.currentRev(closingOrder.pk, closingOrder.rev),
        payload.quantity,
        payload.partition,
        force,
        reason,
        payload.yield_deviation_confirmed,
        payload.yield_deviation_reason,
        overrideProof,
        shortLotProof,
        anotherDoughProof,
      )
    : selectedRecipe.value
      ? await quickFinish(
          selectedRecipe.value.pk,
          payload.quantity,
          payload.partition,
          force,
          reason,
          overrideProof,
          shortLotProof,
          anotherDoughProof,
        )
      : { ok: false };
  if (result.ok) {
    // Fornada finalizada leva o timer junto — senão ele fica órfão no
    // localStorage e alarma depois, num card que nem existe mais.
    if (closingOrder) oven.clear(ovenKey(closingOrder));
    // A tela volta à LISTA (P2-11): o próximo lote só abre se a pessoa tocar.
    const name = closingOrder?.recipe_name ?? selectedRecipe.value?.name ?? "";
    useSonner.success(name ? `Lote de ${name} finalizado.` : "Lote finalizado.");
    backToBoard();
    return;
  }
  // Resposta que o servidor não aceita mais (venceu, ou o lote mudou): a próxima pergunta de novo.
  if (result.invalid || result.blocked?.code === "action_disabled") attempt.value = null;
  if (result.shortage) shortage.value = result.shortage;
}

// "Revisar quantidade": a recusa sai e a tela do lote fica com os números que a
// pessoa digitou, para conferir a contagem.
function reviewShortage() {
  shortage.value = null;
}

const screenTitle = computed(
  () => selectedOrder.value?.recipe_name ?? selectedRecipe.value?.name ?? "",
);
const screenSubtitle = computed(() => {
  const order = selectedOrder.value;
  if (!order) return selectedRecipe.value ? "Lote avulso" : "";
  // "CRO · lote #WO-118 · Forno 2" (v3 celular b).
  const bits = [
    order.output_sku,
    `lote #${order.ref}`,
    order.position_name || order.position_ref,
  ].filter(Boolean);
  return bits.join(" · ");
});
const screenPlanned = computed(() => {
  if (!selectedOrder.value) return null;
  const value = Number(selectedOrder.value.planned_qty);
  return Number.isFinite(value) ? value : null;
});
// A fornada real que entrou no forno (started): quando diverge do previsto,
// é ELA que ancora a finalização — ver `ovenAnchor` em presentation/qc.ts.
const screenStarted = computed(() => {
  if (!selectedOrder.value?.started_qty) return null;
  const value = Number(selectedOrder.value.started_qty);
  return Number.isFinite(value) ? value : null;
});

// O encomendado do lote, pela mesma régua do cartão e da pergunta do lote curto (#3439).
const screenOrdered = computed(() => orderedUnits(selectedOrder.value?.promised));

// O quadradão "Finalizar" mostra a âncora, e a âncora É o previsto DESTA
// tela: o que entrou no forno é o que se espera que saia dele, salvo
// ocorrência. O plano da produção já cumpriu seu papel lá atrás; aqui ele
// não é mais informação, é ruído. Um número, um rótulo.
function cardAnchor(order: QCOrderCardProjection): string {
  return order.started_qty || order.planned_qty;
}

// O lote esquecido não depende de memória: o aviso da tela leva ao dia pendente
// mais recente, numa linha só (WP-F19).
const closeAlerts = computed<OperatorScreenAlert[]>(() => {
  // Dado velho primeiro: finalizar lote com o painel velho é finalizar o lote errado.
  const staleAlerts = stale.value
    ? [
        staleReadAlert(
          "os lotes",
          refresh,
          "Confira antes de finalizar: outro tablet pode ter mudado um lote.",
        ),
      ]
    : [];
  const current = kiosk.value;
  if (!current) return staleAlerts;
  // Abrir um lote de outro dia diz de que dia ele é (o painel do lote não mostra a data).
  if (selectedOrder.value || attempt.value) {
    const notice = otherDayLotNotice(current.selected_date, todayISO.value);
    return notice
      ? [...staleAlerts, { id: "other-day-lot", color: "info", icon: "i-lucide-calendar", title: notice }]
      : staleAlerts;
  }
  if (!(current.previous_open_count > 0) || selectedRecipe.value) return staleAlerts;
  return [
    ...staleAlerts,
    {
      id: "previous-open",
      color: "warning",
      icon: "i-lucide-history",
      title: previousOpenTitle(current.previous_open_count, current.previous_open_date, todayISO.value),
      action: {
        label: "Ver",
        onSelect: () => {
          selectedDate.value = current.previous_open_date;
        },
      },
    },
  ];
});

// ── Timer do forno: lembrete armado por fornada, com som ────────────────────
// A ferramenta ATIVA do forneiro para conferir/retirar — a ação de toda hora
// no rush: arma na enfornada, estende e marca Visto quando toca. Não confundir
// com o relógio de idade do lote (alertas), nem com concluir a fornada. É o
// mesmo mecanismo dos timers avulsos do cabeçalho (useFloorTimers): o forno
// só acrescenta o FATO declarado ao servidor.
const oven = useFloorTimers();
const quickFinishAvailable = computed(
  () =>
    selectedDate.value === "" &&
    (kiosk.value?.recipes ?? []).some((recipe) => quickRecipeAvailable(recipe)),
);
// "Lote avulso" (a fornada fora do plano) mora no ⋯ "Mais ações" do cabeçalho.
const closeActions = computed(() =>
  quickFinishAvailable.value
    ? [
        {
          label: "Lote avulso",
          icon: "i-lucide-plus",
          onSelect: () => {
            recipePickerOpen.value = true;
          },
        },
      ]
    : [],
);
// O countdown é local; o FATO (enfornou/retirou) é declarado ao servidor.
const ovenFacts = useOvenFacts(kiosk, refresh);
const ovenOrder = ref<QCOrderCardProjection | null>(null);
const ovenMinutes = ref("0");
// Lote na tela, timer aberto, ou lote avulso esperando resposta: a tela fica no dia dele.
watch(
  () => Boolean(selectedOrder.value || ovenOrder.value || attempt.value),
  (open) => {
    gestureOpen.value = open;
  },
);
const ovenFresh = ref(true);
const ovenKey = (order: QCOrderCardProjection) => String(order.pk);

// Timers vivem no localStorage — o servidor não os conhece. O primeiro render
// do cliente precisa BATER com o SSR (idle) e só então ligar: senão a classe
// do alarme fica presa no HTML do servidor (mismatch de hidratação não é
// re-aplicado pelo Vue).
const hydrated = ref(false);
onMounted(() => {
  hydrated.value = true;
  window.addEventListener("keydown", onTimerKeydown);
});
onBeforeUnmount(() => window.removeEventListener("keydown", onTimerKeydown));

// ── O lote da URL vira a tela de finalização ─────────────────────────────────
// Só MOSTRA o lote: não declara nada ao servidor nem mexe no timer (P1-10). A
// retirada do forno é do toque em Finalizar, no painel (`openOrder`). Só depois
// de montar: o SSR desenha o painel, e o cliente abre o lote.
function syncLotFromRoute() {
  const lot = routeLot.value;
  if (!lot) {
    if (selectedOrder.value) {
      selectedOrder.value = null;
      shortage.value = null;
      attempt.value = null;
    }
    return;
  }
  if (!hydrated.value || !kiosk.value) return;
  if (selectedOrder.value && String(selectedOrder.value.pk) === lot) return;
  const order = kiosk.value.orders.find(
    (item) => String(item.pk) === lot && !item.closed,
  );
  if (!order && pending.value) return;
  if (!order || !finishAvailable(order)) {
    // Lote finalizado, de outro dia ou sem permissão: volta ao painel, sem pergunta aberta.
    selectedOrder.value = null;
    shortage.value = null;
    attempt.value = null;
    leaveLot();
    return;
  }
  ovenOrder.value = null;
  selectedRecipe.value = null;
  shortage.value = null;
  attempt.value = null;
  selectedOrder.value = order;
}
watch([routeLot, () => kiosk.value, pending, hydrated], syncLotFromRoute);

// No forno pelo servidor: alguém declarou "enfornou" e ninguém retirou ainda.
// Vale em qualquer tablet, com ou sem o timer deste.
function inOven(order: QCOrderCardProjection): boolean {
  return projectedAction(`oven_conclude:${order.pk}`)?.enabled === true;
}
// "No forno até 5h40": a hora é do servidor (enfornou + duração armada), a
// mesma em qualquer tablet, com ou sem o timer deste.
function inOvenLabel(order: QCOrderCardProjection): string {
  return order.oven_until_display ? `No forno até ${order.oven_until_display}` : "No forno";
}
// A recusa do "retirou" fica no cartão (o diálogo do timer mostra a do armar).
function cardOvenError(order: QCOrderCardProjection): string {
  if (ovenOrder.value?.pk === order.pk) return "";
  return ovenFacts.errorFor(order.pk);
}
const minutesWord = (n: number) => (n === 1 ? "1 minuto" : `${n} minutos`);

type OvenMode = "idle" | "running" | "ringing" | "seen";
function ovenMode(order: QCOrderCardProjection): OvenMode {
  if (!hydrated.value) return "idle";
  const key = ovenKey(order);
  if (oven.isRinging(key)) return "ringing";
  if (oven.isSeen(key)) return "seen";
  return oven.get(key) ? "running" : "idle";
}
const dialogMode = computed<OvenMode>(() =>
  ovenOrder.value ? ovenMode(ovenOrder.value) : "idle",
);
const ovenFactPending = computed(() =>
  ovenOrder.value ? ovenFacts.isPending(ovenOrder.value.pk) : false,
);
const ovenFactError = computed(() =>
  ovenOrder.value ? ovenFacts.errorFor(ovenOrder.value.pk) : "",
);
// O diálogo (o elemento `role="dialog"`) carrega a marca da exclusão mútua com o
// timer avulso (`FloorTimerCreateDialog`); o `content` do NuxtModal é o que chega nele.
const TIMER_DIALOG_CONTENT: Record<string, unknown> = {
  "data-production-timer-dialog": "",
};
// As três linhas do teclado do timer: os dígitos e o +N ao lado de 3, 6 e 9.
const OVEN_PAD_ROWS = [
  { digits: [1, 2, 3], add: 1 },
  { digits: [4, 5, 6], add: 5 },
  { digits: [7, 8, 9], add: 10 },
] as const;

function openOven(order: QCOrderCardProjection) {
  if (!ovenFactAvailable(order)) return;
  ovenOrder.value = order;
  ovenMinutes.value = String(
    oven.get(ovenKey(order))?.minutes ?? oven.lastMinutes.value ?? 0,
  );
  ovenFresh.value = true;
}
function ovenDigit(digit: string) {
  const next = ovenFresh.value ? digit : `${ovenMinutes.value}${digit}`;
  ovenMinutes.value = String(Math.min(999, Number(next) || 0));
  ovenFresh.value = false;
}
function ovenBackspace() {
  ovenMinutes.value =
    ovenMinutes.value.length <= 1 ? "0" : ovenMinutes.value.slice(0, -1);
}
function ovenAdd(minutes: number) {
  const order = ovenOrder.value;
  if (!order) return;
  if (dialogMode.value === "idle") {
    ovenMinutes.value = String(
      (parseInt(ovenMinutes.value, 10) || 0) + minutes,
    );
    ovenFresh.value = true;
    return;
  }
  // Correndo, visto ou alarmando: soma ao vivo (visto/alarmando = rearma).
  oven.extend(ovenKey(order), minutes);
}
async function startOven() {
  const order = ovenOrder.value;
  const minutes = parseInt(ovenMinutes.value, 10);
  if (!order || !(minutes >= 1)) return;
  // Enfornar é fato do servidor; com o lote JÁ no forno (outro tablet armou),
  // o Iniciar daqui só arma o lembrete deste dispositivo, sem declarar de novo.
  if (projectedAction(`oven_arm:${order.pk}`)?.enabled === true) {
    const recorded = await ovenFacts.armed(order.pk, order.rev, minutes);
    if (!recorded) return;
  } else if (!inOven(order)) {
    return;
  }
  oven.arm(ovenKey(order), minutes, {
    kind: "oven",
    label: order.recipe_name,
    sku: order.output_sku,
  });
  ovenOrder.value = null;
}
function markOvenSeen() {
  const order = ovenOrder.value;
  if (!order) return;
  oven.seen(ovenKey(order));
  ovenOrder.value = null;
}

function clearOvenMinutes() {
  ovenMinutes.value = "0";
  ovenFresh.value = true;
}

// O timer desenhado e o teclado físico alimentam o mesmo estado. Só o diálogo
// do timer captura estas teclas; nada age por baixo do lock do operador.
function onTimerKeydown(event: KeyboardEvent) {
  if (
    !ovenOrder.value ||
    event.repeat ||
    event.isComposing ||
    productionContextKeysBlocked() ||
    hasOpenDialogOutside("[data-production-timer-dialog]") ||
    isEditableKeyboardTarget(event.target)
  ) {
    return;
  }
  const shortcut = resolveQuantityKeyboardShortcut(event);
  if (!shortcut) return;
  if (
    shortcut.kind === "confirm" &&
    event.code !== "NumpadEnter" &&
    isNativeActionTarget(event.target)
  ) {
    return;
  }

  if (dialogMode.value === "idle") {
    event.preventDefault();
    if (shortcut.kind === "digit") ovenDigit(shortcut.digit);
    else if (shortcut.kind === "backspace") ovenBackspace();
    else if (shortcut.kind === "clear") clearOvenMinutes();
    else startOven();
    return;
  }
  if (dialogMode.value === "ringing" && shortcut.kind === "confirm") {
    event.preventDefault();
    markOvenSeen();
  }
}
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <ProductionHeader
      v-model:query="query"
      title="Finalização"
      :pending="pending"
      :stale="stale"
      :offline="offline"
      :realtime="realtime"
      :poll-ms="fallbackPollMs"
      search-label="filtrando os lotes"
      :actions="closeActions"
      :alerts="closeAlerts"
      @refresh="refresh"
    >
      <!-- Anterior e próximo DENTRO do painel de onde a pessoa veio. Vindo por
           link, sem trilha: o par não aparece. -->
      <template v-if="selectedOrder" #status>
        <OperatorRecordNav
          class="ms-auto"
          :trail="CLOSE_LOTS_TRAIL"
          :current="String(selectedOrder.pk)"
          :to="lotLocation"
          previous-label="Lote anterior"
          next-label="Próximo lote"
        />
      </template>
      <template v-if="!(selectedOrder || selectedRecipe)" #primary>
        <OperatorPeriodPicker
          v-model="period"
          compact
          class="[&_[data-period-today]]:hidden"
          :presets="['day']"
          :today="todayISO"
          :max="pickerMax"
          label="Data dos lotes"
          align="end"
        />
      </template>
    </ProductionHeader>

    <!-- Tela de finalização. -->
    <QcCloseScreen
      v-if="(selectedOrder || selectedRecipe) && kiosk"
      ref="closeScreen"
      :key="selectedOrder?.pk ?? `recipe-${selectedRecipe?.pk}`"
      :title="screenTitle"
      :subtitle="screenSubtitle"
      :planned="screenPlanned"
      :started="screenStarted"
      :unit="selectedOrder?.output_unit ?? ''"
      :grades="kiosk.grades"
      :defects="kiosk.defects"
      :yield-catalog="kiosk.yield_reasons"
      :ordered="screenOrdered"
      :submitting="submitting"
      @back="backToBoard"
      @confirm="onConfirm($event)"
    />

    <!-- Painel de lotes do dia. -->
    <div
      v-else
      class="mx-auto flex w-full max-w-4xl flex-col gap-3 px-3 py-3 md:px-4 md:py-4"
    >
      <!-- Erro só toma a tela quando NÃO há painel nenhum a mostrar; havendo, o aviso
           de dado velho mora nos `alerts` do cabeçalho. -->
      <OperatorScreenState
        v-if="offline"
        state="error"
        what="os lotes"
        description="Estamos tentando reconectar sozinhos."
        data-close-error
        @retry="refresh()"
      />
      <p
        v-else-if="pending && !kiosk"
        class="py-10 text-center text-muted-foreground"
      >
        Carregando…
      </p>
      <!-- O lote entra aqui depois do Confirmar, que é da Produção (#3654): a tela vazia
           diz isso e leva até lá, sem beco. -->
      <div
        v-else-if="kiosk && !kiosk.orders.length"
        class="flex flex-col items-center gap-3 py-10 text-center text-muted-foreground"
        data-close-empty
      >
        <p>Nenhum lote em produção. O lote aparece aqui depois do Confirmar, na Produção.</p>
        <NuxtButton
          color="neutral"
          variant="outline"
          label="Ir para a Produção"
          data-close-go-production
          @click="goToProduction"
        />
      </div>
      <div
        v-else-if="kiosk && !openOrders.length"
        class="flex flex-col items-center gap-3 py-10 text-center text-muted-foreground"
        data-close-empty
      >
        <p>Nenhum lote aguardando finalização.</p>
        <NuxtButton
          v-if="!query.trim()"
          color="neutral"
          variant="outline"
          label="Ir para a Produção"
          data-close-go-production
          @click="goToProduction"
        />
      </div>

      <!-- Uma coluna em todo tamanho (dono, 28/11): a lista se lê de cima
           para baixo, na ordem do forno, sem zigue-zague entre colunas. -->
      <div class="grid gap-2.5" data-close-open-list>
        <!-- O toque no CARD abre o timer (a ação de toda hora); fechar a
             fornada é o botão quadrado do previsto, à direita. Alarmando, o
             card inteiro oscila em danger — visível do outro lado do fournil. -->
        <div
          v-for="order in openOrders"
          :key="order.pk"
          class="flex min-w-0 items-stretch justify-between gap-3 rounded-xl border border-border bg-card px-4 py-3 text-left transition"
          :class="[
            ovenFactAvailable(order) ? 'hover:bg-accent' : '',
            ovenMode(order) === 'ringing'
              ? 'qc-ringing border-destructive/60'
              : {
                  'border-2 border-primary': order.pk === nextPk,
                },
          ]"
          data-close-card
        >
          <div class="relative min-w-0 flex-1">
            <!-- O botão do timer cobre o lado do texto; o texto fica por cima,
                 sem capturar o toque. -->
            <NuxtButton
              v-if="ovenFactAvailable(order)"
              color="neutral"
              variant="ghost"
              class="absolute inset-0 z-0 h-auto w-full p-0 hover:bg-transparent"
              :aria-label="`Timer do forno de ${order.recipe_name}`"
              data-close-oven
              @click="openOven(order)"
            />
            <div class="pointer-events-none relative z-10">
              <p class="truncate op-title">
                {{ order.recipe_name }}
              </p>
              <!-- "em produção desde 5h10 · 6 un. encomendadas" (R17/R18; WP-F10: a
                   régua das reservas). KISS (dono, 28/11): sem o SKU, sem a posição
                   (a casa tem uma área só) e sem o código do lote (ele fica no ⋯ do
                   Finalizar e no leitor). O lote que ainda não passou pelo Confirmar
                   nem entra na lista (#3654). -->
              <p class="op-label text-muted-foreground" data-close-card-line>
                em produção desde {{ order.started_at_display }}
                <template v-if="orderedUnits(order.promised) > 0">
                  ·
                  <span class="text-primary" data-close-card-ordered
                    >{{ orderedLabel(orderedUnits(order.promised), order.output_unit) }}</span
                  >
                </template>
              </p>
              <p
                v-if="ovenFactAvailable(order) && (ovenMode(order) !== 'idle' || inOven(order))"
                class="mt-2 inline-flex min-h-12 items-center gap-2 rounded-lg border border-dashed border-border px-3"
                :class="
                  ovenMode(order) === 'ringing'
                    ? 'op-figure text-destructive'
                    : ovenMode(order) === 'idle'
                      ? 'op-title text-muted-foreground'
                      : ovenMode(order) === 'seen'
                        ? 'op-title border-solid border-success/40 bg-success/10 text-success'
                        : 'op-figure text-foreground'
                "
              >
                <Icon
                  :name="
                    ovenMode(order) === 'seen'
                      ? 'lucide:alarm-clock-check'
                      : ovenMode(order) === 'idle' && inOven(order)
                        ? 'lucide:flame'
                        : 'lucide:alarm-clock'
                  "
                  class="size-5"
                />
                <template v-if="ovenMode(order) === 'ringing'"
                  >Tempo esgotado</template
                >
                <template v-else-if="ovenMode(order) === 'seen'"
                  >Visto<span
                    v-if="seenAtLabel(order)"
                    class="ml-2 op-micro font-normal text-muted-foreground"
                    >às {{ seenAtLabel(order) }}</span
                  ></template
                >
                <template v-else-if="ovenMode(order) === 'running'"
                  ><span class="tnum">{{ oven.remainingLabel(ovenKey(order)) }}</span
                  ><span class="ml-1 op-micro font-normal text-muted-foreground"
                    >restante</span
                  ></template
                >
                <span
                  v-else-if="inOven(order)"
                  class="text-foreground"
                  data-close-in-oven
                  >{{ inOvenLabel(order) }}</span
                >
              </p>
              <!-- Som desligado: o timer daqui vai tocar sem som até alguém
                   tocar na tela (o navegador exige). O toque aqui já liga. -->
              <NuxtButton
                v-if="hydrated && oven.soundOff.value && (ovenMode(order) === 'running' || ovenMode(order) === 'ringing')"
                color="neutral"
                variant="outline"
                icon="i-lucide-volume-x"
                class="pointer-events-auto mt-2 flex min-h-12 w-full justify-start text-left text-warning ring-warning/40"
                :ui="{ leadingIcon: 'text-warning' }"
                data-close-sound-off
                @click.stop="oven.enableSound()"
              >
                <span class="whitespace-normal">Som desligado. Toque para ligar.</span>
              </NuxtButton>
              <p
                v-if="cardOvenError(order)"
                role="alert"
                class="mt-2 rounded-md border border-destructive/50 bg-card p-2.5 op-label text-destructive"
                data-close-oven-error
              >
                {{ cardOvenError(order) }}
              </p>
            </div>
          </div>
          <!-- Tile de 80px mostra quantidade e encerra a fornada com mão ocupada.
               O próximo lote tem o Finalizar cheio (a primária da tela); os outros,
               contornado (v3 celular a). -->
          <NuxtButton
            size="xl"
            variant="outline"
            :active="order.pk === nextPk"
            active-variant="solid"
            class="h-16 w-28 shrink-0 flex-col justify-center gap-1 self-center"
            :data-close-finish-next="order.pk === nextPk ? '' : undefined"
            :disabled="!finishAvailable(order) || ovenFacts.isPending(order.pk)"
            :aria-busy="ovenFacts.isPending(order.pk)"
            :aria-label="`Finalizar o lote de ${order.recipe_name}`"
            data-close-finish
            @click="openOrder(order)"
          >
            <span class="op-figure leading-none"
              >{{ formatQtyUnit(cardAnchor(order), order.output_unit) }}</span
            >
            <span class="op-eyebrow">{{
              ovenFacts.isPending(order.pk) ? "Abrindo…" : "Finalizar"
            }}</span>
          </NuxtButton>
        </div>
      </div>
    </div>

    <!-- "Ler etiqueta do lote" (R19): a câmera lê o QR da etiqueta de preparo e abre
         o Finalizar daquele lote. -->
    <div
      v-if="!(selectedOrder || selectedRecipe) && openOrders.length"
      class="mx-auto w-full max-w-4xl px-3 pb-4 md:px-4"
    >
      <NuxtButton
        color="neutral"
        variant="outline"
        size="xl"
        block
        icon="i-lucide-scan-qr-code"
        label="Ler etiqueta do lote"
        data-close-scan-label
        @click="scannerOpen = true"
      />
    </div>
    <LotLabelScanner v-model:open="scannerOpen" @code="onLotCode" />

    <!-- Lote avulso: lista de receitas, nasce sem previsto. -->
    <NuxtDrawer v-model:open="recipePickerOpen" title="Lote avulso">
      <template #body>
        <div class="grid grid-cols-2 gap-2 sm:grid-cols-3" data-close-recipes>
          <NuxtButton
            v-for="recipe in kiosk?.recipes ?? []"
            :key="recipe.pk"
            color="neutral"
            variant="outline"
            size="xl"
            block
            class="h-auto justify-start whitespace-normal text-left"
            :label="recipe.name"
            :disabled="!quickRecipeAvailable(recipe)"
            @click="openOffPlan(recipe)"
          />
        </div>
      </template>
    </NuxtDrawer>

    <ShortageDialog
      :shortage="shortage"
      allow-short-lot
      :unit="selectedOrder?.output_unit ?? ''"
      @update:open="
        (v: boolean) => {
          if (!v) shortage = null;
        }
      "
      @confirm="(reason: string, overrideProof: string) => confirmAndResend({ force: true, reason, overrideProof })"
      @close-short-lot="(shortLotProof: string) => confirmAndResend({ shortLotProof })"
      @open-anyway="(anotherDoughProof: string) => confirmAndResend({ anotherDoughProof })"
      @review="reviewShortage"
    />

    <!-- timer do forno (lembrete por fornada, com som); o X maior, pensando em
         touch: é a única saída sem ação. -->
    <NuxtModal
      :open="ovenOrder != null"
      :title="`Timer do forno · ${ovenOrder?.recipe_name ?? ''}`"
      description="Toca neste dispositivo."
      :close="{ size: 'xl' }"
      :content="TIMER_DIALOG_CONTENT"
      :ui="{ content: 'sm:max-w-sm' }"
      @update:open="
        (v: boolean) => {
          if (!v) ovenOrder = null;
        }
      "
    >
      <template #body>
        <div class="grid gap-3">
          <p
            v-if="ovenFactError"
            role="alert"
            class="rounded-md border border-destructive/40 bg-destructive/10 p-2.5 text-sm text-destructive"
          >
            {{ ovenFactError }}
          </p>

          <!-- O processo físico não pausa. O mostrador informa; as únicas
               intervenções do timer são estender e marcar Visto. -->
          <div
            v-if="dialogMode === 'running'"
            class="flex h-20 w-full items-center justify-center gap-3 rounded-md border bg-background"
            role="timer"
            aria-label="Tempo restante"
          >
            <Icon name="lucide:alarm-clock" class="size-8 shrink-0" />
            <span class="text-4xl font-bold tabular-nums">
              {{ ovenOrder ? oven.remainingLabel(ovenKey(ovenOrder)) : "" }}
            </span>
          </div>
          <div
            v-else
            class="grid h-20 place-items-center rounded-md border text-center"
            :class="
              dialogMode === 'ringing'
                ? 'border-destructive/50 bg-destructive/10'
                : 'bg-background'
            "
          >
            <p
              v-if="dialogMode === 'ringing'"
              class="animate-pulse text-3xl font-bold text-destructive motion-reduce:animate-none"
            >
              Tempo esgotado
            </p>
            <p v-else-if="dialogMode === 'seen'" class="text-3xl font-bold">
              Visto
            </p>
            <p v-else class="text-4xl font-bold tabular-nums">
              {{ ovenMinutes
              }}<span class="ml-1 text-base font-medium text-muted-foreground"
                >min</span
              >
            </p>
          </div>

          <!-- Armando: teclado de 4 colunas, os +N ao lado de 3/6/9 (eles já
               substituem presets: 10 = C, +10) e o Iniciar fecha a grade. -->
          <div
            v-if="dialogMode === 'idle'"
            class="grid grid-cols-4 gap-1.5"
            role="group"
            aria-label="Minutos do timer"
            data-oven-pad
          >
            <template v-for="row in OVEN_PAD_ROWS" :key="row.add">
              <NuxtButton
                v-for="digit in row.digits"
                :key="digit"
                color="neutral"
                variant="outline"
                size="xl"
                block
                class="tabular-nums"
                :label="String(digit)"
                :aria-label="`Dígito ${digit}`"
                @click="ovenDigit(String(digit))"
              />
              <NuxtButton
                color="neutral"
                variant="ghost"
                size="xl"
                block
                class="tabular-nums"
                :label="`+${row.add}`"
                :aria-label="`Somar ${minutesWord(row.add)}`"
                @click="ovenAdd(row.add)"
              />
            </template>
            <NuxtButton
              color="neutral"
              variant="outline"
              size="xl"
              block
              label="C"
              aria-label="Limpar minutos"
              aria-keyshortcuts="C Delete"
              @click="clearOvenMinutes()"
            />
            <NuxtButton
              color="neutral"
              variant="outline"
              size="xl"
              block
              class="tabular-nums"
              label="0"
              aria-label="Dígito 0"
              @click="ovenDigit('0')"
            />
            <NuxtButton
              color="neutral"
              variant="outline"
              size="xl"
              block
              square
              icon="i-lucide-delete"
              aria-label="Apagar último dígito"
              @click="ovenBackspace()"
            />
            <NuxtButton
              size="xl"
              block
              :label="ovenFactPending ? 'Confirmando…' : 'Iniciar'"
              :disabled="ovenFactPending || !(parseInt(ovenMinutes, 10) >= 1)"
              aria-keyshortcuts="Enter"
              @click="startOven()"
            />
          </div>

          <!-- Correndo/alarmando/visto: +N ao vivo; Visto só silencia. -->
          <div
            v-else
            class="grid gap-1.5"
            :class="dialogMode === 'ringing' ? 'grid-cols-4' : 'grid-cols-3'"
          >
            <NuxtButton
              v-for="extra in [1, 5, 10]"
              :key="`add-${extra}`"
              color="neutral"
              variant="outline"
              size="xl"
              block
              class="tabular-nums"
              :label="`+${extra}`"
              :aria-label="`Somar ${minutesWord(extra)}`"
              @click="ovenAdd(extra)"
            />
            <NuxtButton
              v-if="dialogMode === 'ringing'"
              size="xl"
              block
              label="Visto"
              aria-keyshortcuts="Enter"
              @click="markOvenSeen()"
            />
          </div>
        </div>
      </template>
    </NuxtModal>
  </main>
</template>

<style scoped>
/* O card inteiro oscila em danger quando o alarme toca: visível do outro
   lado do fournil, sem depender de ler o texto. */
@keyframes qc-ring {
  0%,
  100% {
    background-color: var(--card);
  }
  50% {
    background-color: color-mix(in oklab, var(--destructive) 16%, var(--card));
  }
}
.qc-ringing {
  animation: qc-ring 1.1s ease-in-out infinite;
}
@media (prefers-reduced-motion: reduce) {
  .qc-ringing {
    animation: none;
    box-shadow: inset 0 0 0 3px
      color-mix(in oklab, var(--destructive) 55%, transparent);
  }
}
</style>
