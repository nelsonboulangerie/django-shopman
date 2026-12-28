import { describe, expect, it } from "vitest";

import type { POSCartItem } from "../app/types/pos";
import { hasPendingLines, keepPendingLines, savedLinesOf } from "../app/utils/pendingLines";

const line = (line_id: string, extra: Partial<POSCartItem> = {}): POSCartItem => ({
  line_id, sku: line_id, name: line_id, price_q: 100, qty: 1, notes: "", ...extra,
});
const keep = (server: POSCartItem[], screen: POSCartItem[], saved: POSCartItem[]) =>
  keepPendingLines(server, screen, savedLinesOf(saved), () => "NOVA").items.map((item) => [item.line_id, item.qty, item.notes]);

describe("pendingLines: a comanda relida com o que falta gravar por cima", () => {
  it("nada pendente: vale a do servidor, com o que outra estação lançou, tirou ou transferiu", () => {
    const mine = [line("A"), line("B")];
    expect(keep([line("A"), line("C")], mine, mine)).toEqual([["A", 1, ""], ["C", 1, ""]]);
  });

  it("transferida enquanto a pessoa somava mais uma: a unidade nova fica, a que foi não volta", () => {
    expect(keep([], [line("A", { qty: 3 })], [line("A", { qty: 2 })])).toEqual([["NOVA", 1, ""]]);
  });

  it("quantidade e observação mudadas na tela ficam; a linha removida antes de ir à cozinha não volta", () => {
    const before = [line("A"), line("B")];
    expect(keep(before, [line("A", { qty: 3, notes: "sem sal" })], before)).toEqual([["A", 3, "sem sal"]]);
  });

  it("preço, autoria e cozinha não contam como mudança do operador", () => {
    const saved = savedLinesOf([line("A")]);
    expect(hasPendingLines([line("A", { price_q: 90, fired: true, kitchen_status: "done" })], saved)).toBe(false);
    expect(hasPendingLines([line("A", { discount: { value: 10, reason: "cortesia", type: "percent" } })], saved)).toBe(true);
  });
});
