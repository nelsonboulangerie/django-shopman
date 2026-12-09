import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, defineComponent, h, ref } from "vue";
import { mount } from "@vue/test-utils";
import { nuxtUiStubs } from "../support/nuxtUiStubs";

import FormulaLens from "../../app/components/FormulaLens.vue";
import type { FormulaItemProjection, FormulaLensProjection } from "../../app/types/recipeBook";

// FormulaLens é puro sobre a projection (já formatada pelo servidor). Sem runtime
// Nuxt: reatividade Vue real como globais; Icon e as peças Nuxt UI viram stubs, e a
// tabela do kit (`OperatorTable`) vira uma `<table>` que chama os slots de célula.

type StubColumn = { id?: string; accessorKey?: string; header?: string };
const OperatorTableStub = defineComponent({
  name: "OperatorTable",
  inheritAttrs: false,
  props: {
    data: { type: Array, default: () => [] },
    columns: { type: Array, default: () => [] },
    rowKey: { type: Function, required: true },
    emptyTitle: { type: String, default: "" },
    caption: { type: String, default: "" },
  },
  setup(props, { attrs, slots }) {
    return () => {
      const columns = props.columns as StubColumn[];
      const rows = props.data as Record<string, unknown>[];
      if (!rows.length) return h("div", { ...attrs, "data-operator-table-empty": "" }, props.emptyTitle);
      return h("table", attrs, [
        h("caption", props.caption),
        h("thead", h("tr", columns.map((column) => h("th", column.header ?? "")))),
        h(
          "tbody",
          rows.map((original) => {
            const key = String((props.rowKey as (row: unknown) => string)(original));
            const row = { original, id: key };
            return h(
              "tr",
              { "data-row": key },
              columns.map((column) => {
                const id = column.id ?? column.accessorKey ?? "";
                const slot = slots[`${id}-cell`];
                return h("td", slot ? slot({ row }) : String(original[column.accessorKey ?? ""] ?? ""));
              }),
            );
          }),
        ),
      ]);
    };
  },
});

function item(over: Partial<FormulaItemProjection> = {}): FormulaItemProjection {
  return {
    ref: "ingredient-flour",
    sku: "FARINHA-T65",
    name: "Farinha T65",
    role: "flour",
    role_label: "Farinha",
    quantity_display: "1000 g",
    quantity_g: "1000",
    unit: "g",
    pct_display: "100%",
    is_anchor: true,
    matched: true,
    recipe_version_ref: "",
    composition: "additional",
    composition_label: "Adicional",
    quantity_rule_display: "Exata",
    note: "",
    ...over,
  };
}

function lens(over: Partial<FormulaLensProjection> = {}): FormulaLensProjection {
  return {
    is_bakery: true,
    anchor_kind: "flour",
    anchor_label: "Farinhas totais",
    basis_display: "1000 g",
    standardized: true,
    anchor_total_display: "1000 g",
    total_mass_display: "1720 g",
    ingredients: [
      item(),
      item({ ref: "ingredient-water", sku: "AGUA", name: "Água", role: "liquid", role_label: "Líquido", quantity_display: "700 g", quantity_g: "700", pct_display: "70%", is_anchor: false }),
      item({ ref: "ingredient-nut", sku: "", name: "castanha", role: "inclusion", role_label: "Inclusão", quantity_display: "50 g", quantity_g: "50", pct_display: "5%", is_anchor: false, matched: false }),
    ],
    final_mix: [],
    final_mix_differs: false,
    bom: [],
    bom_differs: false,
    metrics: [
      { code: "hydration", label: "Hidratação", value_display: "70%", low_display: "68%", high_display: "80%", max_display: "", tone: "ok", note: "" },
      { code: "salt", label: "Sal", value_display: "3,0%", low_display: "1,8%", high_display: "2,2%", max_display: "2,5%", tone: "warning", note: "" },
    ],
    warnings: [{ code: "prep_without_formula", message: "O levain ainda não tem fórmula publicada.", tone: "warning" }],
    ...over,
  };
}

const stubs = {
  ...nuxtUiStubs,
  Icon: true,
  OperatorTable: OperatorTableStub,
};

function mountLens(props: { lens: FormulaLensProjection | null; pending?: boolean; error?: string; compact?: boolean }) {
  return mount(FormulaLens, { props, global: { stubs } });
}

beforeEach(() => {
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
});
afterEach(() => vi.unstubAllGlobals());

