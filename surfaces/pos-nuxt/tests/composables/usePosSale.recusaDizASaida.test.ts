// A recusa ao validar mostra o motivo E o que fazer: os dois vêm do servidor (DEV-2026-1628).
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

beforeEach(() => {
  const stored = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => stored.set(key, value),
    removeItem: (key: string) => stored.delete(key),
  });
  vi.mocked(toast.error).mockClear();
});
afterEach(() => vi.unstubAllGlobals());

const MESSAGE = "A data ainda não tem lote planejado (Brioche Burger Bun: 40 pedidas, a Produção propõe até 36 para 28/12).";
const RECOVERY = "Diminua a quantidade ou peça à Produção para planejar o lote da data.";

async function refusedSale(error: Record<string, string>) {
  const actionCall = vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
    if (String(path).includes("/sale/close/")) throw { status: 422, data: { detail: error.message, field: "items", error } };
    return {};
  });
  const projection = makeProjection({
    checkout: {
      intent_version: 1,
      capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
    } as ReturnType<typeof makeProjection>["checkout"],
  });
  const h = makeSale({ projection, actionCall });
  h.sale.addProduct(h.handles.posValue.value!.products[0]!);
  await h.sale.submitSale(); // prepara a revisão
  await h.sale.submitSale(); // valida, e o servidor recusa
  return h;
}

describe("usePosSale: a recusa ao validar diz a saída", () => {
  it("encomenda acima do que a Produção propõe: o motivo e o que fazer", async () => {
    const h = await refusedSale({ code: "preorder_over_proposed", message: MESSAGE, recovery: RECOVERY });

    expect(vi.mocked(toast.error)).toHaveBeenCalledWith(`${MESSAGE} ${RECOVERY}`);
    expect(h.sale.result.value).toBeNull();
    expect(h.sale.cart.items).toHaveLength(1);
    h.handles.dispose();
  });

  it("recusa sem saída do servidor fica com o motivo, sem sobra", async () => {
    const h = await refusedSale({ code: "outra", message: MESSAGE });

    expect(vi.mocked(toast.error)).toHaveBeenCalledWith(MESSAGE);
    h.handles.dispose();
  });
});
