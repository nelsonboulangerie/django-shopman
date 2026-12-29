import { mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { beforeEach, expect, it, vi } from "vitest";

import ClosingPage from "~/pages/session/closing.vue";

// Só o dono recebe `cash_review_state` (test_conferencia_que_nao_deu_para_ler.py).
const REVIEW = { shift_id: 4, terminal_label: "PDV", closed_display: "", counted_display: "R$ 80,00", expected_display: "R$ 100,00", causes: [] };
const FAILED = "Não consegui ler a conferência de 28/12. Tente de novo.";

let answer: object = {};
let reads = 0;
registerEndpoint("/api/v1/backstage/closing/", () => {
  reads += 1;
  return { closing: { today: "2026-12-28", items: [], already_closed: true, reconciliation_errors: [], pending_production: [], ...answer } };
});

async function open(next: object) {
  answer = next;
  clearNuxtData();
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  return mountSuspended(ClosingPage, { route: "/session/closing" });
}

beforeEach(() => { reads = 0; });

it("a leitura falhou: a tela diz, e \"Tentar de novo\" lê outra vez e mostra o quadro", async () => {
  const page = await open({ cash_review_state: "unreadable" });
  const alert = page.find("[data-closing-cash-review-failed]");
  expect(alert.exists(), "o aviso está na tela").toBe(true);
  expect(alert.text()).toContain(FAILED);
  answer = { cash_review_state: "ready", cash_review: [REVIEW] };
  await alert.find("button").trigger("click");
  await vi.waitFor(() => expect(page.find("[data-closing-cash-review]").exists()).toBe(true));
  expect(reads).toBe(2);
  expect(page.text()).not.toContain(FAILED);
});

it.each([
  ["há conferência", { cash_review_state: "ready", cash_review: [REVIEW] }],
  ["não houve turno", { cash_review_state: "empty", cash_review: [] }],
  ["quem lê é a gerência", {}],
])("%s: sem o aviso", async (_case, next) => {
  expect((await open(next)).text()).not.toContain(FAILED);
});
