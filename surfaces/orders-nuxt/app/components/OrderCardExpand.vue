<script setup lang="ts">
// O endereço e o troco que não cabem no cartão (dono, 29/12/2026: "um botãozinho de
// expandir o card… mantém os cards uniformes e não exige abrir outra tela").
//
// Envolve as linhas do cartão. O botão só existe enquanto uma linha marcada com
// `data-expand-text` está de fato cortada; tocado, as linhas aparecem inteiras (`open`,
// no slot) e só este cartão cresce. O estado é deste cartão: a releitura do Painel troca
// o texto e não fecha o que está aberto.
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

// ``text``: o que se lê nas linhas marcadas; mudou, mede de novo. ``dense``: o cartão
// enxuto, com as linhas quase encostadas.
const props = defineProps<{ text: string; dense?: boolean }>();

const root = ref<HTMLElement | null>(null);
const lines = ref<HTMLElement | null>(null);
const cut = ref(false);
const open = ref(false);

/** A largura que o próprio botão ocupa conta como livre: texto que caberia sem ele não
 *  está cortado. O 1 px é a folga do layout fracionário, a mesma da barra do topo do kit.
 *  Aberto não se mede (o texto quebra a linha): o botão fica, para recolher. */
function measure() {
  if (open.value || !root.value || !lines.value) return;
  const taken = root.value.clientWidth - lines.value.clientWidth;
  cut.value = [...lines.value.querySelectorAll<HTMLElement>("[data-expand-text]")].some(
    (line) => line.scrollWidth > line.clientWidth + taken + 1,
  );
}

function toggle() {
  open.value = !open.value;
  void nextTick(measure);
}

watch(() => props.text, measure, { flush: "post" });

let observer: ResizeObserver | null = null;
onMounted(() => {
  measure();
  if (root.value && typeof ResizeObserver !== "undefined") {
    observer = new ResizeObserver(measure);
    observer.observe(root.value);
  }
  // A fonte da casa chega depois do primeiro desenho e muda a largura do texto.
  void document.fonts?.ready.then(measure);
});
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <div ref="root" class="flex min-w-0">
    <div
      ref="lines"
      class="flex min-w-0 flex-1 flex-col"
      :class="dense ? 'gap-1' : 'gap-3'"
    >
      <slot :open="open" />
    </div>
    <!-- 44 px de toque sem mudar a altura do cartão: a sobra entra no respiro das linhas
         vizinhas (margem negativa), e o lado direito, no do cartão. Preso no alto, fica
         no mesmo lugar aberto e fechado. -->
    <NuxtButton
      v-if="cut"
      :icon="open ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'"
      color="neutral"
      variant="ghost"
      square
      class="-me-2.5 min-h-11 min-w-11 shrink-0 justify-center self-start"
      :class="dense ? '-my-1' : '-my-3.5'"
      aria-label="Ver endereço e troco inteiros"
      :aria-expanded="open"
      data-card-expand
      @click="toggle"
    />
  </div>
</template>
