// O PDV declara a fila dele ao servidor sozinho (DEV-2026-298, #3758): o fechamento do
// caixa feito em OUTRO dispositivo vê a venda guardada aqui.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import type { OfflineSale } from "~/presentation/offlineSales";
import { memoryOfflineSaleStore } from "~/utils/offlineSaleStore";

const { call, fact, stores } = vi.hoisted(() => ({ call: vi.fn(), fact: vi.fn(), stores: { next: null as unknown } }));
mockNuxtImport("usePosAction", () => () => ({ call }));
mockNuxtImport("reportClientError", () => fact);
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));
vi.mock("~/utils/offlineSaleStore", async (importOriginal) => {
  const real = await importOriginal<typeof import("~/utils/offlineSaleStore")>();
  return { ...real, openOfflineSaleStore: async () => stores.next };
});

const QUEUE = "/api/v1/backstage/pos/offline-queue/";
const sale = (id: string, status: OfflineSale["status"] = "pending"): OfflineSale => ({
  id, capturedAt: `2026-12-09T14:0${id.slice(-1)}:00-03:00`, pricesAt: "", body: { client_request_id: id },
  totalQ: 1250, itemCount: 1, paymentLabel: "Dinheiro", status, attempts: 0,
});
const reports = () => call.mock.calls.filter((args) => args[0] === QUEUE)
  .map((args) => (args[1] as { body: { revision: number; sales: Array<{ id: string }> } }).body);
const ids = () => reports().at(-1)?.sales.map((row) => row.id);

/** A fila mora no módulo (uma por aba): cada caso abre uma aba nova sobre `stores.next`. */
async function freshTab(...rows: OfflineSale[]) {
  stores.next = memoryOfflineSaleStore();
  for (const row of rows) await (stores.next as ReturnType<typeof memoryOfflineSaleStore>).put(row);
  vi.resetModules();
  return (await import("~/composables/usePosOfflineSales")).usePosOfflineSales();
}

beforeEach(() => {
  Object.defineProperty(globalThis.navigator, "onLine", { configurable: true, get: () => true });
  [call, fact, vi.mocked(toast.error)].forEach((mock) => mock.mockReset());
  call.mockImplementation(async (path: string) => {
    if (path === QUEUE) return { ok: true, stale: false };
    throw { status: 0 };
  });
});

describe("usePosOfflineSales: a fila declarada ao servidor", () => {
  it("fila vazia desde o começo não chama o servidor", async () => {
    await freshTab();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(reports()).toEqual([]);
  });

  it("manda ao carregar e depois de guardar, com a fila do disco (a de todas as abas)", async () => {
    const offline = await freshTab(sale("off-1"));
    await vi.waitFor(() => expect(ids()).toEqual(["off-1"]));
    const first = reports().at(-1)!;
    expect(first.sales[0]).toEqual({ id: "off-1", total_q: 1250, captured_at: "2026-12-09T14:01:00-03:00", status: "pending" });
    await (stores.next as ReturnType<typeof memoryOfflineSaleStore>).put(sale("off-2")); // outra aba guardou
    await offline.enqueue(sale("off-3"));
    await vi.waitFor(() => expect(ids()).toEqual(["off-1", "off-2", "off-3"]));
    expect(reports().at(-1)!.revision).toBeGreaterThan(first.revision);
  });

  it("stale: conta da revision devolvida, relê a fila e manda de novo", async () => {
    const futuro = Date.now() + 10_000_000_000;
    call.mockImplementationOnce(async () => ({ ok: true, stale: true, revision: futuro }));
    // Recusada: não há rodada de envio, então o reenvio só pode vir da resposta `stale`.
    await freshTab(sale("off-1", "conflict"));
    await vi.waitFor(() => expect(reports()).toHaveLength(2));
    const [recusado, reenvio] = reports();
    expect(recusado!.revision).toBeLessThan(futuro);
    expect(reenvio).toEqual({ revision: futuro + 1, sales: [expect.objectContaining({ id: "off-1" })] });
  });

  it("recusa do servidor: diz o que resolve e vira fato, uma vez por motivo", async () => {
    const refused = { status: 409, data: { detail: "Sem caixa.", error: { code: "station_required", recovery: "Vincule." } } };
    call.mockRejectedValue(refused);
    const offline = await freshTab(sale("off-1", "conflict"));
    await vi.waitFor(() => expect(fact).toHaveBeenCalledWith(refused, expect.objectContaining({ kind: "station_required" })));
    await offline.enqueue(sale("off-2"));
    await vi.waitFor(() => expect(reports()).toHaveLength(2));
    expect(vi.mocked(toast.error).mock.calls).toEqual([["Sem caixa. Vincule."]]);
  });
});
