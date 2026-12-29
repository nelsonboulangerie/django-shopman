import { describe, expect, it } from "vitest";

import {
  closingCountOrder,
  countedItems,
  allQuantitiesFilled,
  buildQuantitiesPayload,
  closingBadge,
  firstUnfilledItemName,
  pendingStatusDisplay,
  productionRows,
  sanitizeQtyInput,
} from "../app/presentation/closing";
import type { ClosingItemProjection, ClosingPendingProduction } from "../app/types/closing";

const item = (sku: string, classification = "neutral"): ClosingItemProjection => ({
  sku,
  name: sku,
  qty_available: 1,
  classification,
});

describe("presentation/closing — fechamento do dia (contagem cega)", () => {
  it("deriva a badge de classification — o LOTE decide (C4), sem jargão D-1", () => {
    expect(closingBadge("expired").label).toBe("Vira perda");
    expect(closingBadge("mixed").label).toBe("Parte vence");
    expect(closingBadge("keep").label).toBe("Fica");
    expect(closingBadge("unknown").label).toBe("Fica");
    expect(closingBadge("expired").label).not.toContain("D-1");
  });

  it("mapeia production_summary em linhas ordenadas pelo nome, com o código de quem não tem nome", () => {
    const rows = productionRows({
      croissant: { recipe_ref: "croissant", output_sku: "CROIS", planned: 10, finished: 8, loss: 2 },
      baguete: { recipe_ref: "baguete", output_sku: "BAG", planned: 5, finished: 5 },
    }, { CROIS: "Croissant" });
    expect(rows).toEqual([
      { sku: "BAG", name: "BAG", planned: 5, finished: 5, loss: 0 },
      { sku: "CROIS", name: "Croissant", planned: 10, finished: 8, loss: 2 },
    ]);
    expect(productionRows(null)).toEqual([]);
  });

  it("marca produção pendente atrasada como o Admin fazia", () => {
    const row = { status_label: "Planejada", is_overdue: true } as ClosingPendingProduction;
    expect(pendingStatusDisplay(row)).toBe("Planejada (atrasada)");
    expect(pendingStatusDisplay({ ...row, is_overdue: false })).toBe("Planejada");
  });

  it("sanitiza a contagem para dígitos", () => {
    expect(sanitizeQtyInput("12a")).toBe("12");
    expect(sanitizeQtyInput("-3")).toBe("-3");
    expect(sanitizeQtyInput("")).toBe("");
  });

  // Beta 05/11 (PDV-12): "3,5" colava os dígitos e virava 35, dez vezes a sobra.
  it("corta no separador em vez de juntar os dígitos", () => {
    expect(sanitizeQtyInput("3,5")).toBe("3");
    expect(sanitizeQtyInput("-3,5abc😀")).toBe("-3,5abc😀");
    expect(sanitizeQtyInput("12.0")).toBe("12");
    expect(sanitizeQtyInput(",5")).toBe("");
  });

  it("só libera o envio quando toda linha tem contagem explícita", () => {
    const items = [item("PAO"), item("CROIS")];
    expect(allQuantitiesFilled(items, {})).toBe(false);
    expect(allQuantitiesFilled(items, { PAO: "2" })).toBe(false);
    expect(allQuantitiesFilled(items, { PAO: "2", CROIS: "" })).toBe(false);
    expect(allQuantitiesFilled(items, { PAO: "2", CROIS: "0" })).toBe(true);
    expect(allQuantitiesFilled([], {})).toBe(false);
  });

  it("monta o payload sku→qty normalizado", () => {
    const items = [item("PAO"), item("CROIS")];
    expect(buildQuantitiesPayload(items, { PAO: "02", CROIS: "0" })).toEqual({ PAO: "2", CROIS: "0" });
  });

  // A dica acusa O ITEM, não "todos": um "1,5" colado deixava a tela
  // aparentemente preenchida e a dica mandava procurar sem dizer onde.
  it("aponta o primeiro item cuja contagem não vale", () => {
    const items = [item("PAO"), item("CROIS")];
    expect(firstUnfilledItemName(items, { PAO: "2", CROIS: "1,5" })).toBe("CROIS");
    expect(firstUnfilledItemName(items, { CROIS: "3" })).toBe("PAO");
    expect(firstUnfilledItemName(items, { PAO: "2", CROIS: "0" })).toBe("");
    expect(firstUnfilledItemName([], {})).toBe("");
  });

  it("a dica prefere o nome do item e cai no SKU quando não há nome", () => {
    const semNome = { ...item("PAO"), name: "" };
    expect(firstUnfilledItemName([semNome], {})).toBe("PAO");
  });
});

describe("closingCountOrder / countedItems", () => {
  const item = (sku: string, name: string) => ({ sku, name, qty_available: 1, classification: "keep", qty_expiring: 0, qty_nonconforming: 0 });

  it("ordena pelo nome da etiqueta, não pelo SKU", () => {
    expect(closingCountOrder([item("A", "Éclair"), item("B", "Baguete"), item("C", "Croissant")]).map((i) => i.name))
      .toEqual(["Baguete", "Croissant", "Éclair"]);
  });

  it("conta só o que tem número que vale", () => {
    const items = [item("A", "a"), item("B", "b"), item("C", "c")];
    expect(countedItems(items, { A: "0", B: "", C: "1,5" })).toBe(1);
  });
});
