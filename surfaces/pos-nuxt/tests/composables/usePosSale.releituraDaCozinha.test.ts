import { afterEach, describe, expect, it, vi } from "vitest";
import { ref } from "vue";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() } }));

// A releitura da cozinha não perde QUAL comanda pediu (#5763, achado do revisor no #5762).
// Com a leitura de A em voo, o operador abre B e chega o aviso da cozinha de B: no fim da
// leitura de A, B relê. Antes, o pedido pendente era um booleano, a releitura saía com a
// chave de A, e o filtro a descartava: B ficava "Na cozinha" até o próximo aviso.

const lineA = { line_id: "LA", sku: "CROQUE", name: "Croque", price_q: 2500, qty: 1, notes: "", fired: true, fired_qty: 1, kitchen_status: "pending", kitchen_tickets: [] };
const lineB = { line_id: "LB", sku: "PAO", name: "Pão", price_q: 500, qty: 1, notes: "", fired: true, fired_qty: 1, kitchen_status: "pending", kitchen_tickets: [] };
const tabA = makeTabPayload({ tab_ref: "M1", session_key: "sess-A", tab_session_key: "sess-A", revision: "r1", items: [lineA] });
const tabB = makeTabPayload({ tab_ref: "M2", session_key: "sess-B", tab_session_key: "sess-B", revision: "r2", items: [lineB] });

let disposers: Array<() => void> = [];
afterEach(() => {
  disposers.forEach((dispose) => dispose());
  disposers = [];
});

/** A venda com A aberta e a leitura da cozinha de A presa até o teste soltar. */
async function saleWithReadOfAInFlight() {
  let releaseA!: (value: unknown) => void;
  const pendingA = new Promise((resolve) => { releaseA = resolve; });
  const actionCall = vi.fn().mockImplementation(async (path: string, options?: { method?: string }) => {
    if (options?.method === "GET" && String(path).includes("/tabs/M1/open/")) return pendingA;
    if (options?.method === "GET" && String(path).includes("/tabs/M2/open/")) {
      return { ...tabB, items: [{ ...lineB, kitchen_status: "in_progress" }] };
    }
    return { revision: "r1" };
  });
  const kitchenSignal = ref({ sessionKey: "", seq: 0 });
  const h = makeSale({ actionCall, kitchenSignal });
  disposers.push(h.handles.dispose);
  await h.sale.loadPreparedTab(tabA as never);
  const reads = (ref: string) => actionCall.mock.calls.filter(([p, o]) => o?.method === "GET" && String(p).includes(`/tabs/${ref}/open/`)).length;

  kitchenSignal.value = { sessionKey: "sess-A", seq: 1 };
  await vi.waitFor(() => expect(reads("M1")).toBe(1));
  await h.sale.loadPreparedTab(tabB as never);
  expect(h.sale.cart.tabRef).toBe("M2");
  return { h, kitchenSignal, reads, answerA: () => releaseA({ ...tabA, items: [{ ...lineA, kitchen_status: "done" }] }) };
}

describe("a releitura da cozinha não perde a comanda que pediu", () => {
  it("A em voo, abre B, chega o aviso de B: no fim, B relê", async () => {
    const { h, kitchenSignal, reads, answerA } = await saleWithReadOfAInFlight();
    kitchenSignal.value = { sessionKey: "sess-B", seq: 2 };
    answerA();

    await vi.waitFor(() => expect(reads("M2"), "o aviso de B durante a leitura de A não releu B").toBe(1));
    await vi.waitFor(() => expect(h.sale.cart.items[0]?.kitchen_status).toBe("in_progress"));
    // A resposta atrasada de A não entra na comanda B.
    expect(h.sale.cart.items).toHaveLength(1);
    expect(h.sale.cart.items[0]?.line_id).toBe("LB");
  });

  it("o aviso sem chave (poll, volta à aba) durante a leitura de A relê a aberta, B", async () => {
    const { h, kitchenSignal, reads, answerA } = await saleWithReadOfAInFlight();
    kitchenSignal.value = { sessionKey: "", seq: 2 };
    answerA();

    await vi.waitFor(() => expect(reads("M2")).toBe(1));
    await vi.waitFor(() => expect(h.sale.cart.items[0]?.kitchen_status).toBe("in_progress"));
  });
});
