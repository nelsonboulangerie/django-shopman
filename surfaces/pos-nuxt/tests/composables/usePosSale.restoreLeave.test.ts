import { afterEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn(), dismiss: vi.fn() } }));

// O "Desfazer" do aviso de remover uma linha (DEV-2026-1405), no molde de
// `usePosSale.tabGestureLeave.test.ts`. O aviso fica na tela alguns segundos; nesse
// tempo a Caixa pode ir ao quadro e abrir outra comanda. O Desfazer é da comanda de
// onde a linha saiu: ele nunca põe a linha na conta que estiver aberta no toque.

const cappuccino = { line_id: "L1", sku: "CAP", name: "Cappuccino", qty: 2, unit_price_q: 1200, notes: "sem açúcar" };
const pao = { line_id: "L2", sku: "PAO", name: "Pão", qty: 1, unit_price_q: 500 };
const tabA = makeTabPayload({ tab_ref: "1015", tab_display: "Mesa Varanda", session_key: "sess-a", tab_session_key: "sess-a", revision: "a1", items: [cappuccino, pao] });
const tabB = makeTabPayload({ tab_ref: "1016", tab_display: "1016", session_key: "sess-b", tab_session_key: "sess-b", revision: "b1", items: [] });

let instances: Array<ReturnType<typeof makeSale>> = [];
afterEach(() => {
  instances.forEach((h) => h.handles.dispose());
  instances = [];
  vi.mocked(toast.warning).mockClear();
});

/** A venda na comanda 1015, com o Cappuccino acabado de sair (o que o aviso guarda). */
async function saleAfterRemoval() {
  // Reabrir a 1015 relê a comanda do servidor, já sem o Cappuccino (o autosave gravou).
  const actionCall = vi.fn().mockImplementation(async (path: string) => (
    String(path).includes("/tabs/1015/open/") ? { ...tabA, revision: "a2", items: [pao] } : { revision: "a2" }
  ));
  const h = makeSale({ actionCall });
  instances.push(h);
  await h.sale.loadPreparedTab(tabA as never);
  const snapshot = { ...h.sale.cart.items.find((item) => item.line_id === "L1")! };
  h.sale.setQty("L1", 0);
  expect(h.sale.cart.items.map((item) => item.line_id)).toEqual(["L2"]);
  return { h, snapshot, actionCall };
}

describe("usePosSale.restoreItem: o Desfazer da remoção é da comanda de onde a linha saiu", () => {
  it("na mesma comanda, a linha volta como estava", async () => {
    const { h, snapshot } = await saleAfterRemoval();

    h.sale.restoreItem(snapshot);

    const back = h.sale.cart.items.find((item) => item.line_id === "L1");
    expect(back?.qty).toBe(2);
    expect(back?.notes).toBe("sem açúcar");
    expect(toast.warning).not.toHaveBeenCalled();
  });

  it("abriu outra comanda antes do Desfazer: a linha não entra nela, e o aviso diz onde ela era e abre aquela", async () => {
    const { h, snapshot, actionCall } = await saleAfterRemoval();
    h.sale.goToTabs();
    await h.sale.loadPreparedTab(tabB as never);
    expect(h.sale.cart.tabRef).toBe("1016");

    h.sale.restoreItem(snapshot);

    expect(h.sale.cart.items, "o Desfazer pôs a linha da 1015 na conta da 1016").toHaveLength(0);
    expect(h.sale.cart.tabRef).toBe("1016");
    expect(toast.warning).toHaveBeenCalledTimes(1);
    const [title, options] = vi.mocked(toast.warning).mock.calls[0]!;
    const said = `${title} ${(options as { description?: string }).description}`;
    expect(said, "o aviso chama a comanda pelo nome que a Caixa vê").toContain("Mesa Varanda");
    const action = (options as { action?: { label?: string; onClick?: () => void } }).action;
    expect(action?.label).toBe("Abrir a comanda Mesa Varanda");

    // A saída: o botão abre a comanda de origem pela referência, e lá o Desfazer devolve a linha.
    action?.onClick?.();
    await vi.waitFor(() => expect(h.sale.cart.tabRef).toBe("1015"));
    expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/tabs/1015/open/"))).toBe(true);
    h.sale.restoreItem(snapshot);
    expect(h.sale.cart.items.map((item) => item.line_id).sort()).toEqual(["L1", "L2"]);
  });

  it("Desfazer de várias linhas em outra comanda: um aviso só, e nenhuma linha entra nela", async () => {
    const { h } = await saleAfterRemoval();
    const second = { ...h.sale.cart.items.find((item) => item.line_id === "L2")! };
    h.sale.setQty("L2", 0);
    h.sale.goToTabs();
    await h.sale.loadPreparedTab(tabB as never);

    h.sale.restoreItem({ ...cappuccino } as never);
    h.sale.restoreItem(second);

    expect(h.sale.cart.items).toHaveLength(0);
    const ids = vi.mocked(toast.warning).mock.calls.map(([, options]) => (options as { id?: string }).id);
    expect(ids, "cada linha abriu o seu aviso").toHaveLength(2);
    expect(new Set(ids).size, "o mesmo aviso (mesmo id) vale para o lote").toBe(1);
  });

  it("voltou à comanda de onde a linha saiu: o Desfazer devolve a linha nela", async () => {
    const { h, snapshot } = await saleAfterRemoval();
    h.sale.goToTabs();
    await h.sale.loadPreparedTab(tabB as never);
    h.sale.goToTabs();
    await h.sale.loadPreparedTab({ ...tabA, revision: "a2", items: [pao] } as never);

    h.sale.restoreItem(snapshot);

    expect(h.sale.cart.tabRef).toBe("1015");
    expect(h.sale.cart.items.map((item) => item.line_id).sort()).toEqual(["L1", "L2"]);
  });
});
