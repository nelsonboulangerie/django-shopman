import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// O cadastro de quem já está na comanda se lê por `$fetch` (auto-import do Nuxt).
const { dollarFetch } = vi.hoisted(() => ({ dollarFetch: vi.fn() }));
mockNuxtImport("$fetch", () => dollarFetch);

// O que se conversa sobre o cliente é da comanda. O modal fecha com a gravação do cadastro
// no ar, e a Caixa abre a comanda do próximo da fila: a resposta, a pergunta de conflito e
// os padrões do cadastro novo da primeira não podem cair na segunda (nome, telefone e CPF
// da nota de outra pessoa).

const line = { line_id: "L1", sku: "PAO", name: "Pão", qty: 1, unit_price_q: 500, price_q: 500 };
const tabA = makeTabPayload({ tab_ref: "1015", tab_display: "1015", session_key: "sess-a", tab_session_key: "sess-a", items: [line] });
const tabB = makeTabPayload({ tab_ref: "1016", tab_display: "1016", session_key: "sess-b", tab_session_key: "sess-b", items: [line] });

const ANA = {
  ref: "CUST-ANA", name: "Ana Prado", phone: "+5543999990001", email: "", tax_id: "52998224725",
  fiscal_prefs: { cpf_na_nota: true }, is_birthday_today: false, group_discount_label: "", is_staff: false,
  default_address: null, saved_addresses: [], memory: {},
};
const refusal = Object.assign(new Error("conflito"), {
  status: 409,
  data: { error: { code: "customer_conflict", field: "customer_phone", message: "Este WhatsApp é de outro cadastro.",
    candidates: [{ ref: "CUST-BIA", name: "Bia", phone: ANA.phone }] } },
});

let h: ReturnType<typeof makeSale>;
let answer: { ok: (value: unknown) => void; fail: (error: unknown) => void };
let actionCall: ReturnType<typeof vi.fn>;
/** A chamada que fica presa até o teste soltar. */
let held = "";
const sent = (path: string) => actionCall.mock.calls.filter((call) => String(call[0]).includes(path));
const inFlight = (path: string) => vi.waitFor(() => expect(sent(path)).toHaveLength(1));

beforeEach(async () => {
  vi.clearAllMocks();
  held = "/customer/resolve/";
  dollarFetch.mockResolvedValue({ customer: null });
  actionCall = vi.fn().mockImplementation((path: string) => String(path).includes(held)
    ? new Promise((ok, fail) => { answer = { ok, fail }; })
    : Promise.resolve({ revision: "r1" }));
  h = makeSale({ actionCall });
  await h.sale.loadPreparedTab(tabA as never);
});
afterEach(() => h.handles.dispose());

/** Quem atende digita a Ana na 1015 e conclui; a resposta fica presa até o teste soltar. */
async function saveAna() {
  Object.assign(h.sale.cart, { customerName: "Ana Prado", customerPhone: ANA.phone });
  // Um objeto, e não a promessa: devolvida por função async, ela seria esperada aqui.
  const saving = h.sale.resolveCustomer();
  await inFlight("/customer/resolve/");
  return { saving };
}
function expectTabBUntouched() {
  const { cart } = h.sale;
  expect({ tab: cart.tabRef, ref: cart.customerRef, name: cart.customerName, phone: cart.customerPhone, cpf: cart.invoiceTaxId, onInvoice: cart.wantsCpfOnInvoice })
    .toEqual({ tab: "1016", ref: "", name: "", phone: "", cpf: "", onInvoice: false });
}

describe("usePosSale: a conversa sobre o cliente é da comanda", () => {
  it("na mesma comanda, o cadastro salvo entra nela", async () => {
    const { saving } = await saveAna();
    answer.ok({ customer: ANA, created: true });

    expect(await saving).toBe(true);
    expect(h.sale.cart.customerRef).toBe("CUST-ANA");
    expect(h.sale.cart.invoiceTaxId).toBe(ANA.tax_id);
  });

  it("abriu outra comanda com a gravação no ar: a outra segue sem cliente e a Caixa sabe onde concluir", async () => {
    const { saving } = await saveAna();
    await h.sale.loadPreparedTab(tabB as never);
    answer.ok({ customer: ANA, created: true });
    await saving;

    expectTabBUntouched();
    expect(toast.warning).toHaveBeenCalledWith(
      "O cadastro de Ana Prado foi salvo, mas não entrou na comanda",
      expect.objectContaining({ action: expect.objectContaining({ label: "Abrir a comanda 1015" }) }),
    );
  });

  it("abriu outra comanda e o cadastro foi recusado: a pergunta não aparece na outra", async () => {
    const { saving } = await saveAna();
    await h.sale.loadPreparedTab(tabB as never);
    answer.fail(refusal);
    await saving;

    expect(h.sale.customerDecision.value).toBeNull();
    expectTabBUntouched();
  });

  it("a pergunta aberta e os padrões do cadastro novo ficam na comanda de onde vieram", async () => {
    h.sale.applyCustomerPreference("cpf_na_nota", true);
    const { saving } = await saveAna();
    answer.fail(refusal);
    await saving;
    expect(h.sale.customerDecision.value?.other?.ref).toBe("CUST-BIA");

    await h.sale.loadPreparedTab(tabB as never);

    expect(h.sale.customerDecision.value, "a pergunta da 1015 apareceu na 1016").toBeNull();
    expect(h.sale.pendingCustomerPrefs.value).toEqual({});
  });

  it("abriu outra comanda enquanto o contato era liberado: o cliente da outra não é corrigido", async () => {
    held = "/contact/release/";
    h.sale.customerDecision.value = {
      kind: "inactive_owner", field: "phone", typed: ANA.phone, current: null,
      other: { ref: "CUST-OLD", name: "Cadastro antigo", value: ANA.phone },
    };
    const releasing = h.sale.releaseConflictContact();
    await inFlight("/contact/release/");
    await h.sale.loadPreparedTab({ ...tabB, customer_ref: "CUST-CAIO", customer_name: "Caio", customer_phone: "+5543999990002" } as never);
    answer.ok({});
    await releasing;

    expect(sent("/customer/resolve/")).toHaveLength(0);
  });
});
