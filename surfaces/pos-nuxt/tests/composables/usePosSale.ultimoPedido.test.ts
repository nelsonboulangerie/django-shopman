// "Último pedido" do cliente (DEV-2026-1945): o que entra, o que pergunta e o que ficou de fora. Com dois
// itens de peso ou de escolhas só o último diálogo aparecia, e o resto se perdia calado.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { toast } from "vue-sonner";

import type { POSProductProjection } from "~/types/pos";
import { makeProjection, makeSale } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

const product = (sku: string, name: string, extra: Partial<POSProductProjection> = {}) => ({
  sku, name, price_q: 1000, price_display: "R$ 10,00", collection_ref: "", collection_color: "", collection_icon: "", image_url: "", ...extra,
}) as POSProductProjection;
const CHOICES = [{ ref: "adicionais", label: "Adicionais", min: 0, max: 1, options: [{ ref: "ovo", label: "Ovo", price_q: 400, available: true }] }];
const PAO = product("PAO", "Pão");
const CROQUE = product("CROQUE", "Croque Monsieur", { option_groups: CHOICES });
const OMELETE = product("OMELETE", "Omelete", { option_groups: CHOICES });
const QUEIJO = product("QUEIJO", "Queijo", { sold_by_weight: true });

let h: ReturnType<typeof makeSale>;

/** A comanda aberta de um cliente que levou `lines` da última vez. */
function customerWhoTook(lines: Array<[sku: string, name: string, qty: number]>) {
  h = makeSale({
    projection: makeProjection({
      products: [PAO, CROQUE, OMELETE, QUEIJO],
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
const WEIGHED = { entry: "weight", weight_g: 300 } as Parameters<Sale["addWeighedProduct"]>[1];
const settled = async () => { await nextTick(); await nextTick(); await nextTick(); };
const lines = () => h.sale.cart.items.map((item) => [item.sku, item.qty]);

beforeEach(() => { vi.mocked(toast.info).mockClear(); });
afterEach(() => h.handles.dispose());

describe("usePosSale: repetir o último pedido", () => {
  it("cada item que pergunta tem a sua vez, e todos entram", async () => {
    const sale = customerWhoTook([["PAO", "Pão", 2], ["CROQUE", "Croque Monsieur", 1], ["QUEIJO", "Queijo", 1], ["OMELETE", "Omelete", 1]]);
    sale.repeatCustomerLastOrder();
    expect(lines()).toEqual([["PAO", 2]]);
    expect(sale.optionsPrompt.value?.sku).toBe("CROQUE");
    expect(sale.weighedPrompt.value).toBeNull();

    sale.addOptionsProduct(CROQUE, []);
    await settled();
    expect(sale.optionsPrompt.value).toBeNull();
    expect(sale.weighedPrompt.value?.sku).toBe("QUEIJO");

    sale.addWeighedProduct(QUEIJO, WEIGHED);
    await settled();
    expect(sale.optionsPrompt.value?.sku).toBe("OMELETE");

    sale.addOptionsProduct(OMELETE, []);
    await settled();
    expect(lines()).toEqual([["PAO", 2], ["CROQUE", 1], ["QUEIJO", 0.3], ["OMELETE", 1]]);
    expect(sale.optionsPrompt.value).toBeNull();
  });

  it("cancelar um não cancela os seguintes, e o mesmo produto duas vezes pergunta duas vezes", async () => {
    const sale = customerWhoTook([["CROQUE", "Croque com ovo", 1], ["CROQUE", "Croque Monsieur", 1]]);
    sale.repeatCustomerLastOrder();
    sale.cancelOptionsPrompt();
    await settled();
    expect(sale.optionsPrompt.value?.sku).toBe("CROQUE");
    sale.addOptionsProduct(CROQUE, []);
    await settled();
    expect(sale.optionsPrompt.value).toBeNull();
    expect(lines()).toEqual([["CROQUE", 1]]);
  });

  it("o que não está mais à venda é dito pelo nome", () => {
    const sale = customerWhoTook([["PAO", "Pão", 1], ["BRIOCHE", "Brioche de Natal", 1], ["TARTE", "Tarte de figo", 2]]);
    sale.repeatCustomerLastOrder();
    expect(lines()).toEqual([["PAO", 1]]);
    const said = String(vi.mocked(toast.info).mock.calls.at(-1)?.[0]);
    expect(said).toContain("Brioche de Natal");
    expect(said).toContain("Tarte de figo");
    expect(said).not.toContain("Pão");
  });

  it("três do mesmo produto com escolhas: a tela diz quantos eram", () => {
    const sale = customerWhoTook([["CROQUE", "Croque Monsieur", 3]]);
    sale.repeatCustomerLastOrder();
    expect(String(vi.mocked(toast.info).mock.calls.at(-1)?.[0])).toContain("Croque Monsieur (eram 3)");
  });

  // A pergunta aberta e a fila são da venda do toque: de onde se sai, para onde se vai e o que
  // ainda se tenta com o diálogo que ficou na mão.
  const LEAVING = {
    "outra comanda": (sale: Sale) => { sale.cart.tabSessionKey = "sess-2"; },
    "outra venda": (sale: Sale) => sale.clearCurrentTab(),
    "outro cliente": (sale: Sale) => sale.clearCustomer(),
  };
  const ANSWERS = {
    confirmar: (sale: Sale) => { sale.addOptionsProduct(CROQUE, []); sale.addWeighedProduct(QUEIJO, WEIGHED); },
    cancelar: (sale: Sale) => { sale.cancelOptionsPrompt(); sale.cancelWeighedPrompt(); },
  };
  it.each(["sess-1", ""].flatMap((from) => [["CROQUE", "QUEIJO"], ["QUEIJO", "CROQUE"]].flatMap((skus) =>
    Object.entries(LEAVING).flatMap(([to, leave]) => Object.entries(ANSWERS).map(([answer, act]) => ({ from: from || "sem comanda", key: from, skus, to, leave, answer, act }))),
  )))("$from, perguntando $skus: aberta $to, a pergunta e a fila acabam ($answer)", async ({ key, skus, leave, act }) => {
    const sale = customerWhoTook(skus.map((sku) => [sku, sku, 1]));
    sale.cart.tabSessionKey = key;
    sale.repeatCustomerLastOrder();
    expect((sale.optionsPrompt.value ?? sale.weighedPrompt.value)?.sku).toBe(skus[0]);
    await leave(sale);
    expect([sale.optionsPrompt.value, sale.weighedPrompt.value]).toEqual([null, null]);
    act(sale);
    await settled();
    expect([sale.optionsPrompt.value, sale.weighedPrompt.value, lines()]).toEqual([null, null, []]);
  });

  it("no assistente da encomenda nada entra ainda, e a tela diz", () => {
    const sale = customerWhoTook([["PAO", "Pão", 1]]);
    sale.setSalesMode("order");
    sale.repeatCustomerLastOrder();
    expect(lines()).toEqual([]);
    expect(String(vi.mocked(toast.info).mock.calls.at(-1)?.[0])).toContain("Monte a encomenda");
  });
});
