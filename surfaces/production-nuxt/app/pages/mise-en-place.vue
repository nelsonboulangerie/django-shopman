<script setup lang="ts">
// Preparação (mise en place) — the day's separation & weighing station.
// Two lenses over the same planned WOs:
//   · "Por preparo": each prep with its scaled ingredients — é a pesagem real,
//     e de onde saem as ETIQUETAS CEGAS (código do dia, ingrediente, peso,
//     data; nunca o nome da receita — o mapa código↔preparo é visão de gestor
//     no Admin). Impressão via print CSS: só as etiquetas saem no papel.
//   · "Por insumo": aggregated ingredient list — bom para conferir
//     provisionamento ("quanto de farinha no total?").
// As duas lentes marcam "Separado", e a marca mora no servidor: vale para todos os
// tablets do dia (D-042, item 5; `usePrepMarks`).
// Tablet/touch-first.
import type { MiseEnPlaceLineProjection } from "~/types/production";
import type { ProductionPrintingSourceProjection } from "~/types/productionPrinting";
import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import { isStale, previousOpenTitle } from "~/presentation/production";
import { staleReadAlert } from "~/presentation/liveSeal";
import { useProductionDay } from "~/composables/useProductionDay";
import {
  periodAnchor,
  periodOfDay,
  type PeriodSelection,
} from "../../../operator-kit/app/presentation/dates";
import {
  operationalTargetDisplay,
  keepNumberWithUnit,
  projectedQuantityDisplay,
  stockFacts,
  weighingLabels,
} from "~/presentation/weighing";
import {
  lineItemRef,
  markAuthorLine,
  prepIngredientItemRef,
} from "~/composables/useMiseEnPlace";

// Preparação olha hoje por padrão (a pesagem é do dia); amanhã na véspera.
// O "Período" do kit em Dia (Tipo 2): ‹ › andam um dia (amanhã é um toque).
// "Hoje" vira à meia-noite e a data acompanha, se estava em hoje (WP-F19).
const production = useProductionDay();
const todayISO = production.todayISO;
const selectedDate = ref(todayISO.value);
production.follow(selectedDate);
const period = computed<PeriodSelection>({
  get: () => periodOfDay("day", selectedDate.value, todayISO.value),
  set: (next) => {
    selectedDate.value = periodAnchor(next, todayISO.value);
  },
});

useOperatorLock("backstage.operate_production");

const { projection, lines, expand, pending, error, refresh, realtime, fallbackPollMs } =
  useMiseEnPlace(selectedDate);
const weighing = useWeighing(selectedDate);
// A quantidade mudou enquanto a pessoa olhava (409): relê as duas lentes.
const marks = usePrepMarks(selectedDate, () => refreshAll());

const lineMarked = (line: MiseEnPlaceLineProjection) =>
  marks.isMarked(lineItemRef(line.sku), line.quantity_display);
const lineMark = (line: MiseEnPlaceLineProjection) =>
  marks.markOf(lineItemRef(line.sku), line.quantity_display);
function toggleLine(line: MiseEnPlaceLineProjection) {
  marks.toggle(lineItemRef(line.sku), line.quantity_display, line.name);
}
const checkedCount = computed(
  () => lines.value.filter((line) => lineMarked(line)).length,
);

type Ticket = (typeof weighing.tickets.value)[number];
type Row = ReturnType<typeof weighing.rowsFor>[number];
const rowItemRef = (ticket: Ticket, row: Row) =>
  prepIngredientItemRef(ticket.recipe_ref, row.sku);
const rowMarked = (ticket: Ticket, row: Row) =>
  marks.isMarked(rowItemRef(ticket, row), row.quantity);
function toggleRow(ticket: Ticket, row: Row) {
  marks.toggle(rowItemRef(ticket, row), row.quantity, row.name);
}
function ticketCheckedCount(ticket: Ticket) {
  return weighing.rowsFor(ticket).filter((row) => rowMarked(ticket, row)).length;
}

// "Pedir no Compras": só para quem opera o Compras (o servidor manda vazio aos demais).
const purchaseUrl = computed(() => projection.value?.purchase_url ?? "");
const { attrsFor } = useOperatorAppLink();

const mode = ref<"insumos" | "preparos">("preparos");
// As duas visões da mesma preparação, como abas que só trocam a lente (`:content="false"`).
const MODE_ITEMS = [
  { label: "Por preparo", value: "preparos" },
  { label: "Por insumo", value: "insumos" },
];

