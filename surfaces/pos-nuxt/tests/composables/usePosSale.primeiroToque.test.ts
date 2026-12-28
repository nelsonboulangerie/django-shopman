import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { POSCashDrawerProjection } from "~/types/pos";

import { makeProjection, makeSale } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// No Balcão, o primeiro item de uma venda nova espera o agente ler a gaveta. Quem
// atende não espera: toca o segundo produto na sequência, ou "Repetir último pedido"
// lança todos de uma vez. Nenhum toque pode sumir.

const AGENT: POSCashDrawerProjection = { adapter: "agent", can_kick: true, open_on_cash_sale: false, agent_url: "http://127.0.0.1:47811", token: "t" };
type Drawer = "closed" | "open" | "timeout";

let drawer: Drawer;
/** As leituras da gaveta que o agente ainda não respondeu. */
let waiting: Array<() => void>;
let holds: boolean;
let h: ReturnType<typeof makeSale>;

function answer() {
  if (drawer === "timeout") return Promise.reject(new DOMException("signal timed out", "TimeoutError"));
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ known: true, open: drawer === "open", raw: "0x16" }) });
}
function agentAnswers() {
  holds = false;
  for (const release of waiting.splice(0)) release();
}

beforeEach(() => {
  drawer = "closed";
  waiting = [];
  holds = true;
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (!url.endsWith("/drawer")) return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) });
    return holds ? new Promise((resolve, reject) => waiting.push(() => answer().then(resolve, reject))) : answer();
  }));
  h = makeSale({
    projection: makeProjection({
      cash_drawer: AGENT,
      checkout: { intent_version: 1, capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } } } as ReturnType<typeof makeProjection>["checkout"],
    }),
  });
});
afterEach(() => {
  h.sale.drawerLock.dismiss();
  h.handles.dispose();
  vi.unstubAllGlobals();
});

const product = (sku: string) => h.handles.posValue.value!.products.find((entry) => entry.sku === sku)!;
const lines = () => h.sale.cart.items.map((item) => `${item.qty}x ${item.sku}`);

const gestures = {
  "dois produtos em sequência": { run: () => { h.sale.addProduct(product("PAO")); h.sale.addProduct(product("CAFE")); }, expected: ["1x PAO", "1x CAFE"] },
  "o mesmo produto três vezes": { run: () => { for (let tap = 0; tap < 3; tap += 1) h.sale.addProduct(product("PAO")); }, expected: ["3x PAO"] },
  "Repetir último pedido": {
    run: () => {
      h.sale.customerLookup.value = { memory: { last_order_items: [{ sku: "PAO", qty: 3 }, { sku: "CAFE", qty: 2 }] } } as never;
      h.sale.repeatCustomerLastOrder();
    },
    expected: ["3x PAO", "2x CAFE"],
  },
};

describe.each(Object.entries(gestures))("a venda nova começa com %s", (_name, { run, expected }) => {
  it.each(["closed", "timeout"] as const)("gaveta %s: entra tudo o que foi tocado", async (reading) => {
    drawer = reading;
    run();
    agentAnswers();
    await vi.waitFor(() => expect(h.sale.cart.items.length).toBeGreaterThan(0));
    expect(lines()).toEqual(expected);
  });

  it("gaveta aberta: nada entra até ela fechar, e aí entra tudo", async () => {
    drawer = "open";
    run();
    agentAnswers();
    await vi.waitFor(() => expect(h.sale.drawerLock.open.value).toBe(true));
    expect(lines()).toEqual([]);

    drawer = "closed";
    await vi.waitFor(() => expect(h.sale.cart.items.length).toBeGreaterThan(0), { timeout: 3000 });
    expect(lines()).toEqual(expected);
  });
});

it("quem desiste na gaveta aberta não leva os itens para a venda seguinte", async () => {
  drawer = "open";
  h.sale.addProduct(product("PAO"));
  agentAnswers();
  await vi.waitFor(() => expect(h.sale.drawerLock.open.value).toBe(true));
  h.sale.drawerLock.dismiss();

  drawer = "closed";
  h.sale.addProduct(product("CAFE"));
  await vi.waitFor(() => expect(h.sale.cart.items.length).toBeGreaterThan(0));
  expect(lines()).toEqual(["1x CAFE"]);
});
