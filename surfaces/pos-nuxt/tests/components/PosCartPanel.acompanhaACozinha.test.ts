import { afterEach, describe, expect, it, vi } from "vitest";
import { enableAutoUnmount } from "@vue/test-utils";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { ref } from "vue";

import PosCartPanel from "~/components/PosCartPanel.vue";
import type { POSCartItem } from "~/types/pos";
import type { ActionAffordance } from "~/presentation/actions";
import { formatBRL } from "~/utils/posIntent";
import { makeSale, makeTabPayload } from "../composables/_posSaleHarness";

vi.mock("vue-sonner", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue-sonner")>()),
  toast: Object.assign(vi.fn(), { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() }),
}));
enableAutoUnmount(afterEach);

// A comanda ABERTA acompanha a cozinha (DEV-2026-1568, medido no navegador pelo L208 em
// 23/12): com a comanda na tela, o KDS dava Iniciar preparo e Pronto, o PDV tocava o
// aviso de pronto (o quadro relia), e a linha seguia "Na cozinha" depois de 40 s. O
// aviso da cozinha agora relê o GET da comanda aberta, e a linha e o cabeçalho, que
// leem as mesmas linhas, mudam juntos.

const line: POSCartItem = {
  line_id: "L1", sku: "CROQUE", name: "Croque", price_q: 2500, qty: 1, notes: "",
  fired: true, fired_qty: 1, kitchen_status: "pending", kitchen_tickets: [],
};
const tab = makeTabPayload({ revision: "r1", items: [line] });

function affordance(overrides: Partial<ActionAffordance> = {}): ActionAffordance {
  return { ref: "fire_tab", present: true, label: "Enviar à cozinha", priority: "primary", enabled: true, reason: "", href: "/x", ...overrides };
}
function panelProps(items: POSCartItem[]) {
  return {
    items,
    total: { status: "confirmed", display: formatBRL(2500) },
    requiresTab: false,
    hasOpenTab: true,
    loading: false,
    saving: false,
    fireAction: affordance(),
    unfireAction: affordance({ ref: "unfire_tab", label: "Cancelar envio" }),
    firing: false,
  };
}

let disposers: Array<() => void> = [];
afterEach(() => {
  disposers.forEach((dispose) => dispose());
  disposers = [];
});

/** A venda com a comanda aberta; cada GET da comanda devolve o próximo estado da cozinha. */
async function openTabWithKitchen(kitchen: string[]) {
  const actionCall = vi.fn().mockImplementation(async (path: string, options?: { method?: string }) => {
    if (options?.method === "GET" && String(path).includes("/tabs/M1/open/")) {
      return { ...tab, items: [{ ...line, kitchen_status: kitchen.shift() ?? "done" }] };
    }
    return { revision: "r1" };
  });
  const kitchenSignal = ref({ sessionKey: "", seq: 0 });
  const h = makeSale({ actionCall, kitchenSignal });
  disposers.push(h.handles.dispose);
  await h.sale.loadPreparedTab(tab as never);
  const reads = () => actionCall.mock.calls.filter(([path, options]) => options?.method === "GET" && String(path).includes("/tabs/M1/open/")).length;
  return { h, kitchenSignal, reads };
}

describe("a comanda aberta acompanha a cozinha", () => {
  it("Iniciar preparo e Pronto no KDS: a comanda relê, e a linha e o cabeçalho mudam", async () => {
    const { h, kitchenSignal, reads } = await openTabWithKitchen(["in_progress", "done"]);
    const wrapper = await mountSuspended(PosCartPanel, { props: panelProps([...h.sale.cart.items]) });
    const lineText = () => wrapper.find("li").text();
    const header = () => wrapper.find("[data-pos-kitchen-state]").text();
    expect(lineText()).toContain("Na cozinha");
    expect(header()).toBe("1 na cozinha");

    // Iniciar preparo: o aviso da cozinha para esta comanda.
    kitchenSignal.value = { sessionKey: "sess-1", seq: 1 };
    await vi.waitFor(() => expect(reads(), "o aviso da cozinha não releu a comanda aberta").toBe(1));
    await vi.waitFor(() => expect(h.sale.cart.items[0]?.kitchen_status).toBe("in_progress"));
    await wrapper.setProps({ items: [...h.sale.cart.items] });
    expect(lineText()).toContain("Preparando");
    expect(header()).toBe("1 na cozinha");

    // Pronto: a linha diz "Pronto" e o cabeçalho deixa de contá-la na cozinha.
    kitchenSignal.value = { sessionKey: "sess-1", seq: 2 };
    await vi.waitFor(() => expect(reads()).toBe(2));
    await vi.waitFor(() => expect(h.sale.cart.items[0]?.kitchen_status).toBe("done"));
    await wrapper.setProps({ items: [...h.sale.cart.items] });
    expect(lineText()).toContain("Pronto");
    expect(header(), "o cabeçalho seguia contando na cozinha a linha pronta").toBe("1 pronto");
  });

  it("o aviso de OUTRA comanda não relê a que está aberta", async () => {
    const { kitchenSignal, reads } = await openTabWithKitchen(["done"]);
    kitchenSignal.value = { sessionKey: "sess-outra", seq: 1 };
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(reads()).toBe(0);
  });

  it("a leitura da cozinha não grava a comanda: a mudança não é do operador", async () => {
    const { h, kitchenSignal } = await openTabWithKitchen(["done"]);
    const saves = () => h.handles.actionCall.mock.calls.filter(([path]) => String(path).includes("/tabs/save/")).length;
    const before = saves();
    kitchenSignal.value = { sessionKey: "sess-1", seq: 1 };
    await vi.waitFor(() => expect(h.sale.cart.items[0]?.kitchen_status).toBe("done"));
    await new Promise((resolve) => setTimeout(resolve, 1500));
    expect(saves()).toBe(before);
  });
});
