import { expect, it } from "vitest";
import { mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";

// Dia fechado: o dono lê a conferência; o servidor só a manda a ele (test_conferencia_do_caixa_so_do_dono.py).
const REVIEW = {
  shift_id: 4, terminal_label: "PDV principal", closed_display: "Fechado às 19:32", causes: [],
  expected_display: "-R$ 20,00", counted_display: "R$ 80,00", counted_q: 8000, difference_display: "+R$ 100,00",
  late_display: "Aberto em 26/12, contado em 27/12 às 7h.",
  noncash: [{ method: "card", label: "Cartão", counted_display: "R$ 1.230,00", expected_display: "R$ 1.250,00", difference_display: "-R$ 20,00" }],
};
const CLOSED = { today: "2026-12-28", items: [], already_closed: true, reconciliation_errors: [], pending_production: [] };

async function open(closing: object | null) {
  registerEndpoint("/api/v1/backstage/closing/", () => {
    if (!closing) throw createError({ statusCode: 403 });
    return { closing };
  });
  clearNuxtData("day-closing");
  return mountSuspended(ClosingPage);
}

it("dono: a gaveta e o cartão com esperado, contado e diferença, sem o resto do passo do dia", async () => {
  const page = await open({ ...CLOSED, cash_review: [REVIEW] });
  const text = page.text().replace(/\s+/g, " ");
  expect(text).toContain("Diferença: +R$ 100,00");
  expect(text).toContain(REVIEW.late_display);
  expect(text).toContain("Esperado: -R$ 20,00. Contado: R$ 80,00");
  expect(text).toContain("Cartão: contado R$ 1.230,00, esperado R$ 1.250,00, diferença -R$ 20,00");
  for (const mark of ["cash", "showcase", "production", "day", "cash-correct", "noncash-correct"]) {
    expect(page.find(`[data-closing-${mark}]`).exists(), mark).toBe(false);
  }
});

it.each([["gerente", CLOSED, "Dia fechado"], ["operador", null, "Fechamento é do gerente"]])(
  "%s: nem esperado, nem contado, nem diferença", async (_pessoa, closing, shown) => {
    const page = await open(closing);
    expect(page.text()).toContain(shown);
    expect(page.text()).not.toMatch(/esperado|contado|diferença|tolerância/i);
  });

it("a produção do dia: a tela escreve as linhas na ordem do servidor e diz quantas não deu para ler", async () => {
  const line = (sku: string, name: string) => ({ recipe_ref: sku, sku, name, planned: 10, finished: 8, loss: 2 });
  const text = (await open({ ...CLOSED, production_lines: [line("ZZ", "Éclair"), line("AA", "AA")], production_unread: 3 })).text();
  expect(text.replace(/\s+/g, " ")).toMatch(/3 linhas gravadas não puderam ser lidas\..*Éclair ZZ ?10 ?8 ?2.*AA ?10 ?8 ?2/);
  const unread = (await open({ ...CLOSED, production_lines: [], production_unread: 1 })).text();
  expect([unread.includes("1 linha gravada não pôde ser lida."), unread.includes("Sem produção registrada")]).toEqual([true, false]);
});
