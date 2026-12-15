<script setup lang="ts">
// A caixa de marcar de cada linha do `OperatorTable` (#5179, DEV-2026-1201).
//
// É o desenho do `NuxtCheckbox`, com as classes saídas do MESMO tema (o do Nuxt UI e o
// `app.config` da suíte), num componente só. O `NuxtCheckbox` monta e desmonta o indicador
// a cada marcar: oito componentes por caixa e uma leitura de estilo forçada pelo `Presence`
// do reka-ui. Marcar todas as 131 linhas do Catálogo do Gestor levava 122 a 144 ms até o
// sinal (sonda de clique a 375 px). Aqui o indicador nasce montado e marcar troca só o
// atributo. A caixa do cabeçalho continua o `NuxtCheckbox` (uma só, e tem o "algumas").
//
// A paridade com o `NuxtCheckbox` (mesmo HTML, marcada e desmarcada) é travada em
// `tests/components/OperatorTableRowCheckbox.test.ts`.
import theme from "#build/ui/checkbox";
import { tv } from "@nuxt/ui/utils/tv";
import { computed } from "vue";

const props = defineProps<{
  checked: boolean;
  /** O nome da caixa para o leitor de tela ("Selecionar o pedido H58"). */
  label: string;
}>();
const emit = defineEmits<{ toggle: [value: boolean] }>();

// O tipo do `app.config` de cada app muda o que o `tv` devolve para o TypeScript; em
// execução são sempre as funções de cada parte, como no `Checkbox.vue` do Nuxt UI.
type CheckboxPart = "root" | "container" | "base" | "indicator" | "icon";

const appConfig = useAppConfig();
const ui = computed(
  () =>
    tv({ extend: theme, ...(appConfig.ui?.checkbox || {}) })({}) as unknown as Record<CheckboxPart, () => string>,
);
const state = computed(() => (props.checked ? "checked" : "unchecked"));
</script>

<template>
  <div data-slot="root" :class="ui.root()">
    <div data-slot="container" :class="ui.container()">
      <button
        type="button"
        role="checkbox"
        :aria-checked="checked"
        aria-required="false"
        :aria-label="label"
        :data-state="state"
        data-slot="base"
        :class="ui.base()"
        data-operator-table-select
        @keydown.enter.prevent
        @click="emit('toggle', !checked)"
      >
        <span v-show="checked" :data-state="state" style="pointer-events: none" data-slot="indicator" :class="ui.indicator()">
          <NuxtIcon :name="appConfig.ui.icons.check" data-slot="icon" :class="ui.icon()" />
        </span>
      </button>
    </div>
  </div>
</template>
