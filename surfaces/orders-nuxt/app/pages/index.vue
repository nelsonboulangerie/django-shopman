<script setup lang="ts">
import { useAlertDismissals } from "../../../operator-kit/app/composables/useAlertDismissals";
// Order board — the operator hub. Reads the two-zone queue projection + realtime
// (SSE + 30s poll) via useOrdersBoard; renders Entrada / Preparo / Saída columns of
// OrderCards; the gestures POST through the django proxy (CSRF handled there) and
// reconcile. Desktop-first (3 columns), responsive (stacks on tablet/phone).
import type {
  AffordanceRef,
  DispatchStep,
  SortKey,
  TriageOptions,
  ZoneView,
} from "~/presentation/board";
import {
  attentionCard,
  bulkableRefs,
  cardAffordances,
  changeBackSuggestionQ,
  channelOptions,
  EXIT_SELECTION_LABEL,
  exitGesture,
  flattenZones,
  foundOnBoard,
  fulfillmentCounts,
  isStageLate,
  lucideIcon,
  negotiationZoneView,
  nextOutRef,
  nextSort,
  oneTapDispatch,
  paymentLabel,
  realtimeIndicator,
  resolveShortcut,
  buildRidesLabel,
  waitingBandText,
  rowsToCsv,
  schedulePromise,
  SORT_OPTIONS,
  splitRef,
  stageLateMessage,
  stageLateOrders,
  statusTone,
  timerTone,
  triageAwaiting,
  triageCards,
} from "~/presentation/board";
import { moneyInput } from "../../../operator-kit/app/presentation/custody";
import type { OrderCardProjection } from "~/types/orders";
import type { DeliveriesProjection, DeliveryRideProjection } from "~/generated/ordersContract";
import { ORDERS_QUEUE_TRAIL } from "~/presentation/orderTrails";
import type { ReasonOrderFacts } from "~/presentation/orderReason";
import {
  blockPillLabel,
  blockedReasonLines,
  lockedButtonRepeatsPill,
} from "~/presentation/cardBlocks";
import { boardStrip, type BoardStrip } from "~/presentation/boardStrip";
import { provideOrderTicketPrinter } from "~/composables/useOrderTicketPrint";
import type { OperatorActionBarAction } from "../../../operator-kit/app/presentation/actionBar";
import type { OperatorBulkItem } from "../../../operator-kit/app/presentation/bulkBar";
import type { ActiveFilters, FilterDimension } from "../../../operator-kit/app/types/filters";
import type { OperatorSwipeAction } from "../../../operator-kit/app/components/OperatorSwipeRow.vue";
import {
  BOARD_COLUMNS_QUERY,
  BOARD_ZONE_KEYS,
  useBoardLayout,
} from "~/composables/useBoardLayout";
import {
  QUEUE_FOCUS,
  QUEUE_SORT_OPTIONS,
  liveAge,
  queueGesture,
  queueItems,
  queueCode,
  queueScopeCounts,
  type QueueScope,
  type QueueSort,
} from "~/presentation/queue";
import { queueColumnForKey } from "../../../operator-kit/app/presentation/queueColumns";
import { alertActions } from "../../../operator-kit/app/utils/alertActions";
import {
  acceptedIntoPreorders,
  preorderFocusKey,
  PROMISE_HASH,
  type AcceptedPreorder,
} from "~/presentation/preorderList";
import { blockWaits, promiseRisk } from "~/presentation/orderPromise";
import { CANCEL_HASH, notifyHash, type NoticePick } from "~/presentation/promiseResolution";
import {
  orderFocusKey,
  orderFocusKeys,
  promiseRiskAlert,
} from "~/presentation/promiseAlert";
import { focusTargetSelector } from "../../../operator-kit/app/presentation/nextFocus";
import OrderPromiseExits from "~/components/OrderPromiseExits.vue";
import OrderPromiseSuggestions from "~/components/OrderPromiseSuggestions.vue";
import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import { formatClock } from "../../../operator-kit/app/presentation/clock";

const {
  readMetadata,
  queue,
  cancelReasons,
  zones,
  deviceAgent,
  preorders,
  realtime,
  pending,
  error,
  refresh,
  isBusy,
  actionError,
  actionErrorField,
  clearActionError,
  confirm,
  advance,
  reject,
  settleCash,
  equipmentBack,
  courierBack,
  undoHandoff,
  undoReady,
  dismissCourierReminder,
  retryIFoodAccept,
  assign,
  unassign,
  confirmMany,
  advanceMany,
  markStationReady,
  reprintStation,
  recallStation,
  declareVolumes,
  soundOn,
  soundBlocked,
  attentionPending,
  attentionRef,
  toggleSound,
  activateAttentionSound,
  acknowledgeAttention,
} = useOrdersBoard();
// Quem só expede (SUITE-UX §15) opera a Saída daqui; o detalhe do pedido é de quem gerencia.
const { canManageOrders } = useGestorAccess();

// A DANFE da sacola sai sozinha pelo servidor; o card imprime ou reimprime à mão.
const danfePrint = useDanfePrint(deviceAgent, refresh);
// A Via Pedido no ⋯ de cada pedido (cartão e Fila), pela impressora desta estação.
provideOrderTicketPrinter(deviceAgent);

function handleSoundAction() {
  if (!soundOn.value || soundBlocked.value) {
    void activateAttentionSound();
    return;
  }
  toggleSound();
}

// Sinal honesto de tempo-real vs poll (indicador de degradação do SSE).
const realtimeView = computed(() => realtimeIndicator(realtime.value));
// O ponto ao lado do título: verde só com o SSE vivo; leitura que falhou fala em
// vermelho e por extenso. A hora é a da última leitura útil (não a do relógio).
const liveTone = computed(() =>
  error.value
    ? "off"
    : realtime.value === "live"
      ? "live"
      : realtime.value === "connecting"
        ? "late"
        : "calm",
);
const readClock = computed(() => {
  const at = readMetadata.value?.generated_at;
  return at
    ? formatClock(new Date(at))
    : "";
});

// Estação travada pelo servidor: não é falha de leitura, é falta de
// identificação. O board deixa de desenhar o aviso de erro nesse estado.
const { denied: stationLocked } = useStationLock();

// ── triage: search + channel filter + sort + view-mode (Arc 1) ──────────────
definePageMeta({ key: (route) => route.path });
const route = useRoute();
const router = useRouter();
const context = useOrdersContext();
const {
  query,
  channel,
  fulfillment,
  sort,
  viewMode,
  scope,
  queueSort,
  selected,
} = context;
// O recorte vive na URL; seleção/posição/foco ficam só na sessão e pessoa atual.
context.readLocation(route.query);
// A corrida da casa na Saída (M3d, #2937): os pedidos de uma corrida de entregador da
// casa viram UM cartão da corrida (forma E), com os gestos do balcão. Lê as corridas da
// página Entregas sem o plano (que pergunta à central), e relê junto com a fila.
const { data: houseDeliveries, refresh: refreshHouse } = useFetch<DeliveriesProjection>(
  "/api/v1/backstage/deliveries/",
  { key: "orders:board-house-rides", server: false, query: { plan: "0" } },
);
const houseRides = computed(() => (houseDeliveries.value?.rides ?? []).filter((ride) => ride.house));
watch(queue, () => void refreshHouse());
const { busy: houseBusy, run: houseGesture } = useHouseRideGestures(async () => {
  await Promise.all([refreshHouse(), refresh()]);
});
// "Entregador voltou" confere dinheiro e maquininha na página Entregas, no detalhe da corrida.
function houseBack(ride: DeliveryRideProjection) {
  void navigateTo({ path: "/delivery", query: { ride: ride.key } });
}
watch(
  () => route.query,
  (params) => {
    if (route.path === "/") context.readLocation(params);
  },
);
// A pessoa chega depois da primeira leitura (a sessão carrega no cliente): relê a URL
// antes de o recorte reescrevê-la, para "/?view=board" abrir nas colunas.
watch(
  () => context.state.value.owner,
  (owner) => {
    if (owner && route.path === "/") context.readLocation(route.query);
  },
);
watch(
  context.location,
  (location) => {
    if (
      route.path === "/" &&
      JSON.stringify(route.query) !== JSON.stringify(location.query)
    )
      void router.replace(location);
  },
  { deep: true },
);
const queueViewport = ref<HTMLElement | null>(null);
// Conferência das sacolas (P1-13): o leitor do posto Saída bipa o QR da Via
// Pedido em qualquer ponto do painel. Só avisa; a saída segue no cartão.
const volumeCheck = useVolumeCheck({
  enabled: () => !stationLocked.value,
  onChecked: () => refresh(),
});
function rememberPosition(event: Event) {
  context.state.value.scrollTop = (
    event.currentTarget as HTMLElement
  ).scrollTop;
}
function rememberFocus(event: MouseEvent) {
  const link = (event.target as HTMLElement).closest(
    'a[aria-label^="Abrir pedido "]',
  );
  if (link) {
    context.state.value.focusLabel = link.getAttribute("aria-label") || "";
    context.state.value.windowY = window.scrollY;
  }
}
async function restorePosition() {
  if (!queue.value) return;
  await nextTick();
  const viewport = queueViewport.value;
  if (!viewport) return;
  viewport.scrollTop = context.state.value.scrollTop;
  window.scrollTo({ top: context.state.value.windowY, behavior: "instant" });
  const label = context.state.value.focusLabel;
  if (label) {
    const link = [
      ...viewport.querySelectorAll<HTMLAnchorElement>("a[aria-label]"),
    ].find((item) => item.getAttribute("aria-label") === label);
    link?.focus({ preventScroll: true });
    context.state.value.focusLabel = "";
  }
}
let restoreFrame = 0;
function scheduleRestore() {
  cancelAnimationFrame(restoreFrame);
  restoreFrame = requestAnimationFrame(() => {
    restoreFrame = requestAnimationFrame(() => {
      void restorePosition();
    });
  });
}
onMounted(scheduleRestore);
onBeforeUnmount(() => cancelAnimationFrame(restoreFrame));
watch(
  () => Boolean(queue.value),
  (available) => {
    if (available) scheduleRestore();
  },
);

const negotiationCards = computed(
  () => (queue.value?.ifood_negotiation_orders ?? []) as OrderCardProjection[],
);
// As entregas que podem ir juntas numa corrida: com duas ou mais, o Painel leva à
// página Entregas, onde as corridas se montam (F5).
const rideCandidates = computed(() => queue.value?.ride_candidates ?? []);
// O cartão Pronto de entrega chama o entregador ali mesmo (#2876, gesto 3 para 2): abre
// o MESMO sheet das Entregas, com quem a casa sugere levar junto já marcado. Quem dá
// para chamar agora e quantos aguardam vêm da contagem leve das Entregas (a do selo).
const deliveriesWaiting = useDeliveriesWaiting();
const courierCallRefs = computed(() => deliveriesWaiting.data.value?.call_refs ?? []);
const courierCall = useOrderCourierCall({
  onCalled: () => Promise.all([refresh(), deliveriesWaiting.refresh()]),
});
const courierSheet = courierCall.sheet;
const cardBusy = (ref_: string) => isBusy(ref_) || courierCall.calling.value === ref_;
// A faixa da Saída (decisão 4 = A do dono): "Aguardando entregador: 5 · Montar
// corridas", abrindo a parte "A coletar"; leva às Entregas. Some sem ninguém aguardando.
const waitingBand = computed(() => {
  const count = deliveriesWaiting.data.value?.waiting;
  if (count === undefined) return null;
  if (count === null && rideCandidates.value.length < 2) return null;
  const text = waitingBandText(count);
  if (!text) return null;
  const suggested = queue.value?.ride_suggestions ?? 0;
  return { text, action: buildRidesLabel(suggested), suggested: suggested > 0 };
});
const allCards = computed<OrderCardProjection[]>(() =>
  zones.value.flatMap((z) => z.cards),
);
const channels = computed(() => channelOptions(allCards.value));
const fulfillment_ = computed(() => fulfillmentCounts(allCards.value));
const sortLabel = computed(
  () => SORT_OPTIONS.find((o) => o.key === sort.value)?.label ?? "Chegada",
);
const boardOrderHint = computed(() => {
  const by: Record<string, string> = {
    arrival: "Por chegada",
    urgency: "Mais urgente primeiro",
    recent: "Mais recentes primeiro",
  };
  return `${by[sort.value] ?? sortLabel.value}, em cada coluna`;
});
const sortMenuItems = computed(() =>
  (view.value === "queue" ? QUEUE_SORT_OPTIONS : SORT_OPTIONS).map(
    (option) => ({
      label: option.label,
      description:
        "hint" in option && typeof option.hint === "string"
          ? option.hint
          : undefined,
      icon:
        (view.value === "queue" ? queueSort.value : sort.value) === option.key
          ? "i-lucide-check"
          : "i-lucide-arrow-up-down",
      onSelect: () =>
        view.value === "queue"
          ? pickQueueSort(option.key as QueueSort)
          : pickSort(option.key as SortKey),
    }),
  ),
);

