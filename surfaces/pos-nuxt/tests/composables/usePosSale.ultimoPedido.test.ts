// "Último pedido" do cliente (DEV-2026-1945): o que entra, o que pergunta, o que ficou de fora, e a resposta atrasada.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import type { POSProductProjection } from "~/types/pos";
import { makeProjection, makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

const product = (sku: string, name: string, extra: Partial<POSProductProjection> = {}) => ({
  sku, name, price_q: 1000, price_display: "R$ 10,00", collection_ref: "", collection_color: "", collection_icon: "", image_url: "", ...extra,
}) as POSProductProjection;
const CHOICES = [{ ref: "adicionais", label: "Adicionais", min: 0, max: 1, options: [{ ref: "ovo", label: "Ovo", price_q: 400, available: true }] }];
const PAO = product("PAO", "Pão");
const CROQUE = product("CROQUE", "Croque Monsieur", { option_groups: CHOICES });
const OMELETE = product("OMELETE", "Omelete", { option_groups: CHOICES });
const QUEIJO = product("QUEIJO", "Queijo", { sold_by_weight: true });
const PRESUNTO = product("PRESUNTO", "Presunto", { sold_by_weight: true });

let h: ReturnType<typeof makeSale>;

/** A comanda aberta de um cliente que levou `lines` da última vez. */
function customerWhoTook(lines: Array<[sku: string, name: string, qty: number]>, actionCall?: ReturnType<typeof vi.fn>) {
  h = makeSale({
    actionCall,
    projection: makeProjection({
      products: [PAO, CROQUE, OMELETE, QUEIJO, PRESUNTO],
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
    }),
  });
  Object.assign(h.sale.cart, { tabRef: "M1", tabDisplay: "M1", tabSessionKey: "sess-1", customerRef: "CUST-A", customerName: "Ana" });
  h.sale.customerLookup.value = {
    ref: "CUST-A", name: "Ana", memory: { last_order_items: lines.map(([sku, name, qty]) => ({ sku, name, qty, unit_price_q: 1000 })) },
  } as unknown as NonNullable<typeof h.sale.customerLookup.value>;
  return h.sale;
}
type Sale = ReturnType<typeof makeSale>["sale"];
type Asked = POSProductProjection;
const WEIGHED = { entry: "weight", weight_g: 300 } as Parameters<Sale["addWeighedProduct"]>[1];
const settled = async () => { await nextTick(); await nextTick(); await nextTick(); };
/** Responde com o que o diálogo tem na mão: a pergunta que ele recebeu. */
const confirm = (sale: Sale, asked: Asked) => (asked.sold_by_weight ? sale.addWeighedProduct(asked, WEIGHED) : sale.addOptionsProduct(asked, []));
const cancel = (sale: Sale, asked: Asked) => { expect(typeof sale.cancelProductQuestion).toBe("function"); sale.cancelProductQuestion(asked); };
const open = (sale: Sale) => (sale.optionsPrompt.value ?? sale.weighedPrompt.value)!;
const lines = () => h.sale.cart.items.map((item) => [item.sku, item.qty]);

beforeEach(() => { vi.mocked(toast.info).mockClear(); });
afterEach(() => h.handles.dispose());

describe("usePosSale: repetir o último pedido", () => {
  it("cada item que pergunta tem a sua vez, e todos entram", async () => {
    const sale = customerWhoTook([["PAO", "Pão", 2], ["CROQUE", "Croque Monsieur", 1], ["QUEIJO", "Queijo", 1], ["OMELETE", "Omelete", 1]]);
    sale.repeatCustomerLastOrder();
    expect(lines()).toEqual([["PAO", 2]]);
    for (const [options, weighed] of [["CROQUE", undefined], [undefined, "QUEIJO"], ["OMELETE", undefined]]) {
      expect([sale.optionsPrompt.value?.sku, sale.weighedPrompt.value?.sku]).toEqual([options, weighed]);
      confirm(sale, open(sale));
      await settled();
    }
    expect(lines()).toEqual([["PAO", 2], ["CROQUE", 1], ["QUEIJO", 0.3], ["OMELETE", 1]]);
    expect(open(sale)).toBeNull();
  });

  it("cancelar um não cancela os seguintes, e o mesmo produto duas vezes pergunta duas vezes", async () => {
    const sale = customerWhoTook([["CROQUE", "Croque com ovo", 1], ["CROQUE", "Croque Monsieur", 1]]);
    sale.repeatCustomerLastOrder();
    cancel(sale, open(sale));
    await settled();
    confirm(sale, open(sale));
    await settled();
    expect([lines(), open(sale)]).toEqual([[["CROQUE", 1]], null]);
  });

  it("o que não está mais à venda é dito pelo nome, e três do mesmo com escolhas dizem quantos eram", () => {
    const sale = customerWhoTook([["PAO", "Pão", 1], ["BRIOCHE", "Brioche de Natal", 1], ["TARTE", "Tarte de figo", 2], ["CROQUE", "Croque Monsieur", 3]]);
    sale.repeatCustomerLastOrder();
    expect(lines()).toEqual([["PAO", 1]]);
    expect(vi.mocked(toast.info).mock.calls.map(([title]) => title)).toEqual(["Não entrou na comanda: Brioche de Natal, Tarte de figo", "Confira a quantidade: Croque Monsieur (eram 3)"]);
  });

  it("no assistente da encomenda nada entra ainda, e a tela diz", () => {
    const sale = customerWhoTook([["PAO", "Pão", 1]]);
    sale.setSalesMode("order");
    sale.repeatCustomerLastOrder();
    expect(lines()).toEqual([]);
    expect(String(vi.mocked(toast.info).mock.calls.at(-1)?.[0])).toContain("Monte a encomenda");
  });
});

/** O servidor do teste: abre a M2, e o cadastro só responde quando o teste manda. */
function server() {
  const answers: Array<(value: unknown) => void> = [];
  const actionCall = vi.fn((path: string) => (path.includes("/customer/resolve/")
    ? new Promise((yes) => { answers.push(yes); })
    : Promise.resolve(makeTabPayload({ session_key: "sess-2", tab_session_key: "sess-2", tab_ref: "M2", tab_display: "M2" }))));
  return { actionCall: actionCall as never, answer: (index: number, ref: string, name: string) => answers[index]!({ customer: { ref, name, memory: { last_order_items: [] } } }) };
}

// Toda pergunta tem dono: a resposta só vale se a pergunta aberta agora for exatamente aquela.
describe("usePosSale: a resposta atrasada não entra onde não foi pedida", () => {
  const SAME_SALE = "abriu outro item do mesmo tipo";
  const LEAVING: Record<string, (sale: Sale, other: Asked) => unknown> = {
    "trocou de comanda": async (sale) => { for (let tap = 0; tap < 2 && sale.cart.tabRef !== "M2"; tap += 1) await sale.openTab("M2", { drawerChecked: true }); }, // o 1º toque avisa do que falta salvar
    "removeu o cliente": (sale) => sale.clearCustomer(),
    [SAME_SALE]: (sale, other) => sale.addProduct(other),
    "a comanda fechou": (sale) => sale.clearCurrentTab(),
    "voltou ao quadro": (sale) => sale.goToTabs(),
  };
  const ITEMS = { escolhas: [CROQUE, OMELETE, QUEIJO], peso: [QUEIJO, PRESUNTO, CROQUE] } as const;

  async function lateAnswer({ kind, event, session, when, answer, next }: { kind: keyof typeof ITEMS; event: string; session: string; when: string; answer: string; next: "outro" | "o mesmo" }) {
    const [first, other, queued] = ITEMS[kind];
    const sameSale = event === SAME_SALE;
    const sale = customerWhoTook((sameSale ? [first] : [first, queued]).map((item) => [item.sku, item.name, 1]), server().actionCall);
    sale.cart.tabSessionKey = session;
    sale.showTabs.value = false;
    sale.repeatCustomerLastOrder();
    const old = open(sale);
    await settled();
    await LEAVING[event]!(sale, other);
    await settled();
    const late = async () => {
      const before = open(sale);
      (answer === "confirmar" ? confirm : cancel)(sale, old);
      await settled();
      expect([lines(), open(sale)]).toEqual([[], before]);
    };
    expect(open(sale)?.sku).toBe(sameSale ? other.sku : undefined);
    if (when === "antes") await late();
    sale.addProduct(next === "outro" ? other : first);
    const current = open(sale);
    if (when === "depois") await late();
    // A pergunta certa continua aberta e lança uma vez só; a fila da venda que ficou não volta.
    expect(open(sale)).toBe(current);
    for (let tap = 0; tap < 2; tap += 1) confirm(sale, current);
    await settled();
    expect([lines(), open(sale)]).toEqual([[[current.sku, current.sold_by_weight ? 0.3 : 1]], null]);
  }
  const CASES = (["escolhas", "peso"] as const).flatMap((kind) => Object.keys(LEAVING).flatMap((event) => ["sess-1", ""].flatMap((session) => ["antes", "depois"].flatMap((when) =>
    ["confirmar", "cancelar"].flatMap((answer) => (["outro", "o mesmo"] as const).map((next) => ({ kind, event, session, when, answer, next })))))));
  it.each(CASES)("$kind, comanda $session, $event: $answer a antiga, $when de abrir $next", lateAnswer);
  // Os cenários do revisor, com os nomes dele.
  it("resposta velha", () => lateAnswer({ kind: "escolhas", event: "trocou de comanda", session: "sess-1", when: "depois", answer: "confirmar", next: "outro" }));
  it("peso antigo com outro produto aberto", () => lateAnswer({ kind: "peso", event: "removeu o cliente", session: "sess-1", when: "depois", answer: "confirmar", next: "outro" }));

  const typed = (sale: Sale, name: string, customerRef = "") => Object.assign(sale.cart, { customerRef, customerName: name, customerPhone: "", customerTaxId: "", customerEmail: "" });
  it.each(Object.keys(LEAVING).flatMap((event) => ["antes", "depois"].map((when) => ({ event, when }))))("cadastro, $event: a resposta da Ana chega $when de salvar a Bia", async ({ event, when }) => {
    const { actionCall, answer } = server();
    const sale = customerWhoTook([], actionCall);
    sale.showTabs.value = false;
    typed(sale, "Ana");
    const savingAna = sale.resolveCustomer();
    await settled();
    const late = async () => {
      answer(0, "A", "Ana");
      expect([await savingAna, sale.cart.customerRef]).toEqual([false, ""]);
    };
    // No cadastro, "outro do mesmo tipo" é digitar a Bia por cima da Ana.
    await (event === SAME_SALE ? typed(sale, "Bia") : LEAVING[event]!(sale, PAO));
    await settled();
    if (when === "antes") await late();
    typed(sale, "Bia");
    const savingBia = sale.resolveCustomer();
    if (when === "depois") await late();
    answer(1, "B", "Bia");
    expect([await savingBia, sale.cart.customerRef]).toEqual([true, "B"]);
  });

  it("resposta do cadastro de A depois de abrir B", async () => {
    const { actionCall, answer } = server();
    const sale = customerWhoTook([], actionCall);
    typed(sale, "Ana", "A");
    const saving = sale.resolveCustomer();
    typed(sale, "Bia", "B").tabSessionKey = "sess-2";
    answer(0, "A", "Ana");
    expect([await saving, sale.cart.customerRef]).toEqual([false, "B"]);
  });
});
