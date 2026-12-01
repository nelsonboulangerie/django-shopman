<script setup lang="ts">
// A hora em destaque (relógio de parede), uma peça para a suíte: a hora da casa em
// `op-figure` e, com `with-date`, o dia por extenso embaixo. É a hora do KDS (dono,
// 01/12/2026: "a hora em destaque ficou ótima") e a da Central ("Data e Hora em
// destaque é sempre útil").
//
// Só depois de montar: o servidor formata no fuso dele e o dispositivo no da loja, e a
// hora divergente quebraria a hidratação. Anda a cada segundo, para virar o minuto na
// hora certa. `offset-ms` corrige o relógio do dispositivo pelo do servidor (a Central
// conta pela hora do servidor). É de relance: o leitor de tela já tem a hora do sistema.
import { useNow } from "@vueuse/core";
import { computed, onMounted, ref } from "vue";

import { wallClock } from "../presentation/wallClock";

const props = withDefaults(defineProps<{ withDate?: boolean; offsetMs?: number }>(), {
  withDate: false,
  offsetMs: 0,
});

const mounted = ref(false);
onMounted(() => {
  mounted.value = true;
});
const now = useNow({ interval: 1000 });
const reading = computed(() => (mounted.value ? wallClock(now.value.getTime(), props.offsetMs) : null));
</script>

<template>
  <span
    v-if="reading?.time"
    class="inline-flex flex-col items-end justify-center leading-none"
    aria-hidden="true"
    data-operator-clock
  >
    <span class="op-figure leading-none" data-operator-clock-time>{{ reading.time }}</span>
    <span v-if="withDate && reading.day" class="op-micro mt-1 whitespace-nowrap text-muted" data-operator-clock-day>{{
      reading.day
    }}</span>
  </span>
</template>