function triageOptions(): TriageOptions {
  return {
    query: query.value,
    channel: channel.value,
    sort: sort.value,
    fulfillment: fulfillment.value,
  };
}
function triaged(zone: ZoneView): OrderCardProjection[] {
  const cards = triageCards(zone.cards, triageOptions());
  return view.value === "board" ? inBoardScope(cards) : cards;
}
// A coluna como o painel a desenha: a faixa "Aguardando pagamento" passa pela mesma
// busca e pelos mesmos filtros dos cartões (#5189).
function boardZone(zone: ZoneView): ZoneView {
  return zone.awaiting
    ? { ...zone, awaiting: triageAwaiting(zone, triageOptions()) }
    : zone;
}
// Os recortes do Painel (D, prévia `gestor-d`): Todos · Precisa de você · Atrasados,
// com a régua da Fila, em cada coluna. O Painel abre em Todos; a Fila tem o seu.
const boardScope = ref<QueueScope>("all");
function inBoardScope(cards: OrderCardProjection[]): OrderCardProjection[] {
  if (boardScope.value === "all") return cards;
  const keep = new Set(
    queueItems(cards, nowMs.value, { scope: boardScope.value }).map((item) => item.card.ref),
  );
  return cards.filter((card) => keep.has(card.ref));
}
// flat rows for the dense table view, honouring the same triage + zone order.
const tableRows = computed(() =>
  flattenZones(zones.value.map((z) => ({ ...z, cards: triaged(z) }))),
);
// A Tabela (dono, 07/10/2026): linhas integradas num card branco; a linha principal tem
// só o gesto do momento e o ⋯; o resto (detalhes e todas as ações) abre na própria
// linha. A coluna de seleção fica sempre: marcar uma linha liga a barra de lote.
// A seleção e a seta de abrir são da `OperatorTable`; Pedido é a chave (fixada) e
// Situação, Itens e Tempo são de apoio (somem no celular, onde o cartão aberto diz tudo).
const supervisionColumns = [
  { id: "order", header: "Pedido", enableHiding: false },
  { id: "stage", header: "Situação", meta: { supporting: true } },
  { id: "items", header: "Itens", meta: { supporting: true } },
  { id: "total", header: "Total" },
  { id: "elapsed", header: "Tempo", meta: { supporting: true } },
  { id: "actions", header: "Próximo passo", enableHiding: false },
];
type SupervisionRow = (typeof tableRows.value)[number];
// Paginação só quando passa de uma página (dono, 07/10/2026).
const SUPERVISION_PAGE_SIZE = 25;
const supervisionPage = ref(1);
const supervisionRows = computed(() =>
  tableRows.value.slice(
    (supervisionPage.value - 1) * SUPERVISION_PAGE_SIZE,
    supervisionPage.value * SUPERVISION_PAGE_SIZE,
  ),
);
watch(
  () => tableRows.value.length,
  (total) => {
    const last = Math.max(1, Math.ceil(total / SUPERVISION_PAGE_SIZE));
    if (supervisionPage.value > last) supervisionPage.value = last;
  },
);
const supervisionExpanded = ref<Record<string, boolean>>({});
/** O gesto do momento numa linha da Tabela: o primário (ou o travado, com o cadeado). */
function rowPrimary(card: OrderCardProjection) {
  return (
    cardAffordances(card).find(
      (aff) => aff.priority === "primary" || aff.disabled,
    ) ?? null
  );
}
/** Os outros gestos, que moram na linha aberta. */
function rowSecondary(card: OrderCardProjection) {
  const primary = rowPrimary(card);
  return cardAffordances(card).filter((aff) => aff.ref !== primary?.ref);
}
/** O bloqueio como estado, não como botão morto: quando o gesto travado da linha só
 *  leva o nome do bloqueio ("Pix expirado", "Esperando o lote"), a célula mostra o selo
 *  com esse nome (laudo, P1-16). Quem espera algo que anda sozinho não usa a cor de erro. */
function rowBlock(card: OrderCardProjection) {
  const primary = rowPrimary(card);
  const repeats = lockedButtonRepeatsPill({
    primary,
    primaryLabel: primary?.label ?? "",
    blockLabel: card.advance_block_label,
    blockAnnounced: Boolean(card.advance_block_reason),
  });
  if (!repeats) return null;
  const waits = blockWaits(card);
  return {
    label: blockPillLabel(card.advance_block_label),
    color: waits ? ("neutral" as const) : ("error" as const),
    icon: waits ? "i-lucide-hourglass" : "i-lucide-lock",
  };
}
/** Por que o gesto do momento está travado, escrito na própria célula: o `title` não
 *  existe no toque (sobra do WP-G06, #2710). */
function rowPrimaryReason(card: OrderCardProjection): string {
  const primary = rowPrimary(card);
  return primary?.disabled ? String(primary.reason ?? "").trim() : "";
}
/** Por que os outros gestos da linha estão travados, escrito na linha aberta (WP-G06).
 *  O motivo do gesto do momento já está na célula e não se repete. */
function rowBlockedReasons(card: OrderCardProjection) {
  const said = rowPrimaryReason(card);
  return blockedReasonLines({
    primary: null,
    primaryLabel: "",
    secondary: rowSecondary(card),
    blockAnnounced: false,
  }).filter((line) => line !== said);
}
// A faixa "Aguardando pagamento" que a visão desenha, sob a busca e os filtros (#5189).
// A Lista não a desenha: ali só contam as linhas.
function bandOf(zone: ZoneView): OrderCardProjection[] {
  return view.value === "table" ? [] : triageAwaiting(zone, triageOptions());
}
// Quantos pedidos a busca e os filtros deixam, contando a faixa (#5189): o vazio
// "Nenhum pedido" só vale quando nada ficou na tela.
const visibleCount = computed(() => foundOnBoard(zones.value, triaged, bandOf));
const hasFilter = computed(
  () =>
    query.value.trim() !== "" ||
    channel.value !== "all" ||
    fulfillment.value !== "all",
);
function clearFilters() {
  query.value = "";
  channel.value = "all";
  fulfillment.value = "all";
}

// Encomendas (datas futuras) sob o mesmo triage do board (busca/canal/tipo);
// o sort não se aplica — a ordem canônica é a data combinada.
const triagedPreorders = computed(() =>
  preorders.value
    .map((group) => ({
      ...group,
      cards: triageCards(group.cards, {
        query: query.value,
        channel: channel.value,
        sort: "arrival",
        fulfillment: fulfillment.value,
      }),
    }))
    .filter((group) => group.cards.length),
);
const preordersCount = computed(() =>
  triagedPreorders.value.reduce((n, g) => n + g.cards.length, 0),
);

// ── bulk selection (Arc 4) ──────────────────────────────────────────────────
// Seleção em lote é um MODO (UX-KIT-V2, prévia v4): a caixa saiu do cartão; liga pelo ⋯
// do cabeçalho, pelo ⋯ do cartão ou pelo toque longo, e a barra de ação aparece em cima.
const selectingMode = ref(false);
const selecting = computed(
  () => selectingMode.value || selected.value.size > 0,
);
function startSelection(ref_?: string) {
  selectingMode.value = true;
  if (ref_ && !selected.value.has(ref_))
    selected.value = new Set([...selected.value, ref_]);
}
function stopSelection() {
  selectingMode.value = false;
  selected.value = new Set();
}
const isSelected = (ref_: string) => selected.value.has(ref_);
// A seleção da Tabela é a mesma da barra de lote: a tabela marca, o Set guarda.
const supervisionRowSelection = computed<Record<string, boolean>>({
  get: () => Object.fromEntries([...selected.value].map((ref_) => [ref_, true])),
  set: (next) => {
    selected.value = new Set(Object.keys(next).filter((ref_) => next[ref_]));
  },
});
function toggleSelect(ref_: string) {
  const next = new Set(selected.value);
  if (next.has(ref_)) next.delete(ref_);
  else next.add(ref_);
  selected.value = next;
}
// select-all over the currently visible (triaged) cards.
const visibleRefs = computed(() => tableRows.value.map((r) => r.card.ref));
const allVisibleSelected = computed(
  () =>
    visibleRefs.value.length > 0 &&
    visibleRefs.value.every((r) => selected.value.has(r)),
);
function toggleSelectAll() {
  selected.value = allVisibleSelected.value
    ? new Set()
    : new Set(visibleRefs.value);
}
// A barra de seleção (OperatorBulkBar): a ação principal (Aceitar) e o resto no mesmo
// peso; o × sai do modo de seleção. O recorte vai por extenso ("em Entrega · iFood").
const bulkScope = computed(() =>
  [
    fulfillment.value !== "all"
      ? FULFILLMENT_LABELS[fulfillment.value] ?? ""
      : "",
    channel.value !== "all"
      ? channelLabel(channel.value)
      : "",
  ]
    .filter(Boolean)
    .join(" · "),
);
const bulkItems = computed<OperatorBulkItem[]>(() => [
  ...(confirmableSel.value.length
    ? [{
        label: `Aceitar ${confirmableSel.value.length}`,
        icon: "i-lucide-check",
        primary: true,
        loading: bulkConfirming.value,
        disabled: bulkConfirming.value,
        onSelect: () => void bulkConfirm(),
      }]
    : []),
  ...(advanceableSel.value.length
    ? [{
        label: `Avançar ${advanceableSel.value.length}`,
        icon: "i-lucide-arrow-right",
        loading: bulkAdvancing.value,
        disabled: bulkAdvancing.value,
        onSelect: () => void bulkAdvance(),
      }]
    : []),
  {
    label: allVisibleSelected.value ? "Desmarcar todos" : "Marcar todos",
    icon: allVisibleSelected.value ? "i-lucide-square" : "i-lucide-check-check",
    onSelect: toggleSelectAll,
  },
]);
const confirmableSel = computed(() =>
  bulkableRefs(allCards.value, selected.value, "confirm"),
);
const advanceableSel = computed(() =>
  bulkableRefs(allCards.value, selected.value, "advance"),
);
// Aceitar/Avançar em lote: o botão gira até o último pedido responder (clique nunca
// inerte). Antes ele não mudava nada enquanto a fila de N pedidos andava, e o segundo
// toque parecia o primeiro.
const { run: bulkConfirm, pending: bulkConfirming } = usePendingAction(
  async () => {
    const targets = confirmableSel.value.filter((ref) => !isBusy(ref));
    await confirmMany(targets);
    selected.value = new Set(
      [...selected.value].filter(
        (ref) => !targets.includes(ref) || actionError(ref),
      ),
    );
  },
);
const { run: bulkAdvance, pending: bulkAdvancing } = usePendingAction(
  async () => {
    const targets = advanceableSel.value.filter((ref) => !isBusy(ref));
    await advanceMany(targets);
    selected.value = new Set(
      [...selected.value].filter(
        (ref) => !targets.includes(ref) || actionError(ref),
      ),
    );
  },
);

// A régua da suíte (`useScreen` do kit): mesa no servidor e na hidratação, a largura
// real depois. Decidir a árvore com `useMediaQuery` cru fazia o celular hidratar outra
// árvore na carga direta: a Fila ficava no esqueleto para sempre.
// Ela responde "mesa" até montar, então a barra do topo e a toolbar NÃO decidem por ela
// (o celular desenhava a barra da mesa encavalada até hidratar): `phone-actions`,
// `actions-from="md"` e as classes `max-lg:`/`md:` fazem isso pelo CSS. Daqui só o que
// muda a árvore depois de montar: as colunas que viram abas, a Fila só do `lg` e o
// puxar para atualizar.
const screen = useScreen();
// Celular (abaixo de md): as colunas viram abas.
const isPhone = screen.belowMd;
const hydrated = screen.ready;
// Tablet em pé: três colunas de ~240 px cortavam selo e prazo do cartão. Abaixo do
// lg, com mais de uma coluna aberta, o painel usa as abas do celular.
const isNarrowTablet = computed(
  () => screen.belowLg.value && !screen.belowMd.value,
);
// A aba "Negociação" (só quando há): o pedido do iFood já fora das etapas com
// negociação aberta. É ação pendente do gerente; a Fila do desktop o mostra, e no
// painel em abas ele ficava sem lugar. A Saída do celular é do posto, não do gerente.
const negotiationZone = computed(() =>
  queue.value ? negotiationZoneView(queue.value) : null,
);
const tabZones = computed<ZoneView[]>(() => [
  ...zones.value,
  ...(negotiationZone.value ? [negotiationZone.value] : []),
]);
// Celular (prévia v3 `orders-phone3.html`): Entrada, Preparo e Saída viram abas, uma
// coluna por vez, com a contagem na aba. Abre na que tem pedido novo; sem pedido novo,
// na primeira que tem pedido. O toque do operador manda dali em diante.
const pickedZone = ref<string | null>(null);
const phoneZone = computed(() => {
  if (pickedZone.value && tabZones.value.some((z) => z.key === pickedZone.value))
    return pickedZone.value;
  const intake = zones.value.find((z) => z.key === "intake");
  if (intake && triaged(intake).length) return intake.key;
  return (
    tabZones.value.find((z) => triaged(z).length)?.key ??
    zones.value[0]?.key ??
    "intake"
  );
});

function pickPhoneZone(value: string | number) {
  pickedZone.value = String(value);
}
function pickSort(key: SortKey) {
  sort.value = key;
}
// A Saída no celular (G16, v4 `cozinha-celular` (a)): entrou pelo "Saída" da barra, as
// abas são "Prontos para sair" e "Em preparo" (com o ponto de atraso); pelo "Pedidos",
// as três colunas. Na aba da Saída, o mais antigo expandido e o resto em linhas.
const phoneExitMode = ref(false);
const phoneTabs = computed(() => {
  const byKey = new Map(tabZones.value.map((zone) => [zone.key, zone]));
  const tabs = phoneExitMode.value
    ? [
        { key: "expedition", title: "Prontos para sair" },
        { key: "prep", title: "Em preparo" },
      ]
    : [
        // Em abas, as três etapas aparecem sempre: recolher é gesto das colunas, e a
        // aba do Preparo não pode sumir do tablet porque ele abre recolhido na mesa.
        ...zones.value,
        ...(negotiationZone.value ? [negotiationZone.value] : []),
      ].map((zone) => ({
        key: zone.key,
        title: zone.title,
      }));
  return tabs.flatMap((tab) => {
    const zone = byKey.get(tab.key as ZoneView["key"]);
    return zone ? [{ ...tab, zone, late: lateCount(zone) }] : [];
  });
});
// A aba "Negociação" tem ícone, e no celular fica só com ele e a contagem (o nome
// segue para o leitor de tela): com o nome inteiro, a quarta aba passava da largura.
const phoneTabItems = computed(() =>
  phoneTabs.value.map((tab) => ({
    ...tab,
    value: tab.key,
    label: tab.title,
    icon: tab.key === "negotiation" ? "i-lucide-message-square-warning" : undefined,
    iconOnlyOnPhone: tab.key === "negotiation",
    count: triaged(tab.zone).length,
  })),
);
// Puxe para atualizar (celular) e o aviso dos gestos no fim da lista.
const {
  pull,
  refreshing: pullRefreshing,
  label: pullText,
} = usePullToRefresh(queueViewport, () => refresh(), isPhone);
// Deslizar o cartão para a esquerda (G17): Atender (quem gerencia) e Recusar (pedido novo).
function swipeActions(card: OrderCardProjection): OperatorSwipeAction[] {
  const actions: OperatorSwipeAction[] = [];
  if (canManageOrders.value) {
    actions.push({
      key: "assign",
      label: card.assigned_operator ? "Liberar" : "Atender",
      icon: card.assigned_operator ? "lucide:user-minus" : "lucide:user-plus",
      tone: "info",
      disabled: isBusy(card.ref),
    });
  }
  const reject = cardAffordances(card).find((aff) => aff.ref === "reject");
  if (reject)
    actions.push({
      key: "reject",
      label: "Recusar",
      icon: "lucide:circle-x",
      tone: "danger",
      disabled: isBusy(card.ref) || reject.disabled,
    });
  return actions;
}
function onSwipe(card: OrderCardProjection, key: string) {
  if (key === "assign") onToggleAssign(card);
  else if (key === "reject") openReject(card.ref);
}

