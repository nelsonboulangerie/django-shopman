import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";

// A massa vencida fora da vitrine volta a quem fecha o dia: confirma quanto foi para o
// lixo, às cegas, sem travar o fechamento (#5904).
function projection(overrides: Partial<DayClosingProjection> = {}): DayClosingProjection {
  return {
    today: "2026-12-26",
    today_display: "26/12/2026",
    items: [{ sku: "PAO", name: "Pão francês", classification: "keep" }],
    has_items: true,
    expired_materials: [{ sku: "MASSA", name: "Massa Campagne", unit: "g", outcome: "" }],
    already_closed: false,
    existing_closing_display: "",
    reconciliation_errors: [],
    pending_production: [],
    has_pending_production: false,
    upcoming_preorders: [],
    has_upcoming_preorders: false,
    ...overrides,
  };
}

let served: DayClosingProjection;
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: served }));
const { call, confirm } = vi.hoisted(() => ({ call: vi.fn(async () => ({ ok: true })), confirm: vi.fn(async () => true) }));
mockNuxtImport("usePosAction", () => () => ({ call }));
mockNuxtImport("useConfirm", () => () => confirm);

async function openScreen(closing: DayClosingProjection) {
  served = closing;
  clearNuxtData("day-closing");
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  return mountSuspended(ClosingPage, { attachTo: document.body });
}

const FIELD = 'input[aria-label="Vencido de Massa Campagne, em g"]';

describe("fechamento do dia: insumo da casa vencido", () => {
  it("pede a quantidade em grama e só libera a revisão com a resposta, que pode ser 0", async () => {
    const page = await openScreen(projection());
    expect(page.find("[data-closing-expired-materials]").text()).toContain("digite 0: o dia fecha");
    expect(page.find("[data-count-progress]").text()).toBe("0 de 2 contados");

    await page.find('input[aria-label="Sobras de Pão francês"]').setValue("3");
    expect(page.find("[data-closing-count-reason]").text()).toContain("Massa Campagne");
    await page.find(FIELD).setValue("0");
    await flushPromises();
    expect(page.find("[data-count-progress]").text()).toBe("2 de 2 contados");
    expect(page.find("[data-closing-count-reason]").exists()).toBe(false);
    page.unmount();
  });

  it("manda o vencido à parte da vitrine", async () => {
    call.mockClear();
    const page = await openScreen(projection());
    await page.find('input[aria-label="Sobras de Pão francês"]').setValue("3");
    await page.find(FIELD).setValue("1500");
    await page.find("[data-closing-review]").trigger("click");
    expect(page.find("[data-closing-showcase]").text()).toContain("Massa Campagne, vencido1500 g");
    expect(page.find("[data-closing-showcase]").text()).not.toContain("1500 peças");
    await page.find("[data-closing-seal]").trigger("click");
    await flushPromises();
    expect(call).toHaveBeenCalledWith("/api/v1/backstage/closing/", expect.objectContaining({
      body: { closing_date: "2026-12-26", quantities: { PAO: "3" }, expired_materials: { MASSA: "1500" } },
    }));
    page.unmount();
  });

  it("sem vencido não há bloco; fechado, diz o que saiu e o que ficou", async () => {
    const empty = await openScreen(projection({ expired_materials: [] }));
    expect(empty.find("[data-closing-expired-materials]").exists()).toBe(false);
    empty.unmount();

    const outcome = "Baixou 700 g. Ficou no estoque 300 g, com 300 g em reserva.";
    const closed = await openScreen(projection({
      already_closed: true,
      expired_materials: [{ sku: "MASSA", name: "Massa Campagne", unit: "g", outcome }],
    }));
    expect(closed.find("[data-closing-expired-materials]").text()).toContain(outcome);
    expect(closed.find(FIELD).exists()).toBe(false);
    closed.unmount();
  });
});
