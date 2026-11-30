// WP-E11 · Fechar e abrir o caixa: o pendurado pelo nome e as causas por turno.
import { describe, expect, it } from "vitest";

import { closePendenciesTitle } from "../app/presentation/cash";
import { shiftReviewHeading } from "../app/presentation/closing";
import { CASH_GESTURE_IGNORED_FIELDS, cashGestureSignature } from "../app/utils/cashGestureKey";

describe("o pendurado do fechamento", () => {
  it("conta pendências no vocabulário da suíte", () => {
    expect(closePendenciesTitle(1)).toBe("1 pendência no caixa");
    expect(closePendenciesTitle(3)).toBe("3 pendências no caixa");
  });

  it("conferir a lista de novo não faz do fechamento outro gesto", () => {
    expect(CASH_GESTURE_IGNORED_FIELDS).toContain("acknowledged_pending");
    const path = "/api/v1/backstage/pos/cash/close/";
    const antes = cashGestureSignature(path, { closing_amount: "100,00", notes: "", acknowledged_pending: [] });
    const depois = cashGestureSignature(path, { closing_amount: "100,00", notes: "", acknowledged_pending: ["tab:7"] });
    expect(depois).toBe(antes);
    // O valor contado continua mudando o gesto.
    expect(cashGestureSignature(path, { closing_amount: "90,00", notes: "" })).not.toBe(antes);
  });
});

describe("as causas por turno no fechamento do dia", () => {
  it("o título do turno diz o balcão e quem fechou", () => {
    expect(shiftReviewHeading({ terminal_label: "PDV principal", closed_display: "Fechado às 19:02 por joyce" }))
      .toBe("PDV principal · Fechado às 19:02 por joyce");
    expect(shiftReviewHeading({ terminal_label: "", closed_display: "Fechado às 19:02" })).toBe("Fechado às 19:02");
  });
});
