<script setup lang="ts">
// Qualidade = a revisão do gestor sobre o lote já finalizado (quality_reviewed /
// quality_corrected). A classificação continua acontecendo na Finalização
// (ADR-017 §9): o lote fica pronto já classificado, e aqui o gestor confere por
// exceção (QualityGatePanel), confirma o conjunto sem exceção num ato só ou
// corrige a partição de um lote (QcCloseScreen em modo de correção). Mesma
// projeção da Finalização (o quiosque de QC), outra pergunta.
import type { QCOrderCardProjection } from "~/types/production";
import { isStale } from "~/presentation/production";
import { useProductionDay } from "~/composables/useProductionDay";
import type { QcPartitionGroup } from "~/presentation/qc";
import { qualityGate } from "~/presentation/qualityGate";
import { staleReadAlert } from "~/presentation/liveSeal";
import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import {
  periodAnchor,
  periodOfDay,
  type PeriodSelection,
} from "../../../operator-kit/app/presentation/dates";

const route = useRoute();
const routeDate = typeof route.query.date === "string" ? route.query.date : "";
const {
  kiosk,
  selectedDate,
  pending,
  error,
  submitting,
  refresh,
  realtime,
  fallbackPollMs,
  reviewQuality,
  reviewQualityBatch,
  correctQuality,
} = useQcKiosk(routeDate);

const stale = computed(() =>
  isStale({ error: !!error.value, hasData: !!kiosk.value }),
);
// A primeira leitura falhou e não há lote nenhum: a tela diz o erro, com "Tentar de
// novo", em vez de ficar em branco (P1-18). Havendo dado, o aviso de dado velho mora
// nos `alerts` do cabeçalho, com X (P2-07).
const offline = computed(() => !!error.value && !kiosk.value);
const qualityAlerts = computed<OperatorScreenAlert[]>(() =>
  stale.value
    ? [
        staleReadAlert(
          "os lotes",
          refresh,
          "Confira antes de confirmar: outro tablet pode ter mudado um lote.",
        ),
      ]
    : [],
);

useHead({ title: "Qualidade" });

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

// Mesmo "Período" da Finalização: o lote de ontem se revisa a um toque de ‹.
// "Hoje" vira à meia-noite (WP-F19); vazio é hoje e o servidor resolve.
const { todayISO } = useProductionDay();
const period = computed<PeriodSelection>({
  get: () => periodOfDay("day", selectedDate.value, todayISO.value),
  set: (next) => {
    const day = periodAnchor(next, todayISO.value);
    selectedDate.value = day === todayISO.value ? "" : day;
  },
});

// "sáb 03/10 · lotes finalizados hoje" sob o título (v4); a hora vem do ponto ao vivo.
const qualitySubtitle = computed(() => {
  const iso = selectedDate.value || todayISO.value;
  const label = shortDay(iso);
  return selectedDate.value === ""
    ? `${label} · lotes finalizados hoje`
    : `${label} · lotes finalizados no dia`;
});
function shortDay(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!match) return "";
  const day = new Date(Date.UTC(+match[1]!, +match[2]! - 1, +match[3]!));
  const weekday = ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"][day.getUTCDay()];
  return `${weekday} ${match[3]}/${match[2]}`;
}
function shiftDay(delta: number) {
  const base = selectedDate.value || todayISO.value;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(base);
  if (!match) return;
  const day = new Date(Date.UTC(+match[1]!, +match[2]! - 1, +match[3]! + delta));
  const next = day.toISOString().slice(0, 10);
  period.value = periodOfDay("day", next > todayISO.value ? todayISO.value : next, todayISO.value);
}

// O portão vê TODOS os lotes do dia, sem o filtro da busca: o cartão "N lotes
// sem exceção" precisa contar exatamente o conjunto que o ato confirma (o
// servidor assina esse conjunto). Ele mesmo separa os finalizados (sem exceção /
// exceções / confirmados) dos em produção.
const qualityOrders = computed(() => kiosk.value?.orders ?? []);
const batchAvailable = computed(
  () =>
    kiosk.value?.actions.some(
      (action) => action.kind === "review_qc_batch" && action.enabled,
    ) === true,
);
const qualityPendingCount = computed(
  () =>
    (kiosk.value?.orders ?? []).filter(
      (order) => order.closed && !order.quality_reviewed,
    ).length,
);

