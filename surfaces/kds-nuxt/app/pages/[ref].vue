<script setup lang="ts">
// Quadro da estação, no desenho da prévia v4 (`cozinha-estacao4.html`, celular em
// `cozinha-celular4.html` (b)), dentro do shell da suíte (fase 2). Lê a projection
// canônica + tempo real (SSE + poll de 15 s) por useKdsBoard; os gestos (iniciar,
// Pronto, desfazer, reabrir, recebi o cancelamento, visto) passam pelo proxy do Django
// (CSRF lá) de forma otimista.
//
// A FILA do cozinheiro: 4 a 6 tickets em foco (3×2 no tablet deitado), o resto vira
// "+N na fila" e entra no "A fazer" (SUITE-UX §10.3), sempre na ordem de leitura, com a
// posição escrita no ticket (Agora, Próximo, Depois). No celular, um ticket inteiro em foco e os seguintes em linhas, o
// ato na base (`OperatorActionBar`, "Pronto W07"), deslizar a linha para Pronto (F7) e
// ver o pedido, desfazer e reabrir no toque longo.
//
// Os avisos da tela (pedido novo tocando, som bloqueado) moram no `alerts` do
// cabeçalho, cada um com a ação que o resolve; o estado da leitura (carregando, erro,
// sem conexão, vazio) é o `OperatorScreenState` do kit. A MUDANÇA num pedido que já
// estava na cozinha (item cancelado, outra quantidade, observação nova, outro nome,
// pedido inteiro cancelado) mora no PRÓPRIO card, vermelho e no topo da grade, até
// alguém dar ciência nele (dono, 10/10/2026: "jamais silenciosamente").
//
// O quadro é sempre o de HOJE (nota 2: a prévia de outra data foi para a Produção/
// Encomendas). Densidade e som são da estação provisionada (nota 1, Ajustes).
import type { OperatorActionBarAction } from "../../../operator-kit/app/presentation/actionBar";
import type { OperatorHeaderAction } from "../../../operator-kit/app/presentation/pageHeader";
import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import type { KDSHistoryEntryProjection, KDSIndexResponse, KDSTicketProjection } from "~/types/kds";
import { stationTitleFor } from "~/presentation/sections";
import {
  barNeedsArmDelay,
  boardFilterCounts,
  focusGrid,
  focusSlice,
  KDS_ARM_DELAY_MS,
  KDS_UNDO_WINDOW_MS,
  matchesBoardFilter,
  realtimeIndicator,
  queuePositionLabel,
  restSummary,
  splitRef,
  ticketAction,
  ticketClockLabel,
  ticketOverline,
  hasChanges,
  attentionLine,
  stationAlertOrder,
  type KDSBoardFilter,
  type StationAlertId,
} from "~/presentation/board";
import { formatClock } from "../../../operator-kit/app/presentation/clock";

const route = useRoute();
const stationRef = computed(() => String(route.params.ref || ""));

// Write-side é otimista (toque instantâneo) e mora no composable, junto do estado.
const {
  board,
  view,
  pending,
  error,
  stationMissing,
  refresh,
  soundOn,
  soundBlocked,
  attentionPending,
  attentionKeys,
  realtime,
  activateAttentionSound,
  acknowledgeAttention,
  start,
  finish,
  undoFinish,
  finishUntil,
  acknowledgeChange,
  declareVolumes,
  volumesBusy,
} = useKdsBoard(stationRef.value);

const notHere = computed(() => stationMissing.value);
// A régua da suíte (`useScreen` do kit) responde "mesa" até a hidratação terminar. Para
// o celular não nascer com o quadro da mesa e trocar de árvore na frente de quem olha,
// antes de hidratar as DUAS variantes vão no HTML e o CSS mostra a certa (`md:hidden`
// / `max-md:hidden`); depois, a que não serve sai da árvore.
const screen = useScreen();
const isPhone = screen.belowMd;
const phoneVariant = computed(() => !screen.ready.value || isPhone.value);
const deskVariant = computed(() => !screen.ready.value || !isPhone.value);

