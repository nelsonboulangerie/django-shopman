<script setup lang="ts">
import { tabTitleView } from "~/presentation/tabTitle";
import OperatorFitGroup from "../../../operator-kit/app/components/OperatorFitGroup.vue";
// Tab Board (spec §2.3) — the map of open/free comandas. Odoo-style first
// screen: pick or open a comanda before ringing. It renders the tabs Projection
// through `presentation/tabBoard` (ordering, in-use/all filter, per-card shape)
// and emits intent; it owns no orchestration. `move_lines` is Arc 4 — here the
// board only lists, selects and opens.
import type { POSTabProjection } from "~/types/pos";
import { countOpenTabs, filterTabs, filterTabsByQuery, sanitizeTabRef, sortTabs, tabCardAccessibleName, tabCardBadge, tabCardView, type TabCardView, type TabFilter } from "~/presentation/tabBoard";
import { nextFreeNumericTabRef } from "~/utils/posTabLifecycle";

const props = defineProps<{
  tabs: POSTabProjection[];
  /** ref of the comanda bound to the current sale (highlighted). */
  selectedTabRef: string;
  /** there is an un-associated draft cart: selecting a busy tab is blocked. */
  hasDraft: boolean;
  busy: boolean;
  modelValue: string;
  maxLength: number;
  placeholder: string;
  disallowedChars: string[];
  /** Padding do contrato para refs numéricas (`numeric_refs_zero_padded_to`). */
  zeroPadTo: number;
}>();

const emit = defineEmits<{
  "update:modelValue": [string];
  open: [POSTabProjection | string];
  openNextFree: [];
  requestAssociation: [];
}>();

// View preferences are board-local presentation state (not data, not policy).
const tabFilter = ref<TabFilter>("all");
const tabView = ref<"grid" | "list">("grid");

const ordered = computed(() => sortTabs(props.tabs));
const openCount = computed(() => countOpenTabs(props.tabs));
// O input de referência também FILTRA os cards enquanto digita (nome/ref).
const queried = computed(() => filterTabsByQuery(ordered.value, props.modelValue));
const cards = computed(() =>
  filterTabs(queried.value, tabFilter.value).map((tab) => {
    const view = tabCardView(tab, props.selectedTabRef);
    return { tab, view, badge: tabCardBadge(view) };
  }),
);
// A próxima comanda numérica livre — um toque abre sem digitar nada.
const nextFreeRef = computed(() => nextFreeNumericTabRef(props.tabs, props.zeroPadTo));
const nextFreeDisplay = computed(() => nextFreeRef.value.replace(/^0+/, "") || "0");
// A barra do quadro: as duas ações com o curto escrito à mão e o ícone (o último degrau).
const openFit = { label: "Abrir comanda", shortLabel: "Abrir", icon: "i-lucide-plus" } as const;
const nextFit = computed(() => ({
  label: `Próxima livre · #${nextFreeDisplay.value}`,
  shortLabel: `Próxima #${nextFreeDisplay.value}`,
  icon: "i-lucide-arrow-right-circle",
}));
const barActions = computed(() => [openFit, nextFit.value]);
// O número do botão é a leitura deste quadro; quem escolhe e reserva a comanda é o
// servidor, para duas estações nunca abrirem a mesma (#2443).
function openNextFree() {
  if (!nextFreeRef.value) return;
  if (props.hasDraft) emit("requestAssociation");
  else emit("openNextFree");
}

// Board color = a traffic-light semantic (Pablo, 2026-06-10): cor só onde tem
// significado. Selecionada vence (a venda ativa); depois "não pago" (âmbar =
// atenção real, disparado e não quitado); depois "livre" (verde = disponível,
// pode receber); "em uso" recede em neutro (ocupada, em andamento, sem ação).
function cardTone(view: TabCardView): string {
  if (view.selected) return "border-primary bg-primary/5";
  // "Tudo pronto" vence o "não pago": toda comanda pronta foi disparada e não
  // paga, e o que o balcão precisa fazer agora é chamar o cliente.
  if (view.kitchenReady) return "border-success bg-success/15";
  if (view.isUnpaid) return "border-warning/40 bg-warning/10";
  if (view.isFree) return "border-success/45 bg-success/5";
  return "";
}

