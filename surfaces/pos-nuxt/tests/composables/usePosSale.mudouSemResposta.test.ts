import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { nextTick } from "vue";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

beforeEach(() => {
  const values = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
  vi.mocked(toast.warning).mockClear();
});
afterEach(() => vi.unstubAllGlobals());

/** Uma venda de 2 pães no Pix enviada: sem resposta, ou (`tardia`) com a resposta ainda a caminho. */
async function semResposta({ tardia = false, method = "pix", offline = false } = {}) {
  let answer: "lost" | "ok" = "lost";
  let release: (value: unknown) => void = () => {};
  let fail: (error: Error) => void = () => {};
  const bodies: Record<string, unknown>[] = [];
  const actionCall = vi.fn().mockImplementation(async (path: string, options?: { body: Record<string, unknown> }) => {
    if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
    if (String(path).includes("/sale/close/")) {
      bodies.push(options!.body);
      if (tardia) return new Promise((resolve, reject) => { release = resolve; fail = reject; });
      if (answer === "lost") throw new Error("network disconnected");
      return { ok: true, order_ref: "PED-77", payment: null };
    }
    return {};
  });
  const h = makeSale({
    projection: makeProjection({
      offline_sale_enabled: offline,
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
    }),
    actionCall,
  });
  const pao = h.handles.posValue.value!.products[0]!;
  h.sale.addProduct(pao);
  h.sale.addProduct(pao);
  await h.sale.submitSale();
  h.sale.addTender(method);
  const closing = h.sale.submitSale();
  if (tardia) await vi.waitFor(() => expect(bodies).toHaveLength(1));
  else {
    await closing;
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
  }
  return {
    h, pao, bodies, closing,
    chega: () => { answer = "ok"; release({ ok: true, order_ref: "PED-77", payment: null }); },
    cai: () => fail(new Error("network disconnected")),
  };
}

describe("a tela mudou enquanto a venda estava sem resposta (DEV-2026-1744)", () => {
  it("o resultado é o da venda enviada, com o pagamento e os itens dela, e a tela diz que a mudança não entrou", async () => {
    const { h, pao, bodies, chega } = await semResposta();
    h.sale.cart.paymentTenders.splice(0);
    h.sale.addTender("cash");
    h.sale.addProduct(pao);

    chega();
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");

    expect(bodies[1]).toEqual(bodies[0]);
    const receipt = h.sale.result.value?.receipt;
    expect(receipt?.payments.map((line) => line.method)).toEqual(["pix"]);
    expect(receipt?.items.map((line) => line.qty)).toEqual([2]);
    expect(h.sale.cart.items).toHaveLength(0);
    expect(vi.mocked(toast.warning)).toHaveBeenCalledWith(expect.stringContaining("como foi enviada"), expect.anything());
    h.handles.dispose();
  });

  it("a resposta que só demorou também confirma a venda enviada, e não a tela", async () => {
    const { h, pao, closing, chega } = await semResposta({ tardia: true });
    h.sale.cart.paymentTenders.splice(0);
    h.sale.addTender("cash");
    h.sale.addProduct(pao);
    chega();
    await closing;
    const receipt = h.sale.result.value?.receipt;
    expect(receipt?.payments.map((line) => line.method)).toEqual(["pix"]);
    expect(receipt?.items.map((line) => line.qty)).toEqual([2]);
    expect(vi.mocked(toast.warning)).toHaveBeenCalledTimes(1);
    h.handles.dispose();
  });

  it("a queda no meio guarda na fila a venda enviada, com a mesma chave", async () => {
    const { h, pao, bodies, closing, cai } = await semResposta({ tardia: true, method: "cash", offline: true });
    h.sale.addProduct(pao);
    cai();
    await closing;
    expect(h.sale.result.value?.offline?.id).toBe(bodies[0]!.client_request_id);
    expect(h.sale.result.value?.receipt.items.map((line) => line.qty)).toEqual([2]);
    h.handles.dispose();
  });

  it("a tela que mudou e voltou ao que era também sobe o resultado", async () => {
    const { h, chega } = await semResposta();
    h.sale.cart.fulfillmentType = "delivery";
    await nextTick();
    h.sale.cart.fulfillmentType = "pickup";
    await nextTick();
    expect(h.sale.review.value).toBeNull();
    chega();
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");
    expect(h.sale.result.value?.orderRef).toBe("PED-77");
    h.handles.dispose();
  });

  it("sem mudança nenhuma, o resultado sobe sem aviso", async () => {
    const { h, chega } = await semResposta();
    chega();
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");
    expect(h.sale.result.value?.orderRef).toBe("PED-77");
    expect(vi.mocked(toast.warning)).not.toHaveBeenCalled();
    h.handles.dispose();
  });
});
