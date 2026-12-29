import { describe, expect, it } from "vitest";
import { mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";

// O dono lê a conferência depois do dia fechado; o servidor só a manda a ele.

const CLOSED: DayClosingProjection = {
  today: "2026-12-28", today_display: "28/12/2026",
  items: [], has_items: false, already_closed: true, total_available: 0,
  existing_closing_display: "Fechado por joyce às 19:40",
  production_summary: {}, reconciliation_errors: [], pending_production: [], has_pending_production: false,
  upcoming_preorders: [], has_upcoming_preorders: false,
  cash_review: [{
    shift_id: 4, terminal_label: "PDV principal", closed_display: "Fechado às 19:32 por joyce", causes: [],
    expected_display: "R$ 500,00", counted_display: "R$ 480,00", counted_q: 48000, difference_display: "-R$ 20,00",
    verdict: "outside", verdict_display: "Fora da tolerância de R$ 2,00",
    noncash: [{
      method: "card", label: "Cartão", counted_display: "R$ 1.230,00", counted_q: 123000, reports_q: [123000],
      expected_display: "R$ 1.250,00", difference_display: "-R$ 20,00",
      verdict: "outside", verdict_display: "Fora da tolerância de R$ 6,25",
    }],
  }],
};

let served: DayClosingProjection | null = CLOSED;
registerEndpoint("/api/v1/backstage/closing/", () => {
  if (!served) throw createError({ statusCode: 403 });
  return { closing: served };
});

async function open(closing: DayClosingProjection | null) {
  served = closing;
  clearNuxtData("day-closing");
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  return mountSuspended(ClosingPage);
}

const plain = (text: string) => text.replace(/\s+/g, " ");

describe("Fim do dia já fechado: o dono lê a conferência do caixa", () => {
  it("a gaveta e o cartão mostram esperado, contado, diferença e veredito", async () => {
    const review = (await open(CLOSED)).find("[data-closing-cash-review]");
    expect(review.exists(), "a conferência do caixa está na tela do dia fechado").toBe(true);
    const text = plain(review.text());
    expect(text).toContain("Diferença: -R$ 20,00. Fora da tolerância de R$ 2,00");
    expect(text).toContain("Esperado: R$ 500,00. Contado: R$ 480,00");
    expect(text).toContain("Cartão: contado R$ 1.230,00, esperado R$ 1.250,00, diferença -R$ 20,00. Fora da tolerância de R$ 6,25");
  });

  it("o resto do passo do dia não volta depois de fechado", async () => {
    const page = await open(CLOSED);
    for (const mark of ["cash", "showcase", "production", "day", "cash-correct", "noncash-correct"]) {
      expect(page.find(`[data-closing-${mark}]`).exists(), mark).toBe(false);
    }
  });

  // A tabela de quem lê o caixa na API: test_conferencia_do_caixa_so_do_dono.py.
  it.each([["gerente", { ...CLOSED, cash_review: undefined }, "Dia fechado"], ["operador", null, "Fechamento é do gerente"]])(
    "%s: nem esperado, nem contado, nem diferença", async (_pessoa, closing, shown) => {
      const page = await open(closing);
      expect(page.text()).toContain(shown);
      expect(page.find("[data-closing-cash-review]").exists()).toBe(false);
      expect(plain(page.text())).not.toMatch(/esperado|contado|diferença|tolerância/i);
    });
});
