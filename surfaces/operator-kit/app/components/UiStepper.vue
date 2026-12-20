<script setup lang="ts">
import { computed } from "vue";

export type UiStepperItem = {
  title: string;
  description?: string;
  disabled?: boolean;
  /** Pronta pelo fluxo, em qualquer posição. Sem `done`, vale o Nuxt UI: pronta é a de antes da atual. */
  done?: boolean;
};

const props = withDefaults(
  defineProps<{
    items: UiStepperItem[];
    label?: string;
    disabled?: boolean;
    showCurrentDescription?: boolean;
    /** A partir de `sm`: o `xl` do Nuxt UI, o `sm` dele (rótulo e descrição embaixo, para descrição
     * longa), ou `compact` (o círculo de 32 px e o rótulo ao lado). */
    size?: "compact" | "sm" | "xl";
  }>(),
  {
    label: "Etapas",
    disabled: false,
    showCurrentDescription: true,
    size: "xl",
  },
);

const current = defineModel<number>({ default: 0 });

// Pronta: check, verde e a linha verde até a próxima; por fazer: neutra mesmo antes da
// atual; a da vez segue a primária. Só cores do tema.
const DONE_UI = {
  trigger: "bg-success text-inverted group-data-[state=completed]:bg-success",
  separator: "bg-success group-data-[state=completed]:bg-success",
};
const TODO_UI = {
  trigger: "group-data-[state=completed]:bg-elevated group-data-[state=completed]:text-muted",
  separator: "group-data-[state=completed]:bg-accented",
};
const normalizedItems = computed(() =>
  props.items.map((item, index) => ({
    ...item,
    value: index,
    ...(item.done === undefined ? {} : item.done ? { icon: "i-lucide-check", ui: DONE_UI } : { ui: TODO_UI }),
  })),
);
const activeItem = computed(() => props.items[current.value]);

// O reka troca a etapa no mousedown e o navegador poria o foco no botão depois do
// `useNextFocus` do fluxo; sem o foco padrão do mousedown, quem decide é o fluxo.
function keepFlowFocus(event: MouseEvent) {
  if ((event.target as Element | null)?.closest("[data-slot='trigger']")) event.preventDefault();
}

// Tema oficial; no celular, sempre o `sm` (cinco etapas cabem a 320 px). O `sm` e o `xl`
// são literalmente os slots do size canônico. O `compact` é o próprio `sm` numa linha: o
// `container` sai da caixa (`contents`) e círculo, rótulo e linha viram irmãos; a linha
// é decorativa no reka, então a ordem visual não muda o que se lê.
const RESPONSIVE_UI = {
  compact: {
    item: "sm:flex sm:w-auto sm:flex-auto sm:items-center sm:text-start sm:last:flex-none",
    container: "sm:contents",
    trigger: "relative shrink-0 after:absolute after:-inset-1.5 after:content-['']",
    separator: "sm:static sm:order-last sm:mx-2 sm:min-w-6 sm:flex-1",
    wrapper: "hidden sm:mt-0 sm:ms-2.5 sm:block",
    title: "sm:text-sm sm:leading-tight sm:whitespace-nowrap",
    description: "sm:leading-tight sm:whitespace-nowrap",
  },
  sm: {
    trigger: "relative after:absolute after:-inset-1.5 after:content-['']",
    wrapper: "hidden sm:block",
  },
  xl: {
    trigger:
      "relative after:absolute after:-inset-1.5 after:content-[''] sm:size-14 sm:text-xl sm:after:inset-0",
    icon: "sm:size-7",
    separator:
      "sm:start-[calc(50%+36px)] sm:end-[calc(-50%+36px)]",
    wrapper: "hidden sm:mt-3.5 sm:block",
    title: "sm:text-lg",
    description: "sm:text-lg",
  },
} as const;
const responsiveUi = computed(() => RESPONSIVE_UI[props.size]);
</script>

<template>
  <div data-slot="stepper-shell" @mousedown="keepFlowFocus">
    <NuxtStepper
      v-model="current"
      class="ui-stepper-localized"
      :items="normalizedItems"
      :linear="false"
      :disabled="disabled"
      :aria-label="label"
      size="sm"
      :ui="responsiveUi"
    >
      <template #title="{ item }">
        <span class="sr-only">{{ Number(item.value) + 1 }}. </span>{{ item.title }}<span v-if="item.done" class="sr-only">, pronta</span>
      </template>
    </NuxtStepper>

    <!-- O anúncio da etapa é só este, com o nome dela: a tela não repete em outro status. -->
    <span class="sr-only" role="status" aria-live="polite">
      Etapa {{ current + 1 }} de {{ items.length }}<template v-if="activeItem">: {{ activeItem.title }}</template>
    </span>

    <p v-if="showCurrentDescription && activeItem" class="mt-3 text-sm text-muted-foreground sm:hidden">
      <strong class="text-foreground">{{ current + 1 }}. {{ activeItem.title }}</strong><template v-if="activeItem.description"> · {{ activeItem.description }}</template>
    </p>
  </div>
</template>

<style scoped>
/* Reka 2.10 embute "Step N of M" em inglês sem opção de tradução. */
.ui-stepper-localized :deep([role="status"]) {
  display: none;
}
</style>
