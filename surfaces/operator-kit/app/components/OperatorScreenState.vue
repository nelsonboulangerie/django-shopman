<script setup lang="ts">
// O estado da tela, um só na suíte (WP-FASE2-UX-OPERADOR, K7): carregando, vazio, erro e
// sem conexão, com UMA redação por estado (`presentation/screenState.ts`).
//
// - Carregando e vazio são o `NuxtEmpty` oficial (o carregando com `loading`).
// - Erro é o `NuxtAlert` `subtle` `error`, com "Tentar de novo" só quando a tela declarou
//   o `@retry`: um botão que não faz nada é beco, não saída.
// - Sem conexão é o `NuxtAlert` `warning`, com a hora da leitura que está na tela.
// - Sem permissão é o vazio com o escudo, SEM "Tentar de novo": repetir não concede
//   nada (`isForbiddenError` decide; beta 05/11, CEN-05/GES-17).
// - `exit` é a saída do vazio e do sem permissão (rótulo e destino, ou gesto); `calm` é
//   a frase que declara por que não há gesto e vira a descrição do estado.
// - `in-card`: dentro de um cartão o `NuxtEmpty` perde a moldura própria (`naked`); no
//   corpo da página, fica com ela. Uma regra, em vez de cada tela escolher.
//
// O erro e o sem conexão ficam no lugar do conteúdo que não veio. Aviso que vale para a
// tela inteira mora no `alerts` do `OperatorPageHeader`; sem rede no app inteiro, no
// `OfflineBanner`.
import { computed, getCurrentInstance, onUpdated, ref, useSlots, watchEffect } from "vue";

import {
  SCREEN_STATE_RETRY_LABEL,
  screenExitUsable,
  screenStateCopy,
  type OperatorScreenExit,
  type OperatorScreenStateKind,
} from "../presentation/screenState";
import { alertActions } from "../utils/alertActions";

interface OperatorScreenStateProps {
  state: OperatorScreenStateKind;
  /** O que a tela mostra, com artigo: "a fila", "os lotes do período". */
  what?: string;
  /** Título próprio (o vazio quase sempre tem: "Nenhum lote fechado no período"). */
  title?: string;
  description?: string;
  /** Ícone do vazio. */
  icon?: string;
  /** Hora da leitura que está na tela, para o sem conexão ("10:42"). */
  since?: string;
  /** Dentro de um cartão: sem a moldura própria do vazio e do carregando. */
  inCard?: boolean;
  /** A saída do vazio e do sem permissão: rótulo e destino, ou gesto. */
  exit?: OperatorScreenExit;
  /** O vazio sem gesto declara por que não há gesto. Vira a descrição do estado. */
  calm?: string;
}

const props = withDefaults(defineProps<OperatorScreenStateProps>(), {
  what: "",
  title: "",
  description: "",
  icon: "i-lucide-inbox",
  since: "",
  inCard: false,
  exit: undefined,
  calm: "",
});
const emit = defineEmits<{ retry: [] }>();

const copy = computed(() => screenStateCopy(props.state, { what: props.what, since: props.since }));
const title = computed(() => props.title || copy.value.title);
const calmText = computed(() => props.calm.trim());
const description = computed(
  () => calmText.value || props.description || copy.value.description,
);
const variant = computed(() => (props.inCard ? "naked" : "outline"));
const saida = computed(() => (props.exit && screenExitUsable(props.exit) ? props.exit : undefined));
// O contrato do O3: vazio e sem permissão não terminam sem saída. O slot `#actions`,
// o `exit` e o `calm` são as três saídas válidas; sem nenhuma, o componente recusa
// renderizar o beco (o guardrail `screenStateExit` pega a árvore no PR).
const slots = useSlots();
watchEffect(() => {
  if (
    (props.state === "empty" || props.state === "forbidden")
    && !saida.value
    && !calmText.value
    && !slots.actions
  ) {
    throw new Error(`OperatorScreenState ${props.state} sem saída: declare exit, calm ou #actions`);
  }
});

// O `retry` só entra quando o pai declarou `@retry` no vnode; um emit que sempre
// existe desenharia o "Tentar de novo" inerte.
const instance = getCurrentInstance();
// O pai pode declarar ou retirar o `@retry` sem remontar o estado: o `onUpdated` relê o
// vnode e só mexe no ref quando o valor mudou.
const hasRetry = ref(typeof instance?.vnode.props?.onRetry === "function");
onUpdated(() => {
  const next = typeof instance?.vnode.props?.onRetry === "function";
  if (hasRetry.value !== next) hasRetry.value = next;
});
const retryActions = computed(() => {
  if (!hasRetry.value) return [];
  return [
    {
      label: SCREEN_STATE_RETRY_LABEL,
      icon: "i-lucide-refresh-cw",
      onClick: () => emit("retry"),
    },
  ];
});
</script>

<template>
  <NuxtEmpty
    v-if="state === 'loading'"
    loading
    :variant="variant"
    :title="title"
    :description="description || undefined"
    data-operator-screen-state="loading"
  />
  <NuxtEmpty
    v-else-if="state === 'empty'"
    :variant="variant"
    :icon="icon"
    :title="title"
    :description="description || undefined"
    :data-screen-state-calm="calmText ? '' : undefined"
    data-operator-screen-state="empty"
  >
    <template v-if="$slots.actions" #actions><slot name="actions" /></template>
    <template v-else-if="saida" #actions>
      <NuxtButton
        :label="saida.label"
        :to="saida.to"
        color="neutral"
        variant="outline"
        @click="saida.onSelect"
      />
    </template>
  </NuxtEmpty>
  <NuxtAlert
    v-else-if="state === 'error'"
    color="error"
    variant="subtle"
    icon="i-lucide-circle-alert"
    :title="title"
    :description="description || undefined"
    :actions="alertActions('error', retryActions)"
    role="alert"
    data-operator-screen-state="error"
  />
  <NuxtEmpty
    v-else-if="state === 'forbidden'"
    :variant="variant"
    icon="i-lucide-shield-x"
    :title="title"
    :description="description || undefined"
    :data-screen-state-calm="calmText ? '' : undefined"
    data-operator-screen-state="forbidden"
  >
    <template v-if="$slots.actions" #actions><slot name="actions" /></template>
    <template v-else-if="saida" #actions>
      <NuxtButton
        :label="saida.label"
        :to="saida.to"
        color="neutral"
        variant="outline"
        @click="saida.onSelect"
      />
    </template>
  </NuxtEmpty>
  <!-- O2: sem gesto: a conexão volta sozinha -->
  <NuxtAlert
    v-else
    color="warning"
    variant="subtle"
    icon="i-lucide-wifi-off"
    :title="title"
    :description="description || undefined"
    role="status"
    data-operator-screen-state="offline"
  />
</template>
