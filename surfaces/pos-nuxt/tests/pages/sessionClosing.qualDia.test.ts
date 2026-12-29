import { flushPromises } from "@vue/test-utils";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { getQuery } from "h3";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { computed, ref } from "vue";

import ClosingPage from "~/pages/session/closing.vue";
import { closingDayNotice } from "~/presentation/closing";
import type { ClosingDayOption } from "~/types/closing";
import type { POSProjection } from "~/types/pos";

import { makeProjection } from "../composables/_posSaleHarness";

// Quem abre o Fim do dia com um dia esquecido escolhe qual fechar (#6091).

const { call } = vi.hoisted(() => ({ call: vi.fn(async () => ({ ok: true })) }));
const terminal = ref<POSProjection>();
mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => terminal.value), shift: ref({ count: 0 }), actions: computed(() => []),
  station: ref({ ready: true }), pending: ref(false), refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("usePosAction", () => () => ({ call }));
mockNuxtImport("useConfirm", () => () => async () => true);

const TODAY = "2026-12-28";
let options: ClosingDayOption[] = [];
registerEndpoint("/api/v1/backstage/closing/", (event) => {
  const today = String(getQuery(event).closing_date || TODAY);
  return { closing: {
    today, today_display: today.split("-").reverse().join("/"),
    items: [{ sku: "BAG", name: "Baguete", classification: "keep" }], has_items: true,
    already_closed: false, existing_closing_display: "", reconciliation_errors: [], pending_production: [],
    has_pending_production: false, upcoming_preorders: [], has_upcoming_preorders: false, days_to_close: options,
  } };
});

async function open(route = "/session/closing") {
  clearNuxtData();
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  const page = await mountSuspended(ClosingPage, { route });
  await flushPromises();
  return page;
}

const day = (date: string, isClosed = false): ClosingDayOption => ({ date, closed: isClosed });
const plain = (text: string) => text.replace(/\s+/g, " ").trim();
type Page = Awaited<ReturnType<typeof open>>;
const choices = (page: Page) => page.findAll("[data-closing-day]").map((choice) => choice.attributes("aria-label"));
const notice = (page: Page) => page.findAll("[data-closing-day-notice]").map((alert) => plain(alert.text())).join();

describe("Fim do dia: qual dia fechar", () => {
  beforeEach(() => {
    options = [];
    terminal.value = makeProjection({ has_open_cash_session: false, can_close_day: true }) as POSProjection;
  });

  it("com ontem esquecido, pergunta antes da contagem; ontem vem primeiro", async () => {
    options = [day("2026-12-27"), day(TODAY)];
    const page = await open();
    expect(page.find("[data-closing-day-choice]").exists(), "a pergunta está na tela").toBe(true);
    expect(page.text()).toContain("Qual dia você vai fechar?");
    expect(page.text()).toContain("Ontem ficou sem fechamento.");
    expect(choices(page)).toEqual(["Ontem: Domingo, 27/12", "Hoje: Segunda, 28/12"]);
    expect(page.find("[data-closing-day]").attributes("href")).toBe("/session/closing?day=2026-12-27");
    expect(page.find("[data-closing-count]").exists()).toBe(false);
  });

  it("sem dia esquecido, abre direto na contagem", async () => {
    const page = await open();
    expect(page.find("[data-closing-day-choice]").exists()).toBe(false);
    expect(page.find("[data-closing-count]").exists()).toBe(true);
    expect(page.find("[data-closing-day-notice]").exists()).toBe(false);
  });

  it("mais de um dia, com feriado no meio: o mais antigo primeiro", async () => {
    options = [day("2026-12-24"), day("2026-12-26"), day(TODAY, true)];
    const page = await open();
    expect(page.text()).toContain("2 dias ficaram sem fechamento. Comece pelo mais antigo.");
    expect(choices(page)).toEqual(["Sem fechamento: Quinta, 24/12", "Sem fechamento: Sábado, 26/12", "Hoje, já fechado: Segunda, 28/12"]);
  });

  it("ontem escolhido: conta ontem, dá para trocar, e depois diz que falta hoje", async () => {
    options = [day("2026-12-27"), day(TODAY)];
    const before = await open("/session/closing?day=2026-12-27");
    expect(before.find("[data-closing-count]").exists()).toBe(true);
    expect(notice(before)).toContain("Fechar o dia 27/12");
    expect(notice(before)).toContain("Conte o que sobrou de ontem.");
    expect(notice(before)).toContain("Trocar o dia");

    expect(closingDayNotice([day(TODAY)], "2026-12-27", true)).toBe("Falta fechar hoje, 28/12, no fim do dia.");
  });

  it("hoje escolhido: avisa que ontem continua sem fechamento", async () => {
    options = [day("2026-12-27"), day(TODAY)];
    const page = await open(`/session/closing?day=${TODAY}`);
    expect(notice(page)).toContain("Ontem, 27/12, continua sem fechamento. Dá para fechar até o fim de hoje.");
  });

  // [dia escolhido, dia do caixa aberto, abriu antes de hoje, a contagem da gaveta aparece]
  it.each([
    ["2026-12-24", "27/12", true, false],
    ["2026-12-24", "28/12", false, false],
    ["2026-12-27", "27/12", true, true],
    [TODAY, "27/12", true, false],
    [TODAY, "28/12", false, true],
  ])("fechar %s com o caixa de %s aberto: só o caixa do dia se conta", async (chosen, drawer, before, counts) => {
    options = [day("2026-12-24"), day("2026-12-27"), day(TODAY)];
    terminal.value = makeProjection({
      has_open_cash_session: true, can_close_day: true,
      cash_runtime: { has_open_shift: true, opened_before_today: before, opened_day_display: drawer } as POSProjection["cash_runtime"],
    }) as POSProjection;
    const page = await open(`/session/closing?day=${chosen}`);
    expect(page.find("[data-closing-cash-count]").exists()).toBe(counts);
    expect(notice(page).includes(`O caixa aberto é de ${drawer}: ele não é contado nem fechado aqui.`)).toBe(!counts);
    expect(notice(page).includes(`Fechar o caixa de ${drawer}`), "o caminho para o caixa de um dia que passou").toBe(!counts && before);
  });
});
