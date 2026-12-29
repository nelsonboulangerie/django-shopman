import { onScopeDispose, watch } from "vue";

export const AUTO_FIRE_IDLE_MS = 90_000;

/** O relógio do envio automático: a comanda parada por 90 s, ou deixada para trás, manda o que
 *  falta. `waits` segura (rascunho aberto, linhas marcadas, Pagamento); ao soltar, recomeça. */
export function useAutoFireClock(sale: { lines: () => string; waits: () => boolean; inSale: () => boolean; send: () => void }) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  watch([sale.lines, sale.waits], () => {
    clearTimeout(timer);
    if (!sale.waits()) timer = setTimeout(sale.send, AUTO_FIRE_IDLE_MS);
  });
  watch(sale.inSale, (now, was) => { if (was && !now) sale.send(); });
  onScopeDispose(() => clearTimeout(timer));
}