// ── colunas ajustáveis e recolhíveis, lembradas por posto (SUITE-UX §16) ──
// O tablet do passe fica só com a Saída: é o mesmo painel, com Entrada e Preparo
// recolhidas numa faixa. Nenhuma ação muda; muda só o que cabe na tela.
const boardLayout = useBoardLayout();
// O sinal de canal decide se a segunda linha do cabeçalho existe. Montar sempre o
// slot #feedback e deixar só o filho vazio criava a faixa horizontal sem conteúdo que
// aparecia acima da toolbar da Saída.
const { attention: channelAttention } = useChannelAttention();
const hasChannelQueueSignal = computed(() =>
  Boolean(channelAttention.value?.queue?.length),
);
const desktopZones = computed(() =>
  zones.value.filter((zone) => boardLayout.isOpen(zone.key)),
);
// As tiras das colunas recolhidas, presas à coluna aberta seguinte (ou, no fim, à
// última): a ordem Entrada · Preparo · Saída não muda quando uma recolhe.
const boardStrips = computed(() => {
  const out: Record<string, { before: BoardStrip[]; after: BoardStrip[] }> = {};
  let pending: BoardStrip[] = [];
  let last = "";
  for (const zone of zones.value) {
    if (boardLayout.isOpen(zone.key)) {
      out[zone.key] = { before: pending, after: [] };
      pending = [];
      last = zone.key;
    } else pending.push(boardStrip(zone, triaged(zone), nowMs.value));
  }
  if (last && pending.length) out[last]!.after = pending;
  return out;
});
const boardAsTabs = computed(
  () =>
    isPhone.value || (isNarrowTablet.value && desktopZones.value.length > 1),
);
const phoneZones = computed(() =>
  tabZones.value.filter((zone) => zone.key === phoneZone.value),
);
const boardSplitterItems = computed(() => {
  const open = desktopZones.value;
  const totalWeight = open.reduce(
    (total, zone) => total + (boardLayout.layout.value[zone.key]?.weight ?? 1),
    0,
  );
  return open.map((zone) => ({
    id: `orders-board-${zone.key}`,
    slot: zone.key,
    defaultSize:
      totalWeight > 0
        ? ((boardLayout.layout.value[zone.key]?.weight ?? 1) / totalWeight) *
          100
        : 100 / Math.max(1, open.length),
    minSize: open.length > 1 ? 18 : 100,
  }));
});
const boardSplitterPersistenceKey = computed(
  () =>
    `orders-board:${boardLayout.station.value || "device"}:${desktopZones.value.map((zone) => zone.key).join("-")}`,
);
// Abriu ou recolheu uma coluna: a largura guardada no navegador para esse conjunto
// sai antes de o Splitter montar, e as abertas voltam a dividir o espaço por igual.
const boardSplitter = ref<{ reset: () => void } | null>(null);
watch(
  boardSplitterPersistenceKey,
  () => boardSplitter.value?.reset(),
  { flush: "pre" },
);
// O índice de estações da Cozinha (estação de Saída) e o posto de saída chegam com
// `?columns=expedition`: o painel abre só com a Saída, e a arrumação fica no posto.
// O parâmetro sai da URL depois de aplicado, para o operador poder abrir as outras.
// O rail usa o mesmo parâmetro: "Pedidos" abre as três colunas (`?columns=all`) e
// "Saída" abre o posto do passe, inclusive com o painel já na tela.
function applyColumnsQuery() {
  const wanted = route.query[BOARD_COLUMNS_QUERY];
  if (wanted !== "expedition" && wanted !== "all") return;
  if (wanted === "expedition") boardLayout.showOnly("expedition");
  else boardLayout.showAll();
  // No celular as colunas são abas: "Saída" abre a Saída da v4 (abas "Prontos para
  // sair" e "Em preparo"); "Pedidos", as três abas na da vez.
  pickedZone.value = wanted === "expedition" ? "expedition" : null;
  phoneExitMode.value = wanted === "expedition";
  const { [BOARD_COLUMNS_QUERY]: _applied, ...rest } = route.query;
  void router.replace({ path: route.path, query: rest });
}
onMounted(applyColumnsQuery);
watch(
  () => route.query[BOARD_COLUMNS_QUERY],
  () => {
    if (route.path === "/") applyColumnsQuery();
  },
);
// O posto de saída é tablet de toque: todo alvo do cartão sobe para 48 px.
// A Fila "Precisa de você" (V4-G4) segue no desktop e no tablet deitado; a casa é o
// Painel. O celular e
// o tablet em pé seguem com as colunas em abas, e o posto Saída com a Saída larga: lá a
// escolha "Fila" vira o Painel. Antes de montar (SSR), vale a escolha guardada.
const queueAvailable = computed(
  () => !boardLayout.exitPost.value && !screen.belowLg.value,
);
const view = computed(() =>
  viewMode.value === "queue" && !queueAvailable.value
    ? "board"
    : viewMode.value,
);
// Três modos de ver o MESMO trabalho, só com ícone (dono, 14/11): Painel, a casa,
// primeiro; depois Fila e Tabela. O nome fica escondido na tela (leitor de tela e
// teste o acham) e aparece na dica: o NuxtTabs não repassa aria-label do item.
const viewTabs = computed(() => [
  { value: "board", icon: "i-lucide-columns-3", title: "Painel" },
  ...(queueAvailable.value
    ? [{ value: "queue", icon: "i-lucide-rows-3", title: "Fila" }]
    : []),
  { value: "table", icon: "i-lucide-table-2", title: "Tabela" },
]);
function pickView(value: string | number) {
  const next = String(value);
  if (next === "queue" || next === "board" || next === "table")
    viewMode.value = next;
}
const exitPostView = computed(
  () => view.value === "board" && boardLayout.exitPost.value && !isPhone.value,
);
// Tablet em pé (e o posto Saída): a linha de cima fica com o essencial; ordenar e a
// visão entram no ⋯, para o cabeçalho não quebrar em duas linhas.
// Só depois de montar: o servidor não sabe a largura, e classe divergente na hidratação
// não é corrigida pelo Vue (o campo ficaria com a largura do servidor).
// Abaixo do xl, título, busca e todos os controles não cabem numa linha (a 1024 px o
// título "Pedidos" virava "Pe…"): ordenar e a visão vão para o ⋯.
const compactHeader = computed(
  () =>
    screen.ready.value &&
    (exitPostView.value || (screen.belowXl.value && !isPhone.value)),
);

// O rail conta o que o painel vê: pedidos novos em Pedidos e o que está na Saída, e
// acende "Saída" quando o posto está só com ela. Fora do painel, a contagem leve do rail.
const rail = useGestorRail();
watch(
  () => ({
    exitPost: isPhone.value
      ? phoneExitMode.value || phoneZone.value === "expedition"
      : boardLayout.exitPost.value,
    intake: zones.value.find((z) => z.key === "intake")?.count ?? 0,
    exit: zones.value.find((z) => z.key === "expedition")?.count ?? 0,
  }),
  (next) => {
    rail.value = { onBoard: true, ...next };
  },
  { immediate: true },
);
onBeforeUnmount(() => {
  rail.value = { ...rail.value, onBoard: false, exitPost: false };
});

// O nome do recebimento no recorte ativo ("Recebimento: Entrega") e no escopo da seleção.
const FULFILLMENT_LABELS: Record<string, string> = { delivery: "Entrega", pickup: "Retirada" };
const channelLabel = (ref: string) => channels.value.find((option) => option.ref === ref)?.label ?? ref;
// O relógio do painel é o do servidor: ancora no `generated_at` da última leitura
// boa. Ancorava no primeiro pedido novo, e sem pedido novo (a maior parte do dia) caía
// no relógio do dispositivo: um tablet adiantado dava todo mundo por atrasado.
const serverNow = computed(() => readMetadata.value?.generated_at ?? "");
const nowMs = useNowTick(() => serverNow.value);
function zoneNext(zone: ZoneView): string {
  return zone.key === "expedition" ? nextOutRef(triaged(zone)) : "";
}
// A Saída do celular: o ato do "Próximo" ao alcance do polegar, na ação da base da
// suíte (`OperatorActionBar`, no rodapé do painel, depois da área que rola). É o mesmo
// botão largo do cartão e o mesmo deslize à direita, por outro caminho: o mesmo
// `onAction`. Com a seleção ligada, a base é da barra de seleção.
const exitBaseAction = computed<OperatorActionBarAction | null>(() => {
  if (!isPhone.value || view.value !== "board" || selecting.value) return null;
  const zone = zones.value.find((z) => z.key === "expedition");
  if (!zone || phoneZone.value !== "expedition") return null;
  const nextRef = zoneNext(zone);
  const card = triaged(zone).find((c) => c.ref === nextRef);
  const gesture = card ? exitGesture(card) : null;
  if (!card || !gesture) return null;
  return {
    label: gesture.label,
    icon: "i-lucide-hand-platter",
    loading: isBusy(card.ref),
    onSelect: () => {
      if (!isBusy(card.ref)) onAction(card.ref, gesture.action);
    },
  };
});
// A coluna sozinha na tela (posto Saída) usa a largura: grade de cartões, não fila única.
function wideColumn(key: string): boolean {
  return !isPhone.value && key === "expedition" && boardLayout.exitPost.value;
}
function onStationReady(card: OrderCardProjection, stationRef: string) {
  if (card.kitchen)
    void markStationReady(card.ref, stationRef);
}
function onStationReprint(card: OrderCardProjection, stationRef: string) {
  if (card.kitchen)
    void reprintStation(card.ref, stationRef);
}
function lateCount(zone: ZoneView): number {
  return triaged(zone).filter((card) => timerTone(card.timer_class) === "late")
    .length;
}
const shortcutHint = (key: string) =>
  String(BOARD_ZONE_KEYS.indexOf(key as (typeof BOARD_ZONE_KEYS)[number]) + 1);

