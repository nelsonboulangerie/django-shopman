<script setup lang="ts">
// Casar uma linha da BOM com um ingrediente do sistema. É escolha numa lista longa, com
// busca: `NuxtSelectMenu`. A busca vai ao servidor (GET recipes/ingredients/?q=, com
// debounce no composable), então o filtro local fica desligado (`ignore-filter`);
// quando a captura já trouxe candidatos, eles aparecem antes de qualquer digitação.
// O resultado pode ser comprado ou preparado por outra receita. A origem não muda
// o gesto do operador: ele busca e escolhe um ingrediente.
import type { IngredientOptionProjection } from "~/types/recipeBook";
import { purchaseMaterialsHref } from "~/presentation/recipeBook";

const props = defineProps<{
  /** SKU casado ("" = sem ingrediente). */
  modelValue: string;
  /** Nome exibido para o SKU casado (o campo mostra nome, não código). */
  matchedName?: string;
  /** Candidatos sugeridos pela captura (aparecem antes de digitar). */
  candidates?: IngredientOptionProjection[];
  placeholder?: string;
  disabled?: boolean;
  autoOpen?: boolean;
}>();
const emit = defineEmits<{
  "update:modelValue": [value: string];
  select: [option: IngredientOptionProjection];
}>();

const { options, pending, run, search, reset } = useIngredientSearch();
const term = ref("");
const open = ref(false);
watch(term, (value) => search(value));
watch(
  () => props.autoOpen,
  (shouldOpen) => {
    if (shouldOpen) nextTick(() => { open.value = true; });
  },
  { immediate: true },
);
watch(open, (isOpen) => {
  if (isOpen && !props.candidates?.length && !options.value.length && !pending.value) void run("");
});

interface PickerItem {
  value: string;
  label: string;
  description?: string;
  option: IngredientOptionProjection | null;
}

const items = computed<PickerItem[]>(() => {
  const list = term.value.trim() ? options.value : (props.candidates?.length ? props.candidates : options.value);
  const rows: PickerItem[] = list.map((option) => ({
    value: option.sku,
    label: option.name,
    description: option.sku,
    option,
  }));
  // O ingrediente já casado continua na lista, para o campo mostrar o nome dele.
  if (props.modelValue && !rows.some((row) => row.value === props.modelValue)) {
    rows.unshift({
      value: props.modelValue,
      label: props.matchedName || props.modelValue,
      description: props.matchedName ? props.modelValue : undefined,
      option: null,
    });
  }
  return rows;
});

// O Nuxt UI 4.13 limpa o termo de busca ANTES de avisar da escolha: a lista
// buscada pode já estar vazia quando `update:model-value` chega. A última lista
// com linhas fica guardada para o item escolhido continuar resolvido e o
// `select` (unidade, ficha, quantidade padrão) não se perder.
const lastItems = ref<PickerItem[]>([]);
watch(items, (rows) => {
  if (rows.length) lastItems.value = rows;
}, { immediate: true });

function optionFor(value: string, rows: PickerItem[]) {
  return rows.find((row) => row.value === value)?.option ?? null;
}

function onUpdate(value: string | null | undefined) {
  const option = value ? (optionFor(value, items.value) ?? optionFor(value, lastItems.value)) : null;
  term.value = "";
  reset();
  if (!value) {
    emit("update:modelValue", "");
    return;
  }
  emit("update:modelValue", value);
  if (option) emit("select", option);
}

const touch = useTouchPointer();

// O insumo que não existe se cadastra no Compras (#2390): o vazio da busca leva até lá.
// Quem não opera Compras recebe `purchase_url` vazio, e o atalho não aparece.
const { access } = useRecipeBookAccess();
const { attrsFor } = useOperatorAppLink();
const purchaseMaterialsUrl = computed(() => purchaseMaterialsHref(access.value?.purchase_url ?? ""));
</script>

<template>
  <NuxtSelectMenu
    v-model:open="open"
    v-model:search-term="term"
    :model-value="modelValue || undefined"
    :items="items"
    value-key="value"
    ignore-filter
    :loading="pending"
    :clear="!disabled"
    :disabled="disabled"
    :placeholder="placeholder || 'Buscar ingrediente…'"
    :search-input="{ autofocus: !touch, placeholder: 'Buscar ingrediente' }"
    class="w-full min-w-0"
    aria-label="Ingrediente"
    @update:model-value="onUpdate"
  >
    <template #item-label="{ item }">
      <span class="flex min-w-0 items-center gap-2">
        <span class="truncate">{{ item.label }}</span>
        <NuxtBadge v-if="item.option?.has_recipe" color="neutral" label="Receita" />
      </span>
    </template>
    <template #empty>
      <span v-if="pending">Buscando…</span>
      <span v-else class="grid justify-items-center gap-2 text-center" data-ingredient-empty>
        <span>Nenhum insumo com esse nome. Insumo novo se cadastra no Compras.</span>
        <NuxtButton
          v-if="purchaseMaterialsUrl"
          :href="purchaseMaterialsUrl"
          v-bind="attrsFor(purchaseMaterialsUrl)"
          color="neutral"
          variant="outline"
          trailing-icon="i-lucide-external-link"
          label="Abrir o Compras"
        />
      </span>
    </template>
  </NuxtSelectMenu>
</template>
