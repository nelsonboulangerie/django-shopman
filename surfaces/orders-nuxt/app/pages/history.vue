<script setup lang="ts">
// Histórico — os pedidos que já saíram do painel (concluídos, cancelados, devolvidos).
//
// Pedido do dono (03/10/2026): "acesso a um histórico dos pedidos concluídos e
// cancelados, com filtro por data, status, forma de pagamento". O período e os
// recortes moram no painel de filtros único do kit (`OperatorFilterPanel`, com os
// favoritos da pessoa) e tudo mora na URL, então voltar do detalhe devolve a mesma
// lista. Filtrar e paginar é do servidor: a casa tem milhares de pedidos fechados.
import {
  periodLabel,
  resolvePeriod,
  todayIso,
  type PeriodSelection,
} from "../../../operator-kit/app/presentation/dates";
import { useRouteFilters } from "../../../operator-kit/app/composables/useRouteFilters";
import { filterBarActiveFilters } from "../../../operator-kit/app/presentation/filterBar";
import {
  HISTORY_PRESETS,
  historyDimensions,
  historyQueryFromRoute,
  offersWiderSearch,
  routeQueryFromHistory,
  WIDER_SEARCH_LABEL,
  widerSearch,
} from "~/presentation/history";
import { ORDERS_HISTORY_TRAIL } from "~/presentation/orderTrails";

useHead({ title: "Histórico" });

const route = useRoute();
const router = useRouter();
const today = ref(todayIso());
const historyQuery = computed(() => historyQueryFromRoute(route.query));
const { history, pending, error, refresh, readMetadata } = useOrderHistory(
  historyQuery,
  today,
);
// O "hoje" é o da casa, dito pelo servidor: o relógio do dispositivo pode estar em
// outro fuso, e a tela aberta desde ontem não pode seguir chamando ontem de hoje.
// Quando o servidor vira o dia, a lista se refaz no período novo.
watch(
  () => history.value?.today,
  (serverToday) => {
    if (serverToday && serverToday !== today.value) today.value = serverToday;
  },
  { immediate: true },
);
const visibility = useDocumentVisibility();
watch(visibility, (state) => {
  if (state === "visible") void refresh();
});

// O detalhe do pedido volta para cá (e não para o painel) com o mesmo recorte.
const historyLocation = useState<{
  path: string;
  query: Record<string, string>;
} | null>("orders-history-location", () => null);
watch(
  historyQuery,
  (query) => {
    historyLocation.value = {
      path: "/history",
      query: routeQueryFromHistory(query),
    };
  },
  { immediate: true },
);

const dimensions = computed(() =>
  historyDimensions(history.value?.facets ?? []),
);
const filters = useRouteFilters(dimensions, { resetKeys: ["page"] });

// "Atualizar" age sobre a tela inteira: mora no ⋯ da barra (fase 2, regras de
// precedência), no celular e na mesa. Os recortes e o período moram no painel de
// filtros único (`OperatorFilterPanel`): na mesa, chips ao lado do botão; no celular,
// os chips do cabeçalho.
const headerActions = [
  { label: "Atualizar", icon: "i-lucide-refresh-cw", onSelect: () => void refresh() },
];
const DEFAULT_PERIOD: PeriodSelection = { preset: "day", from: "", to: "" };
function clearSku() {
  router.replace({
    // O eixo da data de venda chega junto com o produto (o link do B.I.) e sai com ele.
    query: routeQueryFromHistory({ ...historyQuery.value, sku: "", basis: "", page: 1 }),
  });
}
const activeFilters = computed(() => [
  ...(historyQuery.value.sku
    ? [{
        key: "sku",
        label: `Produto: ${history.value?.sku_name || historyQuery.value.sku}`,
        remove: clearSku,
      }]
    : []),
  ...(historyQuery.value.period.preset !== DEFAULT_PERIOD.preset || historyQuery.value.period.from
    ? [{
        key: "period",
        label: periodLabel(
          historyQuery.value.period,
          resolvePeriod(historyQuery.value.period, { today: today.value }),
          today.value,
        ),
        remove: () => {
          period.value = DEFAULT_PERIOD;
        },
      }]
    : []),
  ...filterBarActiveFilters(dimensions.value, filters.value, (next) => {
    filters.value = next;
  }),
]);