describe("FormulaLens", () => {
  it("renders the anchor line, the g/% table and the unmatched hint", () => {
    const w = mountLens({ lens: lens() });
    const text = w.text();
    expect(text).toContain("Farinhas totais");
    expect(text).toContain("1720 g");
    expect(text).toContain("Padrão da casa");
    expect(w.findAll("tbody tr")).toHaveLength(3);
    expect(text).toContain("70%");
    expect(text).toContain("Sem insumo vinculado no estoque");
    expect(text).toContain("1 ingrediente ainda sem insumo");
  });

  it("shows bakery metrics with the reference range and flags 'fora da faixa' only on warning", () => {
    const w = mountLens({ lens: lens() });
    const text = w.text();
    expect(text).toContain("Hidratação");
    expect(text).toContain("Referência 68% a 80%");
    expect(text).toContain("Referência 1,8% a 2,2% (máx 2,5%)");
    expect(text.match(/fora da faixa/g)).toHaveLength(1);
    expect(text).toContain("O levain ainda não tem fórmula publicada.");
  });

  // Beta 05/11 (CEN-14): fórmula sem ingredientes mostrava "—" em cada métrica.
  it("metric without value says so in words, never with a dash", () => {
    const w = mountLens({
      lens: lens({
        metrics: [
          { code: "hydration", label: "Hidratação", value_display: "", low_display: "", high_display: "", max_display: "", tone: "ok", note: "" },
        ],
      }),
    });
    expect(w.text()).toContain("Não informado");
    expect(w.text()).not.toContain("—");
  });

  it("hides the bakery metrics for a non-flour anchor (a cream gets the same screen, another anchor)", () => {
    const w = mountLens({ lens: lens({ is_bakery: false, anchor_kind: "total", anchor_label: "Massa total", metrics: [], standardized: false }) });
    expect(w.text()).not.toContain("Hidratação");
    expect(w.text()).toContain("Como informada");
  });

  it("shows recipe-backed ingredients in the unified list; final mix and BOM stay out of compact mode", () => {
    const served = lens({
      ingredients: [
        ...lens().ingredients,
        item({ ref: "ingredient-levain", sku: "LEVAIN", name: "Levain", recipe_version_ref: "levain@4", composition: "included", composition_label: "Inclusa", quantity_rule_display: "Exata", quantity_display: "400 g", pct_display: "20%", is_anchor: false }),
      ],
      final_mix: [item({ quantity_display: "800 g" })],
      final_mix_differs: true,
      bom: [item({ sku: "LEVAIN", name: "Levain", quantity_display: "400 g" })],
      bom_differs: true,
    });
    const full = mountLens({ lens: served });
    expect(full.text()).toContain("levain@4");
    expect(full.text()).toContain("Inclusa");
    expect(full.text()).toContain("Mistura final");
    expect(full.text()).toContain("Consumo de insumos");

    const compact = mountLens({ lens: served, compact: true });
    expect(compact.text()).toContain("levain@4");
    expect(compact.text()).not.toContain("Mistura final");
    expect(compact.text()).not.toContain("BOM");

    expect(full.text()).not.toContain("Preps");
  });

  it("hides the final mix and the sheet when they only repeat the base formula", () => {
    // Sem redistribuição as três tabelas são a mesma coisa; repeti-las ensina a não ler.
    const repeated = lens({
      final_mix: [item({ quantity_display: "1000 g" })],
      final_mix_differs: false,
      bom: [item({ quantity_display: "1000 g" })],
      bom_differs: false,
    });
    const w = mountLens({ lens: repeated });
    expect(w.text()).not.toContain("Mistura final");
    expect(w.text()).not.toContain("BOM");
  });

  it("never renders a blank screen: empty, pending and error states are explicit", () => {
    expect(mountLens({ lens: null }).text()).toContain("Adicione ingredientes para ver o resumo da fórmula.");
    expect(mountLens({ lens: null, pending: true }).text()).toContain("Calculando…");
    expect(mountLens({ lens: lens(), error: "Não foi possível calcular a prévia." }).text()).toContain("Não foi possível calcular a prévia.");
    expect(mountLens({ lens: lens({ ingredients: [] }) }).text()).toContain("Nenhum ingrediente ainda.");
  });
});

describe("FormulaLens: a nota do item (#2386)", () => {
  it("shows the item note under its name, and nothing for items without one", () => {
    const w = mountLens({
      lens: lens({
        ingredients: [
          item(),
          item({ ref: "ingredient-water", sku: "AGUA", name: "Água", is_anchor: false, note: "A conferir: no inverno pede 680 g." }),
        ],
      }),
    });
    const notes = w.findAll("[data-item-note]");
    expect(notes).toHaveLength(1);
    expect(notes[0]!.text()).toContain("A conferir: no inverno pede 680 g.");
    expect(notes[0]!.element.closest("tr")?.getAttribute("data-row")).toBe("ingredient-water");
  });
});

describe("FormulaLens: o peso em gramas preso à unidade (#4593)", () => {
  it("item em outra unidade mostra os gramas com número e unidade presos", () => {
    const w = mountLens({
      lens: lens({
        ingredients: [item({ ref: "ingredient-milk", name: "Leite", unit: "l", quantity_display: "0,5 l", quantity_g: "515", is_anchor: false })],
      }),
    });
    const row = w.find('[data-row="ingredient-milk"]');
    expect(row.text()).toContain("(515\u00a0g)");
    expect(row.text()).not.toMatch(/\d g\)/);
  });
});
