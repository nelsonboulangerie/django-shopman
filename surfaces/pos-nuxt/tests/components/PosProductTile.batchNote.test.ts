// O QUANDO da venda na hora (DEV-2026-1673): com a vitrine cobrindo, o tile fica como
// está; quando só o lote de hoje cobre, a pílula da encomenda diz a partir de quando,
// com as mesmas palavras. Lote atrasado não diz hora que passou, e nada bloqueia.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { describe, expect, it } from "vitest";

import PosProductTile from "~/components/PosProductTile.vue";
import { batchNote, productsForOrderDate } from "~/presentation/catalog";
import { mergeAvailability } from "~/presentation/events";
import type { POSProductProjection } from "~/types/pos";

const AT = "2126-12-17T14:30:00-03:00";
const before = () => Date.parse(AT) - 1;

function product(overrides: Partial<POSProductProjection> = {}): POSProductProjection {
  return {
    sku: "PCHOC",
    name: "Pain au Chocolat",
    price_q: 900,
    price_display: "R$ 9,00",
    collection_ref: "",
    collection_color: "",
    collection_icon: "",
    image_url: "",
    sold_out: false,
    units_left: null,
    shelf_left: 0,
    batch_ready_at: AT,
    ...overrides,
  } as POSProductProjection;
}

describe("batchNote", () => {
  it("só o lote cobre: diz a partir de quando", () => {
    expect(batchNote(product(), 0, before)).toBe("Disponível a partir das 14h30");
  });

  it("a vitrine cobre a próxima unidade: nada muda; a que passa dela é do lote", () => {
    const two = product({ shelf_left: 2 });
    expect(batchNote(two, 0, before)).toBe("");
    expect(batchNote(two, 1, before)).toBe("");
    expect(batchNote(two, 2, before)).toBe("Disponível a partir das 14h30");
  });

  it("lote atrasado ou sem previsão: diz que espera o lote, sem prometer hora", () => {
    expect(batchNote(product(), 0, () => Date.parse(AT))).toBe("Esperando o lote");
    expect(batchNote(product({ batch_ready_at: "" }), 0, before)).toBe("Esperando o lote");
    expect(batchNote(product({ batch_ready_at: "", shelf_left: 2 }), 1, before)).toBe("");
    expect(batchNote(product({ batch_ready_at: "", shelf_left: 2 }), 2, before)).toBe("Esperando o lote");
  });

  it("sem lote ou esgotado: não diz nada", () => {
    expect(batchNote(product({ batch_ready_at: "", shelf_left: null }), 0, before)).toBe("");
    expect(batchNote(product({ sold_out: true }), 0, before)).toBe("");
  });
});

describe("tile", () => {
  for (const row of [false, true]) {
    it(`diz a hora e lança do mesmo jeito (${row ? "lista" : "grade"})`, async () => {
      const wrapper = await mountSuspended(PosProductTile, { props: { product: product(), qty: 0, row } });
      const pill = wrapper.find("[data-pos-product-batch]");
      expect(pill.text()).toContain("Disponível a partir das 14h30");
      expect(wrapper.find("[data-pos-product-unplanned]").exists()).toBe(false);
      expect(wrapper.find("[data-pos-product]").attributes("aria-disabled")).toBeUndefined();
      await wrapper.find("[data-pos-product]").trigger("click");
      expect(wrapper.emitted("add")).toHaveLength(1);
    });
  }

  it("sem hora, a mesma pílula diz que espera o lote e o toque lança", async () => {
    const wrapper = await mountSuspended(PosProductTile, { props: { product: product({ batch_ready_at: "" }), qty: 0 } });
    expect(wrapper.find("[data-pos-product-batch]").text()).toContain("Esperando o lote");
    await wrapper.find("[data-pos-product]").trigger("click");
    expect(wrapper.emitted("add")).toHaveLength(1);
  });

  it("com pão na vitrine, o tile fica como sempre", async () => {
    const wrapper = await mountSuspended(PosProductTile, { props: { product: product({ shelf_left: 3, units_left: 39 }), qty: 0 } });
    expect(wrapper.find("[data-pos-product-batch]").exists()).toBe(false);
    expect(wrapper.text()).toContain("Restam 39");
  });

  it("na encomenda para outro dia quem fala é a data, não o lote de hoje", () => {
    const others = productsForOrderDate(
      [product(), product({ batch_ready_at: "" })],
      { date: "2126-12-18", is_today: false, sold_out_skus: [], unplanned_skus: [] },
      "2126-12-18",
    );
    expect(others.map((other) => batchNote(other, 0, before))).toEqual(["", ""]);
  });
});

describe("mergeAvailability", () => {
  it("o aviso de estoque troca a hora do lote; igual, devolve a mesma lista", () => {
    const products = [product()];
    const entry = { sku: "PCHOC", sold_out: false, sold_out_reason: "", units_left: null, running_low: false };
    expect(mergeAvailability(products, [{ ...entry, shelf_left: 0, batch_ready_at: AT }])).toBe(products);
    const [done] = mergeAvailability(products, [{ ...entry, units_left: 36, shelf_left: null, batch_ready_at: "" }]);
    expect(done).toMatchObject({ units_left: 36, shelf_left: null, batch_ready_at: "" });
  });
});
