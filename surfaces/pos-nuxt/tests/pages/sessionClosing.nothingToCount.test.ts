import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";

// O dia em que tudo se vendeu (ou o feriado) não tem o que contar, e fecha do mesmo jeito.
function projection(overrides: Partial<DayClosingProjection> = {}): DayClosingProjection {
  return {
    today: "2026-12-26",
    today_display: "26/12/2026",
    items: [],
    has_items: false,
    expired_materials: [],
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
  call.mockClear();
  confirm.mockClear();
  clearNuxtData("day-closing");
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  return mountSuspended(ClosingPage, { attachTo: document.body });
}

describe("fechamento do dia sem nada a contar", () => {
  it("diz que não há nada, oferece fechar e manda o fato", async () => {
    const page = await openScreen(projection());
    expect(page.find("[data-closing-nothing]").text()).toContain("Nada a contar");
    const review = page.find("[data-closing-review]");
    expect(review.text()).toContain("Nada a contar · Revisar e fechar o dia");
    expect(review.attributes("disabled")).toBeUndefined();
    await review.trigger("click");
    await page.find("[data-closing-seal]").trigger("click");
    await flushPromises();
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({
      description: "Fica registrado que não havia nada a contar. Não reabre: um fechamento por dia.",
    }));
    expect(call).toHaveBeenCalledWith("/api/v1/backstage/closing/", expect.objectContaining({ body: { closing_date: "2026-12-26", quantities: {}, nothing_to_count: true } }));
    page.unmount();
  });

  it("entrou item enquanto isso: o servidor recusa e a tela volta à contagem", async () => {
    const page = await openScreen(projection());
    await page.find("[data-closing-review]").trigger("click");
    call.mockImplementationOnce(async () => {
      served = projection({ has_items: true, items: [{ sku: "PAO", name: "Pão francês", classification: "keep" }] });
      throw Object.assign(new Error("400"), { data: { detail: "Há item para contar que não estava na tela." } });
    });
    await page.find("[data-closing-seal]").trigger("click");
    await vi.waitFor(() => expect(page.find('input[aria-label="Sobras de Pão francês"]').exists()).toBe(true));
    expect(page.find("[data-closing-review]").attributes("disabled")).toBeDefined();
    page.unmount();
  });

  it("com item, segue pedindo a contagem antes", async () => {
    const page = await openScreen(projection({ has_items: true, items: [{ sku: "PAO", name: "Pão francês", classification: "keep" }] }));
    expect(page.find("[data-closing-nothing]").exists()).toBe(false);
    expect(page.find("[data-closing-review]").attributes("disabled")).toBeDefined();
    page.unmount();
  });

  it("fechado, diz que não havia nada e não oferece fechar de novo", async () => {
    const page = await openScreen(projection({ already_closed: true, nothing_to_count: true }));
    expect(page.find("[data-closing-nothing]").text()).toBe("O dia fechou sem nada a contar.");
    expect(page.find("[data-closing-review]").exists()).toBe(false);
    expect(page.find("[data-closing-seal]").exists()).toBe(false);
    page.unmount();
  });
});
