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

const title = computed(() => closePendenciesTitle(props.pendencies.length));
</script>

<template>
  <!-- O2: sem gesto: a lista aponta cada pendência; o fechamento segue na própria tela e a comanda se resolve no pedido, fora do caixa -->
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
        </li>
      </ul>
    </template>
  </NuxtAlert>
</template>
