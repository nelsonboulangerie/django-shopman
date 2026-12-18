// #5504: o fechamento volta 409 com a venda criada e o pagamento sem registro. A tela
// guarda o que o servidor disse (pedido e frase) e o aviso o repete, também depois de
// recarregar; a conferência que volta com a venda criada não vira "não confirmou".
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
afterEach(() => vi.unstubAllGlobals());
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

let storageValues: Map<string, string>;
beforeEach(() => {
  storageValues = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storageValues.get(key) ?? null,
    setItem: (key: string, value: string) => storageValues.set(key, value),
    removeItem: (key: string) => storageValues.delete(key),
  });
});

function committedRefusal(code: string, message: string, recovery: string) {
  return {
    status: 409,
    data: {
      detail: message,
      error: { code, order_created: true, order_ref: "PDV-261217-Z38", field: "payment", focus: "payment", message, recovery },
    },
  };
}

const CONTEXT_MISSING = committedRefusal(
  "sale_settlement_context_missing",
  "Venda PDV-261217-Z38 criada; o registro do pagamento ainda precisa ser conferido.",
  "Mantenha esta tentativa. Não refaça a venda; confira o pedido e o turno original no gestor.",
);
const STILL_RESOLVING = committedRefusal(
  "sale_payment_outcome_unknown",
  "Venda PDV-261217-Z38 criada; o Pix está sendo gerado agora.",
  "Espere alguns segundos e consulte de novo. Não refaça a venda.",
);

function saleAnswering(answers: { close: unknown }) {
  const actionCall = vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes("/sale/review/")) {
      return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
    }
    if (String(path).includes("/sale/close/")) throw answers.close;
    return {};
  });
  const h = makeSale({
    projection: makeProjection({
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
  return h;
}

describe("usePosSale: a venda criada sem o pagamento registrado", () => {
  it("o aviso diz o pedido e a frase do servidor, sem Conferir agora, e sobrevive a recarregar", async () => {
    const h = saleAnswering({ close: CONTEXT_MISSING });
    await h.sale.submitSale(); // prepara
    await h.sale.submitSale(); // valida: 409 com a venda criada

    const notice = h.sale.closeGuardNotice.value;
    expect(notice?.situation).toBe("order_created");
    expect(notice?.title).toBe("Venda PDV-261217-Z38 criada sem o pagamento registrado");
    expect(notice?.body).toBe("Venda PDV-261217-Z38 criada; o registro do pagamento ainda precisa ser conferido. "
      + "Mantenha esta tentativa. Não refaça a venda; confira o pedido e o turno original no gestor.");
    expect(notice?.canRecheck).toBe(false);
    expect(notice?.link?.href).toBe("http://127.0.0.1:3004/PDV-261217-Z38");

    const reloaded = saleAnswering({ close: CONTEXT_MISSING });
    await reloaded.sale.restoreUncertainClose();
    expect(reloaded.sale.closeGuardNotice.value?.title).toBe("Venda PDV-261217-Z38 criada sem o pagamento registrado");
    expect(reloaded.sale.closeGuardNotice.value?.canRecheck).toBe(false);
    h.handles.dispose();
    reloaded.handles.dispose();
  });

  it("o navegador que não guarda o fato diz isto no aviso, com o pedido para anotar", async () => {
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => storageValues.get(key) ?? null,
      setItem: (key: string, value: string) => {
        if (value.includes("committed_sale")) throw new Error("QuotaExceededError");
        storageValues.set(key, value);
      },
      removeItem: (key: string) => storageValues.delete(key),
    });
    const h = saleAnswering({ close: CONTEXT_MISSING });
    await h.sale.submitSale();
    await h.sale.submitSale();

    const notice = h.sale.closeGuardNotice.value;
    expect(notice?.situation).toBe("order_created");
    expect(notice?.canRecheck).toBe(false);
    expect(notice?.body).toContain("Este navegador não guardou este aviso: anote o pedido PDV-261217-Z38 antes de recarregar a página.");
    h.handles.dispose();
  });

  it("a conferência que volta com a venda criada diz o pedido, e não 'não confirmou o pedido'", async () => {
    const answers = { close: STILL_RESOLVING as unknown };
    const h = saleAnswering(answers);
    await h.sale.submitSale();
    await h.sale.submitSale();
    // A cobrança em consulta muda sozinha: o servidor manda consultar de novo.
    expect(h.sale.closeGuardNotice.value?.canRecheck).toBe(true);

    answers.close = CONTEXT_MISSING;
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("unknown");

    const notice = h.sale.closeGuardNotice.value;
    expect(notice?.situation).toBe("order_created");
    expect(notice?.body).toContain("Não refaça a venda; confira o pedido e o turno original no gestor.");
    expect(notice?.canRecheck).toBe(false);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    h.handles.dispose();
  });
});
