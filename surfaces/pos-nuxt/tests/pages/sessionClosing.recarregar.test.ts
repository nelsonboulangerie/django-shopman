import { flushPromises } from "@vue/test-utils";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { computed, ref } from "vue";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";
import type { POSProjection } from "~/types/pos";

import { makeProjection } from "../composables/_posSaleHarness";

// Recarregar o Fim do dia (F5, atualização do app) apagava a contagem das sobras: a
// gerente contava a vitrine inteira de novo (#6319).

const { call, confirm } = vi.hoisted(() => ({ call: vi.fn(async () => ({ ok: true })), confirm: vi.fn(async () => true) }));
const terminal = ref<POSProjection>();
mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => terminal.value),
  shift: ref({ count: 0 }),
  actions: computed(() => []),
  station: ref({ ready: true }),
  pending: ref(false),
  refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("usePosAction", () => () => ({ call }));
mockNuxtImport("useConfirm", () => () => confirm);

let served: DayClosingProjection;
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: served }));

function day(overrides: Partial<DayClosingProjection> = {}): DayClosingProjection {
  return {
    today: "2026-12-28", today_display: "28/12/2026",
    items: [{ sku: "BAG", name: "Baguete", classification: "keep" }, { sku: "CRO", name: "Croissant", classification: "keep" }],
    has_items: true, expired_materials: [{ sku: "MASSA", name: "Massa Campagne", unit: "g", outcome: "" }],
    already_closed: false, existing_closing_display: "", reconciliation_errors: [], pending_production: [],
    has_pending_production: false, upcoming_preorders: [], has_upcoming_preorders: false, ...overrides,
  };
}

function useTerminal(terminalRef: string) {
  terminal.value = { ...makeProjection({ has_open_cash_session: false, can_close_day: true }), terminal_ref: terminalRef } as POSProjection;
}

/** Abre a página como o navegador a abre: sem nada em memória, só o que está no dispositivo. */
async function load(closing: DayClosingProjection = day()) {
  served = closing;
  clearNuxtData("day-closing");
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  const page = await mountSuspended(ClosingPage, { attachTo: document.body });
  await flushPromises();
  return page;
}

type Page = Awaited<ReturnType<typeof load>>;
const progress = (page: Page) => page.find("[data-count-progress]").text();
const value = (page: Page, label: string) => (page.find(`input[aria-label="${label}"]`).element as HTMLInputElement).value;

async function countAll(page: Page) {
  await page.find('input[aria-label="Sobras de Baguete"]').setValue("7");
  await page.find('input[aria-label="Sobras de Croissant"]').setValue("0");
  await page.find('input[aria-label="Vencido de Massa Campagne, em g"]').setValue("1500");
  await flushPromises();
  expect(progress(page)).toBe("3 de 3 contados");
}

describe("Fim do dia: recarregar a página não apaga a contagem", () => {
  beforeEach(() => {
    call.mockClear();
    useTerminal("T1");
  });

  it("a contagem volta inteira, com o zero contado e o vencido", async () => {
    const before = await load();
    await countAll(before);
    before.unmount();

    const after = await load();
    expect(progress(after)).toBe("3 de 3 contados");
    expect(value(after, "Sobras de Baguete")).toBe("7");
    expect(value(after, "Sobras de Croissant")).toBe("0");
    expect(value(after, "Vencido de Massa Campagne, em g")).toBe("1500");
  });

  it("a contagem de ontem não aparece hoje", async () => {
    const yesterday = await load();
    await countAll(yesterday);
    yesterday.unmount();

    const today = await load(day({ today: "2026-12-29", today_display: "29/12/2026" }));
    expect(progress(today)).toBe("0 de 3 contados");
    expect(localStorage.length).toBe(0);
  });

  it("depois de fechar o dia, a contagem some do dispositivo", async () => {
    const page = await load();
    await countAll(page);
    expect(localStorage.length).toBe(1);
    // O servidor fecha o dia ao receber a contagem, e a releitura já o traz fechado.
    call.mockImplementationOnce(async () => {
      served = day({ already_closed: true, existing_closing_display: "Fechado por joyce às 19:40" });
      return { ok: true };
    });
    await page.find("[data-closing-review]").trigger("click");
    await page.find("[data-closing-seal]").trigger("click");
    await flushPromises();
    expect(call).toHaveBeenCalledWith("/api/v1/backstage/closing/", expect.objectContaining({
      body: expect.objectContaining({ quantities: { BAG: "7", CRO: "0" }, expired_materials: { MASSA: "1500" } }),
    }));
    await vi.waitFor(() => expect(localStorage.length).toBe(0));
  });

  it("o dia fechado em outro dispositivo também apaga a contagem deste", async () => {
    const page = await load();
    await countAll(page);
    page.unmount();

    (await load(day({ already_closed: true, existing_closing_display: "Fechado por joyce às 19:40" }))).unmount();
    expect(localStorage.length).toBe(0);
  });

  it("cada balcão tem a sua contagem", async () => {
    const page = await load();
    await countAll(page);
    page.unmount();

    useTerminal("T2");
    expect(progress(await load())).toBe("0 de 3 contados");
  });
});
