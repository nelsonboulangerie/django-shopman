import type { GestorOffBoardCounts } from "~/composables/useGestorSections";
import { coalesceRefresh } from "../utils/coalesceRefresh";

/** Os pedidos novos que pedem alguém, com o Gestor travado: `orders/locked-alert/` manda só
 *  marcas opacas, nada do pedido. Poll, e não o canal de pedidos: o SSE diz qual pedido
 *  mudou, e com a tela travada ninguém se identificou para lê-lo. */
export function useLockedOrderCounts() {
  const counts = ref<GestorOffBoardCounts>({ intake: 0, exit: 0 });
  const read = coalesceRefresh(async () => {
    try {
      counts.value = { intake: 0, exit: 0, ...(await $fetch<object>("/api/v1/backstage/orders/locked-alert/")) };
    } catch {
      // silêncio-deliberado: sem rede, a faixa de conexão já avisa; a próxima leitura toca.
    }
  });
  let timer: ReturnType<typeof setInterval> | undefined;
  onMounted(() => {
    void read();
    timer = setInterval(() => void read(), 15_000);
  });
  onBeforeUnmount(() => clearInterval(timer));
  return counts;
}
