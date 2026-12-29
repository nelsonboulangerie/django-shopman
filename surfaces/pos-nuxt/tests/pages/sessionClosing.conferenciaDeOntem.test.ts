import { mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { getQuery } from "h3";
import { expect, it } from "vitest";

import ClosingPage from "~/pages/session/closing.vue";
import { closingReviewLabel } from "~/presentation/closing";

// Só o dono recebe `last_closed_day` (test_conferencia_do_ultimo_dia_fechado.py).
const TODAY = "2026-12-29";
const REVIEW = { shift_id: 4, terminal_label: "PDV", closed_display: "", counted_display: "R$ 80,00", expected_display: "R$ 100,00", causes: [] };

let lastClosed: string | undefined;
let review: object[] | undefined;
registerEndpoint("/api/v1/backstage/closing/", (event) => {
  const today = String(getQuery(event).closing_date || TODAY);
  const closed = today !== TODAY;
  return { closing: {
    today, items: [], already_closed: closed, reconciliation_errors: [], pending_production: [], last_closed_day: lastClosed,
    days_to_close: closed ? [{ date: TODAY, closed: false }] : [], cash_review: closed ? review : [],
    has_upcoming_preorders: true, upcoming_preorders: [{ date: "2026-12-30", date_display: "amanhã", orders_count: 1 }],
  } };
});

async function open(last: string | undefined, route = "/session/closing", quadro: object[] | undefined = [REVIEW]) {
  [lastClosed, review] = [last, quadro];
  clearNuxtData();
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  return mountSuspended(ClosingPage, { route });
}

it.each([["2026-12-28", "Ver a conferência de ontem, 28/12"], ["2026-12-26", "Ver a conferência de sábado, 26/12"]])(
  "dono: o último dia fechado é %s", async (last, label) => {
    const button = (await open(last)).find("[data-closing-review-day]");
    expect(button.exists(), "o botão está na tela").toBe(true);
    expect(button.text()).toBe(label);
    expect(button.attributes("href")).toBe(`/session/closing?day=${last}`);
  });

it.each([["quem não é o dono", undefined], ["o dono sem nenhum dia fechado", ""]])("%s: sem botão", async (_who, last) => {
  expect((await open(last)).find("[data-closing-review-day]").exists()).toBe(false);
});

it("no dia que passou: o quadro, a volta e nenhum \"hoje\" que fale daquele dia", async () => {
  const page = await open("2026-12-28", "/session/closing?day=2026-12-28");
  expect(page.find("[data-closing-cash-review]").exists(), "o quadro está na tela").toBe(true);
  expect(page.find("[data-closing-cash-review]").text()).toContain("Esperado: R$ 100,00");
  expect(page.find("[data-closing-review-day]").exists(), "a volta está na tela").toBe(true);
  expect(page.find("[data-closing-review-day]").text()).toBe("Voltar para hoje");
  expect(page.find("[data-closing-review-day]").attributes("href")).toBe("/session/closing");
  expect(page.text()).toContain("Sem produção registrada nesse dia.");
  expect(page.text().replace("Voltar para hoje", "")).not.toMatch(/hoje/i);
});

it("dia sem caixa fechado: a tela diz, em vez de ficar sem o quadro", async () => {
  const page = await open("2026-12-28", "/session/closing?day=2026-12-28", []);
  expect(page.text()).toContain("Sem conferência de caixa nesse dia.");
});

it("na virada do ano, a conferência de ontem diz o ano; o mesmo dia de outro ano não é ontem", () => {
  expect(closingReviewLabel("2026-12-31", "2027-01-01")).toBe("Ver a conferência de ontem, 31/12/2026");
  expect(closingReviewLabel("2025-12-28", "2026-12-29")).toBe("Ver a conferência de domingo, 28/12/2025");
});
