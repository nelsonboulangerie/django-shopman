// A etiqueta da balança no leitor do balcão (#2401).
//
// O leitor digita o EAN-13 de prefixo 2 na busca e manda Enter. Antes, o código
// não casava com nada (e, com 13 dígitos, abria a busca de cliente); o operador
// tocava no queijo e digitava o valor impresso. Agora a etiqueta lança a peça
// pelo valor dela, e a que não entra diz por quê, sem prender a busca.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { beforeAll, describe, expect, it } from "vitest";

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

async function mount() {
  return mountSuspended(PosProductGrid, {
    props: {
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
});