// O shell (barras, Ajustes) sabe da estação: o selo dela, a densidade e o som e a
// estação deste dispositivo (a que vai à frente na barra inferior).
// ⚠️ Só depois de montar: o shell é desenhado no servidor antes de o quadro ter dados,
// e gravar aqui durante o setup fazia a hidratação do cliente ver um shell diferente do
// que o servidor mandou (selo e rótulos). Depois de montar, a troca é reatividade comum.
const { remember } = useKdsStation();
const boardState = useKdsBoardState();
function shareWithShell(current: typeof view.value) {
  if (!current || notHere.value) return;
  remember(stationRef.value, current.instanceName);
  boardState.value = {
    onBoard: true,
    total: current.total,
    stationRef: stationRef.value,
    stationName: current.instanceName,
    density: current.density,
    soundEnabled: current.soundEnabled,
  };
}
onMounted(() => {
  shareWithShell(view.value);
  watch(view, shareWithShell);
});
onBeforeUnmount(() => {
  boardState.value = { ...boardState.value, onBoard: false };
});

// O título é o NOME da estação (Cafés, Lanches): estação é um posto específico, e não
// existe estação chamada "Preparo" (dono, 09/10/2026). É o mesmo nome do item aceso na
// navegação.
const { data: stationIndex } = useNuxtData<KDSIndexResponse>("kds-index");
const stationTitle = computed(() =>
  stationTitleFor(stationRef.value, view.value?.instanceName, stationIndex.value?.instances),
);

// O som é da estação. O navegador que bloqueia o áudio vira aviso da tela, com "Ativar
// o som"; ligar e desligar é do botão Som na barra da estação (dono, 13/10/2026), que
// também é o indicador. No celular, sem a barra, os Ajustes da estação seguem no ⋯.
const settingsOpen = useKdsSettingsOpen();
const { save: saveStationSettings } = useKdsStationSettings();
function handleSoundAction() {
  if (soundOn.value && soundBlocked.value) {
    void activateAttentionSound();
    return;
  }
  void saveStationSettings({ sound_enabled: true });
}

// A4: o estado vazio prometia "a gente avisa quando o próximo chegar", e o aviso é o
// SOM: com ele desligado ou bloqueado pelo autoplay, o card entra em silêncio numa tela
// que acabou de convidar a cozinha a não olhar. A frase diz o que de fato vai acontecer.
const soundAnnounces = computed(() => soundOn.value && !soundBlocked.value);
const emptyTodayLine = computed(() =>
  soundAnnounces.value
    ? "Nenhum pedido na fila agora. O próximo avisa com som."
    : "Nenhum pedido na fila agora. O som está desligado: o próximo pedido aparece aqui sem avisar.",
);

// Histórico de hoje (dono, 13/10/2026): concluídos e cancelados desde 0h, só desta
// estação, numa leitura própria (fora do quadro). Reabrir mora lá, onde a régua deixa.
const {
  open: historyOpen,
  query: historyQuery,
  history: historyData,
  pending: historyPending,
  error: historyError,
  reopeningPk: historyReopeningPk,
  load: loadHistory,
  reopen: reopenHistoryTicket,
} = useKdsHistory(stationRef.value);
const historyEntry = ref<KDSHistoryEntryProjection | null>(null);
async function reopenFromHistory(pk: number) {
  const entry = historyData.value?.entries.find((e) => e.ticket.pk === pk);
  if (!(await reopenHistoryTicket(pk))) return;
  historyOpen.value = false;
  historyEntry.value = null;
  const code = entry ? splitRef(entry.ticket.order_ref).code : "";
  useSonner.success(code ? `${code} voltou para a fila, em preparo.` : "O pedido voltou para a fila, em preparo.");
  await refresh();
}

// "Ao vivo" honesto ao lado do título: a hora da última leitura útil, e o estado por
// extenso quando não é tempo real.
const lastRead = ref("");
function markRead() {
  if (import.meta.client && view.value)
    lastRead.value = formatClock(new Date());
}
// É a hora da LEITURA: o quadro anda sozinho entre leituras (#5263), e isso não é leitura.
watch(() => board.value?.generated_at, markRead);
onMounted(markRead);
const liveCue = computed(() => realtimeIndicator(realtime.value));
const liveTone = computed(() => {
  if (error.value) return "off" as const;
  return realtime.value === "live" ? ("live" as const) : ("calm" as const);
});
const liveLabel = computed(() => {
  if (error.value) return "Sem conexão";
  return realtime.value === "polling" ? "Atualiza sozinho a cada 15 s" : liveCue.value.label;
});
const liveShortLabel = computed(() =>
  !error.value && realtime.value === "polling" ? "A cada 15 s" : "",
);

// Densidade da estação (Ajustes): quão estreito o ticket pode ser.
const { density, option: densityOption } = useKdsDensity();