// A troca "Para confirmar | Confirmados" mora na linha do título (prévia v4
// `producao-qualidade4.html`), com as contagens do mesmo portão do painel.
const view = ref<"pending" | "reviewed">("pending");
const gateCounts = computed(() => {
  const gate = qualityGate(qualityOrders.value);
  return {
    pending: gate.clean.length + gate.exceptions.length,
    reviewed: gate.reviewed.length,
  };
});
const viewTabs = computed(() => [
  { value: "pending", label: `Para confirmar ${gateCounts.value.pending}` },
  { value: "reviewed", label: `Confirmados ${gateCounts.value.reviewed}` },
]);
// Dias anteriores e relatórios moram no ⋯ "Mais ações" (dados, o kit desenha).
const dayActions = computed(() => [
  { label: "Dia anterior", icon: "i-lucide-chevron-left", onSelect: () => shiftDay(-1) },
  ...(selectedDate.value !== ""
    ? [
        { label: "Dia seguinte", icon: "i-lucide-chevron-right", onSelect: () => shiftDay(1) },
        {
          label: "Voltar para hoje",
          icon: "i-lucide-calendar-check",
          onSelect: () => {
            selectedDate.value = "";
          },
        },
      ]
    : []),
  { label: "Relatórios de qualidade", icon: "i-lucide-chart-column", to: "/reports" },
]);
// O selo da Qualidade no rail: os lotes finalizados esperando a revisão. Fora desta
// tela o selo some (o número sem a leitura viva mentiria).
const productionRail = useProductionRail();
watch(
  qualityPendingCount,
  (count) => {
    productionRail.value.qualityPending = count;
  },
  { immediate: true },
);
onBeforeUnmount(() => {
  productionRail.value.qualityPending = 0;
});

function projectedAction(ref: string) {
  return kiosk.value?.actions.find((action) => action.ref === ref);
}

function correctionAvailable(order: QCOrderCardProjection): boolean {
  return projectedAction(`correct_qc:${order.pk}`)?.enabled === true;
}

function reviewAvailable(order: QCOrderCardProjection): boolean {
  return projectedAction(`review_qc:${order.pk}`)?.enabled === true;
}

// A consequência já está escrita no cartão, antes do gesto: o toque É a
// confirmação (sem caixa do navegador por cima).
async function confirmQuality(order: QCOrderCardProjection) {
  if (!reviewAvailable(order)) return;
  const result = await reviewQuality(order.pk, order.rev);
  if (result.ok) useSonner.success(`Qualidade de ${order.recipe_name} confirmada.`);
}

async function confirmQualityBatch() {
  if (!batchAvailable.value) return;
  const count = (kiosk.value?.orders ?? []).filter(
    (order) => order.closed && !order.quality_reviewed && !order.quality_exception,
  ).length;
  const result = await reviewQualityBatch();
  if (result.ok)
    useSonner.success(
      count === 1 ? "1 lote confirmado." : `${count} lotes confirmados.`,
    );
}

// O atalho dos lotes ainda em produção leva à Finalização, no mesmo dia.
function goClose() {
  navigateTo({
    path: "/close",
    query: selectedDate.value ? { date: selectedDate.value } : {},
  });
}

// ── Correção da partição de um lote finalizado ─────────────────────────────────
// O lote em correção mora na URL (`?lot=<pk>`, com o dia e a busca), como no
// Finalização: o voltar do navegador volta ao portão, e o anterior e o próximo
// andam entre os lotes que o portão mostra com Corrigir.
const QUALITY_LOTS_TRAIL = "production-quality-lots";
const correcting = ref<QCOrderCardProjection | null>(null);
const routeLot = computed(() =>
  typeof route.query.lot === "string" ? route.query.lot : "",
);

