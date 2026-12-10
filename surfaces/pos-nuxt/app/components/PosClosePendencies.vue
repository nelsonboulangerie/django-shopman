<script setup lang="ts">
// O que ficou pendurado no caixa, pelo nome, antes de quem fecha contar (WP-E11).
//
// Comanda que foi à cozinha e não foi paga, troco pedido e não atendido, devolução
// em dinheiro não feita: a lista vem do servidor (`cash_runtime.close_pendencies`),
// e o fechamento devolve as chaves do que esta lista mostrou. Não segura o caixa:
// avisa, e quem fecha decide. Um item por linha, cada um com o valor dele.
import type { POSClosePendencyProjection } from "~/types/pos";

import { closePendenciesTitle } from "~/presentation/cash";

const props = defineProps<{ pendencies: POSClosePendencyProjection[] }>();
const emit = defineEmits<{ open: [ref: string] }>();

const title = computed(() => closePendenciesTitle(props.pendencies.length));

/** A comanda pendente abre no PDV: `key` é `tab:<ref>`. */
function tabRef(item: POSClosePendencyProjection): string {
  return item.kind === "kitchen_tab" && item.key.startsWith("tab:") ? item.key.slice(4) : "";
}
</script>

<template>
  <!-- O2: a comanda pendente abre no próprio PDV; a contagem e o fechamento seguem na tela -->
  <NuxtAlert
    v-if="pendencies.length"
    color="warning"
    variant="subtle"
    icon="i-lucide-list-checks"
    :title="title"
    orientation="vertical"
    data-close-shift-pendencies
  >
    <template #description>
      <p>Confira cada uma antes de contar. Dá para fechar o caixa assim mesmo.</p>
      <ul class="mt-2 grid gap-1">
        <li
          v-for="item in pendencies"
          :key="item.key"
          class="tabular-nums"
          :data-close-shift-pendency="item.kind"
        >
          <span class="font-medium">{{ item.label }}:</span> {{ item.detail }}
          <NuxtButton
            v-if="tabRef(item)"
            type="button"
            size="xs"
            variant="outline"
            label="Abrir a comanda"
            @click="emit('open', tabRef(item))"
          />
        </li>
      </ul>
    </template>
  </NuxtAlert>
</template>