// Busca: filtra por código, cliente ou item. Recortes: Todos, Entrega, Atrasados.
// Contadores e "A fazer" seguem o total da estação: busca e recorte só filtram a grade.
const query = ref("");
const filter = ref<KDSBoardFilter>("all");
const searchInput = ref<{ focus: () => void } | null>(null);
function matchesQuery(card: KDSTicketProjection, q: string): boolean {
  const hay = [card.order_ref, card.customer_name, ...card.items.map((i) => i.name)].join(" ").toLowerCase();
  return hay.includes(q);
}
const tickets = computed(() => view.value?.cards ?? []);
const filterCounts = computed(() => boardFilterCounts(tickets.value));
// O que pede ciência (mudou, ou caiu inteiro) fica SEMPRE na grade, no topo: busca e
// recorte não escondem um alarme.
const filteredCards = computed(() => {
  const q = query.value.trim().toLowerCase();
  const cancelled = view.value?.cancelled ?? [];
  return [
    ...cancelled,
    ...tickets.value.filter(
      (card) => hasChanges(card) || (matchesBoardFilter(card, filter.value) && (!q || matchesQuery(card, q))),
    ),
  ];
});
watch(filterCounts, (counts) => {
  if (filter.value !== "all" && counts[filter.value] === 0) filter.value = "all";
});
// No celular não há recortes (prévia v4 b): a fila inteira, a mais urgente primeiro.
watch(isPhone, (phone) => {
  if (phone) filter.value = "all";
});
// Os recortes na toolbar (só da mesa): os filtros rápidos da suíte, um de cada vez,
// com a contagem; Entrega e Atrasados só aparecem quando há o que mostrar.
const filterTabs = computed(() => {
  const counts = filterCounts.value;
  return [
    { key: "all", label: "Todos", count: counts.all },
    ...(counts.delivery || filter.value === "delivery"
      ? [{ key: "delivery", label: "Entrega", icon: "i-lucide-bike", count: counts.delivery }]
      : []),
    ...(counts.late || filter.value === "late"
      ? [
          {
            key: "late",
            label: "Atrasados",
            icon: "i-lucide-timer",
            count: counts.late,
          },
        ]
      : []),
  ];
});
const filterModel = computed({
  get: () => filter.value as string,
  set: (value: string | string[]) => {
    filter.value = String(value) as KDSBoardFilter;
  },
});

// A fila em foco: quantos tickets cabem na área (colunas pela densidade, linhas pela
// altura); o resto vira "+N na fila". "Ver a fila inteira" e a busca mostram todos.
const gridBox = ref<HTMLElement | null>(null);
const { width: gridWidth, height: gridHeight } = useElementSize(gridBox);
const expanded = ref(false);
const grid = computed(() => focusGrid({ width: gridWidth.value, height: gridHeight.value }, densityOption.value.min, 10));
const showsEverything = computed(() => expanded.value || Boolean(query.value.trim()));
const slice = computed(() =>
  focusSlice(filteredCards.value, {
    columns: grid.value.columns,
    rows: showsEverything.value ? Number.MAX_SAFE_INTEGER : grid.value.rows,
  }),
);
const rest = computed(() => restSummary(slice.value.rest));
// A grade em LINHAS, na ordem de leitura (dono, 09/10/2026): cada ticket tem a altura
// do PRÓPRIO conteúdo (`self-start`, nunca esticado), e a linha seguinte começa abaixo
// do ticket mais alto da linha de cima. Cada ticket tem a sua célula, posta
// explicitamente na ordem da fila (`focusSlice`): nunca `grid-auto-flow: dense`,
// masonry nem colunas CSS, que reordenam a fila na tela.
const gridStyle = computed(() => ({
  gridTemplateColumns: `repeat(${grid.value.columns}, minmax(0, 1fr))`,
  gridAutoRows: "auto",
  alignItems: "start",
  alignContent: "start",
}));
// A posição de ataque escrita em cada ticket da mesa (Agora, Próximo, Depois), contada
// sobre a fila inteira sem os que estão na janela do Desfazer. Com busca ou recorte a
// grade mostra um pedaço da fila, e a posição sai junto com o destaque do próximo.
const positions = computed(() => {
  const map = new Map<number, string>();
  if (query.value.trim() || filter.value !== "all" || !view.value) return map;
  // O que mudou não é posição na fila: diz "Mudou" na pílula e pede ciência antes.
  view.value.cards
    .filter((card) => !view.value!.finishingPks.has(card.pk) && !hasChanges(card))
    .forEach((card, index) => map.set(card.pk, queuePositionLabel(index)));
  return map;
});
// Enquanto a grade se acomoda (um pedido entrou, saiu ou trocou de célula), nenhum
// toque age: os tickets deslizam uns sobre os outros e o toque cairia no pedido errado.
const { settling: gridSettling, guard: whenSettled } = useKdsGridSettle(
  () => placementSignature(slice.value.visible, slice.value.placements),
  { stillMoving: () => Boolean(gridBox.value?.querySelector(KDS_GRID_MOVING_SELECTOR)) },
);
// A célula de cada ticket, dita ao card: quem muda de célula volta a esperar antes de
// aceitar o Pronto (`KDS_ARM_DELAY_MS`), além do silêncio da grade que se acomoda.
function placementCell(pk: number): string {
  const place = slice.value.placements.get(pk);
  return place ? `${place.row}.${place.column}` : "";
}
function placementStyle(pk: number) {
  const place = slice.value.placements.get(pk);
  if (!place) return {};
  return { gridColumn: String(place.column + 1), gridRow: String(place.row + 1) };
}

