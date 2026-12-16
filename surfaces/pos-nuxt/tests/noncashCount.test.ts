// O cartão e o Pix da venda mista contados às cegas no fechamento (dono, 16/12/2026, #5257).
import { describe, expect, it } from "vitest";

import { emptyNoncashCount, noncashCountBody, noncashCountError } from "~/presentation/cash";
import { noncashReviewLine } from "~/presentation/closing";

describe("conferência de cartão e Pix no fechamento", () => {
  it("manda só as maquininhas preenchidas, e o Pix em branco vale zero", () => {
    expect(noncashCountBody({ card: ["1.000,00", " ", "230,00"], pix: "" })).toEqual({
      card: ["1.000,00", "230,00"],
      pix: "0",
    });
    expect(noncashCountBody(emptyNoncashCount())).toEqual({ card: [], pix: "0" });
  });

  it("acusa o valor ilegível de qualquer campo, e só ele", () => {
    expect(noncashCountError({ card: ["12,,30"], pix: "" })).toContain("Valor ilegível");
    expect(noncashCountError({ card: ["1.230,00"], pix: "abc" })).toContain("Valor ilegível");
    expect(noncashCountError({ card: ["1.230,00", ""], pix: "30" })).toBe("");
  });

  it("quem fecha lê o que digitou; quem vê a diferença lê esperado e diferença", () => {
    expect(noncashReviewLine({ method: "card", label: "Cartão", counted_display: "R$ 1.230,00" })).toBe(
      "Cartão: contado R$ 1.230,00",
    );
    expect(
      noncashReviewLine({
        method: "card",
        label: "Cartão",
        counted_display: "R$ 1.230,00",
        expected_display: "R$ 1.250,00",
        difference_display: "-R$ 20,00",
      }),
    ).toBe("Cartão: contado R$ 1.230,00, esperado R$ 1.250,00, diferença -R$ 20,00");
  });
});
