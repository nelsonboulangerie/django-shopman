import { mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { getQuery } from "h3";
import { beforeEach, expect, it } from "vitest";

import ClosingPage from "~/pages/session/closing.vue";
import { closingReviewLabel } from "~/presentation/closing";

// Só o dono recebe `last_closed_day` (test_conferencia_do_ultimo_dia_fechado.py).
const TODAY = "2026-12-29";
const REVIEW = { shift_id: 4, terminal_label: "PDV", closed_display: "", counted_display: "R$ 80,00", expected_display: "R$ 100,00", causes: [] };

let lastClosed: string | undefined;
let review: object[] | undefined;
let pending: { date: string; closed: boolean }[] = [];
registerEndpoint("/api/v1/backstage/closing/", (event) => {
  const today = String(getQuery(event).closing_date || TODAY);
  const closed = today === lastClosed;
  const owner = lastClosed !== undefined;
  return { closing: {
    today, items: [], already_closed: closed, reconciliation_errors: [], pending_production: [], last_closed_day: lastClosed,
    days_to_close: pending.length || closed ? [...pending, { date: TODAY, closed: false }] : [], cash_review: closed ? review : [],
    cash_review_state: !owner ? undefined : !review ? "unreadable" : review.length ? "ready" : "empty",
    has_upcoming_preorders: true, upcoming_preorders: [{ date: "2026-12-30", date_display: "amanhã", orders_count: 1 }],
  } };
});

beforeEach(() => { pending = []; });

async function open(last: string | undefined, route = "/session/closing", quadro: object[] | null = [REVIEW]) {
  [lastClosed, review] = [last, quadro ?? undefined];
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

const TEXTS = ["O que pode explicar diferença na gaveta", "Sem conferência de caixa nesse dia.", "Não consegui ler a conferência de 28/12. Tente de novo."];
it.each([["ready", [REVIEW], 0], ["empty", [], 1], ["unreadable", null, 2]] as const)(
  "a conferência %s: o dono lê um texto só; a gerência, nenhum, nem o botão", async (_state, quadro, text) => {
    for (const forgotten of [[], [{ date: "2026-12-27", closed: false }]]) {
      pending = forgotten;
      const page = await open("2026-12-28", "/session/closing?day=2026-12-28", quadro as object[]);
      expect(TEXTS.filter((line) => page.text().includes(line))).toEqual([TEXTS[text]]);
      for (const route of ["", "?day=2026-12-27", `?day=${TODAY}`, "?day=2026-12-28"]) {
        const manager = await open(undefined, `/session/closing${route}`, quadro as object[]);
        expect(manager.find("[data-closing-review-day]").exists(), route).toBe(false);
        expect(TEXTS.filter((line) => manager.text().includes(line)), route).toEqual([]);
      }
    }
  });

it("com um dia pendente, o botão está na escolha do dia, e \"Voltar\" devolve à tela de onde o dono veio", async () => {
  pending = [{ date: "2026-12-28", closed: false }];
  const link = async (route: string) => {
    const button = (await open("2026-12-26", route)).find("[data-closing-review-day]");
    return button.exists() ? [button.text(), button.attributes("href")] : [];
  };
  const label = "Ver a conferência de sábado, 26/12";
  const review26 = "/session/closing?day=2026-12-26";
  expect(await link("/session/closing")).toEqual([label, review26]);
  expect(await link(review26)).toEqual(["Voltar", "/session/closing"]);
  for (const [day, back] of [["2026-12-28", "Voltar"], [TODAY, "Voltar para hoje"]]) {
    expect(await link(`/session/closing?day=${day}`)).toEqual([label, `${review26}&from=${day}`]);
    expect(await link(`${review26}&from=${day}`)).toEqual([back, `/session/closing?day=${day}`]);
  }
});

it("na virada do ano, a conferência de ontem diz o ano; o mesmo dia de outro ano não é ontem", () => {
  expect(closingReviewLabel?.("2026-12-31", "2027-01-01")).toBe("Ver a conferência de ontem, 31/12/2026");
  expect(closingReviewLabel("2025-12-28", "2026-12-29")).toBe("Ver a conferência de domingo, 28/12/2025");
});