// Atalho "/" leva à busca (ensinado no campo).
useEventListener(window, "keydown", (event: KeyboardEvent) => {
  if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
  const target = event.target as HTMLElement | null;
  if (target && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))) return;
  event.preventDefault();
  searchInput.value?.focus();
});

// O aviso do pedido novo: QUAL pedido está tocando ("Pedido novo U13"), com o Visto.
const attentionCodes = computed(() => {
  const codes: string[] = [];
  for (const key of attentionKeys.value) {
    if (!key.startsWith("active:")) continue;
    const card = tickets.value.find((c) => `active:${c.pk}` === key);
    if (card) codes.push(splitRef(card.order_ref).code);
  }
  return codes;
});
const attentionTitle = computed(() => {
  const codes = attentionCodes.value;
  if (!codes.length) return "Aviso novo";
  if (codes.length === 1) return `Pedido novo ${codes[0]}`;
  return `${codes.length} pedidos novos: ${codes.slice(0, 3).join(", ")}${codes.length > 3 ? "…" : ""}`;
});
// O dispositivo que não conseguiu seguir a estação (ver `followStation`).
const followFailed = ref(false);
// Os avisos da tela, na ordem do que importa agora (`stationAlertOrder`): o som que o
// navegador bloqueou (nada toca até alguém tocar na tela), o pedido novo e o push que não
// segue esta estação. O primeiro aparece inteiro; os outros ficam em "e mais N" (regra do
// kit). A mudança e o cancelamento não moram aqui: moram no card afetado.
const screenAlerts = computed<OperatorScreenAlert[]>(() => {
  const current = view.value;
  if (!current || notHere.value) return [];
  const alerts: Record<StationAlertId, OperatorScreenAlert> = {
    attention: {
      id: "attention",
      color: "info",
      icon: "i-lucide-bell-ring",
      title: attentionTitle.value,
      description: attentionLine(soundAnnounces.value),
      action: { label: "Visto", onSelect: () => void acknowledgeAttention() },
    },
    "sound-blocked": {
      id: "sound-blocked",
      color: "warning",
      icon: "i-lucide-volume-x",
      title: "O navegador bloqueou o som desta estação",
      description: "Pedido novo entra sem tocar até alguém ativar o som.",
      action: { label: "Ativar o som", onSelect: () => void activateAttentionSound() },
    },
    "follow-failed": {
      id: "follow-failed",
      color: "warning",
      icon: "i-lucide-bell-off",
      title: "Os avisos desta estação não chegam a este dispositivo",
      description: "Com a tela apagada, pedido novo não avisa. Com a tela acesa, o som segue.",
      action: { label: "Tentar de novo", onSelect: followStation },
    },
  };
  return stationAlertOrder({
    attention: attentionPending.value,
    soundBlocked: soundOn.value && soundBlocked.value,
    followFailed: followFailed.value,
  }).map((id) => alerts[id]);
});

// O ⋯ "Mais ações": o que age na tela inteira. O Histórico de hoje (ver e reabrir o que
// já saiu do quadro) e Atualizar. Tamanho do ticket e som moram na barra da estação
// (dono, 13/10/2026); só o celular, que não tem a barra, guarda os Ajustes da estação no ⋯.
const headerActions = computed<OperatorHeaderAction[]>(() => {
  return [
    {
      label: "Histórico de hoje",
      icon: "i-lucide-history",
      onSelect: () => {
        historyOpen.value = true;
      },
    },
    ...(isPhone.value
      ? [
          {
            label: soundOn.value ? "Ajustes da estação (som ligado)" : "Ajustes da estação (som desligado)",
            icon: soundOn.value ? "i-lucide-volume-2" : "i-lucide-volume-x",
            onSelect: () => {
              settingsOpen.value = true;
            },
          },
        ]
      : []),
    { label: "Atualizar", icon: "i-lucide-refresh-cw", onSelect: () => void refresh() },
  ];
});

