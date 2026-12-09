<script setup lang="ts">
// A lente de uma fórmula — a mesma tela para pão e para creme; o que muda é a
// âncora e os painéis que aparecem (§1): métricas de padaria só com âncora
// `flour`; ingredientes com receita continuam na mesma lista; mistura final e
// BOM só quando o servidor os devolveu. Tudo já vem formatado (ADR-014). Os
// avisos e o "fora da faixa" são tom calmo — referência, nunca bloqueio.
import type { FormulaLensProjection } from "~/types/recipeBook";
import { toneChip, toneClass, unmatchedItems } from "~/presentation/recipeBook";
import { joinQty } from "~/presentation/production";

const props = defineProps<{
  lens: FormulaLensProjection | null;
  pending?: boolean;
  error?: string;
  /** Prévia do editor: painéis enxutos (sem BOM/mistura final). */
  compact?: boolean;
}>();

const unmatched = computed(() => (props.lens ? unmatchedItems(props.lens.ingredients) : []));
const showMetrics = computed(() => !!props.lens?.is_bakery && (props.lens?.metrics.length ?? 0) > 0);
const showFinalMix = computed(
  () => !props.compact && !!props.lens?.final_mix_differs && (props.lens?.final_mix.length ?? 0) > 0,
);
const showBom = computed(
  () => !props.compact && !!props.lens?.bom_differs && (props.lens?.bom.length ?? 0) > 0,
);

function rangeLabel(metric: { low_display: string; high_display: string; max_display: string }): string {
  if (!metric.low_display && !metric.high_display) return "";
  const range = `${metric.low_display || "…"} a ${metric.high_display || "…"}`;
  return metric.max_display ? `${range} (máx ${metric.max_display})` : range;
}

const NUM = { class: { th: "text-right", td: "text-right tabular-nums" } };
const ITEM_COLUMNS = [
  { id: "ingredient", header: "Ingrediente", enableHiding: false },
  { accessorKey: "role_label", header: "Papel", meta: { supporting: true } },
  { id: "quantity", header: "Quantidade", meta: NUM },
  { id: "pct", header: "%", meta: NUM },
];
const FINAL_MIX_COLUMNS = [
  { id: "name", header: "Ingrediente", enableHiding: false },
  { accessorKey: "quantity_display", header: "Quantidade", meta: NUM },
  { id: "pct", header: "%", meta: NUM },
];
const BOM_COLUMNS = [
  { id: "name", header: "Insumo", enableHiding: false },
  { accessorKey: "quantity_display", header: "Quantidade", meta: NUM },
];
</script>

