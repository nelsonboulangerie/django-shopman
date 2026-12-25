import { mount } from "@vue/test-utils";
import { computed, defineComponent, ref } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";
import CountPage from "../../app/pages/count.vue";

const Header = defineComponent({ name: "OperatorPageHeader", props: ["alerts"], render: () => null });

function mountCount(notice: { id: string; text: string; toReceive: boolean } | null) {
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("useOperatorLock", () => ({ lock: vi.fn() }));
  vi.stubGlobal("usePurchaseReadSeal", () => ({ tone: ref("success"), time: ref(""), connLabel: ref("") }));
  vi.stubGlobal("usePurchaseDesk", () => ({
    query: ref(""),
    countDivergentRows: ref([]),
    countTotals: ref({ filled: 0, divergent: 0, missingReason: 0 }),
    countExpiredNotice: ref(notice),
  }));
  return mount(CountPage, { shallow: true, global: { stubs: { OperatorPageHeader: Header } } });
}
afterEach(() => vi.unstubAllGlobals());

describe("aviso do vencido depois da contagem (#5843)", () => {
  it("fica na tela com o texto inteiro e leva ao Receber", () => {
    const text = "Contagem registrada. Ficou saldo em lote vencido: Leite integral, 10.000 g, vencido desde 01/10/2026.";
    const alerts = mountCount({ id: "count-expired-1", text, toReceive: true }).findComponent(Header).props("alerts");
    expect(alerts?.[0]).toMatchObject({ color: "warning", description: text, action: { to: "/receive" } });
  });

  it("sem vencido, a tela não avisa nada", () => {
    expect(mountCount(null).findComponent(Header).props("alerts") ?? []).toEqual([]);
  });

  it("o vencido que é só do que se faz aqui não manda a pessoa para Receber (#5904)", () => {
    const alerts = mountCount({ id: "count-expired-2", text: "Ficou saldo vencido", toReceive: false }).findComponent(Header).props("alerts");
    expect(alerts[0].description).toBe("Ficou saldo vencido");
    expect(alerts[0].action).toBeUndefined();
  });
});
