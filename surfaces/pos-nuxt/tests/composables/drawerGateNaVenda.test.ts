// A venda leva no fechamento o fato da gaveta que a liberou (DEV-2026-1528): a linha `sale`
// do livro diz como a tela leu a gaveta, em vez de a auditoria deduzir do silêncio. O agente
// é simulado na fronteira (o `fetch` da loopback); o servidor, no `action.call`.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed } from "vue";

import type { POSCashDrawerProjection } from "~/types/pos";
import { useCounterAgent } from "~/composables/useCounterAgent";
import { useDrawerLock } from "~/composables/useDrawerLock";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

const AGENT: POSCashDrawerProjection = { adapter: "agent", can_kick: true, open_on_cash_sale: false, agent_url: "http://127.0.0.1:47811", token: "t" };
type Reading = "open" | "closed" | "timeout";

function stubAgent(reading: Reading) {
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (!url.endsWith("/drawer")) return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) });
    if (reading === "timeout") return Promise.reject(new DOMException("signal timed out", "TimeoutError"));
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ known: true, open: reading === "open", raw: "0x16" }) });
  }));
}

beforeEach(() => {
  const values = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
});
afterEach(() => vi.unstubAllGlobals());

type Gate = { lock: string; reading: string; cause: string; age_ms: number };
const balcaoLivre = () => makeProjection({
  cash_drawer: AGENT,
  checkout: { intent_version: 1, capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } } } as ReturnType<typeof makeProjection>["checkout"],
});
const factOf = (lock: object) => (lock as { gateFact?: () => Gate }).gateFact?.();

describe("o fato da gaveta que liberou a venda", () => {
  it("o fechamento da venda leva o fato ao servidor", async () => {
    stubAgent("closed");
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 500, total_display: "R$ 5,00" } };
      if (String(path).includes("/sale/close/")) return { ok: true, order_ref: "PED-1" };
      return {};
    });
    const h = makeSale({ projection: balcaoLivre(), actionCall });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await vi.waitFor(() => expect(h.sale.cart.items.length).toBe(1));
    await h.sale.submitSale();
    await h.sale.submitSale();
    const close = actionCall.mock.calls.find(([path]) => String(path).includes("/sale/close/"));
    const body = (close?.[1] as { body?: Record<string, unknown> } | undefined)?.body;
    expect(body?.drawer_gate).toMatchObject({ reading: "closed", cause: "read_closed" });
    h.handles.dispose();
  });

  it("resposta perdida e Conferir agora: a venda concluída consome o fato, e a seguinte sem liberação lê not_checked", async () => {
    stubAgent("closed");
    let answer: "lost" | "ok" = "lost";
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 500, total_display: "R$ 5,00" } };
      if (String(path).includes("/sale/close/")) {
        if (answer === "lost") throw new Error("network disconnected");
        return { ok: true, order_ref: "PED-2" };
      }
      return { revision: "r1" };
    });
    const h = makeSale({ projection: balcaoLivre(), actionCall });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await vi.waitFor(() => expect(h.sale.cart.items.length).toBe(1));
    await h.sale.submitSale();
    await h.sale.submitSale();
    const lost = actionCall.mock.calls.find(([path]) => String(path).includes("/sale/close/"));
    expect((lost?.[1] as { body?: Record<string, unknown> } | undefined)?.body?.drawer_gate).toMatchObject({ cause: "read_closed" });
    answer = "ok";
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");
    // A venda seguinte que começa sem passar pela trava (a comanda pronta) fecha com o que `withDrawerGate` lê aqui.
    const lock = (h.sale as { drawerLock?: { gateFact?: () => Gate } }).drawerLock;
    expect(lock?.gateFact?.()).toEqual({ lock: "unknown", reading: "unknown", cause: "not_checked", age_ms: 0 });
    h.handles.dispose();
  });

  it("resposta perdida e Conferir agora com OUTRO carrinho na tela: o pedido confirmado também consome o fato", async () => {
    stubAgent("closed");
    let answer: "lost" | "ok" = "lost";
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 500, total_display: "R$ 5,00" } };
      if (String(path).includes("/sale/close/")) {
        if (answer === "lost") throw new Error("network disconnected");
        return { ok: true, order_ref: "PED-3" };
      }
      return { revision: "r1" };
    });
    const h = makeSale({ projection: balcaoLivre(), actionCall });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await vi.waitFor(() => expect(h.sale.cart.items.length).toBe(1));
    await h.sale.submitSale();
    await h.sale.submitSale();
    answer = "ok";
    // O carrinho da tela já não é o da venda conferida (recarregou, ou outro começou).
    h.sale.cart.clientRequestId = "outro-carrinho";
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");
    const lock = (h.sale as { drawerLock?: { gateFact?: () => Gate } }).drawerLock;
    expect(lock?.gateFact?.()).toEqual({ lock: "unknown", reading: "unknown", cause: "not_checked", age_ms: 0 });
    h.handles.dispose();
  });

  it.each([
    ["lida fechada com a trava armada", "closed", "armed", { lock: "armed", reading: "closed", cause: "read_closed" }],
    ["sem resposta com a trava armada", "timeout", "armed", { lock: "armed", reading: "unknown", cause: "no_answer" }],
    ["trava desligada (agente desatualizado)", "timeout", "off", { lock: "off", reading: "unknown", cause: "agent_outdated" }],
  ] as const)("%s", async (_nome, reading, status, esperado) => {
    stubAgent(reading);
    const agent = useCounterAgent(computed(() => makeProjection({ cash_drawer: AGENT })));
    const lock = useDrawerLock({
      drawer: agent,
      actions: computed(() => []),
      action: { call: vi.fn().mockResolvedValue({ ok: true }) as <T = unknown>(...args: unknown[]) => Promise<T> },
      lockState: () => (status === "off" ? { status, cause: "agent_outdated" } : { status, cause: null }),
    });
    await lock.guard(vi.fn().mockResolvedValue(undefined));
    expect(factOf(lock)).toMatchObject(esperado);
    expect(factOf(lock)?.age_ms).toBeGreaterThanOrEqual(0);
  });

  it("sem leitura nesta tela (recarregou no meio da venda), o fato diz que não leu", () => {
    const lock = useDrawerLock({
      drawer: { readState: vi.fn() },
      actions: computed(() => []),
      action: { call: vi.fn() as <T = unknown>(...args: unknown[]) => Promise<T> },
      lockState: () => ({ status: "armed", cause: null }),
    });
    expect(factOf(lock)).toEqual({ lock: "armed", reading: "unknown", cause: "not_checked", age_ms: 0 });
  });
});
