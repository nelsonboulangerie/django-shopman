<script setup lang="ts">
// A hora em destaque (relógio de parede), uma peça para a suíte: a hora da casa em
// `op-figure` e, com `with-date`, o dia por extenso embaixo. É a hora do KDS (dono,
// 01/12/2026: "a hora em destaque ficou ótima") e a da tela inicial ("Data e Hora em
// destaque é sempre útil").
//
// `part` mostra uma parte só, para quem monta a linha em volta: `time` herda a letra de
// quem a envolve (a tela inicial põe a hora no mesmo peso da saudação, dono, 02/12/2026)
// e `day` é o dia por extenso, miúdo.
//
// Só depois de montar: o servidor formata no fuso dele e o dispositivo no da loja, e a
// hora divergente quebraria a hidratação. Anda a cada segundo, para virar o minuto na
// hora certa. `offset-ms` corrige o relógio do dispositivo pelo do servidor (a tela
// inicial conta pela hora do servidor). É de relance: o leitor de tela já tem a hora do
// sistema.
import { useNow } from "@vueuse/core";
import { computed, onMounted, ref } from "vue";

import { wallClock } from "../presentation/wallClock";

const props = withDefaults(defineProps<{ withDate?: boolean; offsetMs?: number; part?: "time" | "day" }>(), {
  withDate: false,
  offsetMs: 0,
  part: undefined,
});

const mounted = ref(false);
onMounted(() => {
  mounted.value = true;
});
const now = useNow({ interval: 1000 });
const reading = computed(() => (mounted.value ? wallClock(now.value.getTime(), props.offsetMs) : null));
</script>

<template>
  <span v-if="part === 'time' && reading?.time" class="tabular-nums" aria-hidden="true" data-operator-clock-time>{{
    reading.time
  }}</span>
  <span
    v-else-if="part === 'day' && reading?.day"
    class="op-micro whitespace-nowrap text-muted"
    aria-hidden="true"
    data-operator-clock-day
  >{{ reading.day }}</span>
  <span
    v-else-if="!part && reading?.time"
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
