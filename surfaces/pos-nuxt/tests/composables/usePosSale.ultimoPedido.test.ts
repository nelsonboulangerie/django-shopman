// "Último pedido" do cliente (DEV-2026-1945): o que entra, o que pergunta, o que ficou de fora, e a resposta atrasada.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, watch } from "vue";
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
  h.sale.showTabs.value = false;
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
    : path.includes("/sale/") ? Promise.resolve({ ok: true, order_ref: "PED-1", payment: null, review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } })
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
    "trocou de cliente": (sale) => sale.selectCustomerResult({ ref: "CUST-B", name: "Bia" } as Parameters<Sale["selectCustomerResult"]>[0]),
    "abriu venda nova": (sale) => sale.openNextSale(),
    "terminou a venda": (sale) => { if (sale.review.value) { sale.addTender("cash"); sale.tenderExact(); } return sale.submitSale(); },
  };
  const ITEMS = { escolhas: [CROQUE, OMELETE, QUEIJO], peso: [QUEIJO, PRESUNTO, CROQUE] } as const;
  const qty = (sku: string) => lines().reduce((sum, [line, amount]) => sum + (line === sku ? Number(amount) : 0), 0);

  /** A resposta antiga chega em TODO instante depois da saída, a começar pelo mesmo ciclo, sem esperar tick. */
  async function lateAnswer({ kind, event, session, first: before, answer, next }: { kind: keyof typeof ITEMS; event: string; session: string; first: string; answer: string; next: "outro" | "o mesmo" }) {
    const [first, other, queued] = ITEMS[kind];
    const [respond, sameSale] = [answer === "confirmar" ? confirm : cancel, event === SAME_SALE];
    const sale = customerWhoTook((sameSale ? [first] : [first, queued]).map((item) => [item.sku, item.name, 1]), server().actionCall);
    sale.cart.tabSessionKey = session;
    if (event === "terminou a venda") sale.addProduct(PAO);
    sale.repeatCustomerLastOrder();
    const [old, strays] = [open(sale), [] as string[]];
    if (answer === "cancelar") expect(typeof sale.cancelProductQuestion).toBe("function"); // aqui, e não dentro do vigia
    const where = () => [sale.showTabs.value, sale.cart.tabSessionKey, sale.cart.customerRef].join();
    const asked = where();
    const left = () => where() !== asked || (sameSale && Boolean(open(sale)) && open(sale) !== old);
    const state = () => JSON.stringify([lines(), open(sale)?.sku]);
    const late = () => { const was = state(); if (left()) respond(sale, old); if (state() !== was) strays.push(`${where()}: ${was} virou ${state()}`); };
    watch(where, late, { flush: "sync" });
    if (before === "e antes dela") respond(sale, old); // esta vale: a venda ainda é a que perguntou
    for (let tap = 0; tap < 2 && !left(); tap += 1) { // no fim da venda, o 1º toque revisa
      const leaving = LEAVING[event]!(sale, other);
      late();
      await leaving;
    }
    await settled(); late();
    expect([left(), open(sale)?.sku]).toEqual([true, sameSale ? other.sku : undefined]);
    if (sale.cart.tabSessionKey !== session) expect(lines()).toEqual([]);
    sale.addProduct(next === "outro" ? other : first);
    const [current, had] = [open(sale), qty(next === "outro" ? other.sku : first.sku)];
    late();
    expect([strays, open(sale) === current]).toEqual([[], true]); // a pergunta certa segue aberta e lança uma vez só
    for (let tap = 0; tap < 2; tap += 1) confirm(sale, current);
    await settled();
    expect([qty(current.sku) - had, open(sale)]).toEqual([expect.closeTo(current.sold_by_weight ? 0.3 : 1), null]);
  }
  const CASES = (["escolhas", "peso"] as const).flatMap((kind) => Object.keys(LEAVING).flatMap((event) => ["sess-1", ""].flatMap((session) => ["só depois", "e antes dela"].flatMap((first) =>
    ["confirmar", "cancelar"].flatMap((answer) => (["outro", "o mesmo"] as const).map((next) => ({ kind, event, session, first, answer, next })))))))
    // Venda com item e sem comanda não sai para outra: a tela pede antes a comanda dela.
    .filter((row) => row.session || row.first === "só depois" || row.answer === "cancelar" || !["trocou de comanda", "abriu venda nova"].includes(row.event));
  it.each(CASES)("$kind, comanda $session, $event: $answer a antiga em todo instante, $first, e abrir $next", lateAnswer);
  // Os cenários do revisor, com os nomes dele.
  const scenario = (kind: keyof typeof ITEMS, event: string) => () => lateAnswer({ kind, event, session: "sess-1", first: "só depois", answer: "confirmar", next: "outro" });
  it("resposta velha", scenario("escolhas", "trocou de comanda"));
  it("peso antigo com outro produto aberto", scenario("peso", "removeu o cliente"));
  it("volta ao quadro", scenario("escolhas", "voltou ao quadro"));

  const typed = (sale: Sale, name: string, customerRef = "") => Object.assign(sale.cart, { customerRef, customerName: name, customerPhone: "", customerTaxId: "", customerEmail: "" });
  it.each(Object.keys(LEAVING).slice(0, 5).flatMap((event) => ["antes", "depois"].map((when) => ({ event, when }))))("cadastro, $event: a resposta da Ana chega $when de salvar a Bia", async ({ event, when }) => {
    const { actionCall, answer } = server();
    const sale = customerWhoTook([], actionCall);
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