// ── a Fila "Precisa de você" (V4-G4) ────────────────────────────────────────
// Os mesmos recortes do painel (busca, canal, Entrega/Retirada), mais as encomendas
// que ainda pedem aceite. O foco começa no mais urgente; ↑/↓ andam, Enter faz o gesto.
// A Fila também recebe o pedido em negociação no iFood, inclusive o já entregue (o
// cliente reclama depois): ele espera uma resposta como qualquer outro (dono, 07/10).
// O pedido que só espera o Pix ou o cartão (DEV-2026-091) sai da coluna Novos, mas a
// Fila o recebe para a faixa "Aguardando pagamento" (o `QueueView` o tira da lista).
const awaitingCards = computed<OrderCardProjection[]>(() => {
  const intake = zones.value.find((zone) => zone.key === "intake");
  return intake?.awaiting?.length ? triaged({ ...intake, cards: intake.awaiting }) : [];
});
const queueCards = computed<OrderCardProjection[]>(() => {
  const cards = [
    ...tableRows.value.map((row) => row.card),
    ...triagedPreorders.value.flatMap((group) => group.cards),
    ...awaitingCards.value,
  ];
  const seen = new Set(cards.map((card) => card.ref));
  return [
    ...cards,
    ...negotiationCards.value.filter((card) => !seen.has(card.ref)),
  ];
});
// O que as setas alcançam: o que a Fila mostra (em "Precisa de você", os 4 em foco).
const queueOrder = computed(() => {
  const order = queueItems(queueCards.value, nowMs.value, {
    scope: scope.value,
    sort: queueSort.value,
  }).map((item) => item.card);
  return scope.value === "attention" ? order.slice(0, QUEUE_FOCUS) : order;
});
// A trilha do anterior/próximo do pedido (fase 2, `OperatorRecordNav`): a ordem que
// esta tela mostra, com o recorte (escopo, busca, canal, ordenação). Na Fila, todos
// do escopo, não só os em foco: "3 de 18" conta o que o escopo tem.
const { remember: rememberTrail } = useRecordTrail(ORDERS_QUEUE_TRAIL);
const trailRefs = computed(() =>
  (view.value === "queue"
    ? queueItems(queueCards.value, nowMs.value, {
        scope: scope.value,
        sort: queueSort.value,
      }).map((item) => item.card.ref)
    : tableRows.value.map((row) => row.card.ref)
  ).join("\n"),
);
watch(
  trailRefs,
  (refs) =>
    rememberTrail(refs ? refs.split("\n") : [], {
      from: route.fullPath,
      label: "Pedidos",
    }),
  { immediate: true },
);
const scopeCounts = computed(() =>
  queueScopeCounts(queueCards.value, nowMs.value),
);
const QUEUE_SCOPES: { key: QueueScope; label: string }[] = [
  { key: "attention", label: "Precisa de você" },
  { key: "all", label: "Todos" },
  { key: "late", label: "Atrasados" },
];
const queueScopeTabs = computed(() =>
  QUEUE_SCOPES.map((option) => ({
    key: option.key,
    label: option.label,
    count: scopeCounts.value[option.key],
  })),
);
const boardScopeCounts = computed(() =>
  queueScopeCounts(
    zones.value.flatMap((zone) => zone.cards),
    nowMs.value,
  ),
);
const boardScopeTabs = computed(() =>
  (["all", "attention", "late"] as const).map((key) => ({
    key,
    label: QUEUE_SCOPES.find((option) => option.key === key)!.label,
    count: boardScopeCounts.value[key],
  })),
);
function pickBoardScope(value: string | number) {
  if (value === "attention" || value === "all" || value === "late")
    boardScope.value = value;
}
// O que a Saída do sistema fez sozinho e ainda se desfaz: a faixa abaixo do cabeçalho.
const systemUndoLines = computed(() =>
  (queue.value?.awareness?.system_actions ?? []).filter(
    (line) => Boolean(line.undo_action) && Date.parse(line.undo_until_iso) > nowMs.value,
  ),
);
const boardDesk = computed(() => view.value === "board" && !boardAsTabs.value);
const showSystemBand = computed(() => boardDesk.value && systemUndoLines.value.length > 0);
function pickScope(value: string | number) {
  if (value === "attention" || value === "all" || value === "late")
    scope.value = value;
}
function pickFulfillment(value: string | number) {
  if (value === "all" || value === "delivery" || value === "pickup")
    fulfillment.value = value;
}
// O filtro único da suíte (dono, 04/11/2026): o recebimento e o canal como campos de
// escolha única, e os favoritos da pessoa. É o ÚNICO lugar desses recortes, na mesa e no
// celular: não há abas nem seletor de canal paralelos.
const panelDimensions = computed<FilterDimension[]>(() => [
  {
    id: "fulfillment",
    label: "Recebimento",
    type: "single-select",
    options: [
      { value: "delivery", label: "Entrega", count: fulfillment_.value.delivery },
      { value: "pickup", label: "Retirada", count: fulfillment_.value.pickup },
    ],
  },
  {
    id: "channel",
    label: "Canal",
    type: "single-select",
    options: channels.value.map((option) => ({ value: option.ref, label: option.label, count: option.count })),
  },
]);
const panelFilters = computed<ActiveFilters>({
  get: () => ({
    ...(fulfillment.value !== "all" ? { fulfillment: [fulfillment.value] } : {}),
    ...(channel.value !== "all" ? { channel: [channel.value] } : {}),
  }),
  set: (next) => {
    pickFulfillment(next.fulfillment?.[0] ?? "all");
    channel.value = next.channel?.[0] ?? "all";
  },
});
// As ações da fila no celular, em dados para o kit: o "Visto" (e o som bloqueado)
// disputam a vaga de ícone com a Busca e vencem enquanto valem; o resto vai para o ⋯.
// Declaradas sempre (`phone-actions`): o kit as mostra só abaixo de `sm`, pelo CSS, e o
// servidor já desenha a barra do celular (sem o flash da mesa antes de montar).
const phoneHeaderActions = computed(() => {
  return [
    ...(attentionPending.value && !exitPostView.value
      ? [{ label: "Visto", icon: "i-lucide-check", priority: 1, onSelect: () => acknowledgeAttention() }]
      : []),
    {
      label:
        soundOn.value && soundBlocked.value
          ? "Som bloqueado: ativar"
          : soundOn.value
            ? "Som ligado: desligar"
            : "Som desligado: ligar",
      icon: soundOn.value && !soundBlocked.value ? "i-lucide-volume-2" : "i-lucide-volume-x",
      ...(soundOn.value && soundBlocked.value ? { priority: 2 } : {}),
      onSelect: () => handleSoundAction(),
    },
    { label: "Atualizar", icon: "i-lucide-refresh-cw", onSelect: () => void refresh() },
    {
      label: selecting.value ? EXIT_SELECTION_LABEL : "Selecionar pedidos",
      icon: "i-lucide-list-checks",
      onSelect: () => (selecting.value ? stopSelection() : startSelection()),
    },
    { label: "Exportar CSV", icon: "i-lucide-download", onSelect: () => exportCsv() },
    { label: "Imprimir pedidos", icon: "i-lucide-printer", onSelect: () => printQueue() },
  ];
});
// Os recortes ativos (chips removíveis abaixo da linha e o número no "Filtros").
const activeFilters = computed(() => [
  ...(fulfillment.value !== "all"
    ? [{
        key: "fulfillment",
        label: `Recebimento: ${FULFILLMENT_LABELS[fulfillment.value] ?? fulfillment.value}`,
        remove: () => pickFulfillment("all"),
      }]
    : []),
  ...(channel.value !== "all"
    ? [{
        key: "channel",
        label: `Canal: ${channelLabel(channel.value)}`,
        remove: () => (channel.value = "all"),
      }]
    : []),
]);
const queueSortLabel = computed(
  () =>
    QUEUE_SORT_OPTIONS.find((o) => o.key === queueSort.value)?.label ??
    "Urgência",
);
function pickQueueSort(key: QueueSort) {
  queueSort.value = key;
}
// A tecla A aceita o pedido novo em foco; sem ele, o pedido novo mais urgente da Fila.
const acceptRef = computed(() => {
  const confirmable = (card: OrderCardProjection) =>
    card.attention === "confirm" && card.can_confirm;
  const focused = queueOrder.value.find(
    (card) => card.ref === queueFocus.value,
  );
  if (focused && confirmable(focused)) return focused.ref;
  return queueOrder.value.find(confirmable)?.ref ?? "";
});
const queueFocusPicked = ref("");
const queueFocus = computed(() => {
  const refs = queueOrder.value.map((card) => card.ref);
  return refs.includes(queueFocusPicked.value)
    ? queueFocusPicked.value
    : (refs[0] ?? "");
});
function queueKey(e: KeyboardEvent): boolean {
  const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  if (key === "g" && queueAvailable.value) {
    e.preventDefault();
    viewMode.value = "queue";
    return true;
  }
  if (key === "l") {
    e.preventDefault();
    viewMode.value = "table";
    return true;
  }
  if (view.value !== "queue") return false;
  const order = queueOrder.value;
  const index = order.findIndex((card) => card.ref === queueFocus.value);
  if (key === "ArrowDown" || key === "ArrowUp") {
    if (!order.length) return false;
    e.preventDefault();
    const next =
      key === "ArrowDown"
        ? Math.min(order.length - 1, index + 1)
        : Math.max(0, index - 1);
    queueFocusPicked.value = order[next]!.ref;
    document
      .querySelector(`[data-queue-ref="${CSS.escape(order[next]!.ref)}"]`)
      ?.scrollIntoView({ block: "nearest" });
    return true;
  }
  if (key === "a" && acceptRef.value && !isBusy(acceptRef.value)) {
    e.preventDefault();
    onAction(acceptRef.value, "confirm");
    return true;
  }
  const card = order[index];
  if (!card || isBusy(card.ref)) return false;
  if (
    key === "Enter" &&
    !(e.target as HTMLElement | null)?.closest(
      "button, a, input, textarea, select",
    )
  ) {
    const item = queueItems([card], nowMs.value)[0];
    if (card.attention === "station") {
      const station = card.kitchen?.stations.find((s) => s.can_mark_ready);
      if (!station) return false;
      e.preventDefault();
      onStationReady(card, station.station_ref);
      return true;
    }
    const primary = item ? queueGesture(item).primary : null;
    if (!primary || primary.disabled) return false;
    e.preventDefault();
    onAction(card.ref, primary.ref);
    return true;
  }
  return false;
}

// keyboard shortcuts (Arc 3): / search · r refresh · v view · s sort · Esc clear ·
// 1/2/3 recolhem ou abrem Entrada, Preparo e Saída.
// Pure mapping in resolveShortcut; here we run the effects and skip while typing.
const searchInput = ref<{ focus: () => void } | null>(null);
function onKeydown(e: KeyboardEvent) {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const el = e.target as HTMLElement | null;
  const typing =
    !!el &&
    (el.tagName === "INPUT" ||
      el.tagName === "TEXTAREA" ||
      el.isContentEditable);
  const column =
    view.value === "board" ? queueColumnForKey(e.key, boardLayout.keys) : null;
  if (column) {
    // Com um diálogo aberto a tecla é do diálogo, não do painel atrás dele.
    if (
      typing ||
      rejectRef.value ||
      settleRef.value ||
      dispatchRef.value ||
      courierBackRef.value
    )
      return;
    e.preventDefault();
    boardLayout.toggle(column);
    return;
  }
  // A Fila: F e T trocam a visão; na Fila, ↑/↓ andam, Enter faz o gesto do item em
  // foco e A aceita o pedido novo em foco. O R continua sendo "atualizar".
  if (
    !typing &&
    !rejectRef.value &&
    !settleRef.value &&
    !dispatchRef.value &&
    !courierBackRef.value &&
    queueKey(e)
  )
    return;
  const shortcut = resolveShortcut(e.key);
  if (!shortcut) return;
  // While typing, only Escape (clear-filters / blur) is honoured.
  if (typing && shortcut !== "clear-filters") return;
  switch (shortcut) {
    case "focus-search":
      e.preventDefault();
      searchInput.value?.focus();
      break;
    case "refresh":
      refresh();
      break;
    case "toggle-view":
      // V: as três colunas (Entrada, Preparo, Saída) e de volta à Fila.
      viewMode.value =
        view.value === "board"
          ? queueAvailable.value
            ? "queue"
            : "table"
          : "board";
      break;
    case "cycle-sort":
      sort.value = nextSort(sort.value);
      break;
    case "clear-filters":
      if (selecting.value && !typing) stopSelection();
      query.value = "";
      channel.value = "all";
      fulfillment.value = "all";
      if (typing) (el as HTMLElement).blur();
      break;
  }
}
onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));