const period = computed<PeriodSelection>({
  get: () => historyQuery.value.period,
  set: (next) =>
    router.replace({
      query: routeQueryFromHistory({
        ...historyQuery.value,
        period: next,
        page: 1,
      }),
    }),
});

const search = ref(historyQuery.value.q);
watch(
  () => historyQuery.value.q,
  (q) => {
    if (q !== search.value.trim()) search.value = q;
  },
);
watchDebounced(
  search,
  (q) => {
    if (q.trim() === historyQuery.value.q) return;
    router.replace({
      query: routeQueryFromHistory({
        ...historyQuery.value,
        q: q.trim(),
        page: 1,
      }),
    });
  },
  { debounce: 300 },
);

// Busca sem resultado num período curto: a tela diz onde procurou (no
// `total_label`) e oferece ampliar para os últimos 28 dias (P1-21).
const showWiderSearch = computed(() =>
  Boolean(
    history.value &&
      offersWiderSearch(historyQuery.value, today.value, history.value.total),
  ),
);
function searchWider() {
  router.replace({ query: routeQueryFromHistory(widerSearch(historyQuery.value)) });
}

function goToPage(page: number) {
  router.replace({
    query: routeQueryFromHistory({ ...historyQuery.value, page }),
  });
}

const items = computed(() => history.value?.items ?? []);
// A trilha do anterior/próximo do pedido (fase 2, `OperatorRecordNav`): a página que a
// tela mostra, com o recorte. O detalhe aberto daqui anda dentro destes.
const { remember: rememberTrail } = useRecordTrail(ORDERS_HISTORY_TRAIL);
watch(
  () => items.value.map((item) => item.ref).join("\n"),
  (refs) =>
    rememberTrail(refs ? refs.split("\n") : [], {
      from: route.fullPath,
      label: "Histórico",
    }),
  { immediate: true },
);
type HistoryRow = (typeof items.value)[number];
// Pedido é a chave (fixada, não some); Pagamento é coluna de apoio (some no celular).
// A ordem é a do servidor (paginada): o cabeçalho não ordena só a página da vez.
const historyColumns = [
  { id: "order", header: "Pedido", enableHiding: false },
  { id: "customer", header: "Cliente" },
  { id: "payment", header: "Pagamento", meta: { supporting: true } },
  { id: "total", header: "Total" },
];
function openOrder(ref: string) {
  router.push({ path: `/${encodeURIComponent(ref)}`, query: { from: "history" } });
}
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <OperatorPageHeader
      title="Histórico"
      :filters-wrap="false"
      :actions="headerActions"
      :active-filters="activeFilters"
    >
      <template #status>
        <span class="hidden op-micro text-muted-foreground lg:inline"
          >Pedidos concluídos, cancelados e devolvidos</span
        >
      </template>
      <template #search>
        <OperatorSuiteSearch
          v-model="search"
          screen-label="filtrando o histórico"
          placeholder="Pedido, nome ou telefone"
          aria-label="Buscar pedido no histórico"
        />
      </template>
      <!-- O painel de filtros único: favoritos, data (o período da lista mora aqui) e
           os recortes. O recorte do produto (o "Abrir os N pedidos" do B.I.) vai
           como chip ao lado, na mesa; no celular, com os chips do cabeçalho. -->
      <template #filter-panel>
        <div class="flex min-w-0 flex-wrap items-center gap-2">
          <OperatorFilterPanel
            v-model="filters"
            v-model:period="period"
            :dimensions="dimensions"
            :period-presets="HISTORY_PRESETS"
            custom-period
            :default-period="DEFAULT_PERIOD"
            :today="today"
            :max="today"
            surface="orders"
            screen="history"
          />
          <NuxtButton
            v-if="historyQuery.sku"
            class="max-sm:hidden"
            type="button"
            :label="`Produto: ${history?.sku_name || historyQuery.sku}`"
            trailing-icon="i-lucide-x"
            color="primary"
            variant="ghost"
            active
            active-variant="soft"
            :aria-label="`Tirar o recorte do produto ${history?.sku_name || historyQuery.sku}`"
            data-history-sku
            @click="clearSku()"
          />
        </div>
      </template>
      <!-- A leitura (total e frescor): no fim da linha na mesa; no celular, numa faixa
           de texto logo abaixo da linha. -->
      <template #filters-end>
        <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span
            v-if="history"
            class="shrink-0 text-xs text-muted-foreground tabular-nums"
            data-history-total
            >{{ history.total_label }}</span
          >
          <ReadFreshness
            inline
            :metadata="readMetadata"
            :failed="Boolean(error)"
          />
        </div>
      </template>
    </OperatorPageHeader>

    <section class="min-h-0 flex-1 overflow-auto p-4 sm:p-6">
      <!-- A tabela da suíte (`OperatorTable`): compacta, com o estado da tela e a forma
           guardada no dispositivo ("Exibir" na toolbar). -->
      <OperatorTable
        :data="items"
        :columns="historyColumns"
        :row-key="(row: HistoryRow) => row.ref"
        :row-label="(row: HistoryRow) => `o pedido ${row.ref}`"
        :on-select="(row: HistoryRow) => openOrder(row.ref)"
        :loading="pending"
        :error="Boolean(error)"
        what="o histórico"
        :error-description="history ? 'Exibindo a última lista carregada.' : ''"
        empty-icon="i-lucide-history"
        :empty-title="history ? `${history.total_label}.` : 'Nenhum pedido neste recorte.'"
        pinned="order"
        view-key="orders-history"
        caption="Pedidos concluídos, cancelados e devolvidos"
        data-history-list
        retryable
        @retry="refresh()"
      >
        <template v-if="showWiderSearch" #empty-actions>
          <NuxtButton
            type="button"
            :label="WIDER_SEARCH_LABEL"
            icon="i-lucide-calendar-search"
            color="primary"
            data-history-wider-search
            @click="searchWider()"
          />
        </template>
        <template #order-cell="{ row }">
          <div :data-history-row="row.original.ref">
            <span class="flex flex-wrap items-center gap-x-2 gap-y-1">
              <NuxtLink
                :to="{
                  path: `/${encodeURIComponent(row.original.ref)}`,
                  query: { from: 'history' },
                }"
                class="font-mono font-semibold tabular-nums hover:underline"
                >{{ row.original.ref }}</NuxtLink
              >
              <NuxtBadge
                :color="
                  row.original.status_tone === 'danger'
                    ? 'error'
                    : row.original.status_tone === 'success'
                      ? 'success'
                      : row.original.status_tone === 'warning'
                        ? 'warning'
                        : 'neutral'
                "
                :label="row.original.status_label"
              />
            </span>
            <span class="block text-xs text-muted-foreground tabular-nums"
              data-history-closed
              >{{ row.original.closed_label }} ·
              {{ row.original.channel_label }}</span
            >
          </div>
        </template>
        <template #customer-cell="{ row }">
          <span
            class="block min-w-32"
            :class="row.original.customer_label ? '' : 'text-muted-foreground'"
            >{{
              row.original.customer_label || "Cliente não identificado"
            }}</span
          >
          <span
            v-if="row.original.fulfillment_label"
            class="text-xs text-muted-foreground"
            >{{ row.original.fulfillment_label }}</span
          >
        </template>
        <template #payment-cell="{ row }">
          <span class="text-muted-foreground">{{
            row.original.payment_label
          }}</span>
        </template>
        <template #total-cell="{ row }">
          <span class="block whitespace-nowrap font-semibold tabular-nums">{{
            row.original.total_display
          }}</span>
          <!-- O destino do dinheiro do cancelado e do devolvido, junto do valor (a
               coluna Pagamento some no celular): estornado, a
               estornar, nada cobrado. O que ainda não voltou ao cliente se destaca. -->
          <span
            v-if="row.original.money_outcome"
            class="block min-w-28 text-xs"
            :class="
              row.original.money_outcome_pending
                ? 'font-medium text-warning'
                : 'text-muted-foreground'
            "
            data-history-money
            >{{ row.original.money_outcome }}</span
          >
        </template>
        <template v-if="history && (history.page > 1 || history.has_next)" #footer>
          <div class="flex flex-wrap items-center justify-between gap-3">
            <span class="op-micro text-muted-foreground tnum">{{
              history.total_label
            }}</span>
            <NuxtPagination
              :page="history.page"
              :total="history.total"
              :items-per-page="history.page_size"
              :disabled="pending"
              aria-label="Páginas"
              @update:page="goToPage"
            />
          </div>
        </template>
      </OperatorTable>
    </section>
  </main>
</template>
