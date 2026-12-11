<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import type { MarketingDraftState } from "~/composables/useMarketingDraft";
import type { MarketingDraftConflict } from "~/utils/marketingDraft";
import { formatClock } from "../../../operator-kit/app/presentation/clock";

const props = defineProps<{
  state: MarketingDraftState;
  savedAt: number;
  conflicts?: MarketingDraftConflict[];
  labels?: Record<string, string>;
  /** Frase humana para o valor de um campo composto (público, agendamento,
   *  plataformas). Quem conhece o vocabulário é o formulário dono do campo; sem
   *  frase, o aviso cai numa contagem — nunca em JSON. */
  describe?: (field: string, value: unknown) => string | undefined;
}>();

defineEmits<{
  keepLocal: [];
  keepServer: [];
  discard: [];
}>();

const savedTime = computed(() =>
  props.savedAt
    ? formatClock(props.savedAt)
    : "",
);

// Decisão do dono em #2444 (b): o rascunho salvo aparece discreto e some sozinho.
// O conflito nunca some: ele pede um gesto.
const INLINE_DISMISS_MS = 4000;
const inlineVisible = ref(false);
let dismissTimer: ReturnType<typeof setTimeout> | null = null;

function clearDismiss() {
  if (dismissTimer) clearTimeout(dismissTimer);
  dismissTimer = null;
}

watch(
  () => [props.state, props.savedAt],
  () => {
    clearDismiss();
    inlineVisible.value = Boolean(props.state) && props.state !== "conflict";
    if (inlineVisible.value) {
      dismissTimer = setTimeout(() => {
        inlineVisible.value = false;
        dismissTimer = null;
      }, INLINE_DISMISS_MS);
    }
  },
  { immediate: true },
);

onBeforeUnmount(clearDismiss);

function label(field: string): string {
  return props.labels?.[field] ?? field;
}

function clip(rendered: string): string {
  return rendered.length > 180 ? `${rendered.slice(0, 177)}…` : rendered;
}

// ⚠️ Imprimia `JSON.stringify` para público, agendamento e plataformas: chave em
// inglês e chaves na tela do gestor. Valor composto vira frase (do dono do campo)
// ou contagem; a chave JSON nunca aparece.
function value(field: string, value: unknown): string {
  if (value === undefined || value === null) return "não preenchido";
  if (value === "") return "em branco";
  if (typeof value === "boolean") return value ? "sim" : "não";
  if (typeof value === "string") return clip(value);
  if (typeof value === "number") return String(value);
  const described = props.describe?.(field, value);
  if (described) return clip(described);
  if (Array.isArray(value)) {
    if (value.length === 0) return "nenhum";
    return value.length === 1 ? "1 item" : `${value.length} itens`;
  }
  const count = Object.keys(value as Record<string, unknown>).length;
  if (count === 0) return "nenhum critério";
  return count === 1 ? "1 critério" : `${count} critérios`;
}
</script>

<template>
  <!-- O aviso do rascunho, no NuxtAlert do conjunto mínimo: o conflito pede um gesto
       (warning, com as duas saídas na cor dele); o salvo só conta o fato (success). -->
  <NuxtAlert
    v-if="state === 'conflict'"
    color="warning"
    variant="subtle"
    icon="i-lucide-git-compare"
    title="Este conteúdo também mudou em outra sessão."
    role="alert"
    aria-live="polite"
    data-draft-recovery="conflict"
  >
    <template #description>
      <p>Seu rascunho está guardado. Compare somente os campos em conflito:</p>
      <dl class="mt-2 space-y-2">
        <div v-for="conflict in conflicts" :key="conflict.field" class="rounded-md bg-default/80 p-2">
          <dt class="text-xs font-semibold">{{ label(conflict.field) }}</dt>
          <dd class="mt-1 text-xs"><strong>Versão atual:</strong> {{ value(conflict.field, conflict.current) }}</dd>
          <dd class="mt-0.5 text-xs"><strong>Seu rascunho:</strong> {{ value(conflict.field, conflict.draft) }}</dd>
        </div>
      </dl>
    </template>
    <template #actions>
      <NuxtButton
        color="warning"
        variant="outline"
        label="Manter minhas mudanças"
        @click="$emit('keepLocal')"
      />
      <NuxtButton
        color="warning"
        variant="outline"
        label="Usar a versão atual nos conflitos"
        @click="$emit('keepServer')"
      />
    </template>
  </NuxtAlert>
  <!-- O2: o gesto de descartar mora no mesmo aviso, e o aviso sai sozinho.
       A linha cede espaço aos botões da ação; o Descartar fica só no ícone para não
       apertar o rótulo de quem envia. A página monta este mesmo aviso no rodapé de
       ação do desktop e no do celular. -->
  <p
    v-else-if="inlineVisible && state"
    class="flex items-center gap-1.5 text-xs text-muted-foreground"
    role="status"
    aria-live="polite"
    :data-draft-recovery="state"
    data-draft-recovery-inline
  >
    <Icon name="i-lucide-cloud-check" class="size-3.5 shrink-0" aria-hidden="true" />
    <span class="truncate">
      <template v-if="state === 'restored'">Rascunho restaurado</template>
      <template v-else-if="state === 'rebased'">Rascunho combinado com a versão atual</template>
      <template v-else>Rascunho salvo</template><template v-if="savedTime"> às {{ savedTime }}</template>.
    </span>
    <NuxtButton
      color="neutral"
      variant="ghost"
      icon="i-lucide-x"
      label="Descartar"
      class="[&_[data-slot='label']]:sr-only"
      @click="$emit('discard')"
    />
  </p>
</template>
