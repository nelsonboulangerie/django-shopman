import { afterEach, describe, expect, it, vi } from "vitest";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// Os outros gestos que recebem a comanda de volta (#5460, no molde de
// `usePosSale.fireLeave.test.ts`, DEV-2026-1396): desfazer o envio, cancelar na cozinha
// e renomear. A resposta chega depois; ela atualiza a comanda que ainda está na tela e
// nunca tira a Caixa de onde ela foi: nem do quadro de volta para a venda, nem da
// comanda que ela abriu no caminho para a do toque. Senão ela lança na conta errada.

const line = { line_id: "L1", sku: "CAP", name: "Cappuccino", qty: 1, unit_price_q: 1200, fired: true };
const tabA = makeTabPayload({ tab_ref: "1015", tab_display: "1015", session_key: "sess-a", tab_session_key: "sess-a", revision: "r1", items: [line] });
const tabB = makeTabPayload({ tab_ref: "1016", tab_display: "1016", session_key: "sess-b", tab_session_key: "sess-b", revision: "b1", items: [] });

type Sale = ReturnType<typeof makeSale>["sale"];
interface Gesture {
  name: string;
  path: string;
  run: (sale: Sale) => Promise<unknown>;
  answer: typeof tabA;
  /** O que a resposta muda na comanda, quando ela ainda está na tela. */
  applied: (sale: Sale) => void;
}

const gestures: Gesture[] = [
  {
    name: "desfazer o envio",
    path: "/tabs/unfire/",
    run: (sale) => sale.unfireTab("L1"),
    answer: { ...tabA, revision: "r2", items: [{ ...line, fired: false }] },
    applied: (sale) => expect(sale.cart.items[0]?.fired).toBe(false),
  },
  {
    name: "cancelar na cozinha",
    path: "/tabs/unfire/",
    run: (sale) => sale.cancelLinesInKitchen([{ lineId: "L1" }]),
    answer: { ...tabA, revision: "r2", items: [] },
    applied: (sale) => expect(sale.cart.items).toHaveLength(0),
  },
  {
    name: "renomear",
    path: "/tabs/rename/",
    run: (sale) => sale.renameTab("Mesa 4"),
    answer: { ...tabA, tab_ref: "Mesa 4", tab_display: "Mesa 4", revision: "r2" },
    applied: (sale) => expect(sale.cart.tabRef).toBe("Mesa 4"),
  },
];

let instances: Array<ReturnType<typeof makeSale>> = [];
afterEach(() => {
  instances.forEach((h) => h.handles.dispose());
  instances = [];
});

/** A venda na comanda A, com a resposta do gesto presa até o teste soltar. */
async function saleWithGestureInFlight(gesture: Gesture) {
  let release!: (value: unknown) => void;
  const held = new Promise((resolve) => { release = resolve; });
  const actionCall = vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes(gesture.path)) return held;
    return { revision: "r1" };
  });
  const h = makeSale({ actionCall });
  instances.push(h);
  await h.sale.loadPreparedTab(tabA as never);
  expect(h.sale.inSaleView.value).toBe(true);
  const running = gesture.run(h.sale);
  await vi.waitFor(() => expect(actionCall.mock.calls.some((call) => String(call[0]).includes(gesture.path))).toBe(true));
  return { h, running, answer: () => release({ tab: gesture.answer }) };
}

describe.each(gestures)("usePosSale, $name: a resposta não tira a Caixa de onde ela foi", (gesture) => {
  it("na tela, a comanda se atualiza e a venda segue", async () => {
    const { h, running, answer } = await saleWithGestureInFlight(gesture);
    answer();
    await running;

    expect(h.sale.inSaleView.value).toBe(true);
    gesture.applied(h.sale);
  });

  it("voltou ao quadro durante a resposta: o quadro fica, a venda não reabre sozinha", async () => {
    const { h, running, answer } = await saleWithGestureInFlight(gesture);
    h.sale.goToTabs();
    expect(h.sale.showTabs.value).toBe(true);

    answer();
    await running;

    expect(h.sale.showTabs.value, `a resposta de ${gesture.name} reabriu a venda por cima do quadro`).toBe(true);
    expect(h.sale.inSaleView.value).toBe(false);
  });

  it("abriu outra comanda durante a resposta: a tela fica na comanda nova", async () => {
    const { h, running, answer } = await saleWithGestureInFlight(gesture);
    h.sale.goToTabs();
    await h.sale.loadPreparedTab(tabB as never);
    expect(h.sale.cart.tabRef).toBe("1016");

    answer();
    await running;

    expect(h.sale.cart.tabRef, `a resposta de ${gesture.name} trocou a comanda aberta pela do toque`).toBe("1016");
    expect(h.sale.cart.tabSessionKey).toBe("sess-b");
    expect(h.sale.cart.expectedRevision).toBe("b1");
    expect(h.sale.cart.items).toHaveLength(0);
    expect(h.sale.inSaleView.value).toBe(true);
  });
});

describe("usePosSale.cancelLinesInKitchen: o cancelamento vale só para a comanda do toque", () => {
  it("abriu outra comanda enquanto a conta gravava: nada sai em nome dela e a cozinha não recebe", async () => {
    let releaseSave!: (value: unknown) => void;
    const saveAnswer = new Promise((resolve) => { releaseSave = resolve; });
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/tabs/save/")) return saveAnswer;
      if (String(path).includes("/tabs/unfire/")) return { tab: { ...tabA, items: [] } };
      return {};
    });
    const h = makeSale({ actionCall });
    instances.push(h);
    await h.sale.loadPreparedTab(tabA as never);

    const cancelling = h.sale.cancelLinesInKitchen([{ lineId: "L1" }]);
    await vi.waitFor(() => expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/save/"))).toBe(true));
    h.sale.goToTabs();
    await h.sale.loadPreparedTab(tabB as never);
    releaseSave({ revision: "r2" });

    expect(await cancelling, "quem chamou diz que a cozinha não recebeu e manda avisar de voz").toBe(false);
    const unfires = actionCall.mock.calls.filter((call) => String(call[0]).includes("/tabs/unfire/"));
    expect(unfires, "o cancelamento saiu em nome da comanda que a Caixa abriu no caminho").toHaveLength(0);
    expect(h.sale.cart.tabRef).toBe("1016");
    expect(h.sale.cart.expectedRevision).toBe("b1");
  });
});
