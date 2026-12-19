<script setup lang="ts">
import { computed } from "vue";

export type UiStepperItem = {
  title: string;
  description?: string;
  disabled?: boolean;
  /**
   * A etapa está pronta, em qualquer posição. Sem `done`, vale o do Nuxt UI: pronta é
   * a etapa ANTES da atual. Com `done`, quem diz é o fluxo: no assistente da encomenda
   * o operador volta ao Cliente e a Data, já respondida, segue pronta adiante; no Fim
   * do dia o caixa pulado fica por fazer mesmo antes da etapa atual.
   */
  done?: boolean;
};

const props = withDefaults(
  defineProps<{
    items: UiStepperItem[];
    label?: string;
    disabled?: boolean;
    showCurrentDescription?: boolean;
    /**
     * A partir de `sm`: `xl` é o tamanho `xl` do Nuxt UI; `compact` mantém o círculo na
     * altura de controle da suíte (o `sm` do Nuxt UI, 32 px, a de todo botão: decisão do
     * dono de 09/10/2026) com o rótulo ao lado, numa linha só. No celular é sempre `sm`.
     */
    size?: "compact" | "xl";
  }>(),
  {
    label: "Etapas",
    disabled: false,
    showCurrentDescription: true,
    size: "xl",
  },
);

const current = defineModel<number>({ default: 0 });

// A etapa pronta: o check e o verde do sucesso, e a linha até a próxima também verde
// (o desenho do Fim do dia). A etapa por fazer fica neutra mesmo antes da atual. A da
// vez segue a primária do tema, pronta ou não. Só cores do tema; a anatomia não muda.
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

// O toque numa etapa a troca já no mousedown (reka), e o navegador põe o foco no botão
// DEPOIS, por cima do `useNextFocus` do fluxo, que leva o foco ao gesto da etapa nova.
// Sem o foco padrão do mousedown, quem decide o foco é o fluxo; o teclado não muda.
function keepFlowFocus(event: MouseEvent) {
  if ((event.target as Element | null)?.closest("[data-slot='trigger']")) event.preventDefault();
}

// O componente permanece no tema oficial. A única adaptação visual troca,
// responsivamente, entre dois tamanhos que o próprio Nuxt UI oferece: `sm` no
// celular (cinco etapas preservam um conector de verdade a 320 px) e, a partir de
// `sm`, o `xl` ou o `compact` (o próprio `sm` numa linha). Os valores do `xl` são
// literalmente os slots do size canônico.
const RESPONSIVE_UI = {
  // `compact`: a anatomia do Nuxt UI (círculo, linha, título e descrição), só arrumada
  // numa linha a partir de `sm`: o rótulo AO LADO do círculo e a linha esticada até a
  // próxima etapa (o desenho do Fim do dia). O `container` do Nuxt UI some da caixa
  // (`contents`), e o círculo, o rótulo e a linha viram irmãos na mesma linha; a linha
  // é decorativa (`decorative` do reka), então a ordem visual não muda o que se lê.
  compact: {
    item: "sm:flex sm:w-auto sm:flex-auto sm:items-center sm:text-start sm:last:flex-none",
    container: "sm:contents",
    trigger: "relative shrink-0 after:absolute after:-inset-1.5 after:content-['']",
    separator: "sm:static sm:order-last sm:mx-2 sm:min-w-6 sm:flex-1",
    wrapper: "hidden sm:mt-0 sm:ms-2.5 sm:block",
    title: "sm:text-sm sm:leading-tight sm:whitespace-nowrap",
    description: "sm:leading-tight sm:whitespace-nowrap",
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

    <span class="sr-only" role="status" aria-live="polite">
      Etapa {{ current + 1 }} de {{ items.length }}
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