// Detalhe: o card é leitura de relance; o toque na área de leitura abre o detalhe.
const openTicketPk = ref<number | null>(null);
const openTicket = computed<KDSTicketProjection | null>(() => {
  const pk = openTicketPk.value;
  if (pk == null) return null;
  return tickets.value.find((c) => c.pk === pk) ?? null;
});
// O detalhe mostra o ticket do quadro, ou o do Histórico de hoje em só leitura (por cima
// da lista: fechar o detalhe volta à lista).
const shownTicket = computed(() => openTicket.value ?? historyEntry.value?.ticket ?? null);
async function onVolumes(count: number) {
  const ticket = shownTicket.value;
  if (!ticket) return;
  const saved = await declareVolumes(ticket, count);
  if (saved && historyEntry.value) {
    await loadHistory();
    historyEntry.value = historyData.value?.entries.find((e) => e.ticket.pk === ticket.pk) ?? null;
  }
}
function setModalOpen(value: boolean) {
  if (!value) {
    openTicketPk.value = null;
    historyEntry.value = null;
  }
}

// O ticket em foco no celular: o tocado (ou o deslizado para Pronto), senão o primeiro
// da fila. O ato dele mora na ação na base.
const chosenPk = ref<number | null>(null);
const phoneFocus = computed<KDSTicketProjection | null>(
  () => filteredCards.value.find((card) => card.pk === chosenPk.value) ?? filteredCards.value[0] ?? null,
);
// Armar a ação na base: o botão fica no MESMO lugar ao passar de Iniciar para Pronto e
// quando o pedido em foco troca (o fim do Desfazer passa o botão ao pedido seguinte), então
// o toque que veio antes não pode cair no ato novo (`barNeedsArmDelay`, a mesma janela do
// card, `KDS_ARM_DELAY_MS`).
const barArmed = ref(true);
let barArmTimer: ReturnType<typeof setTimeout> | null = null;
watch(
  () => [phoneFocus.value?.pk, phoneFocus.value?.status] as const,
  ([pk, status], [previousPk, previousStatus]) => {
    if (barArmTimer) clearTimeout(barArmTimer);
    if (barNeedsArmDelay({ pk: previousPk, status: previousStatus }, { pk, status })) {
      barArmed.value = false;
      barArmTimer = setTimeout(() => (barArmed.value = true), KDS_ARM_DELAY_MS);
    } else {
      barArmed.value = true;
    }
  },
);
onBeforeUnmount(() => {
  if (barArmTimer) clearTimeout(barArmTimer);
});
const phoneAction = computed<OperatorActionBarAction | null>(() => {
  const card = phoneFocus.value;
  const current = view.value;
  if (!card || !current) return null;
  const code = splitRef(card.order_ref).code;
  const action = ticketAction(card, {
    armed: barArmed.value,
    finishing: current.finishingPks.has(card.pk),
  });
  switch (action.kind) {
    case "seen":
      return {
        label: `${action.label} ${code}`,
        icon: "i-lucide-eye",
        color: "error",
        disabled: !barArmed.value,
        onSelect: () => void acknowledgeChange(card.pk),
      };
    case "start":
      return {
        label: `Iniciar ${code}`,
        icon: "i-lucide-play",
        disabled: !barArmed.value,
        onSelect: () => void start(card.pk),
      };
    case "finish":
      return {
        label: `Pronto ${code}`,
        icon: "i-lucide-check",
        disabled: !action.enabled,
        onSelect: () => void finish(card.pk),
      };
    case "locked":
      return {
        label: `Pronto ${code}`,
        icon: "i-lucide-lock",
        disabled: true,
        reason: `${card.finish_block_label}. ${card.finish_block_reason}`,
      };
    // O Desfazer mora no MESMO botão da base onde o Pronto foi tocado (dono,
    // 09/10/2026): a barra não muda, só o texto, e o fundo esvazia atrás dele.
    case "undo": {
      const until = finishUntil.value.get(card.pk);
      if (!until) return null;
      return {
        label: `Desfazer ${code}`,
        icon: "i-lucide-undo-2",
        ariaLabel: `Desfazer o Pronto do pedido ${code}`,
        timed: { until, duration: KDS_UNDO_WINDOW_MS },
        onSelect: () => void undoFinish(card.pk),
      };
    }
    default:
      return null;
  }
});
const phoneContext = computed(() => {
  const card = phoneFocus.value;
  if (!card) return { label: "", value: "" };
  return {
    label: `${splitRef(card.order_ref).code} · ${ticketOverline(card)}`,
    value: ticketClockLabel(card),
  };
});

