// O CUPOM NO BALCÃO: o mesmo da loja, com as mesmas regras; quem confere é a revisão.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

let storageValues: Map<string, string>;
beforeEach(() => {
  vi.useFakeTimers();
  storageValues = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storageValues.get(key) ?? null,
    setItem: (key: string, value: string) => storageValues.set(key, value),
    removeItem: (key: string) => storageValues.delete(key),
  });
  vi.mocked(toast.info).mockClear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function freeCartProjection() {
  return makeProjection({
    checkout: {
      intent_version: 1,
      capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
    } as ReturnType<typeof makeProjection>["checkout"],
  });
}

type Deferred = { body: Record<string, unknown>; resolve: (value: unknown) => void; reject: (error: unknown) => void };

/** Cada revisão fica pendurada até o teste responder; o fechamento responde na hora. */
function controlledServer() {
  const reviews: Deferred[] = [];
  const closes: Array<Record<string, unknown>> = [];
  const actionCall = vi.fn().mockImplementation((path: string, options?: { body?: Record<string, unknown> }) => {
    if (String(path).includes("/sale/review/")) {
      return new Promise((resolve, reject) => reviews.push({ body: options?.body ?? {}, resolve, reject }));
    }
    if (String(path).includes("/sale/close/")) {
      closes.push(options?.body ?? {});
      return Promise.resolve({ ok: true, order_ref: `PED-${closes.length}` });
    }
    return Promise.resolve({});
  });
  return { actionCall, reviews, closes };
}

const totalOf = (q: number) => ({ review: { total_q: q, total_display: `R$ ${(q / 100).toFixed(2).replace(".", ",")}` } });

/** Dois pães (R$ 10,00), checkout aberto com a primeira revisão respondida. */
async function openCheckout() {
  const server = controlledServer();
  const h = makeSale({ projection: freeCartProjection(), actionCall: server.actionCall });
  const pao = h.handles.posValue.value!.products[0]!;
  h.sale.addProduct(pao);
  h.sale.addProduct(pao);
  const opening = h.sale.submitSale(); // abre o checkout e pede a revisão
  await vi.advanceTimersByTimeAsync(0);
  server.reviews[0]!.resolve(totalOf(1000));
  await opening;
  await vi.advanceTimersByTimeAsync(0);
  expect(h.sale.totalStatus.value).toBe("confirmed");
  return { h, server };
}

describe("usePosSale: o cupom no balcão", () => {
  it("o cupom vai na revisão; recusado, o motivo fica, o cupom sai e o total volta sem ele", async () => {
    const { h, server } = await openCheckout();
    expect(typeof h.sale.applyCoupon, "o PDV não tem como aplicar cupom").toBe("function");

    h.sale.applyCoupon(" natal10 ");
    await nextTick();
    await vi.advanceTimersByTimeAsync(450);
    expect(server.reviews).toHaveLength(2);
    expect(server.reviews[1]!.body.coupon_code).toBe("NATAL10");

    const recusa = "O cupom NATAL10 está fora da validade.";
    const saida = "Confira o código com o cliente ou tire o cupom para seguir.";
    server.reviews[1]!.reject({
      status: 400,
      data: { detail: recusa, error: { code: "coupon_expired", field: "coupon_code", message: recusa, recovery: saida } },
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(h.sale.couponRefusal.value).toBe(`${recusa} ${saida}`);
    expect(h.sale.cart.couponCode).toBe("");

    // A venda não fica presa: a revisão sem o cupom já saiu, e o total volta.
    await vi.advanceTimersByTimeAsync(450);
    expect(server.reviews).toHaveLength(3);
    expect(server.reviews[2]!.body).not.toHaveProperty("coupon_code");
    server.reviews[2]!.resolve(totalOf(1000));
    await vi.advanceTimersByTimeAsync(0);
    expect(h.sale.totalStatus.value).toBe("confirmed");
    expect(h.sale.reviewFailed.value).toBe(false);
    expect(h.sale.couponRefusal.value).toBe(`${recusa} ${saida}`);
    h.handles.dispose();
  });

  it("outra recusa da revisão segue o caminho de sempre, com o cupom na venda", async () => {
    const { h, server } = await openCheckout();
    expect(typeof h.sale.applyCoupon, "o PDV não tem como aplicar cupom").toBe("function");

    h.sale.applyCoupon("NATAL10");
    await nextTick();
    await vi.advanceTimersByTimeAsync(450);
    server.reviews[1]!.reject({ status: 503, data: { detail: "O servidor está ocupado. Tente em instantes." } });
    await vi.advanceTimersByTimeAsync(0);
    expect(h.sale.couponRefusal.value).toBe("");
    expect(h.sale.cart.couponCode).toBe("NATAL10");
    expect(h.sale.reviewFailed.value).toBe(true);
    h.handles.dispose();
  });

  it("o cupom vence entre a revisão e o Validar: o fechamento recusa, o motivo e a saída ficam, o cupom sai", async () => {
    const { h, server } = await openCheckout();
    expect(typeof h.sale.applyCoupon, "o PDV não tem como aplicar cupom").toBe("function");
    h.sale.applyCoupon("NATAL10");
    await nextTick();
    await vi.advanceTimersByTimeAsync(450);
    server.reviews[1]!.resolve(totalOf(900));
    await vi.advanceTimersByTimeAsync(0);
    const recusa = "O cupom NATAL10 está fora da validade.";
    const saida = "Confira o código com o cliente ou tire o cupom para seguir.";
    const serve = server.actionCall.getMockImplementation()!;
    server.actionCall.mockImplementation((path: string, options?: { body?: Record<string, unknown> }) =>
      String(path).includes("/sale/close/")
        ? Promise.reject({
            status: 422,
            data: { detail: recusa, error: { code: "coupon_expired", field: "coupon_code", message: recusa, recovery: saida } },
          })
        : serve(path, options));
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(0);
    expect(h.sale.couponRefusal.value).toBe(`${recusa} ${saida}`);
    expect(h.sale.cart.couponCode).toBe("");
    // A revisão sem o cupom sai: o total volta e a venda segue.
    await vi.advanceTimersByTimeAsync(450);
    expect(server.reviews.at(-1)!.body).not.toHaveProperty("coupon_code");
    h.handles.dispose();
  });
});
