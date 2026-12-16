// O link da encomenda que não nasceu: o aviso diz "link", com as saídas no nome certo.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { toast } from "vue-sonner";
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

const LINK_NOT_CREATED = {
  status: 409,
  data: {
    detail: "O link de pagamento da venda PED-LINK não foi gerado. Nada foi cobrado.",
    error: {
      code: "sale_charge_not_created", order_created: true, order_ref: "PED-LINK", focus: "payment",
      message: "O link de pagamento da venda PED-LINK não foi gerado. Nada foi cobrado.",
      recovery: "Gere o link de novo ou cancele a encomenda. Não refaça a venda.",
    },
  },
};

function linkSale() {
  const actionCall = vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes("/sale/review/")) {
      return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
    }
    if (String(path).includes("/sale/close/")) throw LINK_NOT_CREATED;
    return { ok: true, order_ref: "PED-LINK" };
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
  h.sale.cart.paymentTenders = [{ method: "link", amount_q: 1000, collection: "terminal" }];
  return h;
}

async function closeWithoutLink(h: ReturnType<typeof linkSale>) {
  await h.sale.submitSale(); // abre o pagamento
  await h.sale.submitSale(); // revisa
  await h.sale.submitSale(); // valida
}

describe("usePosSale — o link de pagamento que não foi gerado", () => {
  it("o aviso diz link, não Pix, e as saídas são gerar o link de novo e cancelar a encomenda", async () => {
    const h = linkSale();
    await closeWithoutLink(h);

    const notice = h.sale.closeGuardNotice.value;
    expect(notice?.title).toBe("O link de pagamento não foi gerado");
    expect(notice?.body).toBe("A encomenda PED-LINK está registrada e nada foi cobrado. Gere o link de novo ou cancele a encomenda.");
    expect(notice?.exits?.regenerate).toBe("Gerar o link de novo");
    expect(notice?.exits?.release).toBe("Cancelar encomenda");
    expect(notice?.exits?.icon).toBe("i-lucide-link");
    // Recarregar a página não troca o link pelo Pix.
    const reloaded = linkSale();
    reloaded.sale.restoreUncertainClose();
    expect(reloaded.sale.closeGuardNotice.value?.title).toBe("O link de pagamento não foi gerado");
    h.handles.dispose();
    reloaded.handles.dispose();
  });

  it("cancelar a encomenda tira o link da comanda e diz que a encomenda foi cancelada", async () => {
    const h = linkSale();
    await closeWithoutLink(h);

    expect(await h.sale.payAnotherWay()).toBe(true);

    expect(h.handles.actionCall.mock.calls.some((call) => String(call[0]).includes("/pos/orders/PED-LINK/pay-another-way/"))).toBe(true);
    expect(h.sale.cart.paymentTenders.some((tender) => tender.method === "link")).toBe(false);
    expect(vi.mocked(toast.info).mock.calls.at(-1)?.[0]).toBe("Encomenda PED-LINK cancelada, nada foi cobrado.");
    h.handles.dispose();
  });
});