// Tolerante a dado velho: se a atualização falhar mas já houver uma leitura, mantém a
// última leitura boa no ar (os composables a guardam) e o cabeçalho avisa (dado velho
// visível > tela em branco, #3671). A guarda vazia de um dia sem preparos também conta:
// `lines.length`/`tickets.length` não distinguem "li e não há nada" de "não li" (#4568).
const staleIngredients = computed(() =>
  isStale({ error: !!error.value, hasData: !!projection.value }),
);
const staleWeighing = computed(() =>
  isStale({
    error: !!weighing.error.value,
    hasData: !!weighing.projection.value,
  }),
);

// O aviso fala da lente aberta (menos ruído); a outra avisa ao ser aberta.
const staleNow = computed(() =>
  mode.value === "insumos" ? staleIngredients.value : staleWeighing.value,
);

const route = useRoute();
const query = ref(typeof route.query.q === "string" ? route.query.q : "");
watch(
  () => route.query.q,
  (q) => {
    if (typeof q === "string") query.value = q;
  },
);

const visibleLines = computed<MiseEnPlaceLineProjection[]>(() => {
  const term = query.value.trim().toLowerCase();
  if (!term) return lines.value;
  return lines.value.filter(
    (line) =>
      line.sku.toLowerCase().includes(term) ||
      line.name.toLowerCase().includes(term),
  );
});

const visibleTickets = computed(() => {
  const term = query.value.trim().toLowerCase();
  if (!term) return weighing.tickets.value;
  return weighing.tickets.value.filter(
    (ticket) =>
      ticket.name.toLowerCase().includes(term) ||
      ticket.output_sku.toLowerCase().includes(term) ||
      ticket.blind_code.toLowerCase().includes(term) ||
      ticket.ingredients.some((ing) => ing.name.toLowerCase().includes(term)),
  );
});

// A linha aberta mostra as receitas que usam o insumo (o `#expanded` da tabela).
const expandedLines = ref<Record<string, boolean>>({});
const NUM = { class: { th: "text-right", td: "text-right tabular-nums" } };
// A caixa do "Separado" se toca de luva e farinha: 20 px à vista, 44 px de alvo
// (o pseudo-elemento do kit, aqui no tamanho da bancada).
const PREP_CHECKBOX_UI = { base: "after:size-11" };
const lineColumns = computed(() => [
  { id: "name", header: "Insumo", enableHiding: false },
  { id: "quantity", header: "Quantidade", meta: NUM },
  // No celular a coluna de saldo sai (coluna de apoio) e o saldo vira a segunda linha
  // da quantidade: com número e unidade presos (#3656) ela não cabe ao lado.
  ...(projection.value?.has_stock_readings
    ? [{ id: "available", header: "Saldo", meta: { ...NUM, supporting: true } }]
    : []),
]);

// Dois artefatos de impressão, papéis distintos:
//   · etiquetas CEGAS de pesagem (uma por preparo × ingrediente) — só o
//     código do dia, para qualquer colaborador pesar sem correlacionar;
//   · identificação INTERNA do preparo (uma por preparo) — nunca se apresenta
//     como rótulo de venda. Data e validade vêm do servidor; sem validade
//     responsável, o servidor recusa a emissão.
const printMode = ref<"pesagem" | "preparo">("pesagem");
const printTicketRef = ref<string | null>(null);
const printDialogOpen = ref(false);

function ticketIdentity(ticket: (typeof weighing.tickets.value)[number]) {
  return ticket.ticket_ref?.trim() || ticket.recipe_ref;
}

const printableTickets = computed(() => {
  if (!printTicketRef.value) return weighing.tickets.value;
  return weighing.tickets.value.filter(
    (ticket) => ticketIdentity(ticket) === printTicketRef.value,
  );
});

// A prévia da etiqueta sai das mesmas linhas do cartão (P1-26).
const labels = computed(() =>
  weighingLabels(
    printableTickets.value,
    ticketIdentity,
    weighing.dateDisplay.value,
  ),
);

const printProjection = computed(
  () => weighing.projection.value as ProductionPrintingSourceProjection | null,
);
const scaleRoundingNote = computed(
  () => printProjection.value?.scale_rounding_note || "",
);

