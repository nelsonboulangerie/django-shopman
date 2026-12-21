import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { makeProjection, makeSale } from "./_posSaleHarness";

// DEV-2026-1488: a nota pedida em papel no fechamento chega à impressão UMA vez,
// em qualquer fechamento. Antes só a tela de resultado no estado `queued` puxava
// a DANFE: a nota que já voltava autorizada e o Pix confirmado com a tela fechada
// ficavam sem papel e sem aviso.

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
  fetchMock.mockReset();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const PIX = { method: "pix", status: "pending", amount_q: 1000, amount_display: "R$ 10,00", qr_code_base64: "abc", copy_paste: "000201", expires_at: "" };

type Scenario = {
  name: string;
  channels: string[];
  tender: "cash" | "card" | "pix";
  fiscal: string;
  /** O que acontece depois do fechamento. */
  after?: "pix_paid_on_screen" | "pix_paid_off_screen";
  due: string[];
};

const MATRIX: Scenario[] = [
  { name: "dinheiro, nota em papel, NFC-e na fila", channels: ["print"], tender: "cash", fiscal: "queued", due: ["PED-1"] },
  { name: "cartão, papel e e-mail, NFC-e já autorizada no fechamento", channels: ["print", "email"], tender: "card", fiscal: "authorized", due: ["PED-1"] },
  { name: "Pix confirmado com a tela aberta", channels: ["print"], tender: "pix", fiscal: "awaiting_payment", after: "pix_paid_on_screen", due: ["PED-1"] },
  { name: "Pix confirmado com a tela já fechada (Nova venda)", channels: ["print"], tender: "pix", fiscal: "awaiting_payment", after: "pix_paid_off_screen", due: ["PED-1"] },
  { name: "Pix ainda aberto: nada a imprimir ainda", channels: ["print"], tender: "pix", fiscal: "awaiting_payment", due: [] },
  { name: "só e-mail: papel nenhum", channels: ["email"], tender: "cash", fiscal: "queued", due: [] },
  { name: "NFC-e recusada: a tela diz a recusa, papel nenhum", channels: ["print"], tender: "cash", fiscal: "failed", due: [] },
  { name: "venda sem nota esperada", channels: ["print"], tender: "cash", fiscal: "not_expected", due: [] },
  { name: "encomenda: a nota sai na retirada", channels: ["print"], tender: "cash", fiscal: "awaiting_pickup", due: [] },
];

describe("usePosSale: o papel da nota devido, um caminho só para todo fechamento", () => {
  it.each(MATRIX)("$name", async ({ channels, tender, fiscal, after, due }) => {
    vi.useFakeTimers();
    fetchMock.mockResolvedValue({ is_paid: true });
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      if (String(path).includes("/sale/close/")) {
        return { ok: true, order_ref: "PED-1", fiscal_expected: fiscal !== "not_expected", fiscal_state: fiscal, payment: tender === "pix" ? PIX : null };
      }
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
    h.sale.cart.receiptChannels = channels;
    await h.sale.submitSale();
    h.sale.addTender(tender);
    if (tender === "cash") h.sale.tenderAdd(1000);
    await h.sale.submitSale();
    expect(h.sale.result.value?.orderRef).toBe("PED-1");

    if (after === "pix_paid_off_screen") h.sale.dismissResult();
    if (after) await vi.advanceTimersByTimeAsync(2600);
    // A promoção a `authorized` (a própria espera da DANFE) não pede o papel de novo.
    if (due.length) h.sale.markFiscalState("PED-1", "authorized");

    expect(h.sale.invoicePapersDue?.value ?? []).toEqual(due);
    h.handles.dispose();
  });
});