// reject dialog: o MESMO `OrderReasonDialog` do detalhe (beta 06/11: o painel tinha
// um diálogo próprio, com texto livre). Uma lista de motivos em qualquer canal; no
// iFood o diálogo esconde o que o iFood não oferece.
const rejectRef = ref<string | null>(null);
// O diálogo diz quando há motivo escolhido ou texto; ele mesmo pede confirmação ao
// fechar, e a página guarda só a saída por rota e por recarga.
const rejectDirty = ref(false);
const confirmDiscard = useConfirm();
// Recusar sem surpresa (WP-G06): ao abrir, o diálogo lê o detalhe do pedido para dizer
// o que acontece com o dinheiro (o cartão não tem esse fato, e não ganha). A falha da
// recusa fica guardada aqui e aparece DENTRO do diálogo: o aviso do cartão está atrás
// dele.
const rejectRead = useOrderReasonRead();
const rejectError = ref("");
const rejectErrorField = ref("");
function closeReject() {
  if (rejectRef.value && isBusy(rejectRef.value)) return;
  rejectRef.value = null;
  rejectDirty.value = false;
  rejectError.value = "";
  rejectErrorField.value = "";
  rejectRead.clear();
}
onBeforeRouteLeave(
  () =>
    !rejectDirty.value ||
    confirmDiscard({
      title: "Sair sem recusar o pedido?",
      description:
        "O motivo que você escolheu se perde, e o pedido não é recusado.",
      confirmLabel: "Descartar e sair",
      cancelLabel: "Continuar escolhendo",
    }),
);
function beforeUnload(event: BeforeUnloadEvent) {
  if (!rejectDirty.value) return;
  event.preventDefault();
  event.returnValue = "";
}
onMounted(() => window.addEventListener("beforeunload", beforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", beforeUnload));
// O pedido do diálogo: o cartão diz quem é na hora em que o diálogo abre; o detalhe,
// quando chega, vale por cima (e continua valendo se o cartão sair do painel).
const rejectOrder = computed<ReasonOrderFacts | null>(() => {
  const ref_ = rejectRef.value;
  if (!ref_) return null;
  const card = allCards.value.find((c) => c.ref === ref_);
  return { ...card, ...rejectRead.order.value, ref: ref_ };
});
const isMarketplaceReject = computed(
  () => rejectOrder.value?.channel_ref === "ifood",
);
function openReject(ref_: string) {
  rejectRef.value = ref_;
  rejectError.value = "";
  rejectErrorField.value = "";
  void rejectRead.read(ref_);
}
async function confirmReject(payload: { reasonKey: string; internalNote: string }) {
  const ref_ = rejectRef.value;
  if (!ref_ || isBusy(ref_)) return;
  rejectError.value = "";
  rejectErrorField.value = "";
  if (await reject(ref_, payload)) {
    closeReject();
    return;
  }
  // O diálogo continua aberto, com o motivo escolhido e a frase da falha.
  rejectError.value = actionError(ref_);
  rejectErrorField.value = actionErrorField(ref_);
}

// settle-cash dialog (needs an amount; and, when the courier took change from
// the drawer, how much of it came back — zero included; the server requires it).
const settleRef = ref<string | null>(null);
const cashDrafts = useOrderCashDrafts();
const settleCard = computed(
  () => allCards.value.find((c) => c.ref === settleRef.value) ?? null,
);
const settleAction = computed(() =>
  settleCard.value?.actions.find(
    (action) => action.ref === "settle-delivery-cash",
  ),
);
const settlementDraft = computed(() => {
  const initial = {
    amount: "",
    changeBack: settleCard.value?.change_back_pending
      ? moneyInput(changeBackSuggestionQ(settleCard.value))
      : "",
    equipmentBack: false,
    revision: String(settleAction.value?.payload_schema.base_revision || ""),
    custody: String(settleAction.value?.confirmation.description || ""),
  };
  return (
    (settleRef.value ? cashDrafts.settlements.value[settleRef.value] : null) ??
    initial
  );
});
const settleAmount = computed({
  get: () => settlementDraft.value.amount,
  set: (v: string) => {
    settlementDraft.value.amount = v;
  },
});
const settleChangeBack = computed({
  get: () => settlementDraft.value.changeBack,
  set: (v: string) => {
    settlementDraft.value.changeBack = v;
  },
});
const settleEquipmentBack = computed({
  get: () => settlementDraft.value.equipmentBack,
  set: (v: boolean) => {
    settlementDraft.value.equipmentBack = v;
  },
});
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
const settleAsksChangeBack = computed(() =>
  Boolean(settleCard.value?.change_back_pending),
);
const settleAsksEquipment = computed(() =>
  Boolean(settleCard.value?.equipment_back_pending),
);
function openSettle(ref_: string) {
  settleRef.value = ref_;
  cashDrafts.settlement(ref_, settlementDraft.value);
}
async function confirmSettle() {
  const ref_ = settleRef.value;
  if (!ref_) return;
  const changeBack = settleAsksChangeBack.value
    ? settleChangeBack.value.trim() || "0"
    : undefined;
  const ok = await settleCash(
    ref_,
    settleAmount.value.trim(),
    changeBack,
    settleAsksEquipment.value && settleEquipmentBack.value,
    settleRevision.value,
  );
  if (ok) {
    cashDrafts.clear("settlement", ref_);
    settleRef.value = null;
  }
}

// Saída para entrega: um toque quando não há o que perguntar (a maquininha
// livre é escolhida sozinha); senão, o diálogo (troco, ir junto, qual maquininha,
// ou onde elas estão). Os passos saem em ordem: quem abre a saída primeiro.
const dispatchRef = ref<string | null>(null);
const dispatchCard = computed(
  () => allCards.value.find((c) => c.ref === dispatchRef.value) ?? null,
);
async function runDispatch(steps: DispatchStep[]) {
  for (const step of steps) {
    const ok = await advance(
      step.ref,
      step.changeOut,
      step.equipment,
      step.tripRef,
    );
    if (!ok) return false;
  }
  return true;
}
async function onDispatch(steps: DispatchStep[]) {
  if (await runDispatch(steps)) dispatchRef.value = null;
}

// "Entregador voltou": confirma o que deve estar na mão e fecha a saída inteira.
const courierBackRef = ref<string | null>(null);
const courierBackCard = computed(
  () => allCards.value.find((c) => c.ref === courierBackRef.value) ?? null,
);
async function confirmCourierBack() {
  const ref_ = courierBackRef.value;
  if (!ref_) return;
  if (await courierBack(ref_)) courierBackRef.value = null;
}
function courierBackDifferent() {
  const card = courierBackCard.value;
  courierBackRef.value = null;
  if (!card) return;
  if (card.can_settle_delivery_cash) openSettle(card.ref);
  else navigateTo(`/${card.ref}`);
}

function onAdvanceAction(ref_: string) {
  const card = allCards.value.find((c) => c.ref === ref_);
  if (card?.next_status !== "dispatched") advance(ref_);
  else {
    const steps = oneTapDispatch(card, allCards.value);
    if (steps) runDispatch(steps);
    else dispatchRef.value = card.ref;
  }
}

function onAction(ref_: string, action: AffordanceRef) {
  if (action === "confirm") confirm(ref_);
  else if (action === "advance") onAdvanceAction(ref_);
  else if (action === "courier_back") courierBackRef.value = ref_;
  else if (action === "reject") openReject(ref_);
  else if (action === "settle_cash") openSettle(ref_);
  else if (action === "equipment_back") equipmentBack(ref_);
  else if (action === "undo_handoff") undoHandoff(ref_);
  else if (action === "undo_ready") undoReady(ref_);
  else if (action === "dismiss_courier_reminder")
    void dismissCourierReminder(ref_);
  else if (action === "ifood_accept_retry") retryIFoodAccept(ref_);
  else if (action === "resolve_promise") openResolve(ref_);
  else if (action === "call_courier") void courierCall.open(ref_);
}

// "Resolver" a promessa em risco (WP-G08): UM diálogo para o painel inteiro (cartão,
// Fila e Tabela), aberto com o pedido que foi tocado. Ele lê as escolhas ao abrir; o
// cartão não leva o contato do cliente. Tirar o item grava dali e a leitura do painel
// se refaz; cancelar o pedido inteiro segue para o pedido, que abre o cancelar com
// motivo e dinheiro (o MESMO diálogo do menu).
const resolveRef = ref("");
const resolveOpen = ref(false);
function openResolve(ref_: string) {
  resolveRef.value = ref_;
  resolveOpen.value = true;
}
function cancelFromResolve(ref_: string) {
  void navigateTo(`/${ref_}${CANCEL_HASH}`);
}
// "Avisar o cliente": o envio mora no detalhe do pedido, que abre o diálogo do G07 com
// o aviso e os itens em risco marcados.
function notifyFromResolve(ref_: string, pick: NoticePick) {
  void navigateTo(`/${ref_}${notifyHash(pick)}`);
}

// O interruptor do canal na coluna da Fila (G09): o MESMO diálogo de Canais, com
// período, motivo e a aprovação do gerente; a leitura da Fila se refaz depois.
const menuChannels = computed(
  () => queue.value?.awareness?.menu_channels ?? [],
);
const switchRef = ref<string | null>(null);
const switchTarget = computed(
  () =>
    menuChannels.value.find((row) => row.ref === switchRef.value)?.switch ??
    null,
);
const { switchChannel, isSwitching } = useChannelSwitch(
  (ref_) => menuChannels.value.find((row) => row.ref === ref_)?.switch,
  () => refresh(),
);
const submitSwitch = (
  request: Parameters<typeof switchChannel>[1],
  approval?: Record<string, string>,
) => switchChannel(switchRef.value!, request, approval);

// claim/release an order ("estou atendendo").
function onToggleAssign(card: OrderCardProjection) {
  if (card.assigned_operator) unassign(card.ref);
  else assign(card.ref);
}

// ── export / print (Arc 5) ───────────────────────────────────────────────
// CSV of the current (triaged) queue for a shift handover; print uses the
// browser dialog (the print stylesheet hides the chrome and shows the table).
function exportCsv() {
  const csv = rowsToCsv(tableRows.value);
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const stamp = new Date()
    .toISOString()
    .slice(0, 16)
    .replace("T", "-")
    .replace(":", "h");
  const a = document.createElement("a");
  a.href = url;
  a.download = `pedidos-${stamp}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}
function printQueue() {
  window.print();
}
// A linha do chão no celular (modelo de navegação, 31/10/2026): o ⋮ dela leva as MESMAS
// ações do ⋯ do celular (som, atualizar, selecionar, exportar, imprimir).
// O aviso não é só de pedido novo: toca para o pedido que acabou de ter algo a fazer, em
// qualquer zona. A pílula diz qual é, com o mesmo status que o cartão mostra (a zona
// mentia: um pedido já na rua aparecia como "pronto para sair"), e Ver leva à zona dele.
const attention = computed(() => {
  const found = attentionCard(zones.value, preorders.value, attentionRef.value);
  const card = found?.card;
  return {
    zone: found ? found.zone : "intake",
    code: card ? queueCode(card) : "",
    what:
      card && isStageLate(card, nowMs.value)
        ? stageLateMessage(card)
        : (card?.attention === "promise" && promiseRisk(card)?.label) || card?.status_label || "Pedido para tratar",
  };
});
// Ver: abre a zona do pedido. Na Saída, fica nela se o pedido é da Saída ou do preparo;
// senão sai do posto e abre Pedidos (o selo muda junto). A encomenda dos próximos dias não
// mora em zona nenhuma: abre o pedido, na faixa da promessa que fez o aviso tocar.
async function seeAttention() {
  const zone = attention.value.zone;
  if (!zone) {
    // Quem só expede não abre o pedido: vai até a linha dele na lista de Encomendas.
    if (canManageOrders.value) return void navigateTo(`/${attentionRef.value}${PROMISE_HASH}`);
    const target = await bringOnScreen(attentionRef.value);
    if (target) revealFocus(target);
    return;
  }
  if (phoneExitMode.value && zone !== "expedition" && zone !== "prep") phoneExitMode.value = false;
  pickPhoneZone(zone);
}
// O X da pílula dispensa o aviso só nesta montagem (a regra do kit, `useAlertDismissals`):
// o próximo pedido que pedir atenção traz a pílula de volta. Visto continua sendo o "eu vi,
// pode parar de avisar".
const notices = useAlertDismissals();

// A encomenda recém-aceita (WP-G03): sai das colunas do dia e vai morar na lista
// "Encomendas", abaixo da dobra. O aviso diz para onde ela foi e em que dia, e leva
// até a linha. Sem ele, depois do aceite o painel dizia só "Nenhum pedido novo agora.".
const acceptedPreorder = ref<AcceptedPreorder | null>(null);
watch(queue, (after, before) => {
  const [accepted] = acceptedIntoPreorders(before ?? null, after ?? null);
  if (accepted) acceptedPreorder.value = accepted;
  else if (
    acceptedPreorder.value &&
    !(after?.preorders ?? []).some((card) => card.ref === acceptedPreorder.value?.ref)
  )
    acceptedPreorder.value = null;
});
const { reveal: revealFocus } = useNextFocus();
function showAcceptedPreorder() {
  if (acceptedPreorder.value) revealFocus(preorderFocusKey(acceptedPreorder.value.ref));
}
// Promessa em risco (WP-G08): enquanto houver pedido cuja reserva perdeu o lastro, o
// cabeçalho diz quantos são e leva ao primeiro. Conta o painel inteiro, sem os filtros
// da tela: a encomenda de amanhã que perdeu o lote mora abaixo da dobra, e era ali que
// ela ficava quieta (P0-1). Os de hoje primeiro; depois as encomendas, por data.
const promiseAlert = computed(() =>
  promiseRiskAlert(
    [
      ...zones.value.flatMap((zone) => zone.cards),
      ...preorders.value.flatMap((group) => group.cards),
    ],
    { canOpen: canManageOrders.value },
  ),
);
// O pedido como a tela o desenha agora: o cartão do quadro, a linha da Fila ou da
// Tabela e, depois, a linha da lista de Encomendas. Só conta o que está de fato
// desenhado: a forma que o CSS esconde nesta largura não é destino.
function findOnScreen(ref_: string): HTMLElement | null {
  for (const key of orderFocusKeys(ref_)) {
    const drawn = [
      ...document.querySelectorAll<HTMLElement>(focusTargetSelector(key)),
    ].find((element) => element.getClientRects().length > 0);
    if (drawn) return drawn;
  }
  return null;
}
const bringOnScreen = useBringOnScreen({ find: findOnScreen, hasFilter, clearFilters });
// Um pedido só, com o "Resolver" aberto para a conta: o diálogo abre aqui mesmo. Sem
// ele, abre o pedido, na faixa que tem as saídas. Vários: a tela vai até
// o primeiro (o cartão, a linha da Fila ou a da lista de Encomendas). Se ele não está
// à vista (um filtro o tirou da tela), o aviso abre o pedido: botão de aviso nunca
// fica sem efeito.
async function showPromiseRisk() {
  const alert = promiseAlert.value;
  if (!alert) return;
  const open = () => navigateTo(`/${alert.firstRef}${PROMISE_HASH}`);
  if (alert.opensResolver) return openResolve(alert.firstRef);
  if (alert.opensOrder) return void open();
  let target = findOnScreen(alert.firstRef);
  const zone = zones.value.find((z) =>
    z.cards.some((card) => card.ref === alert.firstRef),
  );
  if (!target && zone) {
    // No celular e no tablet as etapas são abas: a do pedido abre antes.
    if (phoneExitMode.value && zone.key !== "expedition" && zone.key !== "prep")
      phoneExitMode.value = false;
    pickPhoneZone(zone.key);
    await nextTick();
    target = findOnScreen(alert.firstRef);
  }
  if (!target && !canManageOrders.value) target = await bringOnScreen(alert.firstRef);
  if (target) revealFocus(target);
  else if (canManageOrders.value) void open();
}
// O pedido de depois do aceite parado além da meta da etapa (DEV-2026-1383): um aviso
// por pedido, com o que houve, o efeito e o gesto; some quando o pedido anda.
const stageLateCards = computed(() => stageLateOrders(queue.value, nowMs.value));
// "Ver pedido": quem gerencia abre o pedido (os gestos moram lá); quem só expede vai ao cartão.
async function showStageLate(ref_: string) {
  if (canManageOrders.value) return void navigateTo(`/${ref_}`);
  const target = await bringOnScreen(ref_);
  if (target) return revealFocus(target);
  const zone = zones.value.find((z) => z.cards.some((card) => card.ref === ref_));
  if (zone) pickPhoneZone(zone.key);
}
// Os avisos moram nas `alerts` do cabeçalho (o lugar declarado do kit): ficam fixos com
// ele, fecham no X e não rolam com o conteúdo. O `id` leva os pedidos: outra encomenda
// aceita, ou outro pedido em risco, é aviso novo, e o que foi fechado volta. A promessa
// em risco vem primeiro: o cabeçalho mostra um aviso inteiro e resume o resto.
const promiseScreenAlert = computed<OperatorScreenAlert | null>(() => {
  const risk = promiseAlert.value;
  if (!risk) return null;
  return {
    id: risk.id,
    color: "error",
    icon: "i-lucide-package-x",
    title: risk.title,
    description: risk.description,
    action: { label: risk.actionLabel, onSelect: () => void showPromiseRisk() },
  };
});
const screenAlerts = computed<OperatorScreenAlert[]>(() => {
  const alerts = promiseScreenAlert.value ? [promiseScreenAlert.value] : [];
  if (acceptedPreorder.value)
    alerts.push({
      id: `preorder-accepted:${acceptedPreorder.value.ref}`,
      color: "info",
      icon: "i-lucide-calendar-check",
      title: acceptedPreorder.value.message,
      action: { label: "Ver em Encomendas", onSelect: showAcceptedPreorder },
    });
  for (const card of stageLateCards.value)
    alerts.push({
      id: `stage-late:${card.ref}:${card.attention}`,
      color: "warning",
      icon: "i-lucide-timer-off",
      title: stageLateMessage(card),
      action: { label: "Ver pedido", onSelect: () => void showStageLate(card.ref) },
    });
  return alerts;
});
// "Falha ao atualizar os pedidos" fecha e volta na próxima leitura que falhar: cada falha nova
// (outro erro) é outra chave.
const queueFailures = ref(0);
watch(error, (now, before) => {
  if (now && now !== before) queueFailures.value += 1;
});
// O ⋮ da linha do chão: as ações da fila e, em grupos próprios, Ordenar e Ver como (não
// são filtro: ficam fora do painel). No celular a Fila não existe: Painel ou Tabela.
const compactOptions = computed(() => [
  phoneHeaderActions.value.map(({ priority: _p, ...item }) => item),
  ...(phoneExitMode.value
    ? []
    : [
        [
          { type: "label" as const, label: "Ordenar" },
          ...sortMenuItems.value,
        ],
        [
          { type: "label" as const, label: "Ver como" },
          ...(
            [
              { key: "board", label: "Painel", icon: "i-lucide-columns-3" },
              { key: "table", label: "Tabela", icon: "i-lucide-table-2" },
            ] as const
          ).map((option) => ({
            label: option.label,
            icon: view.value === option.key ? "i-lucide-check" : option.icon,
            onSelect: () => (viewMode.value = option.key),
          })),
        ],
      ]),
]);
// O total conta a faixa "Aguardando pagamento" onde a visão a desenha, como a
// contagem da busca (#5189).
const compactTotal = computed(() =>
  zones.value.reduce(
    (n, z) => n + z.cards.length + (view.value === "table" ? 0 : (z.awaiting?.length ?? 0)),
    0,
  ),
);
const compactFilterLabel = computed(() => activeFilters.value.map((f) => f.label).join(', '));
function compactClear() {
  query.value = "";
  channel.value = "all";
  fulfillment.value = "all";
}
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col" data-compact-page>
    <!-- Cabeçalho de UMA linha (UX-KIT-V2, prévia v4 `gestor-fila4.html`): título, ao vivo,
         busca e poucos controles (som, ordenar, visão, ⋯). Atualizar, exportar, imprimir,
         a seleção em lote e a última leitura útil moram no ⋯; Visto aparece aqui só
         enquanto há pedido novo esperando. No posto Saída (`gestor-colunas4.html`):
         "Visão: Saída", "Mostrar as 3 colunas" e o som; o resto no ⋯. -->
    <OperatorCompactBar
      title="Pedidos"
      :tone="liveTone"
      :time="readClock"
      :conn-label="error ? 'Atualização falhou' : realtimeView.label"
      :query="query"
      search-button-label="Buscar por código, cliente ou item"
      :filter-active="channel !== 'all' || fulfillment !== 'all'"
      :filter-label="compactFilterLabel"
      :summary="visibleCount + ' de ' + compactTotal + ' pedidos no painel.'"
      :options="compactOptions"
      @clear="compactClear"
    >
      <!-- O filtro único da suíte (dono, 04/11/2026): o ícone na linha, antes da busca, com
           o número no canto, como o sino. Ordenar e Ver como moram no ⋮. -->
      <template v-if="!phoneExitMode" #filter-panel>
        <OperatorFilterPanel
          v-model="panelFilters"
          :dimensions="panelDimensions"
          trigger="icon"
          :chips="false"
          surface="orders"
          screen="queue"
          data-queue-filters-compact
        />
      </template>
    </OperatorCompactBar>
    <!-- Sem conexão segue EXPLÍCITO (cor + texto), não só o chip do selo. Com a
         leitura falhada o conteúdo já diz "Falha ao atualizar os pedidos"; aqui não repete. -->
    <p v-if="liveTone === 'off' && !error" class="flex items-center gap-2 border-b border-default bg-error/10 px-3 py-2 text-sm text-error md:hidden" role="status" data-compact-offline>
      <NuxtIcon name="i-lucide-wifi-off" class="size-4 shrink-0" /><span>Sem conexão.<template v-if="readClock"> Última leitura às {{ readClock }}.</template></span>
    </p>
    <!-- O aviso no polegar, sem empurrar a fila: qual pedido, o status do cartão dele, Ver
         e Visto. Na Saída fica acima do "Entregar", a ação do momento ali. Sobe pela altura da
         barra de baixo do shell (`--operator-quick-bar-inset`, do kit): nunca a cobre. -->
    <div v-if="attentionPending && !exitPostView && notices.isOpen(`attention:${attentionRef}`)" :class="phoneExitMode ? 'bottom-[calc(var(--operator-quick-bar-inset,0px)+6rem)]' : 'bottom-[calc(var(--operator-quick-bar-inset,0px)+1rem)]'" class="fixed inset-x-3 z-40 md:hidden" role="status" data-attention-pill>
      <div class="flex items-center gap-2 rounded-2xl bg-inverted py-1.5 pl-4 pr-1.5 text-inverted shadow-lg">
        <NuxtIcon name="i-lucide-bell-ring" class="size-5 shrink-0" />
        <p class="min-w-0 flex-1 leading-tight"><strong class="block truncate">{{ attention.code || attention.what }}</strong><span v-if="attention.code" class="block truncate text-xs opacity-80">{{ attention.what }}</span></p>
        <NuxtButton label="Ver" color="neutral" variant="ghost" class="min-h-11 text-inverted" data-attention-see @click="seeAttention" />
        <NuxtButton icon="i-lucide-check" label="Visto" color="neutral" variant="outline" class="min-h-11" data-attention-seen @click="acknowledgeAttention" />
        <NuxtButton icon="i-lucide-x" color="neutral" variant="ghost" square class="size-11 justify-center text-inverted" aria-label="Fechar o aviso" data-attention-close @click="notices.close(`attention:${attentionRef}`)" />
      </div>
    </div>
    <OperatorPageHeader
      title="Pedidos"
      :alerts="screenAlerts"
      :filters-wrap="false"
      :phone-actions="phoneHeaderActions"
      actions-from="md"
      actions-label="Mais ações dos pedidos"
      :active-filters="activeFilters"
    >
      <template #status>
        <!-- O texto visível é do selo (a hora, a cadência, "Última leitura às…",
             "Sem conexão"); o rótulo do estado e o detalhe vão ao nome acessível. -->
        <OperatorLiveStatus
          :tone="liveTone"
          :time="readClock"
          :label="error ? 'Atualização falhou' : realtimeView.label"
          :short-label="realtimeView.shortLabel"
          :detail="realtimeView.title"
        />
      </template>
      <template #search>
        <OperatorSuiteSearch
          ref="searchInput"
          :model-value="query"
          screen-label="filtrando o painel"
          :placeholder="
            exitPostView
              ? 'Código ou cliente'
              : 'Buscar pedido, cliente ou item'
          "
          aria-label="Buscar por código, cliente ou item (atalho: /)"
          @update:model-value="(v) => (query = v)"
        />
      </template>
      <!-- Os controles da mesa (do `md` para cima) escolhidos pelo CSS, não pela régua
           do JS: ela responde "mesa" até montar, e o celular desenhava esta linha
           encavalada sobre o título até a hidratação terminar. -->
      <template #actions>
        <!-- a visão deste posto e o caminho de volta às três colunas -->
        <template
          v-if="view === 'board' && boardAsTabs && !boardLayout.allOpen.value"
        >
          <NuxtButton
            icon="i-lucide-columns-3"
            label="Mostrar as 3 colunas"
            color="neutral"
            variant="outline"
            title="Mostrar as 3 colunas (atalhos: 1, 2 e 3)"
            data-board-show-all
            @click="boardLayout.showAll()"
          />
        </template>
        <!-- Juntar entregas numa corrida mora na página Entregas (F5): o atalho leva
             para lá com quantas a casa sugere. Some com menos de duas. -->
        <NuxtButton
          v-if="rideCandidates.length >= 2 && !(view === 'board' && !boardAsTabs && boardLayout.isOpen('expedition'))"
          to="/delivery"
          icon="i-lucide-route"
          :label="buildRidesLabel(queue?.ride_suggestions ?? 0)"
          color="neutral"
          variant="outline"
          data-build-rides
        />
        <!-- Onde está a maquininha: some quando todas estão na loja (no Painel, mora na
             linha de baixo). -->
        <EquipmentOutMenu
          v-if="!boardDesk"
          :items="queue?.equipment_out ?? []"
          :is-busy="isBusy"
          @back="equipmentBack"
        />
        <!-- O som de pedido novo e o "Visto" que o cala formam um grupo só: o Visto
             aparece enquanto há pedido novo tocando e, reconhecido, some, deixando o
             botão do som sozinho. No posto Saída o Visto fica no ⋯. O som tem os
             mesmos 3 estados do KDS: ligado, desligado e ligado-mas-bloqueado pelo
             autoplay (ponto âmbar até o 1º gesto). -->
        <NuxtFieldGroup data-sound-group>
          <!-- Filhos diretos do FieldGroup, sem Chip no meio: o grupo arredonda só as
               pontas e cola as bordas pelo primeiro e último filho. "Som bloqueado
               pelo navegador" é a cor do próprio botão (warning) até o 1º gesto. -->
          <NuxtButton
            :icon="soundOn ? 'i-lucide-volume-2' : 'i-lucide-volume-x'"
            :color="soundOn && soundBlocked ? 'warning' : 'neutral'"
            variant="outline"
            square
            :aria-label="
              soundOn && soundBlocked
                ? 'Som bloqueado: toque para ativar'
                : soundOn
                  ? 'Som de pedido novo ativo'
                  : 'Som de pedido novo desativado'
            "
            :title="
              soundOn && soundBlocked
                ? 'Som bloqueado: toque para ativar'
                : 'Som de pedido novo'
            "
            data-sound-toggle
            @click="handleSoundAction"
          />
          <NuxtButton
            v-if="attentionPending && !exitPostView"
            icon="i-lucide-check"
            label="Visto"
            color="neutral"
            variant="outline"
            aria-label="Visto: parar o som de pedido novo"
            @click="acknowledgeAttention"
          />
        </NuxtFieldGroup>
        <!-- O volume dos avisos deste dispositivo, o mesmo do KDS, do PDV e da Central. -->
        <OperatorSoundVolume />
        <template v-if="!compactHeader">
          <!-- ordenar (no Painel, mora no ⋮ e a ordem em vigor aparece na linha de baixo): na Fila, "Urgência ▾" (tempo contra a meta, chegada, mais recentes);
               no painel e na tabela, a ordem deles -->
          <NuxtDropdownMenu
            v-if="!boardDesk"
            :items="sortMenuItems"
            :content="{ align: 'end' }"
          >
            <NuxtButton
              icon="i-lucide-arrow-up-down"
              trailing-icon="i-lucide-chevron-down"
              :label="view === 'queue' ? queueSortLabel : sortLabel"
              color="neutral"
              variant="outline"
              :title="
                view === 'queue' ? 'Ordenar a Fila' : 'Ordenar (atalho: s)'
              "
              data-board-sort
            />
          </NuxtDropdownMenu>

          <!-- visão: Painel · Fila · Tabela, um controle só, só com ícone (dono,
               14/11/2026). A Fila some abaixo do lg (não cabe); o dispositivo lembra a
               escolha. -->
          <NuxtTabs
            :model-value="view"
            :items="viewTabs"
            :content="false"
            variant="pill"
            aria-label="Visão do Gestor"
            data-view-switch
            @update:model-value="pickView"
          >
            <!-- o nome, só para o leitor de tela: o NuxtTabs não repassa aria-label do
                 item, e o rótulo visível ocuparia espaço. -->
            <template #trailing="{ item }"><span class="sr-only">{{ item.title }}</span></template>
          </NuxtTabs>
          <!-- Exibir (linhas e colunas) só existe com a Tabela na tela. -->
          <OperatorTableView v-if="view === 'table'" table-key="orders-queue" />
        </template>
      </template>
      <template #more>
        <!-- ⋮ da fila (do tablet para cima; no celular ele mora no fim dos recortes), no
             canto do cabeçalho, depois do sino (`#more` do kit). O posto
             Saída (v4 `gestor-colunas`) não tem ⋯: a leitura se atualiza sozinha e o Visto
             é tocar a faixa da Entrada que pulsa. -->
        <BoardMenu
          v-if="!exitPostView"
          mode="dropdown"
          :metadata="readMetadata"
          :failed="Boolean(error)"
          :pending="pending"
          :sort="sort"
          :view-mode="view"
          :queue-available="queueAvailable"
          :sound-on="soundOn"
          :sound-blocked="soundBlocked"
          :attention-pending="attentionPending"
          :selecting="selecting"
          :full="compactHeader"
          :sort-in-menu="boardDesk"
          @refresh="refresh()"
          @acknowledge="acknowledgeAttention"
          @select="selecting ? stopSelection() : startSelection()"
          @sort="pickSort"
          @view="(mode) => (viewMode = mode)"
          @sound="handleSoundAction"
          @export="exportCsv"
          @print="printQueue"
        />
      </template>

      <!-- O filtro único da suíte (dono, 04/11/2026): na mesa, "Filtros (n)" no começo da
           linha de baixo e os recortes ativos ao lado, cada um com ×. O recebimento e o
           canal só existem aqui (nada de abas ou seletor repetindo o mesmo recorte); o
           posto Saída usa o mesmo painel. Abaixo do `md` a linha do chão (acima) leva o
           mesmo painel pelo ícone. -->
      <template #filter-panel>
        <OperatorFilterPanel
          v-model="panelFilters"
          :dimensions="panelDimensions"
          surface="orders"
          screen="queue"
          data-queue-filters
        />
      </template>
      <!-- na Fila (v4): "Precisa de você N · Todos N · ● Atrasados N", o recorte do que
           muda o trabalho; no painel e na tabela, "Todos" tira os recortes. É o primário
           da toolbar: no celular fica na linha, ao lado do "Filtros". -->
      <template
        v-if="(view === 'queue' && !(isPhone && phoneExitMode)) || boardDesk"
        #filters-primary
      >
        <!-- Um controle só para os recortes (o da Fila e o do Painel, cada um com o seu
             estado). A Fila só existe do `lg` para cima (`queueAvailable`): o CSS diz o
             mesmo, e o celular não desenha os escopos antes de montar. -->
        <OperatorQuickFilters
          :class="view === 'queue' ? 'max-lg:hidden' : undefined"
          :model-value="view === 'queue' ? scope : boardScope"
          :items="view === 'queue' ? queueScopeTabs : boardScopeTabs"
          :label="view === 'queue' ? 'Recortes da fila' : 'Recortes do painel'"
          :data-queue-scopes="view === 'queue' ? '' : undefined"
          :data-board-scopes="view === 'queue' ? undefined : ''"
          @update:model-value="
            view === 'queue'
              ? pickScope(String($event))
              : pickBoardScope(String($event))
          "
        />
      </template>
      <!-- À direita da linha de baixo, no Painel: a ordem em vigor (trocar fica no ⋮) e
           a maquininha na rua, que só aparece enquanto alguma está fora. -->
      <template v-if="boardDesk" #filters-end>
        <div class="flex items-center gap-2">
          <EquipmentOutMenu
            :items="queue?.equipment_out ?? []"
            :is-busy="isBusy"
            @back="equipmentBack"
          />
          <span class="op-micro text-muted-foreground" data-board-order-hint>
            {{ boardOrderHint }}
          </span>
        </div>
      </template>
      <template v-if="hasChannelQueueSignal || showSystemBand" #feedback>
        <div class="flex flex-col gap-2">
          <!-- a loja no iFood: só o SINAL, e só quando muda o que entra na fila. -->
          <ChannelQueueSignal v-if="hasChannelQueueSignal" :attention="channelAttention" />
          <OrderSystemBand
            v-if="showSystemBand"
            :lines="systemUndoLines"
            :busy="isBusy"
            :server-now="serverNow || undefined"
            @undo="(ref_) => onAction(ref_, 'undo_ready')"
          />
        </div>
      </template>
      <!-- Com o modo de seleção ligado, a barra de seleção toma o lugar da toolbar. -->
      <template v-if="selecting" #selection>
        <OperatorBulkBar
          :escape="false"
          :count="selected.size"
          :scope="bulkScope"
          empty="Toque nos pedidos para marcar"
          :items="bulkItems"
          :clear-label="EXIT_SELECTION_LABEL"
          data-bulk-bar
          @clear="stopSelection"
        />
      </template>
      <!-- celular: as colunas viram abas dentro da segunda faixa canônica do header. O
           traço da aba ativa assenta na borda da faixa, sem vão nem segunda linha (dono,
           02/11/2026): a faixa não tem respiro embaixo, e a aba dentro da faixa não
           desenha linha própria (tema do kit, `tabs` link). Mora no `#below`: é a última
           barra do topo, e o aviso da tela vem depois dela (dono, 20/11/2026,
           DEV-2026-063). Fora do cabeçalho ela ficava embaixo do aviso. -->
      <template v-if="boardAsTabs && view === 'board' && zones.length" #below>
        <OperatorToolbar class="items-end pt-2 pb-0" data-board-zone-bar>
          <NuxtTabs
            :model-value="phoneZone"
            :items="phoneTabItems"
            :content="false"
            variant="link"
            data-board-zone-tabs
            @update:model-value="pickPhoneZone"
          >
            <template #default="{ item }"><span :class="item.iconOnlyOnPhone ? 'max-sm:sr-only' : undefined">{{ item.label }}</span></template>
            <template #trailing="{ item }"><OperatorCountChip :count="item.count" /></template>
          </NuxtTabs>
        </OperatorToolbar>
      </template>
    </OperatorPageHeader>


    <section
      ref="queueViewport"
      class="flex min-h-0 flex-1 flex-col gap-4 overflow-auto p-4 *:shrink-0 sm:p-6"
      @scroll.passive="rememberPosition"
      @click.capture="rememberFocus"
    >
      <!-- puxe para atualizar (celular) -->
      <p
        v-if="isPhone && (pull > 0 || pullRefreshing)"
        class="flex shrink-0 items-center justify-center gap-2 overflow-hidden op-micro text-muted-foreground"
        :style="{ height: `${pullRefreshing ? 40 : pull}px` }"
        aria-live="polite"
        data-pull-refresh
      >
        <Icon
          name="lucide:refresh-cw"
          class="size-4"
          :class="pullRefreshing ? 'motion-safe:animate-spin' : ''"
        />{{ pullText }}
      </p>
      <VolumeCheckBar
        :state="volumeCheck.state.value"
        @switch="volumeCheck.switchTo"
        @dismiss-alarm="volumeCheck.dismissAlarm"
        @end="volumeCheck.end"
      />
      <!-- O navegador só deixa tocar som depois do primeiro toque na tela, e qualquer toque
           já liga (o kit escuta o primeiro gesto). O aviso não bloqueia a fila (dono,
           14/11): fecha no X e volta enquanto o som seguir mudo. -->
      <!-- O2: sem gesto: o som volta no próximo toque na tela -->
      <NuxtAlert
        v-if="isPhone && soundOn && soundBlocked && notices.isOpen('sound-blocked')"
        v-bind="notices.closeProps"
        color="warning"
        variant="subtle"
        icon="i-lucide-volume-x"
        title="Som dos pedidos desligado"
        description="Toque na tela para ligar."
        data-sound-blocked
        @update:open="notices.onOpen('sound-blocked', $event)"
      />
      <!-- A fila é lida só no cliente (`server: false`): o servidor e a hidratação
           desenham o esqueleto também, senão o cliente hidratava um nó que o servidor
           não mandou. -->
      <div
        v-if="(pending || !hydrated) && !zones.length"
        class="grid gap-3 md:grid-cols-2 lg:grid-cols-3"
        aria-label="Carregando pedidos"
      >
        <NuxtSkeleton v-for="i in 3" :key="i" class="h-40 w-full" />
      </div>
      <!-- `!stationLocked`: antes do PIN toda leitura volta 403 `station_locked`; quem
           fala nesse estado é a identificação que sobe por cima (app.vue). -->
      <!-- O2: o botão Atualizar, no topo -->
      <NuxtAlert
        v-else-if="error && !stationLocked && notices.isOpen(`queue-error:${queueFailures}`)"
        v-bind="notices.closeProps"
        color="error"
        variant="subtle"
        icon="i-lucide-triangle-alert"
        title="Falha ao atualizar os pedidos"
        description="Mantivemos a última leitura; atualize antes de confirmar ações."
        data-queue-error
        @update:open="notices.onOpen(`queue-error:${queueFailures}`, $event)"
      />

      <template v-if="queue">
        <!-- no results across all zones for the active filters -->
        <NuxtEmpty
          v-if="hasFilter && !visibleCount"
          icon="i-lucide-search-x"
          title="Nenhum pedido para os filtros atuais"
          :actions="[
            {
              label: 'Limpar filtros',
              onClick: clearFilters,
            },
          ]"
        />

        <!-- a Fila "Precisa de você" (v4): só o fato humano é botão -->
        <QueueView
          v-else-if="view === 'queue'"
          :cards="queueCards"
          :awareness="queue.awareness"
          :now-ms="nowMs"
          :focus-ref="queueFocus"
          :accept-ref="acceptRef"
          :scope="scope"
          :sort="queueSort"
          :is-busy="isBusy"
          :action-error="actionError"
          :can-open="canManageOrders"
          :switching="isSwitching"
          @action="onAction"
          @station-ready="onStationReady"
          @focus="(ref_) => (queueFocusPicked = ref_)"
          @dismiss-error="clearActionError"
          @scope="(next) => (scope = next)"
          @toggle-assign="onToggleAssign"
          @select-mode="
            (ref_) => {
              startSelection(ref_);
              viewMode = 'table';
            }
          "
          @volumes="(ref_, count) => declareVolumes(ref_, count, 'orders')"
          @station-recall="recallStation"
          @switch="(ref_) => (switchRef = ref_)"
        />

        <!-- O painel usa o Splitter oficial do kit no desktop. No celular, as tabs
             mantêm uma coluna por vez: nenhuma alça ou faixa paralela ao Nuxt UI. -->
        <template v-else-if="view === 'board'">
          <OperatorSplitter
            v-if="!boardAsTabs"
            id="orders-board-columns"
            ref="boardSplitter"
            :persistence-key="boardSplitterPersistenceKey"
            :items="boardSplitterItems"
            class="min-h-full flex-1"
            handle-label="Ajustar largura das colunas"
            quiet
            data-board-columns
            @layout="boardLayout.applySizes"
          >
            <template v-for="zone in desktopZones" :key="zone.key" #[zone.key]>
              <!-- As colunas recolhidas ficam no lugar delas, como tira: as que vêm
                   antes desta coluna aberta (e, na última, as que vêm depois). -->
              <div class="flex h-full min-h-0 w-full min-w-0 gap-2.5 px-1">
              <OrderBoardStrip
                v-for="closed in boardStrips[zone.key]?.before ?? []"
                :key="closed.key"
                :strip="closed"
                :shortcut="shortcutHint(closed.key)"
                @open="boardLayout.open(closed.key)"
              />
              <OrderBoardColumn
                :zone="boardZone(zone)"
                :courier-call-refs="courierCallRefs"
                :waiting-band="waitingBand"
                :cards="triaged(zone)"
                :now-ms="nowMs"
                :next-ref="zoneNext(zone)"
                :phone="false"
                :wide="wideColumn(zone.key)"
                :two-up="desktopZones.length === 1 && !wideColumn(zone.key)"
                :can-open="canManageOrders"
                :selecting="selecting"
                :can-collapse="boardLayout.canCollapse(zone.key)"
                :shortcut="shortcutHint(zone.key)"
                :is-busy="cardBusy"
                :action-error="actionError"
                :is-selected="isSelected"
                :danfe-printing="danfePrint.isPrinting"
                :swipe-actions="swipeActions"
                :heading="!exitPostView"
                :house-rides="houseRides"
                :house-busy="houseBusy"
                @house-gesture="houseGesture"
                @house-back="houseBack"
                @collapse="boardLayout.toggle(zone.key)"
                @action="onAction"
                @dismiss-error="clearActionError"
                @toggle-select="toggleSelect"
                @toggle-assign="onToggleAssign"
                @select-mode="startSelection"
                @print-danfe="danfePrint.printDanfe"
                @station-ready="onStationReady"
                @station-reprint="onStationReprint"
                @station-recall="recallStation"
                @volumes="declareVolumes"
                @swipe="onSwipe"
              />
              <OrderBoardStrip
                v-for="closed in boardStrips[zone.key]?.after ?? []"
                :key="closed.key"
                :strip="closed"
                :shortcut="shortcutHint(closed.key)"
                @open="boardLayout.open(closed.key)"
              />
              </div>
            </template>
          </OperatorSplitter>

          <OrderBoardColumn
            v-for="zone in phoneZones"
            v-else
            :key="zone.key"
            :zone="boardZone(zone)"
            :courier-call-refs="courierCallRefs"
            :waiting-band="waitingBand"
            :cards="triaged(zone)"
            :now-ms="nowMs"
            :next-ref="zoneNext(zone)"
            phone
            :wide="false"
            :can-open="canManageOrders"
            :selecting="selecting"
            :can-collapse="false"
            :shortcut="shortcutHint(zone.key)"
            :is-busy="cardBusy"
            :action-error="actionError"
            :is-selected="isSelected"
            :danfe-printing="danfePrint.isPrinting"
            :swipe-actions="swipeActions"
            :house-rides="houseRides"
            :house-busy="houseBusy"
            @house-gesture="houseGesture"
            @house-back="houseBack"
            @action="onAction"
            @dismiss-error="clearActionError"
            @toggle-select="toggleSelect"
            @toggle-assign="onToggleAssign"
            @select-mode="startSelection"
            @print-danfe="danfePrint.printDanfe"
            @station-ready="onStationReady"
            @station-reprint="onStationReprint"
            @station-recall="recallStation"
            @volumes="declareVolumes"
            @swipe="onSwipe"
          />
        </template>

        <!-- A Tabela: a tabela da suíte (`OperatorTable`, compacta por padrão), com a
             linha que abre os detalhes e as outras ações. -->
        <OperatorTable
          v-else
          v-model:expanded="supervisionExpanded"
          v-model:row-selection="supervisionRowSelection"
          :data="supervisionRows"
          :columns="supervisionColumns"
          :row-key="(row: SupervisionRow) => row.card.ref"
          :row-label="(row: SupervisionRow) => `o pedido ${row.card.ref}`"
          selectable
          pinned="order"
          view-key="orders-queue"
          empty-icon="i-lucide-inbox"
          empty-title="Nenhum pedido em andamento."
          caption="Tabela dos pedidos em andamento"
          data-supervision-table
        >
          <template #order-cell="{ row }">
            <div
              class="flex min-w-36 flex-col"
              :data-focus-target="orderFocusKey(row.original.card.ref)"
            >
              <NuxtLink
                v-if="canManageOrders"
                :to="`/${row.original.card.ref}`"
                class="font-semibold tabular-nums hover:underline"
                :aria-label="`Abrir pedido ${row.original.card.ref}`"
                >{{ splitRef(row.original.card.ref).code }}</NuxtLink
              >
              <span v-else class="font-semibold tabular-nums">{{
                splitRef(row.original.card.ref).code
              }}</span>
              <span
                class="inline-flex items-start gap-1 text-xs text-muted-foreground"
              >
                <Icon
                  :name="`lucide:${lucideIcon(row.original.card.channel_icon)}`"
                  class="size-3.5 shrink-0"
                />
                <span>{{
                  row.original.card.customer_name || "Sem cliente"
                }}</span>
              </span>
              <!-- O combinado, com as palavras do cartão (WP-G01). -->
              <NuxtBadge
                v-if="schedulePromise(row.original.card)"
                class="mt-1 max-w-full self-start"
                :color="schedulePromise(row.original.card)!.color"
                :icon="schedulePromise(row.original.card)!.icon"
                :data-table-promise="schedulePromise(row.original.card)!.state"
              >
                <!-- O texto quebra a linha, nunca corta: o dia e a hora são o motivo do selo. -->
                <span class="whitespace-normal text-start">{{ schedulePromise(row.original.card)!.label }}</span>
              </NuxtBadge>
              <!-- A promessa em risco (WP-G08): o nome do estado; o item e as saídas
                   moram na linha aberta. -->
              <NuxtBadge
                v-if="promiseRisk(row.original.card)"
                class="mt-1 self-start"
                color="error"
                icon="i-lucide-package-x"
                :label="promiseRisk(row.original.card)!.label"
                data-table-promise-risk
              />
            </div>
          </template>
          <template #stage-cell="{ row }">
            <NuxtBadge
              :color="
                statusTone(row.original.card.status) === 'danger'
                  ? 'error'
                  : statusTone(row.original.card.status) === 'success'
                    ? 'success'
                    : statusTone(row.original.card.status) === 'warning'
                      ? 'warning'
                      : 'neutral'
              "
              :label="row.original.card.status_label"
            />
          </template>
          <template #items-cell="{ row }">
            <span class="block min-w-40 text-muted-foreground">{{
              row.original.card.items_summary
            }}</span>
          </template>
          <template #total-cell="{ row }">
            <span class="whitespace-nowrap font-semibold tabular-nums">{{
              row.original.card.total_display
            }}</span>
          </template>
          <template #elapsed-cell="{ row }">
            <!-- O relógio vivo do kit (useNowTick), como a Grade: P1-8. -->
            <NuxtBadge
              :color="
                liveAge(row.original.card, nowMs).tone === 'neutral'
                  ? 'neutral'
                  : 'warning'
              "
              :label="liveAge(row.original.card, nowMs).label"
              class="tabular-nums"
            />
          </template>
          <template #actions-cell="{ row }">
            <div class="flex min-w-max items-center justify-end gap-1.5">
              <NuxtBadge
                v-if="rowBlock(row.original.card)"
                :color="rowBlock(row.original.card)!.color"
                :icon="rowBlock(row.original.card)!.icon"
                :label="rowBlock(row.original.card)!.label"
                data-supervision-block
              />
              <NuxtButton
                v-else-if="rowPrimary(row.original.card)"
                :icon="
                  rowPrimary(row.original.card)!.disabled
                    ? 'i-lucide-lock'
                    : rowPrimary(row.original.card)!.icon.replace(
                        'lucide:',
                        'i-lucide-',
                      )
                "
                :label="rowPrimary(row.original.card)!.label"
                :color="
                  rowPrimary(row.original.card)!.disabled
                    ? 'neutral'
                    : 'primary'
                "
                :variant="
                  rowPrimary(row.original.card)!.disabled
                    ? 'outline'
                    : 'solid'
                "
                :disabled="
                  isBusy(row.original.card.ref) ||
                  rowPrimary(row.original.card)!.disabled
                "
                data-supervision-primary
                @click="
                  onAction(
                    row.original.card.ref,
                    rowPrimary(row.original.card)!.ref,
                  )
                "
              />
              <OrderCardMenu
                :card="row.original.card"
                :busy="isBusy(row.original.card.ref)"
                :can-open="canManageOrders"
                :selecting="selecting"
                :selected="isSelected(row.original.card.ref)"
                @toggle-assign="onToggleAssign(row.original.card)"
                @toggle-select="toggleSelect(row.original.card.ref)"
                @select-mode="startSelection(row.original.card.ref)"
                @volumes="
                  (count) => declareVolumes(row.original.card.ref, count)
                "
                @station-recall="
                  (pk) => recallStation(row.original.card.ref, pk)
                "
              />
            </div>
            <!-- Por que o gesto do momento está travado, escrito: o `title` não existe
                 no toque. Quebra a linha, nunca corta. -->
            <p
              v-if="rowPrimaryReason(row.original.card)"
              class="ms-auto mt-1 max-w-64 whitespace-normal text-end text-xs text-muted"
              data-supervision-primary-reason
            >
              {{ rowPrimaryReason(row.original.card) }}
            </p>
            <!-- Pix ou link vencido nunca destrava sozinho: a frase diz o fato, e o botão
                 que resolve vem junto, na própria célula (coordenação, 21/11/2026). -->
            <div
              v-if="row.original.card.payment_lapsed && canManageOrders"
              class="mt-1.5 flex flex-wrap justify-end gap-1.5"
            >
              <NuxtButton
                :to="`/${row.original.card.ref}#cancel-unpaid`"
                icon="i-lucide-ban"
                label="Cancelar pedido"
                color="error"
                variant="outline"
                data-supervision-cancel-unpaid-cell
              />
              <!-- Abre a conversa direto, sem escrever o número na linha (#2434). -->
              <NuxtButton
                v-if="row.original.card.customer_whatsapp_url"
                :to="row.original.card.customer_whatsapp_url"
                external
                target="_blank"
                rel="noopener noreferrer"
                icon="i-lucide-message-circle"
                label="Chamar no WhatsApp"
                color="neutral"
                variant="outline"
                data-supervision-call-customer-cell
              />
            </div>
            <NuxtAlert
              v-if="actionError(row.original.card.ref)"
              class="mt-2"
              color="error"
              variant="subtle"
              icon="i-lucide-triangle-alert"
              :description="actionError(row.original.card.ref)"
              :actions="alertActions('error', [
                {
                  label: 'Dispensar',
                  onClick: () => clearActionError(row.original.card.ref),
                },
              ])"
            />
          </template>
          <!-- a linha aberta: os detalhes do pedido e todas as outras ações -->
          <template #expanded="{ row }">
            <div
              class="grid gap-4 whitespace-normal lg:grid-cols-[minmax(0,1fr)_auto]"
              data-supervision-detail
            >
              <dl
                class="grid gap-x-6 gap-y-2 op-body sm:grid-cols-[auto_minmax(0,1fr)]"
              >
                <dt class="text-muted-foreground">Itens</dt>
                <dd>{{ row.original.card.items_summary }}</dd>
                <dt class="text-muted-foreground">Recebimento</dt>
                <dd>
                  {{ row.original.card.fulfillment_label
                  }}<template v-if="row.original.card.delivery_address">
                    · {{ row.original.card.delivery_address }}</template
                  >
                </dd>
                <template v-if="paymentLabel(row.original.card)">
                  <dt class="text-muted-foreground">Pagamento</dt>
                  <dd>
                    {{ paymentLabel(row.original.card)
                    }}<template v-if="row.original.card.change_label">
                      · {{ row.original.card.change_label }}</template
                    >
                  </dd>
                </template>
                <template v-if="row.original.card.equipment_label">
                  <dt class="text-muted-foreground">Maquininha</dt>
                  <dd>{{ row.original.card.equipment_label }}</dd>
                </template>
                <template v-if="row.original.card.assigned_operator">
                  <dt class="text-muted-foreground">Atende</dt>
                  <dd>{{ row.original.card.assigned_operator }}</dd>
                </template>
                <template
                  v-if="
                    row.original.card.advance_block_reason &&
                    row.original.card.advance_block_reason !==
                      rowPrimaryReason(row.original.card)
                  "
                >
                  <dt class="text-muted-foreground">Por que espera</dt>
                  <dd>{{ row.original.card.advance_block_reason }}</dd>
                </template>
                <template v-if="promiseRisk(row.original.card)">
                  <dt class="font-medium text-error">
                    {{ promiseRisk(row.original.card)!.label }}
                  </dt>
                  <dd data-supervision-promise-risk>
                    <ul class="flex flex-col gap-1.5">
                      <li
                        v-for="item in promiseRisk(row.original.card)!.items"
                        :key="item.key"
                        class="flex flex-col"
                      >
                        <span class="font-medium">{{ item.label }}</span>
                        <span class="text-muted-foreground">{{ item.detail }}</span>
                        <OrderPromiseSuggestions
                          v-if="item.suggestions.length"
                          class="mt-1"
                          :options="item.suggestions"
                        />
                      </li>
                    </ul>
                    <!-- O próximo passo, com as palavras do servidor. -->
                    <p
                      v-if="promiseRisk(row.original.card)!.nextStep"
                      class="mt-2 font-medium"
                      data-supervision-promise-next-step
                    >
                      {{ promiseRisk(row.original.card)!.nextStep }}
                    </p>
                    <div class="mt-2 flex flex-wrap gap-2">
                      <OrderPromiseExits
                        :exits="promiseRisk(row.original.card)!.exits"
                        :code="splitRef(row.original.card.ref).code"
                        @resolve="openResolve(row.original.card.ref)"
                      />
                    </div>
                    <p
                      v-for="reason in promiseRisk(row.original.card)!.blockedReasons"
                      :key="reason"
                      class="mt-1 text-xs text-muted"
                    >
                      {{ reason }}
                    </p>
                  </dd>
                </template>
              </dl>
              <div class="flex flex-col gap-2">
                <div
                  class="flex flex-wrap content-start items-start justify-end gap-2"
                >
                  <NuxtButton
                    v-for="aff in rowSecondary(row.original.card)"
                    :key="aff.ref"
                    :icon="aff.icon.replace('lucide:', 'i-lucide-')"
                    :label="aff.label"
                    :color="aff.priority === 'danger' ? 'error' : 'neutral'"
                    variant="outline"
                    :disabled="isBusy(row.original.card.ref) || aff.disabled"
                    @click="onAction(row.original.card.ref, aff.ref)"
                  />
                  <!-- Pix ou link vencido nunca destrava sozinho: a saída vem pronta,
                       como no cartão (o detalhe abre o cancelar com o motivo marcado). -->
                  <NuxtButton
                    v-if="row.original.card.payment_lapsed && canManageOrders"
                    :to="`/${row.original.card.ref}#cancel-unpaid`"
                    icon="i-lucide-ban"
                    label="Cancelar pedido"
                    color="error"
                    variant="outline"
                    data-supervision-cancel-unpaid
                  />
                  <NuxtButton
                    v-if="row.original.card.payment_lapsed && row.original.card.customer_whatsapp_url && canManageOrders"
                    :to="row.original.card.customer_whatsapp_url"
                    external
                    target="_blank"
                    rel="noopener noreferrer"
                    icon="i-lucide-message-circle"
                    label="Chamar no WhatsApp"
                    color="neutral"
                    variant="outline"
                    data-supervision-call-customer
                  />
                  <NuxtButton
                    v-if="canManageOrders"
                    :to="`/${row.original.card.ref}`"
                    icon="i-lucide-file-text"
                    label="Abrir o pedido"
                    color="neutral"
                    variant="outline"
                  />
                </div>
                <!-- Por que o gesto está travado, escrito (o `title` não existe no toque). -->
                <p
                  v-for="line in rowBlockedReasons(row.original.card)"
                  :key="line"
                  class="text-end text-xs text-muted"
                  data-supervision-blocked-reason
                >
                  {{ line }}
                </p>
              </div>
            </div>
          </template>
          <template v-if="tableRows.length > SUPERVISION_PAGE_SIZE" #footer>
            <div class="flex flex-wrap items-center justify-between gap-3">
              <span class="op-micro text-muted-foreground tnum"
                >{{ tableRows.length }} pedidos</span
              >
              <NuxtPagination
                v-model:page="supervisionPage"
                :total="tableRows.length"
                :items-per-page="SUPERVISION_PAGE_SIZE"
              />
            </div>
          </template>
        </OperatorTable>

        <!-- Encomendas: os pedidos dos próximos dias, fora das colunas do dia, numa lista
             simples (dono, 13/11/2026). No dia, o despertador devolve o pedido ao
             fluxo normal do painel. -->
        <OrderPreorderList
          v-if="preordersCount"
          :groups="triagedPreorders"
          :count="preordersCount"
          :highlight-ref="acceptedPreorder?.ref"
          @resolve="openResolve"
        />
      </template>
      <!-- Tem mais abaixo: a lista de Encomendas fica depois do painel de altura cheia.
           Contida, porque quem rola é esta seção, não a janela. -->
      <MoreBelow v-if="preordersCount" contained />
    </section>

    <!-- A barra de seleção da suíte, abaixo do `lg`: na base (a da mesa toma o lugar
         da toolbar, no `#selection` do cabeçalho). -->
    <OperatorBulkBar
      v-if="selecting"
      placement="base"
      :count="selected.size"
      :scope="bulkScope"
      empty="Toque nos pedidos para marcar"
      :items="bulkItems"
      :clear-label="EXIT_SELECTION_LABEL"
      data-bulk-bar
      @clear="stopSelection"
    />
    <!-- A Saída do celular: o "Próximo" na ação da base (F7). -->
    <OperatorActionBar
      v-else-if="exitBaseAction"
      :action="exitBaseAction"
      label="Saída do próximo pedido"
      data-exit-base-action
    />

    <!-- reject dialog: o mesmo diálogo de motivo do detalhe do pedido. No painel ele
         diz qual pedido é e lê o destino do dinheiro ao abrir. -->
    <OrderReasonDialog
      :open="rejectRef != null"
      mode="reject"
      identify
      :order="rejectOrder"
      :money-effect="rejectRead.order.value?.cancel_money_effect ?? ''"
      :money-read="rejectRead.state.value"
      :error="rejectError"
      :error-field="rejectErrorField"
      :marketplace="isMarketplaceReject"
      :cancel-reasons="cancelReasons"
      :busy="Boolean(rejectRef && isBusy(rejectRef))"
      @retry-money="rejectRef && rejectRead.read(rejectRef)"
      @dirty-change="rejectDirty = $event"
      @update:open="
        (v) => {
          if (!v) closeReject();
        }
      "
      @confirm="confirmReject"
    />

    <!-- "Resolver" a promessa em risco: um diálogo só para o cartão, a Fila e a Tabela -->
    <OrderPromiseResolveDialog
      :open="resolveOpen"
      :order-ref="resolveRef"
      :managers="queue?.awareness?.managers ?? []"
      :viewer-name="queue?.awareness?.viewer_name ?? ''"
      @update:open="(value: boolean) => (resolveOpen = value)"
      @changed="refresh()"
      @cancel="cancelFromResolve"
      @notify="notifyFromResolve"
    />

    <!-- o interruptor do canal (coluna da Fila): o mesmo diálogo de Canais -->
    <ChannelSwitchDialog
      :open="Boolean(switchTarget)"
      :sw="switchTarget"
      :managers="queue?.awareness?.managers ?? []"
      :viewer-name="queue?.awareness?.viewer_name ?? ''"
      :busy="Boolean(switchRef && isSwitching(switchRef))"
      :submit="submitSwitch"
      @update:open="
        (value: boolean) => {
          if (!value) switchRef = null;
        }
      "
    />

    <!-- Chamar entregador do cartão Pronto: o MESMO sheet das Entregas e do detalhe (#2876). -->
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

    <!-- saída para entrega (só quando há o que perguntar) -->
    <DispatchDialog
      :card="dispatchCard"
      :cards="allCards"
      :busy="dispatchRef != null && isBusy(dispatchRef)"
      @dispatch="onDispatch"
      @courier-back="(ref_) => (courierBackRef = ref_)"
      @close="dispatchRef = null"
    />

    <!-- entregador voltou: confere e fecha a saída inteira -->
    <CourierBackDialog
      :card="courierBackCard"
      :busy="courierBackRef != null && isBusy(courierBackRef)"
      @confirm="confirmCourierBack"
      @different="courierBackDifferent"
      @close="courierBackRef = null"
    />

    <!-- settle-cash dialog -->
    <NuxtModal
      :open="settleRef != null"
      :title="
        settleCard?.fulfillment_type === 'pickup'
          ? 'Pagamento na retirada'
          : 'Acerto da entrega'
      "
      :description="`${settleCard?.fulfillment_type === 'pickup' ? 'Valor recebido na retirada' : 'Valor recebido na entrega'} (${settleRef}). Em branco usa o total de ${settleCard?.total_display}. ${settleCustody}`"
      @update:open="
        (v) => {
          if (!v) settleRef = null;
        }
      "
    >
      <template #body>
        <div class="grid gap-4">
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
              v-model="settleAmount"
              class="w-full"
              type="text"
              inputmode="decimal"
              placeholder="Ex.: 15,00"
            />
          </NuxtFormField>
          <!-- o entregador levou troco da gaveta: quanto voltou (zero vale) -->
          <NuxtFormField
            v-if="settleAsksChangeBack"
            :label="`${settleCard?.change_label}. Quanto voltou?`"
            data-change-back
          >
            <NuxtInput
              v-model="settleChangeBack"
              class="w-full"
              type="text"
              inputmode="decimal"
              placeholder="0,00"
              aria-label="Troco que voltou"
            />
          </NuxtFormField>
          <NuxtCheckbox
            v-if="settleAsksEquipment"
            v-model="settleEquipmentBack"
            :label="`${settleCard?.equipment_label}. Voltou junto`"
            data-equipment-back
          />
        </div>
      </template>
      <template #footer>
        <NuxtButton
          label="Voltar"
          color="neutral"
          variant="outline"
          @click="settleRef = null"
        />
        <NuxtButton
          label="Confirmar acerto"
          color="primary"
          :disabled="
            settleChanged ||
            !settleAction?.enabled ||
            (settleRef ? isBusy(settleRef) : false)
          "
          @click="confirmSettle"
        />
      </template>
    </NuxtModal>
  </main>
</template>