function qualityQuery(lot = ""): Record<string, string> {
  const next: Record<string, string> = {};
  if (selectedDate.value) next.date = selectedDate.value;
  const search = query.value.trim();
  if (search) next.q = search;
  if (lot) next.lot = lot;
  return next;
}
function lotLocation(lot: string) {
  return { path: "/quality", query: qualityQuery(lot) };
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

function openCorrection(order: QCOrderCardProjection) {
  if (!correctionAvailable(order)) return;
  void navigateTo(lotLocation(String(order.pk)));
}

// Sair da correção substitui a entrada dela no histórico.
function backToGate() {
  correcting.value = null;
  if (routeLot.value) void navigateTo(lotLocation(""), { replace: true });
}

// O lote da URL vira a correção. Guardado ao entrar (a revisão vista é a que a
// correção confirma); lote sem correção possível volta ao portão.
watch(
  [routeLot, () => kiosk.value, pending],
  ([lot]) => {
    if (!lot) {
      correcting.value = null;
      return;
    }
    if (!kiosk.value) return;
    if (correcting.value && String(correcting.value.pk) === lot) return;
    const order = kiosk.value.orders.find((item) => String(item.pk) === lot);
    if (!order && pending.value) return;
    if (!order || !correctionAvailable(order)) {
      backToGate();
      return;
    }
    correcting.value = order;
  },
  { immediate: true },
);

// A trilha: os lotes que o portão mostra com Corrigir, na vista e com a busca da
// pessoa. Gravada só com o portão na tela.
function matchesQuery(order: QCOrderCardProjection): boolean {
  const q = query.value.trim().toLowerCase();
  if (!q) return true;
  return (
    order.recipe_name.toLowerCase().includes(q) ||
    order.output_sku.toLowerCase().includes(q) ||
    order.ref.toLowerCase().includes(q)
  );
}
const { remember: rememberLots } = useRecordTrail(QUALITY_LOTS_TRAIL);
const trailFrom = computed(() => {
  const search = new URLSearchParams(qualityQuery()).toString();
  return search ? `/quality?${search}` : "/quality";
});
watch(
  () => {
    const gate = qualityGate(qualityOrders.value);
    const shown = view.value === "pending" ? gate.exceptions : gate.reviewed;
    return [
      shown
        .filter((order) => matchesQuery(order) && correctionAvailable(order))
        .map((order) => String(order.pk))
        .join("\n"),
      trailFrom.value,
      view.value === "pending" ? "Exceções para olhar" : "Confirmados",
      routeLot.value,
    ] as const;
  },
  ([ids, from, label, lot]) => {
    if (lot) return;
    rememberLots(ids ? ids.split("\n") : [], { from, label });
  },
  { immediate: true },
);

interface QcCorrectionPayload {
  partition: QcPartitionGroup[];
  reason: string;
}

async function onConfirm(payload: QcCorrectionPayload) {
  const order = correcting.value;
  if (!order) return;
  const result = await correctQuality(
    order.pk,
    order.rev,
    payload.partition,
    payload.reason,
  );
  if (result.ok) {
    useSonner.success("Qualidade corrigida.");
    backToGate();
  }
}

const screenSubtitle = computed(() => {
  const order = correcting.value;
  if (!order) return "";
  return [order.output_sku, order.started_at_display].filter(Boolean).join(" · ");
});
const screenPlanned = computed(() => {
  if (!correcting.value) return null;
  const value = Number(correcting.value.planned_qty);
  return Number.isFinite(value) ? Math.round(value) : null;
});
const screenStarted = computed(() => {
  if (!correcting.value?.started_qty) return null;
  const value = Number(correcting.value.started_qty);
  return Number.isFinite(value) ? Math.round(value) : null;
});
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <ProductionHeader
      v-model:query="query"
      title="Qualidade"
      :subtitle="qualitySubtitle"
      :pending="pending"
      :stale="stale"
      :offline="offline"
      :realtime="realtime"
      :poll-ms="fallbackPollMs"
      :alerts="qualityAlerts"
      search-placeholder="Buscar lote ou produto"
      search-label="filtrando os lotes"
      :actions="dayActions"
      @refresh="refresh"
    >
      <!-- Anterior e próximo DENTRO do portão de onde a pessoa veio. Vindo por
           link, sem trilha: o par não aparece. -->
      <template v-if="correcting" #status>
        <OperatorRecordNav
          class="ms-auto"
          :trail="QUALITY_LOTS_TRAIL"
          :current="String(correcting.pk)"
          :to="lotLocation"
          previous-label="Lote anterior"
          next-label="Próximo lote"
        />
      </template>
      <template v-if="!correcting && kiosk && kiosk.orders.length" #primary>
        <NuxtTabs
          v-model="view"
          :items="viewTabs"
          :content="false"
          variant="pill"
          aria-label="Lotes da Qualidade"
          data-quality-view
        />
      </template>
    </ProductionHeader>

    <QcCloseScreen
      v-if="correcting && kiosk"
      ref="closeScreen"
      :key="`correct-${correcting.pk}`"
      :title="correcting.recipe_name"
      :subtitle="screenSubtitle"
      :planned="screenPlanned"
      :started="screenStarted"
      :grades="kiosk.grades"
      :defects="kiosk.defects"
      mode="correct"
      :initial-partition="correcting.partition"
      :submitting="submitting"
      @back="backToGate"
      @confirm="onConfirm($event)"
    />

    <div
      v-else
      class="flex w-full flex-col gap-4 px-4 py-4"
    >
      <OperatorScreenState
        v-if="offline"
        state="error"
        what="os lotes"
        description="Estamos tentando reconectar sozinhos."
        data-quality-error
        @retry="refresh()"
      />
      <p
        v-else-if="pending && !kiosk"
        class="py-10 text-center text-muted-foreground"
      >
        Carregando…
      </p>
      <p
        v-else-if="kiosk && !kiosk.orders.length"
        class="py-10 text-center text-muted-foreground"
      >
        Nenhum lote planejado para hoje.
      </p>

      <QualityGatePanel
        v-if="kiosk && kiosk.orders.length"
        v-model:view="view"
        hide-tabs
        :orders="qualityOrders"
        :query="query"
        :grades="kiosk.grades"
        :defects="kiosk.defects"
        :is-today="selectedDate === ''"
        :batch-available="batchAvailable"
        :submitting="submitting"
        :review-available="reviewAvailable"
        :correction-available="correctionAvailable"
        @confirm-batch="confirmQualityBatch"
        @confirm-one="confirmQuality"
        @correct="openCorrection"
        @go-close="goClose"
      />
      <!-- Tem mais abaixo (WP-F21): no fim do conteúdo que rola, antes do chrome. -->
      <MoreBelow />
    </div>
  </main>
</template>
