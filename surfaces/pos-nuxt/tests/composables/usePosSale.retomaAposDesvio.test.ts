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
const CPF = "52998224725";
const owner = { ref: "CUST-P", name: "Pablo Souza", phone: "", email: EMAIL, tax_id: CPF, matched_by: ["email"], is_current: false };
const ana = { ...owner, ref: "CUST-A", name: "Ana Prado", email: "", tax_id: "", is_current: true };
type Body = Record<string, any>;
let instances: ReturnType<typeof makeSale>[] = [];

/**
 * O servidor do balcão: o e-mail (ou o CPF) da nota é de Pablo; com Pablo na venda,
 * ou depois de unificar, a recusa some e o total é `linkedTotalQ`.
 */
function setup({ refusal = "receipt_identity_conflict", at = "close", linkedTotalQ = 500, field = "email", current = false } = {}) {
  const closes: Body[] = [];
  let merged = false;
  const actionCall = vi.fn(async (path: string, options?: { body?: Body }): Promise<any> => {
    const body = options?.body || {};
    if (path.includes("customer/merge")) {
      merged = true;
      return { customer: ana, merge: {} };
    }
    const linked = body.customer_ref === owner.ref || merged;
    const typed = field === "email" ? body.receipt_email?.trim().toLowerCase() === EMAIL : body.fiscal_tax_id === CPF;
    if (path.includes(`/sale/${at}/`) && !linked && typed) {
      const serverField = field === "email" ? "receipt_email" : "fiscal_tax_id";
      throw { status: 409, data: { error: refusal === "receipt_identity_conflict"
        ? { code: refusal, field: serverField, value: field === "email" ? EMAIL : CPF, customer_ref: body.customer_ref || "",
          client_request_id: body.client_request_id, candidates: [owner] }
        : { code: refusal, field: "customer_email", candidates: current ? [ana, owner] : [owner] } } };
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
  if (field === "email") Object.assign(h.sale.cart, { receiptEmail: EMAIL, receiptChannels: ["email"] });
  else Object.assign(h.sale.cart, { invoiceTaxId: CPF, wantsCpfOnInvoice: true });
  if (current) Object.assign(h.sale.cart, { customerRef: ana.ref, customerName: ana.name });
  return { ...h, closes };
}

beforeEach(() => {
  instances = [];
  vi.useFakeTimers();
  vi.mocked(toast.info).mockClear();
  dollarFetch.mockReset().mockImplementation(async (_url: string, options?: { body?: Body }) => {
    const found = options?.body?.ref === ana.ref ? ana : owner;
    return { customer: { ...found, is_current: undefined, fiscal_prefs: {}, saved_addresses: [] } };
  });
});
afterEach(() => {
  instances.forEach((h) => h.handles.dispose());
  vi.clearAllTimers();
  vi.useRealTimers();
});

describe("o Validar do operador sobrevive ao desvio do cliente", () => {
  it.each(["email", "tax_id"])("%s da nota é de um cadastro: confirmar o cliente fecha a venda sem segundo Validar", async (field) => {
    const h = setup({ field });
    await nextTick(); await h.sale.prepareCheckout(); await h.sale.submitSale();
    expect(h.sale.customerDecision.value?.kind).toBe("receipt_identity");
    expect(h.closes).toHaveLength(0);

    await h.sale.confirmCustomerDecision(owner.ref);

    expect(h.closes).toHaveLength(1);
    expect(h.closes[0]).toMatchObject(field === "email" ? { customer_ref: owner.ref, receipt_email: EMAIL } : { customer_ref: owner.ref, fiscal_tax_id: CPF });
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

  it("unificar os dois cadastros no Validar também retoma a venda", async () => {
    const h = setup({ refusal: "customer_conflict", current: true });
    await nextTick(); await h.sale.prepareCheckout(); await h.sale.submitSale();
    expect(h.sale.customerDecision.value?.current?.ref).toBe(ana.ref);

    await h.sale.mergeConflictCustomers();

    expect(h.closes).toHaveLength(1);
    expect(h.closes[0]).toMatchObject({ customer_ref: ana.ref });
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
  });

  it("o cadastro atendido não carregou: a venda não fecha e o operador vê a falha", async () => {
    const h = setup({ refusal: "customer_conflict" });
    await nextTick(); await h.sale.prepareCheckout(); await h.sale.submitSale();
    dollarFetch.mockReset().mockRejectedValue(new Error("offline"));

    await h.sale.confirmCustomerDecision();

    expect(h.closes).toHaveLength(0);
    expect(h.sale.result.value).toBeNull();
    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("Não deu para buscar o cadastro do cliente."));
  });
});
