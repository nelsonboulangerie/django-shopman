import { nextTick, type Ref } from "vue";

/**
 * Acha o pedido na tela; se é um filtro que o esconde, limpa os filtros e procura de novo.
 * Quem só expede não abre o pedido: para essa pessoa o botão do aviso só tem este destino,
 * e sem isto ele não fazia nada.
 */
export function useBringOnScreen(options: {
  find: (ref: string) => HTMLElement | null;
  hasFilter: Ref<boolean>;
  clearFilters: () => void;
}) {
  return async function bringOnScreen(ref: string): Promise<HTMLElement | null> {
    const drawn = options.find(ref);
    if (drawn || !options.hasFilter.value) return drawn;
    options.clearFilters();
    await nextTick();
    return options.find(ref);
  };
}