// O aviso de etiqueta que não saiu (topo da tela) traz o trabalho no endereço.
const printJobRef = ref("");
watch(
  () => route.query.print_job,
  (value) => {
    if (typeof value !== "string" || !value) return;
    printJobRef.value = value;
    printDialogOpen.value = true;
  },
  { immediate: true },
);
// Fechou: o endereço volta ao normal, e o mesmo aviso abre de novo.
watch(printDialogOpen, (open) => {
  if (open || !printJobRef.value) return;
  printJobRef.value = "";
  void navigateTo({ query: { ...route.query, print_job: undefined } }, { replace: true });
});

function openLabelsPreview(
  kind: "pesagem" | "preparo",
  ticketRef: string | null = null,
) {
  printMode.value = kind;
  printTicketRef.value = ticketRef;
  mode.value = "preparos";
  printDialogOpen.value = true;
}

// O lote de ontem ainda em produção some da Preparação à meia-noite; a linha leva à
// Finalização daquele dia (WP-F19).
const previousOpenAlerts = computed<OperatorScreenAlert[]>(() => {
  const current = projection.value;
  if (!current || !(current.previous_open_count > 0)) return [];
  return [
    {
      id: "previous-open",
      color: "warning",
      icon: "i-lucide-history",
      title: previousOpenTitle(current.previous_open_count, current.previous_open_date, todayISO.value),
      action: { label: "Ver", to: `/close?date=${current.previous_open_date}` },
    },
  ];
});
const headerAlerts = computed<OperatorScreenAlert[]>(() => [
  ...(staleNow.value
    ? [
        // Um id por lente: o cabeçalho lembra a dispensa pelo id, e fechar o aviso de
        // uma lente não pode calar o da outra.
        mode.value === "insumos"
          ? { ...staleReadAlert("a lista", refresh), id: "stale-read-insumos" }
          : { ...staleReadAlert("os preparos", weighing.refresh), id: "stale-read-preparos" },
      ]
    : []),
  ...previousOpenAlerts.value,
]);
const isPending = computed(() =>
  mode.value === "insumos" ? pending.value : weighing.pending.value,
);
function refreshAll() {
  refresh();
  weighing.refresh();
}
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <div class="print:hidden">
      <ProductionHeader
        v-model:query="query"
        title="Preparação"
        :count="mode === 'insumos' ? lines.length : visibleTickets.length"
        :count-label="mode === 'insumos' ? 'insumos' : 'preparos'"
        :pending="isPending"
        :stale="staleNow"
        :realtime="realtime"
        :poll-ms="fallbackPollMs"
        :alerts="headerAlerts"
        @refresh="refreshAll()"
      >
        <template #primary>
          <OperatorPeriodPicker
            v-model="period"
            compact
            class="[&_[data-period-today]]:hidden"
            :presets="['day']"
            :today="todayISO"
            label="Data da preparação"
            align="end"
          />
        </template>
      </ProductionHeader>
    </div>

    <section class="min-h-0 flex-1 overflow-auto p-3 md:p-4 print:hidden">
      <div class="mb-3 flex flex-wrap items-center gap-3">
        <!-- Modo: alterna duas visões da mesma preparação. -->
        <NuxtTabs
          v-model="mode"
          :items="MODE_ITEMS"
          :content="false"
          variant="pill"
          aria-label="Modo de visualização"
        />

        <span
          v-if="mode === 'insumos' && projection?.work_order_count"
          class="text-sm tabular-nums text-muted-foreground"
        >
          {{ checkedCount }}/{{ lines.length }} separados
        </span>

        <div class="ml-auto flex flex-wrap items-center gap-3">
          <NuxtCheckbox
            v-if="mode === 'insumos'"
            v-model="expand"
            label="Mostrar ingredientes dos pré-preparos"
          />
          <template v-if="mode === 'preparos' && visibleTickets.length">
            <NuxtButton
              icon="i-lucide-printer"
              label="Etiquetas de pesagem"
              @click="openLabelsPreview('pesagem')"
            />
            <NuxtButton
              color="neutral"
              variant="outline"
              icon="i-lucide-tag"
              label="Etiquetas dos preparos"
              title="Etiquetas com nome, data prevista e validade configurada"
              @click="openLabelsPreview('preparo')"
            />
          </template>
        </div>
      </div>

      <!-- ── Modo Insumos: agregado do dia (provisionamento + checklist) ── -->
      <template v-if="mode === 'insumos'">
        <p
          v-if="pending && !projection"
          class="text-sm text-muted-foreground"
        >
          Carregando…
        </p>
        <div
          v-else-if="error && !projection"
          class="grid place-items-center gap-2 rounded-md border border-dashed border-destructive/30 py-16 text-center text-muted-foreground"
        >
          <Icon name="lucide:cloud-off" class="size-8 text-destructive/70" />
          <p class="text-base font-medium text-foreground">
            Não foi possível carregar a lista.
          </p>
          <NuxtButton
            class="mt-1"
            color="neutral"
            variant="outline"
            icon="i-lucide-refresh-cw"
            label="Tentar de novo"
            @click="refresh()"
          />
        </div>

        <div
          v-else-if="!lines.length"
          class="grid place-items-center gap-2 rounded-md border border-dashed py-16 text-center text-muted-foreground"
        >
          <Icon name="lucide:scale" class="size-8" />
          <p class="text-base font-medium">Nada para separar nesta data.</p>
          <NuxtLink
            :to="{ path: '/plan', query: { date: selectedDate } }"
            class="inline-flex min-h-8 items-center text-sm text-primary underline-offset-2 hover:underline"
            >Planejar produção</NuxtLink
          >
        </div>

        <template v-else>
          <!-- A margem já está somada nas quantidades. Ela precisa de motivo à
               vista: no modo explodido a linha do preparo some, e este
               cabeçalho é o único lugar onde a explicação cabe. -->
          <p
            v-if="projection?.yield_margin_applied"
            class="mb-3 flex items-start gap-2 rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground"
          >
            <Icon name="lucide:scale" class="mt-0.5 size-4 shrink-0" />
            <span>{{ projection.yield_margin_note }}</span>
          </p>
          <!-- A tabela da suíte: o insumo fica (fixado); a caixa marca o separado (é
               lista de conferência da bancada, não seleção de linhas); a seta abre as
               receitas que usam o insumo. -->
          <OperatorTable
            v-model:expanded="expandedLines"
            :data="visibleLines"
            :columns="lineColumns"
            :row-key="(line) => line.sku"
            :row-label="(line) => line.name"
            :row-class="(line) => (lineMarked(line) ? 'bg-muted/40 text-muted-foreground' : '')"
            pinned="name"
            expand-at="end"
            :empty-title="query ? `Nenhum insumo para “${query.trim()}”.` : 'Nenhum insumo para separar.'"
            caption="Insumos da preparação"
            data-mise-lines
          >
            <!-- A caixa de "Separado" é o primeiro gesto da linha (dono, 26/11): mora na
                 coluna fixada, antes do nome, em qualquer largura. -->
            <template #name-cell="{ row }">
              <div class="flex items-start gap-3">
                <NuxtCheckbox
                  size="xl"
                  :ui="PREP_CHECKBOX_UI"
                  class="mt-0.5 shrink-0"
                  :model-value="lineMarked(row.original)"
                  :aria-label="`Marcar ${row.original.name} como separado`"
                  data-prep-mark
                  @update:model-value="toggleLine(row.original)"
                />
                <div class="min-w-0">
                  <span
                    class="block font-semibold"
                    :class="lineMarked(row.original) ? 'line-through decoration-1' : ''"
                    >{{ row.original.name }}</span
                  >
                  <span
                    v-if="lineMark(row.original)"
                    class="block text-xs text-muted-foreground"
                    data-prep-mark-author
                    >{{ markAuthorLine(lineMark(row.original)) }}</span
                  >
                  <span class="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-muted-foreground">
                    <!-- Insumo sem nome cadastrado tem o SKU como nome; repetir embaixo
                         seria a mesma linha duas vezes. -->
                    <span v-if="row.original.name !== row.original.sku">{{ row.original.sku }}</span>
                    <NuxtBadge v-if="row.original.is_subrecipe" color="neutral" label="Pré-preparo" />
                  </span>
                  <!-- A falta mora sob o nome: é o que se lê em qualquer largura (a coluna
                       de saldo sai da tela no celular). Quanto falta e o que fazer. -->
                  <span
                    v-if="stockFacts(row.original).shortage"
                    class="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1"
                  >
                    <span class="text-sm font-semibold text-error" data-prep-shortage>{{
                      stockFacts(row.original).shortage
                    }}</span>
                    <NuxtButton
                      v-if="purchaseUrl"
                      :href="purchaseUrl"
                      v-bind="attrsFor(purchaseUrl)"
                      color="error"
                      variant="outline"
                      trailing-icon="i-lucide-external-link"
                      label="Pedir no Compras"
                      data-prep-purchase
                    />
                  </span>
                </div>
              </div>
            </template>
            <template #quantity-cell="{ row }">
              <span class="font-semibold">{{ projectedQuantityDisplay(row.original.quantity_display) }}</span>
              <!-- O mesmo peso dito na contagem da bancada. O "≈" vem do servidor quando
                   o fator é aproximado; aqui só se mostra. -->
              <span v-if="row.original.annotation" class="block text-xs text-muted-foreground">{{
                keepNumberWithUnit(row.original.annotation)
              }}</span>
              <!-- Os gramas a mais são margem, e a linha diz por quê: número que cresceu
                   sozinho não entra nesta lista. O texto do motivo vem pronto do servidor. -->
              <span
                v-if="row.original.margin_display"
                class="block text-xs text-muted-foreground"
                :title="row.original.margin_reason"
                >{{ keepNumberWithUnit(row.original.margin_display) }}</span
              >
              <span
                v-if="projection?.has_stock_readings && stockFacts(row.original).available"
                class="block text-xs sm:hidden"
                :class="row.original.is_short ? 'font-semibold text-error' : 'text-muted-foreground'"
                data-prep-available-inline
                >Saldo {{ stockFacts(row.original).available }}</span
              >
            </template>
            <template #available-cell="{ row }">
              <!-- Pré-preparo nunca mostra saldo nem falta (decisão de 03/07): ele se faz na hora. -->
              <template v-if="!row.original.is_subrecipe">
                <span :class="row.original.is_short ? 'font-semibold text-error' : 'text-muted-foreground'">
                  {{ stockFacts(row.original).available || "—" }}
                </span>
              </template>
            </template>
            <template #expanded="{ row }">
              <ul v-if="row.original.breakdown.length" class="flex flex-col gap-1 text-xs text-muted-foreground">
                <li
                  v-for="item in row.original.breakdown"
                  :key="item.output_sku"
                  class="flex items-center justify-between gap-3"
                >
                  <span
                    >{{ item.recipe_name }} <span class="opacity-70">({{ item.output_sku }})</span></span
                  >
                  <span class="tabular-nums">{{ projectedQuantityDisplay(item.quantity_display) }}</span>
                </li>
                <!-- A quebra por receita NÃO fecha com o total quando há margem, e é aqui
                     que a diferença se explica por extenso, em vez de virar conta que
                     não bate. -->
                <li v-if="row.original.margin_reason" class="border-t pt-1 italic">
                  {{ row.original.margin_reason }}
                </li>
              </ul>
              <p v-else class="text-xs text-muted-foreground">
                Este insumo entra direto na ficha, sem receita intermediária.
              </p>
            </template>
          </OperatorTable>
        </template>
      </template>

      <!-- ── Modo Por preparo: a pesagem real (fonte das etiquetas) ── -->
      <template v-else>
        <p
          v-if="weighing.pending.value && !weighing.projection.value"
          class="text-sm text-muted-foreground"
        >
          Carregando…
        </p>
        <div
          v-else-if="weighing.error.value && !weighing.projection.value"
          class="grid place-items-center gap-2 rounded-md border border-dashed border-destructive/30 py-16 text-center text-muted-foreground"
        >
          <Icon name="lucide:cloud-off" class="size-8 text-destructive/70" />
          <p class="text-base font-medium text-foreground">
            Não foi possível carregar os preparos.
          </p>
          <NuxtButton
            class="mt-1"
            color="neutral"
            variant="outline"
            icon="i-lucide-refresh-cw"
            label="Tentar de novo"
            @click="weighing.refresh()"
          />
        </div>

        <div
          v-else-if="!weighing.tickets.value.length"
          class="grid place-items-center gap-2 rounded-md border border-dashed py-16 text-center text-muted-foreground"
        >
          <Icon name="lucide:scale" class="size-8" />
          <p class="text-base font-medium">
            Nenhum preparo para pesar nesta data.
          </p>
          <NuxtLink
            :to="{ path: '/plan', query: { date: selectedDate } }"
            class="inline-flex min-h-8 items-center text-sm text-primary underline-offset-2 hover:underline"
            >Planejar produção</NuxtLink
          >
        </div>

        <template v-else>
          <p
            v-if="scaleRoundingNote"
            class="mb-3 flex items-center gap-1.5 text-xs text-muted-foreground"
          >
            <Icon name="lucide:scale" class="size-3.5" />
            {{ scaleRoundingNote }}
          </p>
          <div class="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <article
              v-for="ticket in visibleTickets"
              :key="ticketIdentity(ticket)"
              class="flex flex-col gap-2.5 rounded-xl border border-border bg-card p-4"
            >
              <header class="flex items-start justify-between gap-2">
                <div class="flex min-w-0 items-start gap-2">
                  <span
                    class="shrink-0 rounded-md border border-primary/30 bg-primary/5 px-2 py-0.5 font-mono text-sm font-bold tracking-wide text-primary"
                    title="Código cego do dia: vai nas etiquetas no lugar do nome"
                    >{{ ticket.blind_code }}</span
                  >
                  <div class="min-w-0">
                    <p class="op-title leading-tight">
                      {{ ticket.name }}
                    </p>
                    <p class="text-xs text-muted-foreground">
                      {{ ticket.output_sku
                      }}<template
                        v-if="
                          ticket.total_weight_display ||
                          ticket.dough_weight_display
                        "
                      >
                        · Peso total
                        {{
                          operationalTargetDisplay(
                            ticket.total_weight_display,
                            ticket.dough_weight_display,
                          )
                        }}</template
                      >
                    </p>
                  </div>
                </div>
                <NuxtButton
                  class="shrink-0"
                  color="neutral"
                  variant="outline"
                  icon="i-lucide-printer"
                  square
                  :aria-label="`Abrir etiquetas de pesagem de ${ticket.name}`"
                  :title="`Conferir etiquetas de ${ticket.name}`"
                  @click="openLabelsPreview('pesagem', ticketIdentity(ticket))"
                />
              </header>
              <p class="text-sm tabular-nums text-muted-foreground" data-ticket-progress>
                {{ ticketCheckedCount(ticket) }}/{{ weighing.rowsFor(ticket).length }} separados
              </p>
              <ul class="flex flex-col divide-y text-sm">
                <li
                  v-for="row in weighing.rowsFor(ticket)"
                  :key="row.key"
                  class="flex items-center gap-3 py-1"
                  :class="rowMarked(ticket, row) ? 'text-muted-foreground' : ''"
                >
                  <NuxtCheckbox
                    size="xl"
                    :ui="PREP_CHECKBOX_UI"
                    class="shrink-0"
                    :model-value="rowMarked(ticket, row)"
                    :aria-label="`Marcar ${row.name} de ${ticket.name} como separado`"
                    data-prep-mark
                    @update:model-value="toggleRow(ticket, row)"
                  />
                  <span class="min-w-0 flex-1">
                    <span
                      class="block truncate font-medium"
                      :class="rowMarked(ticket, row) ? 'line-through decoration-1' : ''"
                      >{{ row.name }}</span
                    >
                    <span
                      class="block truncate font-mono text-xs text-muted-foreground"
                      >{{ row.sku }}</span
                    >
                  </span>
                  <span class="shrink-0 text-right">
                    <span class="block font-semibold tabular-nums">{{
                      row.target
                    }}</span>
                    <span
                      v-if="row.annotation"
                      class="block text-xs text-muted-foreground"
                      >{{ row.annotation }}</span
                    >
                  </span>
                </li>
              </ul>
              <footer
                v-if="ticket.output_quantity_display || ticket.sources_display"
                class="space-y-0.5 text-xs text-muted-foreground"
              >
                <p v-if="ticket.output_quantity_display">
                  Rendimento:
                  {{ projectedQuantityDisplay(ticket.output_quantity_display) }}
                </p>
                <p v-if="ticket.sources_display">
                  Objetivo: {{ ticket.sources_display }}
                </p>
              </footer>
            </article>
          </div>
          <p
            v-if="
              query && !visibleTickets.length && weighing.tickets.value.length
            "
            class="mt-3 rounded-md border border-dashed p-3 text-center text-sm text-muted-foreground"
          >
            Nenhum preparo para “{{ query.trim() }}”.
          </p>
        </template>
      </template>
      <!-- Tem mais abaixo (WP-F21): no fim do conteúdo que rola, antes do chrome. -->
      <MoreBelow />
    </section>

    <ProductionLabelPrintDialog
      v-model:open="printDialogOpen"
      :print-mode="printMode"
      :labels="labels"
      :tickets="printableTickets"
      :selected-date="selectedDate"
      :date-display="weighing.dateDisplay.value"
      :projection="printProjection"
      :refresh-projection="weighing.refresh"
      :job-ref="printJobRef || undefined"
    />
  </main>
</template>
