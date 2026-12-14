// Aceite da DEV-2026-1173 (#2408): na mesa, o card que muda de célula não chega armado
// sob o dedo. A grade se reorganiza (um Pronto sai, um pedido urgente entra) e o card
// seguinte assume a célula onde o dedo já vinha: o Pronto dele volta a esperar o
// `KDS_ARM_DELAY_MS`, como a base do celular faz na troca de pedido (#2070).
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { mount } from "@vue/test-utils";

import KdsTicketCard from "../../app/components/KdsTicketCard.vue";
import { useLongPress } from "../../app/composables/useLongPress";
import { KDS_ARM_DELAY_MS } from "../../app/presentation/board";
import type { KDSTicketProjection } from "../../app/types/kds";
import { nuxtUiStubs } from "../support/nuxtUi";

vi.stubGlobal("computed", computed);
vi.stubGlobal("ref", ref);
vi.stubGlobal("watch", watch);
vi.stubGlobal("nextTick", nextTick);
vi.stubGlobal("onBeforeUnmount", onBeforeUnmount);
vi.stubGlobal("useLongPress", useLongPress);

function ticket(over: Partial<KDSTicketProjection> = {}): KDSTicketProjection {
  return {
    pk: 1,
    order_ref: "WEB-20260625-0007",
    channel_icon: "language",
    customer_name: "Ana",
    fulfillment_icon: "storefront",
    created_at_display: "08:00",
    elapsed_seconds: 90,
    target_seconds: 600,
    timer_class: "timer-ok",
    items: [
      { sku: "A", name: "Pão na Chapa", qty: 2, notes: "", stock_warning: "" },
    ],
    status: "in_progress",
    previous_tab_ref: "",
    status_label: "",
    is_cancelled: false,
    cancelled_at_display: "",
    completed_at_display: "",
    kitchen_note: "",
    customer_note: "",
    test_order_label: "",
    finish_block_label: "",
    finish_block_reason: "",
    volumes: 0,
    volumes_order_ref: "",
    volumes_revision: "",
    started_by: "",
    started_at_display: "",
    is_preorder: false,
    due_time_display: "",
    due_clock_display: "",
    due_in_seconds: null,
    seen: false,
    changes: [],
    change_ticket_pks: [],
    ...over,
  };
}

const stubs = { Icon: true, OperatorTimedButton: true, ...nuxtUiStubs };
const mountCard = (props: Record<string, unknown>) =>
  mount(KdsTicketCard, { props, global: { stubs } });
const action = (w: ReturnType<typeof mountCard>) =>
  w.get("button[data-kds-action]");

afterEach(() => {
  vi.useRealTimers();
});

describe("KdsTicketCard: o card que muda de célula não chega armado", () => {
  it("em preparo, ao trocar de célula o Pronto só aceita toque depois de KDS_ARM_DELAY_MS", async () => {
    vi.useFakeTimers();
    const w = mountCard({ ticket: ticket(), cell: "0.1" });
    // Na célula em que nasceu, o card em preparo está armado.
    expect(action(w).attributes("disabled")).toBeUndefined();

    // O vizinho saiu e este card assumiu a célula dele, sob o dedo.
    await w.setProps({ cell: "0.0" });
    expect(action(w).text()).toContain("Pronto 0007");
    expect(action(w).attributes("disabled")).toBeDefined();
    await action(w).trigger("click");
    expect(w.emitted("finish")).toBeUndefined();

    // Um instante antes do prazo ainda não aceita.
    vi.advanceTimersByTime(KDS_ARM_DELAY_MS - 1);
    await nextTick();
    expect(action(w).attributes("disabled")).toBeDefined();
    await action(w).trigger("click");
    expect(w.emitted("finish")).toBeUndefined();

    vi.advanceTimersByTime(1);
    await nextTick();
    expect(action(w).attributes("disabled")).toBeUndefined();
    await action(w).trigger("click");
    expect(w.emitted("finish")).toHaveLength(1);
  });

  it("cada troca de célula recomeça a espera", async () => {
    vi.useFakeTimers();
    const w = mountCard({ ticket: ticket(), cell: "1.0" });
    await w.setProps({ cell: "0.2" });
    vi.advanceTimersByTime(KDS_ARM_DELAY_MS - 100);
    await w.setProps({ cell: "0.1" });
    vi.advanceTimersByTime(KDS_ARM_DELAY_MS - 100);
    await nextTick();
    expect(action(w).attributes("disabled")).toBeDefined();
    vi.advanceTimersByTime(100);
    await nextTick();
    expect(action(w).attributes("disabled")).toBeUndefined();
  });

  it("a mesma célula não desarma: a atualização da fila que não move o card não o trava", async () => {
    const w = mountCard({ ticket: ticket(), cell: "0.1" });
    await w.setProps({ ticket: ticket({ elapsed_seconds: 120 }), cell: "0.1" });
    expect(action(w).attributes("disabled")).toBeUndefined();
    await action(w).trigger("click");
    expect(w.emitted("finish")).toHaveLength(1);
  });

  it("a grade da mesa entrega a célula a cada card", () => {
    const page = readFileSync(
      resolve(__dirname, "../../app/pages/[ref].vue"),
      "utf8",
    );
    const card = page.slice(page.indexOf("data-kds-grid-cell"));
    expect(card.slice(0, card.indexOf("/>"))).toContain(
      ':cell="placementCell(card.pk)"',
    );
  });
});
