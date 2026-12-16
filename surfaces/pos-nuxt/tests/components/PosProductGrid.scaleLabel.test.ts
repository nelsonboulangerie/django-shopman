// A etiqueta da balança no leitor do balcão (#2401): no main o código não casava com nada
// e, com 13 dígitos, abria a busca de cliente.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { beforeAll, describe, expect, it } from "vitest";

import PosCodeScanner from "~/components/PosCodeScanner.vue";
import PosProductGrid from "~/components/PosProductGrid.vue";
import type { POSProductProjection } from "~/types/pos";

function product(overrides: Partial<POSProductProjection>): POSProductProjection {
  return {
    sku: "PAO",
    name: "Pão",
    price_q: 500,
    price_display: "R$ 5,00",
    collections: [],
    image_url: "",
    gtin: "",
    ...overrides,
  } as unknown as POSProductProjection;
}

const QUEIJO = product({ sku: "QUEIJO-VT", name: "Queijo Vale do Testo", price_q: 8990, sold_by_weight: true });

function ean(first12: string): string {
  let sum = 0;
  for (let i = 0; i < 12; i += 1) sum += Number(first12[i]) * (i % 2 === 0 ? 1 : 3);
  return `${first12}${(10 - (sum % 10)) % 10}`;
}

async function mount(extra: Record<string, unknown> = {}) {
  return mountSuspended(PosProductGrid, {
    props: {
      ...extra,
      products: [product({}), QUEIJO],
      collections: [],
      cartItems: [],
      pending: false,
      favoriteRefs: [],
      customerSearch: true,
      scaleLabel: { code_digits: 4, value_digits: 6, codes: { "12": "QUEIJO-VT" } },
    },
    attachTo: document.body,
  });
}

describe("PosProductGrid: etiqueta da balança", () => {
  beforeAll(() => {
    if (globalThis.localStorage) return;
    const store = new Map<string, string>();
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      value: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => void store.set(k, String(v)),
        removeItem: (k: string) => void store.delete(k),
        clear: () => store.clear(),
      },
    });
  });

  it("o leitor lança a peça pelo valor da etiqueta, sem pedir o valor", async () => {
    const wrapper = await mount();
    const input = wrapper.find('input[type="search"]');
    await input.setValue(ean("200120002805")); // código 12, R$ 28,05
    await input.trigger("keydown.enter");

    const added = wrapper.emitted("add")?.[0];
    expect(added?.[0]).toMatchObject({ sku: "QUEIJO-VT" });
    expect(added?.[1]).toMatchObject({ entry: "label", label_q: 2805 });
    expect(wrapper.emitted("findCustomer")).toBeUndefined();
    expect((wrapper.find('input[type="search"]').element as HTMLInputElement).value).toBe("");
    wrapper.unmount();
  });

  it("etiqueta com verificador errado não lança nada, não vira cliente e libera a busca", async () => {
    const wrapper = await mount();
    const input = wrapper.find('input[type="search"]');
    const good = ean("200120002805");
    await input.setValue(`${good.slice(0, 12)}${(Number(good[12]) + 1) % 10}`);
    await input.trigger("keydown.enter");

    expect(wrapper.emitted("add")).toBeUndefined();
    expect(wrapper.emitted("findCustomer")).toBeUndefined();
    expect((wrapper.find('input[type="search"]').element as HTMLInputElement).value).toBe("");
    // O porquê e a saída ficam abaixo da busca.
    expect(wrapper.find("[data-pos-scale-refusal]").text()).toContain("Leia de novo");
    wrapper.unmount();
  });

  it("a leitura seguinte que entra tira a recusa da anterior, também pela mesma busca no mesmo tick", async () => {
    const wrapper = await mount();
    const input = wrapper.find('input[type="search"]');
    await input.setValue(ean("299990002805")); // código sem produto
    await input.trigger("keydown.enter");
    expect(wrapper.find("[data-pos-scale-refusal]").exists()).toBe(true);

    // A câmera põe o código e dispara o Enter sem a busca chegar a ser vista com ele.
    (input.element as HTMLInputElement).value = ean("200120002805");
    input.element.dispatchEvent(new Event("input"));
    await input.trigger("keydown.enter");

    expect(wrapper.emitted("add")?.[0]?.[0]).toMatchObject({ sku: "QUEIJO-VT" });
    expect(wrapper.find("[data-pos-scale-refusal]").exists()).toBe(false);
    wrapper.unmount();
  });

  it("a câmera que lê uma comanda depois da recusa tira a recusa", async () => {
    const tab = { ref: "MESA-7", display_ref: "7", customer_name: "", item_count: 1, state: "in_use" };
    const wrapper = await mount({ tabs: [tab] });
    const input = wrapper.find('input[type="search"]');
    await input.setValue(ean("299990002805"));
    await input.trigger("keydown.enter");
    expect(wrapper.find("[data-pos-scale-refusal]").exists()).toBe(true);

    wrapper.findComponent(PosCodeScanner).vm.$emit("code", "MESA-7");
    await wrapper.vm.$nextTick();

    expect(wrapper.emitted("openTab")?.[0]).toEqual(["MESA-7"]);
    expect(wrapper.find("[data-pos-scale-refusal]").exists()).toBe(false);
    wrapper.unmount();
  });
});
