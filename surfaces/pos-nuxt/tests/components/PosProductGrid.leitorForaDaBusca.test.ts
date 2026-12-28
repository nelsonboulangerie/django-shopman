// O leitor do balcão com o foco fora da busca (depois do Esc, ou de tocar numa linha):
// o EAN digitado por ele virava a quantidade da última linha da comanda.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";

import PosCartPanel from "~/components/PosCartPanel.vue";
import PosProductGrid from "~/components/PosProductGrid.vue";

const EAN = "7891234567895";
const SCALE_LABEL = "2001200028052"; // código 12 da balança, R$ 28,05

const product = (extra: Record<string, unknown>) => ({
  price_q: 500, price_display: "R$ 5,00", collections: [], image_url: "", gtin: "", ...extra,
});
const affordance = (ref: string) => ({ ref, present: true, label: ref, priority: "primary", enabled: true, reason: "", href: "/x" });

/** A tela de venda no que importa aqui: a grade e a comanda ouvindo o mesmo teclado. */
async function mountSale() {
  const onAdd = vi.fn();
  const onSetQty = vi.fn();
  const Host = defineComponent({
    setup: () => () => h("div", [
      h(PosProductGrid, {
        products: [
          product({ sku: "GELEIA", name: "Geleia", gtin: EAN }),
          product({ sku: "QUEIJO", name: "Queijo", price_q: 8990, sold_by_weight: true }),
        ] as never,
        collections: [{ ref: "bebidas", name: "Bebidas" }] as never, favoriteRefs: [], cartItems: [], pending: false,
        scaleLabel: { code_digits: 4, value_digits: 6, codes: { "12": "QUEIJO" } },
        onAdd,
      }),
      h(PosCartPanel, {
        items: [{ line_id: "L-PAO", sku: "PAO", name: "Pão", price_q: 500, qty: 1, notes: "" }] as never,
        total: { status: "confirmed", display: "R$ 5,00" } as never,
        requiresTab: false, hasOpenTab: true, loading: false, saving: false, firing: false,
        fireAction: affordance("fire_tab") as never, unfireAction: affordance("unfire_tab") as never,
        onSetQty,
      }),
    ]),
  });
  const wrapper = await mountSuspended(Host, { attachTo: document.body });
  const search = wrapper.find('input[type="search"]').element as HTMLInputElement;
  search.blur();
  return { wrapper, search, onAdd, onSetQty };
}

function press(key: string, target: HTMLElement = document.body): KeyboardEvent {
  const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
  target.dispatchEvent(event);
  return event;
}
async function type(text: string, gapMs: number) {
  for (const key of text) {
    press(key);
    await vi.advanceTimersByTimeAsync(gapMs);
  }
}
const quiet = () => vi.advanceTimersByTimeAsync(300);

describe("PosProductGrid: o leitor com o foco fora da busca", () => {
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
  beforeEach(() => { vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] }); });
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("o código lança o produto, a quantidade da linha não muda e o Enter não clica em nada", async () => {
    const { wrapper, search, onAdd, onSetQty } = await mountSale();
    await type(EAN, 12);
    const enter = press("Enter");
    await quiet();
    expect(onSetQty).not.toHaveBeenCalled();
    expect(onAdd).toHaveBeenCalledTimes(1);
    expect(onAdd.mock.calls[0]![0]).toMatchObject({ sku: "GELEIA" });
    expect(enter.defaultPrevented).toBe(true);
    expect(search.value).toBe("");

    // O teclado ficou na comanda: "3" depois da leitura é quantidade.
    expect(document.activeElement).not.toBe(search);
    await type("3", 0);
    await quiet();
    expect(onSetQty.mock.calls.at(-1)).toEqual(["L-PAO", 3]);
    wrapper.unmount();
  });

  it("lido logo depois do Esc, ou do Enter da leitura anterior, o código também lança", async () => {
    const { wrapper, onAdd, onSetQty } = await mountSale();
    press("Escape");
    await vi.advanceTimersByTimeAsync(50);
    for (const _reading of [1, 2]) {
      await type(EAN, 12);
      press("Enter");
      await vi.advanceTimersByTimeAsync(20);
    }
    await quiet();
    expect(onSetQty).not.toHaveBeenCalled();
    expect(onAdd.mock.calls.map(([added]) => added.sku)).toEqual(["GELEIA", "GELEIA"]);
    wrapper.unmount();
  });

  it("a etiqueta da balança entra pelo valor impresso", async () => {
    const { wrapper, onAdd, onSetQty } = await mountSale();
    await type(SCALE_LABEL, 12);
    press("Enter");
    await quiet();
    expect(onSetQty).not.toHaveBeenCalled();
    expect(onAdd.mock.calls[0]?.[0]).toMatchObject({ sku: "QUEIJO" });
    expect(onAdd.mock.calls[0]?.[1]).toMatchObject({ entry: "label", label_q: 2805 });
    wrapper.unmount();
  });

  it("com uma coleção escolhida na grade, o produto de outra coleção entra igual", async () => {
    const { wrapper, onAdd, onSetQty } = await mountSale();
    await wrapper.findAll("button").find((button) => button.text() === "Bebidas")!.trigger("click");
    await type(EAN, 12);
    press("Enter");
    await quiet();
    expect(onAdd.mock.calls[0]?.[0]).toMatchObject({ sku: "GELEIA" });
    expect(onSetQty).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("código que não é de produto daqui fica na busca, à vista, e não vira quantidade", async () => {
    const { wrapper, search, onAdd, onSetQty } = await mountSale();
    await type("7890000000017", 12);
    press("Enter");
    await quiet();
    expect(onSetQty).not.toHaveBeenCalled();
    expect(onAdd).not.toHaveBeenCalled();
    expect(search.value).toBe("7890000000017");
    expect(wrapper.text()).toContain("Nenhum produto encontrado");
    wrapper.unmount();
  });

  it.each([["devagar", 150], ["rápido", 60]])("o dedo digitando 12 %s segue mudando a quantidade", async (_ritmo, gapMs) => {
    const { wrapper, onAdd, onSetQty } = await mountSale();
    await type("12", gapMs);
    await quiet();
    expect(onSetQty.mock.calls.at(-1)).toEqual(["L-PAO", 12]);
    expect(onAdd).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("com um diálogo por cima, a leitura não lança nada", async () => {
    const { wrapper, onAdd, onSetQty } = await mountSale();
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    dialog.dataset.state = "open";
    document.body.appendChild(dialog);
    await type(EAN, 12);
    press("Enter");
    await quiet();
    expect(onAdd).not.toHaveBeenCalled();
    expect(onSetQty).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