// Toque longo no celular (prévia v4 nota 7): o menu do pedido com ver o pedido,
// desfazer e reabrir.
const heldPk = ref<number | null>(null);
const heldTicket = computed(() => tickets.value.find((card) => card.pk === heldPk.value) ?? null);
const holdOpen = computed({
  get: () => heldPk.value != null,
  set: (value: boolean) => {
    if (!value) heldPk.value = null;
  },
});
function onHold(pk: number) {
  heldPk.value = pk;
}

// O celular da estação pequena leva a estação no bolso: o pedido novo chega por push
// e vibra com a tela apagada (SUITE-UX §10.3, prévia v4 b). Abrir o quadro no celular
// segue a estação por um turno (o servidor guarda; seguir outra deixa esta).
// Sem seguir, o push desta estação não chega a este dispositivo: a tela diz isso em vez
// de "Avisos ligados", e o som segue enquanto a tela está acesa (K2, #3918).
const push = useWebPush();
function followStation() {
  void ($fetch as (path: string, opts: { method: string; body: Record<string, unknown> }) => Promise<unknown>)(
    `/api/v1/backstage/kds/${encodeURIComponent(stationRef.value)}/follow/`,
    { method: "POST", body: {} },
  ).then(
    () => { followFailed.value = false; },
    () => { followFailed.value = true; },
  );
}
onMounted(() => {
  if (!isPhone.value) return;
  followStation();
});

