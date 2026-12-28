// "Ver" no aviso, quando um filtro esconde o pedido (DEV-2026-1784). Quem só expede não abre o
// pedido, e o botão não fazia nada.
import { describe, expect, it, vi } from "vitest";
import { ref } from "vue";
import { useBringOnScreen } from "../app/composables/useBringOnScreen";

const line = {} as HTMLElement;

function screen(filtered: boolean, exists = true) {
  const hasFilter = ref(filtered);
  const clearFilters = vi.fn(() => { hasFilter.value = false; });
  const find = vi.fn(() => (exists && !hasFilter.value ? line : null));
  return { clearFilters, bring: useBringOnScreen({ find, hasFilter, clearFilters }) };
}

describe("levar até o pedido do aviso", () => {
  it("o filtro que o esconde sai, e o pedido aparece", async () => {
    const { bring, clearFilters } = screen(true);
    expect(await bring("PRE-1")).toBe(line);
    expect(clearFilters).toHaveBeenCalledOnce();
  });

  it("pedido à vista: nada muda na tela", async () => {
    const { bring, clearFilters } = screen(false);
    expect(await bring("PRE-1")).toBe(line);
    expect(clearFilters).not.toHaveBeenCalled();
  });
});
