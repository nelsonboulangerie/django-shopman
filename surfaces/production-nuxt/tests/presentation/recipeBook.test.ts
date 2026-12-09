import { describe, expect, it } from "vitest";

import {
  STEP_TEMPERATURE_RANGE,
  readStepMinutes,
  readStepTemperature,
  yieldNumberFromServed,
  yieldPayload,
  PRODUCTION_MODE_ALL,
  PRODUCTION_MODE_FILTER_OPTIONS,
  addItem,
  anchorLabel,
  anchorTotalOf,
  bookQuery,
  compareQuery,
  comparePath,
  compareSides,
  purchaseMaterialsHref,
  versionUsage,
  versionUsageLine,
  downscaleTarget,
  emptyFormula,
  emptyItem,
  exactQuantity,
  errorField,
  favoriteActionHint,
  favoriteToggleLabel,
  filterEntries,
  formatNumber,
  formulaFromDraft,
  formulaFromServed,
  formulaHasFlour,
  gramsLabel,
  itemFromCapture,
  itemGrams,
  kindLabel,
  moveItem,
  originLines,
  quantityPreset,
  outputMediaType,
  parseVersionRef,
  pctOf,
  removeItem,
  roleLabel,
  setAnchor,
  splitDataUrl,
  statusBadgeColor,
  statusTone,
  stepsForPayload,
  stepsFromText,
  stepsToText,
  suggestedAnchor,
  toneChip,
  toneClass,
  totalMassOf,
  unmatchedItems,
  updateItem,
  withQuantityPreset,
  versionRefLabel,
} from "../../app/presentation/recipeBook";
import type {
  CaptureItemProjection,
  Formula,
  FormulaItemProjection,
  RecipeCaptureDraftProjection,
  RecipeEntryCardProjection,
} from "../../app/types/recipeBook";

// ── Fixtures ────────────────────────────────────────────────────────────────
function formula(over: Partial<Formula> = {}): Formula {
  return {
    anchor: { kind: "flour" },
    basis_g: null,
    standardized: false,
    ingredients: [
      emptyItem({ sku: "FARINHA-T65", name: "Farinha T65", role: "flour", quantity: exactQuantity(900, "g") }),
      emptyItem({ sku: "", name: "farinha de centeio", role: "flour", quantity: exactQuantity(100, "g") }),
      emptyItem({ sku: "AGUA", name: "Água", role: "liquid", quantity: exactQuantity(0.7, "kg") }),
      emptyItem({ sku: "SAL", name: "Sal", role: "salt", quantity: exactQuantity(20, "g") }),
    ],
    ...over,
  };
}

function card(over: Partial<RecipeEntryCardProjection> = {}): RecipeEntryCardProjection {
  return {
    ref: "pao-campanha",
    name: "Pão de campanha",
    kind: "bread",
    kind_label: "Pão",
    output_sku: "PAO-CAMP",
    output_name: "Pão de campanha 800 g",
    has_ficha: true,
    current_version_number: 2,
    version_count: 3,
    draft_count: 0,
    anchor_kind: "flour",
    hydration_display: "72%",
    updated_at_display: "hoje 08:10",
    is_active: true,
    is_favorite: false,
    ...over,
  };
}

function captureItem(over: Partial<CaptureItemProjection> = {}): CaptureItemProjection {
  return {
    name: "Farinha T65",
    original_text: "farine T65",
    quantity: "1000",
    unit: "g",
    role: "flour",
    sku: "FARINHA-T65",
    match_confidence: "alta",
    candidates: [],
    ...over,
  };
}

function draft(over: Partial<RecipeCaptureDraftProjection> = {}): RecipeCaptureDraftProjection {
  return {
    name: "Pain de campagne",
    kind: "bread",
    language: "fr",
    yield_quantity: "2",
    yield_unit: "kg",
    items: [
      captureItem(),
      captureItem({ name: "Eau", original_text: "eau", quantity: "700", unit: "ml", role: "liquid", sku: "AGUA" }),
      captureItem({ name: "Sel", original_text: "sel", quantity: "20", role: "salt", sku: "" }),
    ],
    steps: ["Autolyse 40 min", "Pétrir"],
    notes: "",
    formula: {},
    ...over,
  };
}

