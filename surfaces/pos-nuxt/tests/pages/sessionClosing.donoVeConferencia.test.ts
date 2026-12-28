import { describe, expect, it } from "vitest";
import { mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";

// A gerência fecha o dia às cegas; o dono lê a conferência depois. O servidor já
// mandava o esperado, o contado e a diferença a quem a loja deixa ver, mas a tela os
// escondia assim que o dia fechava: nesta tela, o dono nunca chegava a lê-los.

const CLOSED: DayClosingProjection = {
  today: "2026-12-28",
  today_display: "28/12/2026",
  items: [{ sku: "BAG", name: "Baguete", qty_available: 0, classification: "keep", qty_expiring: 0, qty_nonconforming: 0 }],
  has_items: true,
  already_closed: true,
  existing_closing_display: "Fechado por joyce às 19:40",
  total_available: 0,
  production_summary: {},
  reconciliation_errors: [],
  pending_production: [],
  has_pending_production: false,
  upcoming_preorders: [],
  has_upcoming_preorders: false,
  cash_review: [{
    shift_id: 4,
    terminal_label: "PDV principal",
    closed_display: "Fechado às 19:32 por joyce",
    causes: [],
    counted_display: "R$ 480,00",
    counted_q: 48000,
    difference_display: "-R$ 20,00",
    verdict: "outside",
    verdict_display: "Fora da tolerância de R$ 2,00",
    noncash: [{
      method: "card", label: "Cartão", counted_display: "R$ 1.230,00", counted_q: 123000, reports_q: [123000],
      expected_display: "R$ 1.250,00", difference_display: "-R$ 20,00",
      verdict: "outside", verdict_display: "Fora da tolerância de R$ 6,25",
    }],
  }],
};

let served: DayClosingProjection = CLOSED;
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: served }));

async function open(closing: DayClosingProjection) {
  served = closing;
  clearNuxtData("day-closing");
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  return mountSuspended(ClosingPage);
}

const plain = (text: string) => text.replace(/\s+/g, " ");

describe("Fim do dia já fechado: o dono lê a conferência do caixa", () => {
  it("a gaveta e o cartão mostram esperado, contado, diferença e veredito", async () => {
    const page = await open(CLOSED);
    const review = page.find("[data-closing-cash-review]");
    expect(review.exists(), "a conferência do caixa está na tela do dia fechado").toBe(true);
    const text = plain(review.text());
    expect(text).toContain("Diferença: -R$ 20,00. Fora da tolerância de R$ 2,00");
    expect(text).toContain("Contado: R$ 480,00");
    const card = plain(review.find('[data-closing-noncash="card"]').text());
    expect(card).toContain("R$ 1.250,00");
    expect(card).toContain("Fora da tolerância de R$ 6,25");
  });

  it("o resto do passo do dia não volta depois de fechado", async () => {
    const page = await open(CLOSED);
    for (const mark of ["cash", "showcase", "production", "day", "cash-correct", "noncash-correct"]) {
      expect(page.find(`[data-closing-${mark}]`).exists(), mark).toBe(false);
    }
  });

  it("quem a loja não deixa ver lê só o que já lia: o contado, sem diferença nem veredito", async () => {
    const page = await open({
      ...CLOSED,
      cash_review: [{
        ...CLOSED.cash_review![0]!,
        difference_display: "",
        verdict: "",
        verdict_display: "",
        noncash: [{ method: "card", label: "Cartão", counted_display: "R$ 1.230,00", counted_q: 123000, reports_q: [123000] }],
      }],
    });
    const review = page.find("[data-closing-cash-review]");
    expect(review.exists()).toBe(true);
    expect(review.find("[data-closing-cash-difference]").exists()).toBe(false);
    expect(plain(review.text())).not.toContain("tolerância");
  });
});