function updateInput(value: unknown) {
  emit("update:modelValue", sanitizeTabRef(String(value || ""), {
    maxLength: props.maxLength,
    disallowedChars: props.disallowedChars,
  }));
}

// Enter no campo vazio é a "Próxima livre": o mesmo toque do botão, sem a mão sair
// do teclado (P2-3 do WP-E8). Antes era mudo, porque o "Abrir comanda" fica
// desabilitado sem referência e o navegador não envia o formulário.
function onEmptyEnter(event: KeyboardEvent) {
  if ((event.target as HTMLElement | null)?.tagName !== "INPUT") return;
  if (props.modelValue.trim() || event.isComposing || props.busy) return;
  event.preventDefault();
  openNextFree();
}

function submitInput() {
  if (!props.modelValue.trim()) return;
  // Enter com UM único card filtrado abre exatamente aquele card — digitou
  // "ana" e só a comanda da Ana sobrou, Enter é ela.
  if (queried.value.length === 1) {
    activateTab(queried.value[0]!);
    return;
  }
  emit("open", props.modelValue);
}

function activateTab(tab: POSTabProjection) {
  if (props.hasDraft) emit("requestAssociation");
  else emit("open", tab);
}

// F2 focuses the comanda input (the shell owns the shortcut, the board the field).
const inputRef = ref<{ inputRef?: HTMLInputElement } | null>(null);
// A tecla impressa no campo só do `md` para cima, como antes (régua do kit).
const { belowMd } = useScreen();
defineExpose({ focus: () => inputRef.value?.inputRef?.focus() });
</script>