<template>
  <div class="grid gap-3" data-testid="formula-lens">
    <p v-if="error" class="flex items-center gap-2 rounded-md border border-destructive/30 px-3 py-2 text-sm text-muted-foreground">
      <Icon name="lucide:cloud-off" class="size-4 shrink-0 text-destructive/70" />
      <span>{{ error }}</span>
    </p>

    <p v-else-if="!lens && pending" class="text-sm text-muted-foreground">Calculando…</p>

    <div
      v-else-if="!lens"
      class="grid place-items-center gap-1 rounded-md border border-dashed py-10 text-center text-sm text-muted-foreground"
    >
      <Icon name="lucide:scale" class="size-6" />
      <p>Adicione ingredientes para ver o resumo da fórmula.</p>
    </div>

    <template v-else>
      <!-- Âncora e base -->
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm" :class="pending ? 'opacity-60' : ''">
        <span>
          <span class="text-muted-foreground">Âncora</span>
          <b class="ml-1">{{ lens.anchor_label }}</b>
        </span>
        <span v-if="lens.anchor_total_display">
          <span class="text-muted-foreground">Total da âncora</span>
          <b class="ml-1 tabular-nums">{{ lens.anchor_total_display }}</b>
        </span>
        <span v-if="lens.total_mass_display">
          <span class="text-muted-foreground">Massa total</span>
          <b class="ml-1 tabular-nums">{{ lens.total_mass_display }}</b>
        </span>
        <NuxtBadge
          v-if="lens.standardized"
          color="neutral"
          :label="`Padrão da casa${lens.basis_display ? ` · ${lens.basis_display}` : ''}`"
        />
        <NuxtBadge v-else color="neutral" label="Como informada" />
      </div>

      <!-- Avisos: calmos, nunca bloqueiam -->
      <ul v-if="lens.warnings.length" class="grid gap-1" aria-label="Avisos da fórmula">
        <li
          v-for="warning in lens.warnings"
          :key="warning.code + warning.message"
          class="flex items-start gap-2 rounded-md border px-3 py-1.5 text-sm"
          :class="toneChip(warning.tone)"
        >
          <Icon name="lucide:info" class="mt-0.5 size-4 shrink-0" />
          <span>{{ warning.message }}</span>
        </li>
      </ul>

      <!-- Tabela g / % (a tabela da suíte; o ingrediente fica, o papel é de apoio) -->
      <OperatorTable
        :data="lens.ingredients"
        :columns="ITEM_COLUMNS"
        :row-key="(row) => row.ref"
        :row-class="(row) => (row.is_anchor ? 'bg-primary/5' : '')"
        pinned="ingredient"
        empty-title="Nenhum ingrediente ainda."
        caption="Ingredientes em quantidade e porcentagem"
      >
        <template #ingredient-cell="{ row }">
          <span class="block font-medium" :class="row.original.is_anchor ? 'text-primary' : ''">{{
            row.original.name || row.original.sku
          }}</span>
          <span class="block text-xs text-muted-foreground">
            <span v-if="row.original.sku" class="font-mono">{{ row.original.sku }}</span>
            <span v-else class="text-warning">Sem insumo vinculado no estoque</span>
          </span>
          <span v-if="row.original.recipe_version_ref" class="mt-0.5 flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
            <NuxtBadge color="neutral" label="Receita" />
            <span>{{ row.original.recipe_version_ref }}</span>
            <span v-if="row.original.composition_label">· {{ row.original.composition_label }}</span>
          </span>
          <!-- A anotação prática do item (#2386): quem lê a ficha precisa dela. -->
          <span
            v-if="row.original.note"
            class="mt-1 flex items-start gap-1 whitespace-pre-line text-xs text-foreground"
            data-item-note
          >
            <Icon name="lucide:sticky-note" class="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span><span class="sr-only">Nota: </span>{{ row.original.note }}</span>
          </span>
        </template>
        <template #quantity-cell="{ row }">
          <span>{{ row.original.quantity_display }}</span>
          <span v-if="row.original.quantity_rule_display" class="ml-1 text-xs text-muted-foreground">{{ row.original.quantity_rule_display }}</span>
          <span v-if="row.original.quantity_g && row.original.unit !== 'g'" class="ml-1 text-xs text-muted-foreground"
            >({{ joinQty(row.original.quantity_g, "g") }})</span
          >
        </template>
        <template #pct-cell="{ row }">
          <span class="font-semibold">{{ row.original.pct_display || "Não informado" }}</span>
        </template>
      </OperatorTable>
      <p v-if="unmatched.length" class="text-xs text-muted-foreground">
        {{ unmatched.length === 1 ? "1 ingrediente ainda sem insumo" : `${unmatched.length} ingredientes ainda sem insumo` }}.
        Publicar exige todos casados.
      </p>

      <!-- Métricas de padaria (só âncora `flour`) -->
      <div v-if="showMetrics" class="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        <div
          v-for="metric in lens.metrics"
          :key="metric.code"
          class="rounded-md border p-3"
          :class="metric.tone === 'warning' ? 'border-warning/40 bg-warning/10' : 'bg-card'"
        >
          <p class="text-xs font-medium uppercase tracking-wider text-muted-foreground">{{ metric.label }}</p>
          <p class="mt-1 text-xl font-bold tabular-nums" :class="toneClass(metric.tone)">
            {{ metric.value_display || "Não informado" }}
          </p>
          <p v-if="rangeLabel(metric)" class="text-xs text-muted-foreground">
            Referência {{ rangeLabel(metric) }}
            <span v-if="metric.tone === 'warning'" class="ml-1 text-warning">fora da faixa</span>
          </p>
          <p v-if="metric.note" class="mt-0.5 text-xs text-muted-foreground">{{ metric.note }}</p>
        </div>
      </div>

      <!-- Mistura final (calculada, nunca digitada) -->
      <div v-if="showFinalMix" class="grid gap-2">
        <h4 class="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Mistura final</h4>
        <OperatorTable
          :data="lens.final_mix"
          :columns="FINAL_MIX_COLUMNS"
          :row-key="(row) => `fm-${row.sku || row.name}`"
          caption="Mistura final calculada"
        >
          <template #name-cell="{ row }">{{ row.original.name || row.original.sku }}</template>
          <template #pct-cell="{ row }">
            <span class="text-muted-foreground">{{ row.original.pct_display || "Não informado" }}</span>
          </template>
        </OperatorTable>
      </div>

      <!-- BOM interna: os insumos efetivamente consumidos na produção. -->
      <div v-if="showBom" class="grid gap-2">
        <h4 class="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Consumo de insumos</h4>
        <OperatorTable
          :data="lens.bom"
          :columns="BOM_COLUMNS"
          :row-key="(row) => `bom-${row.sku || row.name}`"
          caption="Insumos consumidos na produção"
        >
          <template #name-cell="{ row }">
            <span>{{ row.original.name || row.original.sku }}</span>
            <span v-if="row.original.sku" class="ml-1 font-mono text-xs text-muted-foreground">{{ row.original.sku }}</span>
            <span v-if="row.original.note" class="block whitespace-pre-line text-xs text-muted-foreground" data-item-note>{{ row.original.note }}</span>
          </template>
        </OperatorTable>
      </div>
    </template>
  </div>
</template>
