import { mount } from "@vue/test-utils";
import { computed, ref } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import CountPage from "../../app/pages/count.vue";

const slot = { template: "<div><slot /></div>" };

function mountCount(taken: string[]) {
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("useOperatorLock", () => ({ lock: vi.fn() }));
  vi.stubGlobal("usePurchaseReadSeal", () => ({ tone: ref("success"), time: ref(""), connLabel: ref("") }));
  vi.stubGlobal("usePurchaseDesk", () => ({
    query: ref(""),
    countDivergentRows: ref([]),
    countTotals: ref({ filled: 0, divergent: 0, missingReason: 0 }),
    countExpiredNotice: ref(null),
    countTaken: ref(taken),
  }));
  return mount(CountPage, { shallow: true, global: { stubs: { PurchaseLoadState: slot, NuxtCard: slot } } });
}
afterEach(() => vi.unstubAllGlobals());

describe("de onde saiu a falta da contagem (#5845)", () => {
  it("a tela lista cada insumo com o saldo de onde baixou", () => {
    const line = "Leite integral: 400 g do lote vencido em 19/12/2026 (Depósito)";
    expect(mountCount([line]).find("[data-count-taken]").text()).toContain(line);
  });

  it("sem falta, a lista não aparece", () => {
    expect(mountCount([]).find("[data-count-taken]").exists()).toBe(false);
  });
});