// Toque no Pronto travado pelo pagamento: o motivo, com as palavras do servidor.
function warnLocked(pk: number) {
  const card = tickets.value.find((c) => c.pk === pk);
  if (!card) return;
  useSonner.warning(`${card.finish_block_label}. ${card.finish_block_reason}`);
}
function clearSearchAndFilter() {
  query.value = "";
  filter.value = "all";
}
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col" data-compact-page>
    <!-- No celular (abaixo de `md`), a linha do chão do kit, como no Gestor: o selo com o
         ponto de conexão (a cadência e a hora da leitura no topo do ⋮), a busca, o sino e
         o ⋮ no canto. Ela toma o lugar da barra de cima e do "Ao vivo" da mesa. -->
    <OperatorCompactBar
      :title="stationTitle"
      :tone="liveTone"
      :time="lastRead"
      :conn-label="liveLabel"
      :query="query"
      search-button-label="Buscar por código, cliente ou item"
      :options="headerActions"
      @clear="clearSearchAndFilter"
    />
    <OperatorPageHeader
      :title="stationTitle"
      :alerts="screenAlerts"
      :actions="headerActions"
      desk-only-filters
    >
      <template #status>
        <OperatorLiveStatus :tone="liveTone" :time="lastRead" :label="liveLabel" :short-label="liveShortLabel" :detail="liveCue.title" />
      </template>
      <template #search>
        <OperatorSuiteSearch
          ref="searchInput"
          v-model="query"
          screen-label="filtrando os tickets"
          placeholder="Código, cliente ou item"
          aria-label="Buscar pedido por código, cliente ou item (atalho: /)"
        />
      </template>
      <!-- Na mesa, os controles da estação (tamanho do ticket e som, que também dizem o
           estado) e a hora de relance; o resto age pelo ⋯ "Mais ações". Depois de
           montar: o quadro conta a densidade e o som ao shell só no cliente. -->
      <template #actions>
        <ClientOnly>
          <KdsStationControls
            v-if="view && !notHere && !isPhone"
            class="max-md:hidden"
            :sound-blocked="soundBlocked"
            @activate-sound="activateAttentionSound"
          />
        </ClientOnly>
        <OperatorClock class="pl-1 max-md:hidden" />
      </template>
      <!-- Os recortes da fila (só na mesa: o celular mostra a fila inteira, a mais
           urgente primeiro, prévia v4 b). -->
      <template v-if="tickets.length" #filters>
        <OperatorQuickFilters
          v-model="filterModel"
          :items="filterTabs"
          label="Recortes da fila"
          data-kds-filters
        />
        <span class="text-sm text-muted-foreground">Mais urgente primeiro, da esquerda para a direita.</span>
      </template>
    </OperatorPageHeader>

    <!-- No celular a região rola; na mesa a grade enche a altura e rola por dentro. -->
    <section
      class="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-3 pt-3 pb-3 md:overflow-hidden md:px-4 md:pt-2.5 md:pb-2"
    >
      <OperatorScreenState v-if="pending && !view" state="loading" what="os pedidos desta estação" />
      <!-- Estação que não existe mais (404): não é falha de conexão, e o board em
           cache seria de uma estação que sumiu. Diz o que houve e leva à lista. -->
      <OperatorScreenState
        v-else-if="notHere"
        state="empty"
        icon="i-lucide-map-pin-off"
        title="Esta estação não existe mais"
        description="Escolha a estação deste dispositivo na lista."
      >
        <template #actions>
          <NuxtButton to="/" color="neutral" variant="outline" icon="i-lucide-list" label="Ver estações" />
        </template>
      </OperatorScreenState>
      <OperatorScreenState
        v-else-if="error && !view"
        state="error"
        what="os pedidos desta estação"
        @retry="refresh()"
      />
      <!-- Erro com dados em cache NUNCA apaga o board: um blip de 1 poll não pode
           esconder os tickets da cozinha. O aviso em cima, os cards embaixo. -->
      <OperatorScreenState v-else-if="error && view" state="offline" :since="lastRead" />

      <template v-if="view && !notHere">
        <!-- A FAZER: o que falta somando a fila INTEIRA (inclusive o "+N"), numa linha,
             sem chip cortado na borda. Só na mesa. -->
        <KdsAllDayStrip v-if="view.allDay.length && deskVariant" class="max-md:hidden" :entries="view.allDay" />

        <!-- vazio: estação zerada, estado calmo (omotenashi) -->
        <OperatorScreenState
          v-if="!view.cards.length && !view.cancelled.length"
          state="empty"
          icon="i-lucide-coffee"
          title="Tudo em dia"
          :description="emptyTodayLine"
          :calm="soundAnnounces ? emptyTodayLine : ''"
        >
          <template v-if="!soundAnnounces" #actions>
            <NuxtButton
              color="neutral"
              variant="outline"
              icon="i-lucide-volume-2"
              :label="soundOn && soundBlocked ? 'Ativar o som' : 'Ligar o som'"
              @click="handleSoundAction"
            />
          </template>
        </OperatorScreenState>

        <!-- busca ou recorte sem resultado -->
        <OperatorScreenState
          v-else-if="!filteredCards.length"
          state="empty"
          icon="i-lucide-search-x"
          :title="query.trim() ? `Nenhum pedido para “${query.trim()}”.` : 'Nenhum pedido neste recorte.'"
        >
          <template #actions>
            <NuxtButton color="neutral" variant="outline" label="Limpar busca e recorte" @click="clearSearchAndFilter" />
          </template>
        </OperatorScreenState>

        <template v-else>
          <!-- celular: um ticket em foco + a fila em linhas -->
          <KdsPhoneQueue
            v-if="phoneVariant"
            class="md:hidden"
            :cards="filteredCards"
            :focus-pk="phoneFocus?.pk ?? null"
            :next-pk="query ? null : view.nextPk"
            :addition-pks="view.additionPks"
            :finishing-pks="view.finishingPks"
            :finish-until="finishUntil"
            :all-day="view.allDay"
            :density="density"
            :push-on="push.active.value && !followFailed"
            @choose="(pk) => (chosenPk = pk)"
            @open="(pk) => (openTicketPk = pk)"
            @undo="(pk) => undoFinish(pk)"
            @finish="(pk) => finish(pk)"
            @seen="(pk) => acknowledgeChange(pk)"
            @hold="onHold"
          />

          <!-- tablet e desktop: a fila em foco -->
          <div v-if="deskVariant" class="flex min-h-0 flex-1 flex-col gap-2 max-md:hidden">
            <div ref="gridBox" class="min-h-0 flex-1 overflow-y-auto" data-kds-grid-box>
              <TransitionGroup
                tag="div"
                name="kds-card"
                class="relative grid gap-2.5"
                :class="{ 'pointer-events-none': gridSettling }"
                :style="gridStyle"
                :data-kds-settling="gridSettling || undefined"
                data-kds-grid
              >
                <div
                  v-for="card in slice.visible"
                  :key="card.pk"
                  class="relative isolate z-[1] flex self-start"
                  :style="placementStyle(card.pk)"
                  :data-kds-grid-pk="card.pk"
                  data-kds-grid-cell
                >
                  <KdsTicketCard
                    :ticket="card"
                    :density="density"
                    :eyebrow="positions.get(card.pk) ?? ''"
                    :next="!query && filter === 'all' && card.pk === view.nextPk"
                    :addition="view.additionPks.has(card.pk)"
                    :finishing="view.finishingPks.has(card.pk)"
                    :finish-until="finishUntil.get(card.pk)"
                    :cell="placementCell(card.pk)"
                    @open="whenSettled(() => (openTicketPk = card.pk))"
                    @start="whenSettled(() => start(card.pk))"
                    @finish="whenSettled(() => finish(card.pk))"
                    @undo="whenSettled(() => undoFinish(card.pk))"
                    @seen="whenSettled(() => acknowledgeChange(card.pk))"
                    @locked="whenSettled(() => warnLocked(card.pk))"
                  />
                </div>
              </TransitionGroup>
            </div>
            <!-- o excedente: número e agregado, nunca card minúsculo nem paginação -->
            <NuxtButton
              v-if="slice.rest.length"
              color="neutral"
              variant="outline"
              block
              class="shrink-0 justify-center whitespace-normal text-center"
              data-kds-rest
              @click="expanded = true"
            >
              <span>
                <b class="tabular-nums text-highlighted">{{ rest.count }}</b>
                · {{ rest.detail }} ·
                <span class="font-semibold text-highlighted underline underline-offset-2">Ver a fila inteira</span>
              </span>
            </NuxtButton>
            <NuxtButton
              v-else-if="expanded"
              color="neutral"
              variant="outline"
              block
              class="shrink-0 justify-center"
              label="Voltar à fila em foco"
              data-kds-rest-collapse
              @click="expanded = false"
            />
          </div>
        </template>
      </template>
    </section>

    <!-- celular: o ato do ticket em foco, na base, entre a fila e a barra inferior -->
    <div v-if="phoneVariant && phoneAction && view && !notHere" class="contents md:hidden">
      <OperatorActionBar
        :action="phoneAction"
        :context-label="phoneContext.label"
        :context-value="phoneContext.value"
        label="Ato do pedido em foco"
      />
    </div>

    <!-- toque longo no celular: ver o pedido, desfazer, o Histórico de hoje -->
    <KdsHoldSheet
      v-model:open="holdOpen"
      :ticket="heldTicket"
      :finishing="heldTicket ? view?.finishingPks.has(heldTicket.pk) ?? false : false"
      @view="heldTicket && (openTicketPk = heldTicket.pk)"
      @undo="heldTicket && undoFinish(heldTicket.pk)"
      @history="historyOpen = true"
    />

    <!-- Histórico de hoje: concluídos e cancelados desde 0h, só desta estação. Vem ANTES
         do detalhe: o detalhe aberto da lista desenha por cima dela (ordem do portal). -->
    <KdsHistoryDialog
      v-model:open="historyOpen"
      v-model:query="historyQuery"
      :history="historyData"
      :pending="historyPending"
      :error="historyError"
      :reopening-pk="historyReopeningPk"
      @view="(entry) => (historyEntry = entry)"
      @reopen="reopenFromHistory"
      @retry="loadHistory()"
    />

    <!-- detalhe (aberto pelo card ou pelo toque longo) -->
    <KdsTicketModal
      :open="shownTicket != null"
      :ticket="shownTicket"
      :history="openTicket ? null : historyEntry"
      :volumes-busy="volumesBusy"
      @update:open="setModalOpen"
      @volumes="onVolumes"
    />
  </main>
