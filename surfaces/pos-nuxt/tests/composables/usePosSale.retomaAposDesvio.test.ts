// DEV-2026-1482. O dono validou a venda com a nota por e-mail; o e-mail era de um
// cadastro, ele confirmou o cliente e teve de apertar Validar DE NOVO. O Validar já
// era a decisão: resolvido o desvio, a venda segue sozinha. Só para se o cadastro
// mudou o total, e aí a tela diz o total novo.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";
import { makeProjection, makeSale } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));
const { dollarFetch } = vi.hoisted(() => ({ dollarFetch: vi.fn() }));
mockNuxtImport("$fetch", () => dollarFetch);

const EMAIL = "pablo@example.org";
const owner = { ref: "CUST-P", name: "Pablo Souza", phone: "", email: EMAIL, tax_id: "", matched_by: ["email"], is_current: false };
type Body = Record<string, any>;
let instances: ReturnType<typeof makeSale>[] = [];

/** O servidor do balcão: o e-mail da nota é de Pablo; com Pablo na venda, o total é `linkedTotalQ`. */
function setup({ refusal = "receipt_identity_conflict", at = "close", linkedTotalQ = 500 } = {}) {
  const closes: Body[] = [];
  const actionCall = vi.fn(async (path: string, options?: { body?: Body }): Promise<any> => {
    const body = options?.body || {};
    const linked = body.customer_ref === owner.ref;
    if (path.includes(`/sale/${at}/`) && !linked && body.receipt_email?.trim().toLowerCase() === EMAIL) {
      throw { status: 409, data: { error: refusal === "receipt_identity_conflict"
        ? { code: refusal, field: "receipt_email", value: EMAIL, customer_ref: body.customer_ref || "",
          client_request_id: body.client_request_id, candidates: [owner] }
        : { code: refusal, field: "customer_email", candidates: [owner] } } };
    }
    if (path.includes("/sale/close/")) {
      closes.push(body);
      return { ok: true, order_ref: "PED-1", payment: null };
    }
    const total = linked ? linkedTotalQ : 500;
    return { review: { total_q: total, subtotal_q: total, total_display: "" } };
  });
  const h = makeSale({ actionCall, projection: makeProjection({ checkout: {
    intent_version: 1, capabilities: { supports_fiscal_document: true, tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
  } as ReturnType<typeof makeProjection>["checkout"] }) });
  instances.push(h);
  h.sale.addProduct(h.handles.posValue.value!.products[0]!);
  Object.assign(h.sale.cart, { receiptEmail: EMAIL, receiptChannels: ["email"] });
  return { ...h, closes };
}

beforeEach(() => {
  instances = [];
  vi.useFakeTimers();
  vi.mocked(toast.info).mockClear();
  dollarFetch.mockReset().mockResolvedValue({ customer: { ...owner, fiscal_prefs: {}, saved_addresses: [] } });
});
afterEach(() => {
  instances.forEach((h) => h.handles.dispose());
  vi.clearAllTimers();
  vi.useRealTimers();
});

describe("o Validar do operador sobrevive ao desvio do cliente", () => {
  it("e-mail da nota é de um cadastro: confirmar o cliente fecha a venda sem segundo Validar", async () => {
    const h = setup();
    await nextTick(); await h.sale.prepareCheckout(); await h.sale.submitSale();
    expect(h.sale.customerDecision.value?.kind).toBe("receipt_identity");
    expect(h.closes).toHaveLength(0);

    await h.sale.confirmCustomerDecision(owner.ref);

    expect(h.closes).toHaveLength(1);
    expect(h.closes[0]).toMatchObject({ customer_ref: owner.ref, receipt_email: EMAIL });
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
  });

  it("o cadastro mudou o total: a venda para, diz o total novo e um Validar fecha", async () => {
    const h = setup({ linkedTotalQ: 450 });
    await nextTick(); await h.sale.prepareCheckout(); await h.sale.submitSale();
    await h.sale.confirmCustomerDecision(owner.ref);

    expect(h.closes).toHaveLength(0);
    expect(h.sale.result.value).toBeNull();
    expect(h.sale.review.value?.total_q).toBe(450);
    expect(toast.info).toHaveBeenCalledWith(expect.stringMatching(/^O total mudou para R\$\s4,50 com o cadastro\. Confira com o cliente e valide\.$/));

    await h.sale.submitSale();
    expect(h.closes).toHaveLength(1);
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
  });

  it("desvio no Cobrar, antes de qualquer Validar, não fecha a venda sozinho", async () => {
    const h = setup({ at: "review" });
    await nextTick(); await h.sale.prepareCheckout();
    expect(h.sale.customerDecision.value?.kind).toBe("receipt_identity");

    await h.sale.confirmCustomerDecision(owner.ref);

    expect(h.sale.cart.customerRef).toBe(owner.ref);
    expect(h.sale.review.value?.total_q).toBe(500);
    expect(h.closes).toHaveLength(0);
    expect(h.sale.result.value).toBeNull();
  });

  it("contato de outro cadastro no Validar: atender o cliente também retoma a venda", async () => {
    const h = setup({ refusal: "customer_conflict" });
    await nextTick(); await h.sale.prepareCheckout(); await h.sale.submitSale();
    expect(h.sale.customerDecision.value?.kind).toBe("existing_customer");

    await h.sale.confirmCustomerDecision();

    expect(h.closes).toHaveLength(1);
    expect(h.closes[0]).toMatchObject({ customer_ref: owner.ref });
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
  });
});
