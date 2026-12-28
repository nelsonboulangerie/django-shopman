import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

// A busca do cliente da comanda é por `$fetch` (auto-import do Nuxt).
const { dollarFetch } = vi.hoisted(() => ({ dollarFetch: vi.fn() }));
mockNuxtImport("$fetch", () => dollarFetch);

// A pergunta sobre o cliente é da comanda: "Este WhatsApp é de outro cadastro" da 1015 não
// pode aparecer na 1016, nem o CPF na nota pedido para quem ainda não tinha cadastro.

const line = { line_id: "L1", sku: "PAO", name: "Pão", qty: 1, unit_price_q: 500, price_q: 500 };
const tabA = makeTabPayload({ tab_ref: "1015", tab_display: "1015", session_key: "sess-a", tab_session_key: "sess-a", items: [line] });
const tabB = makeTabPayload({ tab_ref: "1016", tab_display: "1016", session_key: "sess-b", tab_session_key: "sess-b", items: [line], customer_ref: "CUST-CAIO", customer_name: "Caio" });
const QUESTION = {
  kind: "conflict", field: "phone", typed: "+5543999990001",
  current: { ref: "CUST-ANA", name: "Ana", value: "" }, other: { ref: "CUST-BIA", name: "Bia", value: "+5543999990001" },
} as never;

let h: ReturnType<typeof makeSale>;
let merged: (value: unknown) => void;

beforeEach(async () => {
  vi.clearAllMocks();
  dollarFetch.mockResolvedValue({ customer: null });
  const actionCall = vi.fn().mockImplementation((path: string) => String(path).includes("/customer/merge/")
    ? new Promise((resolve) => { merged = resolve; })
    : Promise.resolve({ revision: "r1" }));
  h = makeSale({ actionCall });
  await h.sale.loadPreparedTab(tabA as never);
});
afterEach(() => h.handles.dispose());

it("a pergunta aberta e o CPF na nota do cadastro novo não seguem para a comanda seguinte", async () => {
  h.sale.pendingCustomerPrefs.value = { cpf_na_nota: true };
  h.sale.customerDecision.value = QUESTION;

  await h.sale.loadPreparedTab(tabB as never);

  expect(h.sale.customerDecision.value, "a pergunta da 1015 apareceu na 1016").toBeNull();
  expect(h.sale.pendingCustomerPrefs.value).toEqual({});
});

it("a comanda relida continua com a pergunta aberta", async () => {
  h.sale.customerDecision.value = QUESTION;

  await h.sale.loadPreparedTab(tabA as never);

  expect(h.sale.customerDecision.value).not.toBeNull();
});

it.each([["na mesma comanda", tabA, true], ["com outra aberta no caminho", tabB, false]] as const)(
  "unificar cadastros %s: só a comanda da pergunta relê o cliente",
  async (_where, tab, reads) => {
    Object.assign(h.sale.cart, { customerRef: "CUST-ANA", customerName: "Ana" });
    h.sale.customerDecision.value = QUESTION;
    const merging = h.sale.mergeConflictCustomers();
    if (!reads) await h.sale.loadPreparedTab(tab as never);
    await vi.waitFor(() => expect(h.sale.lookupBusy.value).toBe(false));
    dollarFetch.mockClear();
    merged({ ok: true });
    await merging;

    const lookups = dollarFetch.mock.calls.filter(([path]) => String(path).includes("/customer/lookup/"));
    expect(lookups.length > 0).toBe(reads);
    expect(toast.success).toHaveBeenCalled();
  },
);