</template>

<style scoped>
/* Transição da grade: no Pronto, o card sai com um respiro e o próximo "assume o
   foco"; novos pedidos entram com o mesmo respiro. Ninguém DESLIZA de uma célula para
   outra (a grade não tem classe de movimento): o deslize fazia um ticket passar por cima do botão de
   outro (beta 06/11, Separação 800x600: o E09 cobria o T69). Quem troca de célula
   aparece direto nela; o respiro de quem entra fica dentro da própria célula. */
.kds-card-enter-active,
.kds-card-leave-active {
  transition:
    opacity 0.28s ease,
    transform 0.28s ease;
}
.kds-card-enter-from,
.kds-card-leave-to {
  opacity: 0;
  transform: scale(0.96);
}

/* O ticket que sai fica ATRÁS de quem entra na célula dele, não recebe toque (a
   célula já é de outro pedido) e sai do fluxo da grade: posto sobre a área da célula
   (a grade é o bloco de contenção), não alonga a linha nem empurra os vizinhos. */
.kds-card-leave-active {
  position: absolute;
  inset-inline: 0;
  top: 0;
  z-index: 0;
  pointer-events: none;
}

@media (prefers-reduced-motion: reduce) {
  .kds-card-enter-active,
  .kds-card-leave-active {
    transition: none;
  }
}
</style>
