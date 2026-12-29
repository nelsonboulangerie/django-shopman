<script setup lang="ts">
// O botão de expandir do cartão (dono, 29/12/2026: "um botãozinho de expandir o card…
// mantém os cards uniformes e não exige abrir outra tela"). A regra é uma só: se QUALQUER
// texto do cartão está cortado, ele aparece; aberto, NADA no cartão fica cortado.
//
// O corte se mede aqui e em nenhum outro lugar, no cartão inteiro, sem lista de campos:
// todo texto que se corta leva `truncate`, e é ele que o `OrderCard` desfaz ao abrir. O
// estado é do cartão: a releitura do Painel troca o texto e não fecha o que está aberto.
import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";

const open = defineModel<boolean>("open", { required: true });

defineOptions({ inheritAttrs: false });

const anchor = ref<HTMLElement | null>(null);
const cut = ref(false);

/** Mede com o botão fora do fluxo: texto que caberia sem ele não está cortado, e o
 *  resultado não depende de ele já estar na tela. Aberto não se mede (o texto quebra a
 *  linha): o botão fica, para recolher. O 1 px é a folga do layout fracionário, a mesma
 *  da barra do topo do kit (`usePageHeaderFit`). */
function measure() {
  const card = anchor.value?.closest("article");
  if (!card || open.value) return;
  const button = anchor.value!.firstElementChild as HTMLElement | null;
  if (button) button.style.position = "absolute";
  cut.value = [...card.querySelectorAll(".truncate")].some(
    (text) => text.scrollWidth > text.clientWidth + 1,
  );
  if (button) button.style.position = "";
}

function toggle() {
  open.value = !open.value;
  void nextTick(measure);
}

let resize: ResizeObserver | null = null;
let content: MutationObserver | null = null;
onMounted(() => {
  measure();
  const card = anchor.value?.closest("article");
  if (!card) return;
  resize = new ResizeObserver(measure);
  resize.observe(card);
  content = new MutationObserver(measure);
  content.observe(card, { childList: true, characterData: true, subtree: true });
  // A fonte da casa chega depois do primeiro desenho e muda a largura do texto.
  void document.fonts?.ready.then(measure);
});
onBeforeUnmount(() => {
  resize?.disconnect();
  content?.disconnect();
});
</script>

<template>
  <!-- 44 px de toque sem mudar a altura do cartão: o botão desenhado é o pequeno, e o
       alvo em volta (o `after`, como na caixa de seleção do kit) entra no respiro das
       linhas. Quem usa dá a margem que o encaixa na altura da linha. Preso no alto, não
       sai do lugar ao abrir. -->
  <span ref="anchor" class="contents">
    <NuxtButton
      v-if="cut || open"
      :icon="open ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'"
      color="neutral"
      variant="ghost"
      square
      class="relative -me-1.5 shrink-0 self-start after:absolute after:start-1/2 after:top-1/2 after:size-11 after:-translate-x-1/2 after:-translate-y-1/2 after:content-['']"
      :class="$attrs.class"
      :aria-label="open ? 'Ver menos' : 'Ver tudo'"
      data-card-expand
      @click="toggle"
    />
  </span>
</template>
