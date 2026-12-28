// O leitor do balcão com o foco fora da busca (depois do Esc, ou de tocar numa linha):
// o EAN digitado por ele virava a quantidade da última linha da comanda.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";

import PosCartPanel from "~/components/PosCartPanel.vue";
import PosProductGrid from "~/components/PosProductGrid.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);

const EAN = "7891234567895";
const KITCHEN_TICKET = "KT-1234-ABCDEFGHIJ";
const SCALE_LABEL = "2001200028052"; // código 12 da balança, R$ 28,05

const product = (extra: Record<string, unknown>) => ({
  price_q: 500, price_display: "R$ 5,00", collections: [], image_url: "", gtin: "", ...extra,
});
const affordance = (ref: string) => ({ ref, present: true, label: ref, priority: "primary", enabled: true, reason: "", href: "/x" });

const KitchenScanner = defineComponent({
  setup() {
    useKitchenTicketScanner({ enabled: () => true });
    return () => null;
  },
});

/** A tela de venda no que importa aqui: a grade, a comanda e o leitor da Via Cozinha
 *  ouvindo o mesmo teclado. */
async function mountSale(kitchen: "antes" | "depois" = "depois") {
  const onAdd = vi.fn();
  const onSetQty = vi.fn();
  const Host = defineComponent({
    setup: () => () => h("div", [
      kitchen === "antes" ? h(KitchenScanner) : null,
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
      kitchen === "depois" ? h(KitchenScanner) : null,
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
/** A tecla de verdade: vai para onde está o foco e, num campo, escreve nele. */
function strike(key: string) {
  const field = document.activeElement instanceof HTMLInputElement ? document.activeElement : null;
  const event = press(key, field ?? document.body);
  if (!field || event.defaultPrevented || key.length !== 1) return;
  field.value += key;
  field.dispatchEvent(new Event("input", { bubbles: true }));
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

  it.each(["antes", "depois"] as const)("o código da Via Cozinha segue inteiro para ela, com o leitor dela montado %s", async (order) => {
    fetchMock.mockReset().mockResolvedValue({ ticket: { completed_now: true, message: "Lanches pronto" } });
    const { wrapper, search, onAdd, onSetQty } = await mountSale(order);
    await type(KITCHEN_TICKET, 12);
    press("Enter");
    await quiet();
    expect(fetchMock.mock.calls.map(([, options]) => options.body)).toEqual([{ code: KITCHEN_TICKET }]);
    expect(onAdd).not.toHaveBeenCalled();
    expect(onSetQty).not.toHaveBeenCalled();
    expect(search.value).toBe("");
    wrapper.unmount();
  });

  it("o foco entrou na busca no meio da leitura: o código fica inteiro nela e lança o produto", async () => {
    const { wrapper, search, onAdd, onSetQty } = await mountSale();
    for (const [index, key] of [...EAN].entries()) {
      if (index === 4) search.focus();
      strike(key);
      await vi.advanceTimersByTimeAsync(12);
    }
    expect(search.value).toBe(EAN);
    strike("Enter");
    await quiet();
    expect(onAdd.mock.calls.map(([added]) => added.sku)).toEqual(["GELEIA"]);
    expect(onSetQty).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  // A varredura: tudo o que pode vir antes de uma leitura, em todas as ordens de até quatro
  // passos que terminam nela. A leitura lança o produto uma vez e nunca vira quantidade. Só
  // não lança quando o código cai atrás de um texto que já estava na busca, onde ele fica à vista.
  const STEPS = ["foco", "esc", "letra", "silêncio", "leitura"] as const;
  type Step = (typeof STEPS)[number];
  const orders = (length: number): Step[][] => (length === 0
    ? [[]]
    : orders(length - 1).flatMap((rest) => STEPS.map((step) => [step, ...rest])));
  const cases = [5, 50].flatMap((gapMs) => STEPS.map((first) => [gapMs, first] as const));

  it.each(cases)("a %i ms do passo anterior, começando por %s: a leitura nunca vira quantidade", async (gapMs, first) => {
    const { wrapper, search, onAdd, onSetQty } = await mountSale();
    const befores = [0, 1, 2].flatMap(orders).map((rest) => [first, ...rest]);
    for (const steps of [...befores.map((before) => [...before, "leitura" as const]), ...(first === "leitura" ? [[first]] : [])]) {
      strike("Escape");
      search.focus();
      strike("Escape");
      await quiet();
      onAdd.mockClear();
      onSetQty.mockClear();
      let expected = 0;
      for (const step of steps) {
        if (step === "foco") search.focus();
        else if (step === "esc") strike("Escape");
        else if (step === "letra") strike("a");
        else if (step === "silêncio") await quiet();
        else {
          if (document.activeElement !== search || !search.value) expected += 1;
          for (const key of EAN) {
            strike(key);
            await vi.advanceTimersByTimeAsync(3);
          }
          strike("Enter");
        }
        await vi.advanceTimersByTimeAsync(gapMs);
      }
      await quiet();
      const label = steps.join(" > ");
      expect(onSetQty, label).not.toHaveBeenCalled();
      expect(onAdd.mock.calls.map(([added]) => added.sku), label).toEqual(Array(expected).fill("GELEIA"));
    }
    wrapper.unmount();
  });
});