function lensItem(over: Partial<FormulaItemProjection> = {}): FormulaItemProjection {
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

// ── Vocabulário e tom ───────────────────────────────────────────────────────
describe("labels", () => {
  it("translates roles, kinds and anchors; unknown falls to a calm default", () => {
    expect(roleLabel("flour")).toBe("Farinha");
    expect(roleLabel("liquid")).toBe("Líquido");
    expect(roleLabel("weird")).toBe("Outro");
    expect(kindLabel("bread")).toBe("Pão");
    expect(kindLabel("sweet_dough")).toBe("Massa doce");
    expect(kindLabel("cookie")).toBe("Biscoito");
    expect(kindLabel("nope")).toBe("Outra");
    expect(anchorLabel("flour")).toBe("Farinhas totais");
  });

  it("maps version status to tone and badge variant", () => {
    expect(statusTone("draft")).toBe("warning");
    expect(statusTone("published")).toBe("ok");
    expect(statusTone("superseded")).toBe("muted");
    expect(statusBadgeColor("draft")).toBe("warning");
    expect(statusBadgeColor("published")).toBe("success");
    expect(statusBadgeColor("superseded")).toBe("neutral");
  });

  it("only the warning tone carries saturated color", () => {
    expect(toneClass("warning")).toContain("amber");
    expect(toneClass("ok")).not.toContain("amber");
    expect(toneClass("muted")).toContain("muted-foreground");
    expect(toneChip("warning")).toContain("amber");
    expect(toneChip("muted")).toContain("bg-muted");
  });
});

// ── <ref>@<n> ───────────────────────────────────────────────────────────────
describe("versionRefLabel / parseVersionRef", () => {
  it("builds and parses the canonical version reference", () => {
    expect(versionRefLabel("croissant", 3)).toBe("croissant@3");
    expect(parseVersionRef("croissant@3")).toEqual({ ref: "croissant", number: 3 });
    expect(parseVersionRef("pao-de-queijo@12")).toEqual({ ref: "pao-de-queijo", number: 12 });
  });

  it("rejects malformed references", () => {
    expect(parseVersionRef("croissant")).toBeNull();
    expect(parseVersionRef("@3")).toBeNull();
    expect(parseVersionRef("croissant@0")).toBeNull();
    expect(parseVersionRef("croissant@x")).toBeNull();
    expect(parseVersionRef("")).toBeNull();
  });
});

// ── Fórmula: vazio e edição imutável ────────────────────────────────────────
describe("emptyFormula and immutable edits", () => {
  it("starts empty with the requested anchor", () => {
    expect(emptyFormula()).toEqual({ anchor: { kind: "flour" }, basis_g: null, standardized: false, ingredients: [] });
    expect(emptyFormula("total").anchor).toEqual({ kind: "total" });
    expect(emptyFormula("ingredient", "LEITE").anchor).toEqual({ kind: "ingredient", sku: "LEITE" });
  });

  it("addItem/updateItem/removeItem never mutate the input", () => {
    const base = formula();
    const added = addItem(base, emptyItem({ name: "Levain", role: "other", quantity: exactQuantity(200) }));
    expect(added.ingredients).toHaveLength(5);
    expect(base.ingredients).toHaveLength(4);

    const updated = updateItem(base, 1, { sku: "FARINHA-CENTEIO" });
    expect(updated.ingredients[1]?.sku).toBe("FARINHA-CENTEIO");
    expect(base.ingredients[1]?.sku).toBe("");
    expect(updated.ingredients[0]).toBe(base.ingredients[0]);

    const removed = removeItem(base, 0);
    expect(removed.ingredients.map((item) => item.name)).toEqual(["farinha de centeio", "Água", "Sal"]);
    expect(base.ingredients).toHaveLength(4);
  });

  it("ignores out-of-range indexes (returns the same formula)", () => {
    const base = formula();
    expect(updateItem(base, 9, { sku: "X" })).toBe(base);
    expect(removeItem(base, -1)).toBe(base);
    expect(moveItem(base, 0, 9)).toBe(base);
    expect(moveItem(base, 2, 2)).toBe(base);
  });

  it("moveItem reorders without losing anything", () => {
    const base = formula();
    const moved = moveItem(base, 3, 0);
    expect(moved.ingredients.map((item) => item.name)).toEqual(["Sal", "Farinha T65", "farinha de centeio", "Água"]);
    expect(base.ingredients[0]?.name).toBe("Farinha T65");
    expect(moveItem(base, 0, 3).ingredients.map((item) => item.name)).toEqual(["farinha de centeio", "Água", "Sal", "Farinha T65"]);
  });

  it("derives the four quantity presets from minimum, target and maximum", () => {
    const exact = exactQuantity(20);
    expect(quantityPreset(exact)).toBe("exact");
    expect(quantityPreset(withQuantityPreset(exact, "minimum"))).toBe("minimum");
    expect(quantityPreset(withQuantityPreset(exact, "maximum"))).toBe("maximum");
    expect(quantityPreset(withQuantityPreset(exact, "range"))).toBe("range");
  });

  it("setAnchor keeps the sku only for the ingredient anchor", () => {
    const base = formula();
    expect(setAnchor(base, "ingredient", "AGUA").anchor).toEqual({ kind: "ingredient", sku: "AGUA" });
    expect(setAnchor(base, "total", "AGUA").anchor).toEqual({ kind: "total" });
  });

  it("suggests the flour anchor only when there is flour", () => {
    expect(formulaHasFlour(formula())).toBe(true);
    expect(suggestedAnchor(formula())).toBe("flour");
    const cream = formula({ ingredients: [emptyItem({ name: "Leite", role: "dairy", quantity: exactQuantity(500) })] });
    expect(formulaHasFlour(cream)).toBe(false);
    expect(suggestedAnchor(cream)).toBe("total");
  });
});

// ── Feedback imediato ───────────────────────────────────────────────────────
describe("local percentages (editor feedback only)", () => {
  it("converts units to grams like the server does (volume 1.0, count needs grams_per_unit)", () => {
    expect(itemGrams(emptyItem({ quantity: exactQuantity(700, "g") }))).toBe(700);
    expect(itemGrams(emptyItem({ quantity: exactQuantity(0.7, "kg") }))).toBeCloseTo(700);
    expect(itemGrams(emptyItem({ quantity: exactQuantity(700, "ml") }))).toBe(700);
    expect(itemGrams(emptyItem({ quantity: exactQuantity(0.5, "L"), density_g_per_ml: 1.03 }))).toBeCloseTo(515);
    expect(itemGrams(emptyItem({ quantity: exactQuantity(3, "un") }))).toBe(0);
    expect(itemGrams(emptyItem({ quantity: exactQuantity(3, "un"), grams_per_unit: 55 }))).toBe(165);
  });

  it("anchorTotalOf follows the anchor kind", () => {
    const base = formula();
    expect(anchorTotalOf(base)).toBe(1000);
    expect(anchorTotalOf(setAnchor(base, "total"))).toBeCloseTo(1720);
    expect(anchorTotalOf(setAnchor(base, "ingredient", "AGUA"))).toBeCloseTo(700);
    expect(totalMassOf(base)).toBeCloseTo(1720);
  });

  it("pctOf formats in pt-BR and stays silent without an anchor", () => {
    const water = formula().ingredients[2]!;
    expect(pctOf(water, 1000)).toBe("70,0");
    expect(pctOf(water, 0)).toBe("");
    expect(pctOf(emptyItem({ quantity: exactQuantity(0) }), 1000)).toBe("");
    expect(formatNumber(72.456, 1)).toBe("72,5");
    expect(gramsLabel(1719.6)).toBe("1720\u00a0g");
  });

  it("pctOf preserves a percentage quantity instead of treating it as grams", () => {
    const levain = emptyItem({
      quantity: {
        kind: "ratio",
        minimum: 20,
        target: 20,
        maximum: 20,
        basis: { kind: "flour" },
      },
    });
    expect(pctOf(levain, 1000)).toBe("20,0");
    expect(pctOf({ ...levain, quantity: { ...levain.quantity, target: 200 } }, 1000)).toBe("200,0");
    expect(pctOf({ ...levain, quantity: { ...levain.quantity, target: 0 } }, 1000)).toBe("");
  });
});

// ── Captura → fórmula ───────────────────────────────────────────────────────
describe("formulaFromDraft", () => {
  it("keeps the matched skus, parses quantities and infers the flour anchor", () => {
    const result = formulaFromDraft(draft());
    expect(result.anchor).toEqual({ kind: "flour" });
    expect(result.ingredients).toHaveLength(3);
    expect(result.ingredients[0]).toMatchObject({ sku: "FARINHA-T65", role: "flour", quantity: exactQuantity(1000), note: "farine T65" });
    expect(result.ingredients[1]).toMatchObject({ sku: "AGUA", quantity: exactQuantity(700, "ml") });
    expect(result.ingredients[2]).toMatchObject({ sku: "", role: "salt" });
    expect(result.standardized).toBe(false);
    expect(result.basis_g).toBeNull();
  });

  it("prefers the anchor and unified ingredients the server assembled", () => {
    const result = formulaFromDraft(
      draft({
        formula: { anchor: { kind: "ingredient", sku: "AGUA" }, ingredients: [], basis_g: 1000, standardized: true },
      }),
    );
    expect(result.anchor).toEqual({ kind: "ingredient", sku: "AGUA" });
    expect(result.ingredients).toHaveLength(3);
    expect(result.basis_g).toBe(1000);
    expect(result.standardized).toBe(true);
  });

  it("falls back to the total anchor when nothing is flour", () => {
    const result = formulaFromDraft(draft({ items: [captureItem({ name: "Leite", role: "dairy", sku: "LEITE" })] }));
    expect(result.anchor).toEqual({ kind: "total" });
  });

  it("itemFromCapture tolerates commas, unknown units and roles", () => {
    const item = itemFromCapture(captureItem({ quantity: "1,5", unit: "l", role: "mystery", original_text: "Farinha T65" }));
    expect(item.quantity).toEqual(exactQuantity(1.5, "L"));
    expect(item.role).toBe("other");
    expect(item.note).toBe("");
  });
});

describe("formulaFromServed", () => {
  it("rebuilds an editable formula from a served version dict", () => {
    const result = formulaFromServed({
      anchor: { kind: "flour" },
      basis_g: 1000,
      standardized: true,
      ingredients: [{ sku: "FARINHA-T65", name: "Farinha T65", role: "flour", quantity: exactQuantity(1000), composition: "additional", grams_per_unit: null }],
    });
    expect(result.ingredients[0]).toMatchObject({ sku: "FARINHA-T65", quantity: exactQuantity(1000), role: "flour" });
    expect(result.standardized).toBe(true);
  });

  it("degrades a broken dict to an empty flour formula", () => {
    expect(formulaFromServed({})).toEqual(emptyFormula());
  });
});

describe("steps and unmatched", () => {
  it("round-trips steps through the textarea, dropping blank lines", () => {
    expect(stepsFromText("Autólise 40 min\n\n  Sova  \n")).toEqual([{ name: "Autólise 40 min" }, { name: "Sova" }]);
    expect(stepsToText([{ name: "a" }, { name: "b" }])).toBe("a\nb");
  });

  it("keeps instructions, target time, temperature and note of a step whose name stays", () => {
    const blank = { temperature_celsius: null, temperature_display: "" };
    const previous = [
      { name: "Sova", instructions: "Até o ponto de véu.", target_seconds: 600, target_display: "10 min", ...blank, note: "" },
      {
        name: "Forno", instructions: "", target_seconds: null, target_display: "",
        temperature_celsius: 230, temperature_display: "230 °C", note: "Vapor no início.",
      },
    ];
    expect(stepsFromText("Autólise\nForno\nSova", previous)).toEqual([
      { name: "Autólise" },
      { name: "Forno", temperature_celsius: 230, note: "Vapor no início." },
      { name: "Sova", instructions: "Até o ponto de véu.", target_seconds: 600 },
    ]);
  });

  it("copies projected steps into the write shape, without display fields or blanks", () => {
    expect(
      stepsForPayload([
        {
          name: "Sova", instructions: "Até o véu.", target_seconds: 600, target_display: "10 min",
          temperature_celsius: null, temperature_display: "", note: "",
        },
        {
          name: "Câmara", instructions: "", target_seconds: null, target_display: "",
          temperature_celsius: 0, temperature_display: "0 °C", note: "",
        },
      ]),
    ).toEqual([{ name: "Sova", instructions: "Até o véu.", target_seconds: 600 }, { name: "Câmara", temperature_celsius: 0 }]);
  });

  it("unmatchedItems lists lens rows without a matched sku", () => {
    const rows = [lensItem(), lensItem({ sku: "", name: "castanha", matched: false }), lensItem({ sku: "X", matched: false })];
    expect(unmatchedItems(rows).map((row) => row.name)).toEqual(["castanha", "Farinha T65"]);
  });

  it("originLines renders what was informed without inventing", () => {
    expect(originLines(null)).toEqual([]);
    expect(originLines({})).toEqual([]);
    expect(
      originLines({
        yield_quantity: "2",
        yield_unit: "kg",
        items: [
          { name: "farine T65", quantity: "1000", unit: "g" },
          { name: "eau", quantity: 700 },
          { name: "sel", quantity: 20, unit: "g" },
          { garbage: true },
        ],
        text: "ignored when items exist",
      }),
    ).toEqual(["Rendimento 2\u00a0kg", "farine T65: 1000\u00a0g", "eau: 700", "sel: 20\u00a0g"]);
    expect(originLines({ text: "1 kg farine\n700 g eau\n" })).toEqual(["1 kg farine", "700 g eau"]);
  });

  it("errorField reads the canonical dialect", () => {
    expect(errorField({ detail: "x", field: "output_sku" })).toBe("output_sku");
    expect(errorField({ detail: "x" })).toBe("");
    expect(errorField("nope")).toBe("");
  });
});

// ── Inventário ──────────────────────────────────────────────────────────────
describe("filterEntries", () => {
  const entries = [
    card(),
    card({ ref: "brioche", name: "Brioche", kind: "viennoiserie", output_sku: "", output_name: "", draft_count: 1 }),
    card({ ref: "creme-pat", name: "Creme pâtissier", kind: "cream", output_sku: "CREME-PAT", output_name: "Creme", draft_count: 2 }),
  ];

  it("matches on name, ref, sku and product name, case-insensitively", () => {
    expect(filterEntries(entries, "BRIO", "", false, false).map((e) => e.ref)).toEqual(["brioche"]);
    expect(filterEntries(entries, "creme-pat", "", false, false).map((e) => e.ref)).toEqual(["creme-pat"]);
    expect(filterEntries(entries, "pao-camp", "", false, false).map((e) => e.ref)).toEqual(["pao-campanha"]);
    expect(filterEntries(entries, "800 g", "", false, false).map((e) => e.ref)).toEqual(["pao-campanha"]);
  });

  it("filters by kind and by the two toggles", () => {
    expect(filterEntries(entries, "", "cream", false, false).map((e) => e.ref)).toEqual(["creme-pat"]);
    expect(filterEntries(entries, "", "", true, false).map((e) => e.ref)).toEqual(["brioche"]);
    expect(filterEntries(entries, "", "", false, true).map((e) => e.ref)).toEqual(["brioche", "creme-pat"]);
    expect(filterEntries(entries, "", "", true, true).map((e) => e.ref)).toEqual(["brioche"]);
  });

  it("returns everything with no filters", () => {
    expect(filterEntries(entries, "  ", "", false, false)).toHaveLength(3);
  });

  it("'Não conferidas' keeps pending and changed, never the confirmed or the unpublished", () => {
    const reviewed = [
      card({ ref: "a", review_status: "pending" }),
      card({ ref: "b", review_status: "changed" }),
      card({ ref: "c", review_status: "confirmed" }),
      card({ ref: "d", review_status: "" }),
    ];
    expect(filterEntries(reviewed, "", "", false, false, false, true).map((e) => e.ref)).toEqual(["a", "b"]);
    expect(filterEntries(reviewed, "", "", false, false, false, false)).toHaveLength(4);
  });

  it("bookQuery sends unreviewed only when asked", () => {
    expect(bookQuery("", "", false, { unreviewed: true })).toEqual({ unreviewed: "1" });
    expect(bookQuery("", "", false, { unreviewed: false })).toEqual({});
  });

  it("'Favoritas' keeps only the operator's starred entries, combined with the other filters", () => {
    const starred = [
      card({ is_favorite: true }),
      card({ ref: "brioche", name: "Brioche", kind: "viennoiserie", output_sku: "", output_name: "", is_favorite: true }),
      card({ ref: "creme-pat", name: "Creme pâtissier", kind: "cream", output_sku: "CREME-PAT", output_name: "Creme" }),
    ];
    expect(filterEntries(starred, "", "", false, false, true).map((e) => e.ref)).toEqual(["pao-campanha", "brioche"]);
    expect(filterEntries(starred, "", "", true, false, true).map((e) => e.ref)).toEqual(["brioche"]);
    expect(filterEntries(starred, "", "cream", false, false, true)).toEqual([]);
    expect(filterEntries(starred, "", "", false, false, false)).toHaveLength(3);
  });

  it("the star is a toggle: fixed name with the recipe, hint says what the tap does", () => {
    expect(favoriteToggleLabel("Massa Tradição")).toBe("Favorita: Massa Tradição");
    expect(favoriteToggleLabel("  ")).toBe("Favorita");
    expect(favoriteActionHint(false)).toBe("Marcar como favorita");
    expect(favoriteActionHint(true)).toBe("Tirar das favoritas");
    for (const text of [favoriteToggleLabel("Pão"), favoriteActionHint(true), favoriteActionHint(false)]) {
      expect(text).not.toMatch(/[—–]/);
    }
  });

  it("bookQuery omits empty filters", () => {
    expect(bookQuery("", "", false)).toEqual({});
    expect(bookQuery(" pão ", "bread", true)).toEqual({ q: "pão", kind: "bread", archived: "1" });
    expect(bookQuery("", "", false, {
      withoutSku: true,
      withDraft: true,
      favorites: true,
      sort: "name",
      page: 2,
    })).toEqual({ without_sku: "1", with_draft: "1", favorites: "1", sort: "name", page: "2" });
  });
});

// ── Comparação ──────────────────────────────────────────────────────────────
describe("compareQuery / comparePath", () => {
  it("builds the a/b query in the <ref>@<n> dialect", () => {
    expect(compareQuery("croissant", 2, "croissant", 3)).toEqual({ a: "croissant@2", b: "croissant@3" });
    expect(comparePath("croissant", 2, "brioche", 1)).toBe("/recipes/compare?a=croissant%402&b=brioche%401");
    expect(comparePath("croissant", 2)).toBe("/recipes/compare?a=croissant%402");
  });
});

// ── Foto ────────────────────────────────────────────────────────────────────
describe("downscaleTarget", () => {
  it("never upscales", () => {
    expect(downscaleTarget(800, 600)).toEqual({ width: 800, height: 600, scale: 1 });
    expect(downscaleTarget(1600, 1200)).toEqual({ width: 1600, height: 1200, scale: 1 });
  });

  it("fits the longest edge to 1600 keeping the ratio, in both orientations", () => {
    expect(downscaleTarget(4000, 3000)).toEqual({ width: 1600, height: 1200, scale: 0.4 });
    expect(downscaleTarget(3000, 4000)).toEqual({ width: 1200, height: 1600, scale: 0.4 });
    const odd = downscaleTarget(4032, 3024);
    expect(odd.width).toBe(1600);
    expect(odd.height).toBe(1200);
  });

  it("accepts a custom edge and survives zero", () => {
    expect(downscaleTarget(1000, 500, 100)).toEqual({ width: 100, height: 50, scale: 0.1 });
    expect(downscaleTarget(0, 0)).toEqual({ width: 0, height: 0, scale: 1 });
  });

  it("splits a data url into media type and base64 payload", () => {
    expect(splitDataUrl("data:image/jpeg;base64,AAAA")).toEqual({ media_type: "image/jpeg", data_base64: "AAAA" });
    expect(splitDataUrl("nope")).toBeNull();
    expect(outputMediaType("image/png")).toBe("image/png");
    expect(outputMediaType("image/heic")).toBe("image/jpeg");
  });
});

describe("recipeBook: modo de produção", () => {
  it("os filtros têm valor próprio e a consulta só leva o modo escolhido", () => {
    expect(PRODUCTION_MODE_FILTER_OPTIONS.map((option) => option.label)).toEqual(["Todos os modos", "Em lote", "Na hora"]);
    expect(PRODUCTION_MODE_FILTER_OPTIONS.every((option) => option.value !== "")).toBe(true);
    expect(bookQuery("", "", false, { mode: "made_to_order" })).toEqual({ mode: "made_to_order" });
    expect(bookQuery("", "", false, { mode: PRODUCTION_MODE_ALL })).toEqual({});
  });

  it("o recorte local acompanha o modo", () => {
    const base = { kind: "other", output_sku: "SP", output_name: "", draft_count: 0, is_favorite: false, review_status: "" };
    const entries = [
      { ...base, ref: "espresso", name: "Espresso", production_mode: "made_to_order" },
      { ...base, ref: "batard", name: "Bâtard", production_mode: "batch" },
    ] as never[];
    expect(filterEntries(entries, "", "", false, false, false, false, "made_to_order").map((e: { ref: string }) => e.ref)).toEqual(["espresso"]);
    expect(filterEntries(entries, "", "", false, false, false, false, PRODUCTION_MODE_ALL)).toHaveLength(2);
  });
});

describe("rendimento digitado (beta 05/11/2026, PROD-03)", () => {
  it("travels in machine format: 1500 is 1500, never 1,5", () => {
    expect(yieldPayload(1500)).toBe("1500");
    expect(yieldPayload(1.5)).toBe("1.5");
    expect(yieldPayload(null)).toBe("1");
    expect(yieldPayload(0)).toBe("1");
    expect(yieldNumberFromServed("1500")).toBe(1500);
    expect(yieldNumberFromServed("1.5")).toBe(1.5);
    expect(yieldNumberFromServed("")).toBeNull();
  });
});

describe("tempo e temperatura da etapa (beta 05/11/2026, PROD-19)", () => {
  it("says why a time is refused instead of dropping it", () => {
    expect(readStepMinutes("-15")).toEqual({ seconds: null, error: "O tempo precisa ser maior que zero." });
    expect(readStepMinutes("abc").error).toBe("Use só números, em minutos.");
    expect(readStepMinutes("1,5")).toEqual({ seconds: 90, error: "" });
    expect(readStepMinutes("")).toEqual({ seconds: null, error: "" });
  });

  it("refuses an oven no kitchen has", () => {
    expect(readStepTemperature("9999").error).toBe(
      `Use uma temperatura entre ${STEP_TEMPERATURE_RANGE.min} e ${STEP_TEMPERATURE_RANGE.max} °C.`,
    );
    expect(readStepTemperature("230")).toEqual({ celsius: 230, error: "" });
    expect(readStepTemperature("-18")).toEqual({ celsius: -18, error: "" });
    expect(readStepTemperature("26,55")).toEqual({ celsius: 26.6, error: "" });
  });
});

describe("receitas que se leem (WP-F05)", () => {
  it("compareSides says which side is published and since when", () => {
    const sides = compareSides({
      a_title: "Pão (versão 1)", a_status: "superseded", a_status_label: "Substituída", a_is_current: false, a_when_display: "publicada 02/10/2026 05:40",
      b_title: "Pão (versão 2)", b_status: "published", b_status_label: "Publicada", b_is_current: true, b_when_display: "publicada 18/11/2026 06:10",
      rows: [],
      metrics: [],
    });
    expect(sides.map((side) => [side.key, side.statusLabel, side.isCurrent, side.when])).toEqual([
      ["a", "Substituída", false, "publicada 02/10/2026 05:40"],
      ["b", "Publicada", true, "publicada 18/11/2026 06:10"],
    ]);
  });

  it("versionUsage finds the executed batches of a version, never a version without batches", () => {
    const row = (number: number | null, batches: number) => ({
      version_ref: "", version_number: number, is_versioned: number != null, label: "", batches,
      batches_display: batches === 1 ? "1 lote" : `${batches} lotes`, planned_display: "", finished_display: "",
      loss_display: "", yield_pct: "", yield_display: batches ? "96%" : "", started_assumed_batches: 0, avg_loss: "",
      avg_loss_display: "", loss_pct_display: "", summary_display: "", quality: [],
    });
    const usage = {
      date_from: "", date_to: "", bake_loss_basis: "", caveats: [],
      versions: [row(2, 12), row(1, 0)],
      unversioned: row(null, 4),
    };
    expect(versionUsageLine(versionUsage(usage, 2))).toBe("12 lotes · aproveitamento 96%");
    expect(versionUsage(usage, 1)).toBeNull();
    expect(versionUsage(usage, 3)).toBeNull();
    expect(versionUsage(null, 2)).toBeNull();
    expect(versionUsageLine(null)).toBe("");
  });

  it("purchaseMaterialsHref opens the materials of the Compras, or nothing without it", () => {
    expect(purchaseMaterialsHref("https://compras.exemplo.test/")).toBe("https://compras.exemplo.test/base/materials");
    expect(purchaseMaterialsHref("https://compras.exemplo.test")).toBe("https://compras.exemplo.test/base/materials");
    expect(purchaseMaterialsHref("")).toBe("");
  });
});
