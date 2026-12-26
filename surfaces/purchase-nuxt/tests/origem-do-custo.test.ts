// Todo preço de custo diz de onde veio e de quando é (#5972).
import { describe, expect, it } from "vitest";

import * as purchase from "../app/presentation/purchase";
import type { CostOrigin } from "../app/types/purchase";

function label(origin: Partial<CostOrigin> | null): string {
  return purchase.costOriginLabel({ origin: origin && ({ kind: "invoice", date: "2026-10-10", matchesCost: true, ...origin } as CostOrigin) });
}

describe("costOriginLabel", () => {
  it("diz o tipo e a data do preço", () => {
    expect(label({})).toBe("Nota de 10/10/2026");
    expect(label({ kind: "quote" })).toBe("Cotação de 10/10/2026");
    expect(label({ kind: "typed" })).toBe("Digitado em 10/10/2026");
    // A nota que não disse o dia fica com o mês, que é certo.
    expect(label({ date: "2026-08" })).toBe("Nota de 08/2026");
  });

  it("sem origem diz que não há, e origem de outro preço não passa pela deste", () => {
    expect(label(null)).toBe("Sem origem registrada");
    expect(label({ matchesCost: false })).toBe("A origem registrada é de outro preço");
  });
});

describe("costOriginReady", () => {
  it("só libera o salvar com tipo e data completa", () => {
    expect(purchase.costOriginReady({ kind: "", date: "2026-10-10" })).toBe(false);
    expect(purchase.costOriginReady({ kind: "quote", date: "" })).toBe(false);
    expect(purchase.costOriginReady({ kind: "quote", date: "2026-10-10" })).toBe(true);
  });
});
