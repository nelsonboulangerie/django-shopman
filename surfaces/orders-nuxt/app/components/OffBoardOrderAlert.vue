<script setup lang="ts">
// O pedido novo também toca com o Gestor noutra tela: no detalhe de um pedido, em
// Entregas, no Histórico, no Catálogo. O som morava só no painel, e nessas telas o
// pedido chegava mudo, com o prazo do aceite correndo. Também tocam a negociação do
// iFood, o aceite que não chegou ao iFood e a promessa em risco (`laterFactKey`). Sem tela própria: o selo de
// Pedidos, no menu, já diz quantos são. Montado só fora do painel, para nunca haver
// dois sons, e com a mesma voz, a mesma memória e o mesmo mudo dele.
import { readAnnounced, rememberAnnounced } from "../../../operator-kit/app/utils/announcedFacts";
import { GESTOR_ALERT, GESTOR_ANNOUNCED_SCOPE } from "~/composables/useOrdersBoard";
import { useLockedOrderCounts } from "~/composables/useLockedOrderCounts";
import type { GestorOffBoardCounts } from "~/composables/useGestorSections";
import { attentionKeyRef, laterFactKey } from "~/presentation/board";
import { showTreatableOrderNotification } from "~/utils/treatableNotification";

// Com a tela de PIN (`locked`) toca igual, sem dizer nada do pedido: a leitura traz só
// marcas opacas, e não sai aviso do dispositivo.
const props = defineProps<{ locked?: boolean }>();
const counts = props.locked ? useLockedOrderCounts() : useState<GestorOffBoardCounts>("gestor-rail-counts");
const { playbackCount, soundBlocked, startAlert, stopAlert } = useAlertSound("gestor_sound", GESTOR_ALERT);

// O que já foi ouvido nesta montagem: sem `localStorage` (janela privada, cota cheia) a
// memória do dispositivo não guarda, e o aviso voltaria a cada leitura.
const acknowledged = new Set<string>();
let ringing: string[] = [];
let heard = false;

function evaluate() {
  const { new_attention: fresh = [], other_attention: later = [], service_day: day = "" } = counts.value ?? {};
  if (!day) return;
  const seen = readAnnounced(GESTOR_ANNOUNCED_SCOPE, day);
  const keys = [...fresh, ...later.map(laterFactKey).filter(Boolean)];
  const unseen = keys.filter((key) => !seen.has(key) && !acknowledged.has(key));
  const arrived = unseen.find((key) => !ringing.includes(key));
  ringing = unseen;
  if (!unseen.length) return stopAlert(); // aceito ou visto, aqui ou noutro dispositivo
  if (!arrived) return;
  heard = false;
  startAlert();
  if (props.locked) return;
  // Tela fora de vista, ou som que o navegador ainda não liberou: avisa pelo dispositivo.
  if (document.visibilityState === "visible" && !soundBlocked.value) return;
  const ref_ = attentionKeyRef(arrived);
  void showTreatableOrderNotification(ref_, {
    permission: "Notification" in window ? Notification.permission : "denied",
    serviceWorker: "serviceWorker" in navigator ? navigator.serviceWorker : undefined,
    actionUrl: `/${ref_}`,
  });
}

watch(playbackCount, () => {
  heard = ringing.length > 0;
});
// Como no painel: o toque ou a tecla depois de o aviso soar é de quem está ali e ouviu.
function acknowledge() {
  if (!heard) return;
  for (const key of ringing) acknowledged.add(key);
  rememberAnnounced(GESTOR_ANNOUNCED_SCOPE, counts.value?.service_day ?? "", new Set(ringing));
  ringing = [];
  heard = false;
  stopAlert();
}
onMounted(() => {
  watch(counts, evaluate, { immediate: true });
  // Na CAPTURA, como o relógio do dispositivo (`deviceActivity`): a tela de PIN consome a
  // tecla e o crachá (`useIdentityCapture`), e isso não pode esconder que alguém está ali.
  window.addEventListener("pointerdown", acknowledge, true);
  window.addEventListener("keydown", acknowledge, true);
});
onBeforeUnmount(() => {
  window.removeEventListener("pointerdown", acknowledge, true);
  window.removeEventListener("keydown", acknowledge, true);
});
</script>

<template><span hidden data-off-board-order-alert /></template>