<template>
  <section class="flex h-full min-h-0 flex-col gap-3">
    <!-- No celular a busca ocupa a linha inteira e os dois botões dividem a de baixo:
         nada colapsa num quadrado vazio nem sai da tela (régua da v4). -->
    <form class="flex shrink-0 flex-wrap gap-2" @submit.prevent="submitInput" @keydown.enter="onEmptyEnter">
      <!-- Autofocus: o board remonta a cada volta (inclusive pós-venda) e a
           primeira ação do operador é digitar a comanda — o foco já espera lá. -->
      <!-- A busca do PDV (`PosSearchField`), a mesma da venda: o campo com fundo de
           cartão sobre a página. O `UiInput` cru pintava o tom da página e sumia nela. -->
      <div class="min-w-0 max-sm:basis-full sm:max-w-xs sm:flex-1">
        <PosSearchField
          ref="inputRef"
          :model-value="modelValue"
          :kbd="belowMd ? undefined : 'F2'"
          :maxlength="maxLength"
          :placeholder="placeholder"
          autofocus
          @update:model-value="updateInput"
        />
      </div>
      <!-- As duas ações da barra são UM grupo do rótulo que cabe (kit, dono 10/10/2026):
           completo, curto escrito à mão, só ícone (com o completo no aria e na dica).
           No celular dividem a linha de baixo ao meio; nada quebra nem corta. -->
      <OperatorFitGroup
        :actions="barActions"
        equal
        class="grid grid-cols-2 gap-2 max-sm:basis-full sm:flex sm:flex-1"
        data-pos-tab-board-actions
      >
        <OperatorButton
          type="submit"
          :label="openFit.label"
          :short-label="openFit.shortLabel"
          :icon="openFit.icon"
          class="sm:shrink-0"
          :disabled="busy || !modelValue.trim()"
          data-pos-open-tab
        />
        <OperatorButton
          variant="outline"
          color="neutral"
          :label="nextFit.label"
          :short-label="nextFit.shortLabel"
          :icon="nextFit.icon"
          class="sm:shrink-0"
          :disabled="busy"
          data-pos-open-next-free
          @click="openNextFree"
        />
      </OperatorFitGroup>
    </form>
    <div v-if="tabs.length" class="flex shrink-0 flex-wrap items-center gap-2">
      <!-- Recorte e arrumação: o ligado é `solid` (o ativo único da suíte), os outros
           `outline`, como a faixa de filtros rápidos do kit (`OperatorQuickFilters`). -->
      <div class="flex gap-1" role="group" aria-label="Quais comandas">
        <NuxtButton
          color="neutral"
          variant="outline"
          active-color="primary"
          active-variant="solid"
          :active="tabFilter === 'all'"
          :aria-pressed="tabFilter === 'all'"
          :label="`Todas ${tabs.length}`"
          @click="tabFilter = 'all'"
        />
        <NuxtButton
          color="neutral"
          variant="outline"
          active-color="primary"
          active-variant="solid"
          :active="tabFilter === 'in_use'"
          :aria-pressed="tabFilter === 'in_use'"
          :label="`Em uso ${openCount}`"
          @click="tabFilter = 'in_use'"
        />
      </div>
      <div class="ml-auto flex gap-1" role="group" aria-label="Arrumação das comandas">
        <NuxtButton
          color="neutral"
          variant="outline"
          active-color="primary"
          active-variant="solid"
          icon="i-lucide-layout-grid"
          square
          :active="tabView === 'grid'"
          :aria-pressed="tabView === 'grid'"
          aria-label="Ver em grade"
          title="Grade"
          @click="tabView = 'grid'"
        />
        <NuxtButton
          color="neutral"
          variant="outline"
          active-color="primary"
          active-variant="solid"
          icon="i-lucide-list"
          square
          :active="tabView === 'list'"
          :aria-pressed="tabView === 'list'"
          aria-label="Ver em lista"
          title="Lista"
          @click="tabView = 'list'"
        />
      </div>
    </div>

    <p v-if="!tabs.length" class="rounded-md border border-dashed p-8 text-center text-sm text-muted-foreground">
      Nenhuma comanda ainda. Digite uma referência acima para abrir a primeira.
    </p>
    <p v-else-if="!cards.length && modelValue.trim()" class="rounded-md border border-dashed p-4 text-center text-sm text-muted-foreground">
      Nenhuma comanda combina com "{{ modelValue.trim() }}". Enter abre uma nova com essa referência.
    </p>
    <p v-else-if="!cards.length" class="rounded-md border border-dashed p-4 text-center text-sm text-muted-foreground">
      Nenhuma comanda em uso agora.
      <NuxtButton color="neutral" variant="ghost" class="px-1 font-medium underline underline-offset-4" @click="tabFilter = 'all'">Ver todas</NuxtButton>
    </p>
    <div
      v-else
      class="max-h-[72vh] content-start overflow-y-auto pr-1 md:max-h-none md:min-h-0 md:flex-1"
      :class="tabView === 'grid' ? 'grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 2xl:grid-cols-6' : 'grid gap-2'"
    >
      <NuxtButton
        v-for="{ tab, view, badge } in cards"
        :key="view.ref"
        color="neutral"
        variant="ghost"
        class="@container flex h-[5.5rem] flex-col gap-0.5 overflow-hidden rounded-md border px-3 py-2 text-left transition hover:border-primary/50 hover:bg-accent items-stretch justify-start font-normal"
        :class="cardTone(view)"
        :aria-label="tabCardAccessibleName(view, badge, tabTitleView(view.displayRef, '').title)"
        data-pos-tab-card
        @click="activateTab(tab)"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="truncate font-semibold tabular-nums" :title="tabTitleView(view.displayRef, '').title">{{ tabTitleView(view.displayRef, "").title }}</span>
          <!-- O selo de estado do cartão (dono, 13/10/2026): UM selo, sempre o NuxtBadge
               soft da suíte, do mesmo tamanho em todo estado (D1/D5/D11); a cor e o
               ícone vêm de `tabCardBadge`. Não se corta: no cartão estreito (container
               query do cartão) fica só o ícone, com o nome no aria-label e na dica. -->
          <NuxtBadge
            :color="badge.color"
            size="md"
            :icon="badge.icon"
            class="shrink-0 whitespace-nowrap"
            :aria-label="badge.label"
            :title="badge.title"
            :data-tab-badge="badge.kind"
            :data-tab-kitchen-ready="view.kitchenReady ? '' : undefined"
          >
            <span class="hidden @[9rem]:inline" data-tab-badge-label>{{ badge.label }}</span>
          </NuxtBadge>
        </div>
        <span v-if="view.identity" class="truncate text-xs font-medium" :title="view.identity">{{ view.identity }}</span>
        <span
          v-if="view.summary"
          class="mt-auto truncate text-xs font-semibold tabular-nums"
          :title="view.summary"
        >
          {{ view.summary }}
        </span>
      </NuxtButton>
    </div>
  </section>
</template>
