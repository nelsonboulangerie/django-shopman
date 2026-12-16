// @vitest-environment happy-dom
// O relógio do card anda na tela (#5263, DEV-2026-1331). Com o SSE vivo o quadro não
// relê de 15 em 15 s, e o card parado ficaria "no prazo" para sempre: o atrasado é o que
// a cozinha precisa ver. O quadro conta o tempo desde a leitura pelo relógio do kit e
// relê só nas viradas de tempo.
//
// Montado num componente de verdade: o relógio do kit (`useNowTick`) só anda montado.
import { mount } from "@vue/test-utils";
import { defineComponent, h, nextTick } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useKdsBoard } from "~/composables/useKdsBoard";
import type { KDSTicketProjection } from "~/types/kds";

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: { value: { operator: { id: 1 } } } }));

const READ_AT = Date.parse("2026-12-16T15:00:00.000-03:00");

function ticket(over: Partial<KDSTicketProjection> = {}): KDSTicketProjection {
  return {
    pk: 1, order_ref: "WEB-0007", channel_icon: "language", customer_name: "Ana",
    fulfillment_icon: "storefront", created_at_display: "14:50", elapsed_seconds: 590,
    target_seconds: 600, timer_class: "timer-ok", items: [], status: "in_progress",
    previous_tab_ref: "", status_label: "", is_cancelled: false, cancelled_at_display: "",
    completed_at_display: "", kitchen_note: "", customer_note: "", service_label: "",
    test_order_label: "", finish_block_label: "", finish_block_reason: "", volumes: 0,
    volumes_order_ref: "", volumes_revision: "", started_by: "", started_at_display: "",
    is_preorder: false, due_time_display: "", due_clock_display: "", due_in_seconds: null,
    seen: true, changes: [], change_ticket_pks: [], order_created_at_display: "14:40",
    order_elapsed_seconds: 1190,
    ...over,
  };
}

function mountBoard(tickets: KDSTicketProjection[], over: Record<string, unknown> = {}) {
  env.fetchData.value = {
    board: {
      instance_ref: "bancada", instance_name: "Bancada", instance_type: "prep", tickets,
      counts: { total: tickets.length }, cancelled_tickets: [], recent_done: [],
      density: "cozy", sound_enabled: true,
      generated_at: "2026-12-16T15:00:00.000-03:00", next_turn_in_seconds: 32_400,
      ...over,
    },
  };
  let api!: ReturnType<typeof useKdsBoard>;
  const wrapper = mount(defineComponent({
    setup() {
      api = useKdsBoard("bancada");
      return () => h("div");
    },
  }));
  return { api, wrapper };
}

async function passSeconds(seconds: number) {
  vi.advanceTimersByTime(seconds * 1000);
  await nextTick();
}

describe("useKdsBoard: o relógio do card anda na tela, sem releitura", () => {
  beforeEach(() => {
    env.reset();
    vi.useFakeTimers({ toFake: ["Date", "performance", "setInterval", "clearInterval", "setTimeout", "clearTimeout"] });
    vi.setSystemTime(READ_AT);
  });
  afterEach(() => vi.useRealTimers());

  it("o card passa da meta e muda de cor sozinho; a virada pede uma releitura só", async () => {
    const { api, wrapper } = mountBoard([ticket()]);
    expect(api.view.value?.cards[0]?.timer_class).toBe("timer-ok");

    await passSeconds(9);
    expect(api.view.value?.cards[0]?.elapsed_seconds).toBe(599);
    expect(api.view.value?.cards[0]?.order_elapsed_seconds).toBe(1199);
    expect(api.view.value?.cards[0]?.timer_class).toBe("timer-ok");
    expect(env.refresh).not.toHaveBeenCalled();

    // A releitura é um mock que não traz nada: a cor muda pelo relógio da tela.
    await passSeconds(1);
    expect(api.view.value?.cards[0]?.timer_class).toBe("timer-warning");
    expect(env.refresh).toHaveBeenCalledTimes(1);

    await passSeconds(600);
    expect(api.view.value?.cards[0]?.timer_class).toBe("timer-late");
    expect(env.refresh).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it("a encomenda vira atrasada quando passa a hora combinada, não pela meta", async () => {
    const { api, wrapper } = mountBoard([
      ticket({ elapsed_seconds: 50_000, due_in_seconds: 5, due_clock_display: "15h" }),
    ]);
    expect(api.view.value?.cards[0]?.timer_class).toBe("timer-ok");
    await passSeconds(4);
    expect(api.view.value?.cards[0]?.due_in_seconds).toBe(1);
    expect(api.view.value?.cards[0]?.timer_class).toBe("timer-ok");
    await passSeconds(1);
    expect(api.view.value?.cards[0]?.timer_class).toBe("timer-late");
    expect(env.refresh).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it("relê na virada que o servidor anunciou (o Pronto sai da janela, o dia vira)", async () => {
    const { wrapper } = mountBoard([ticket({ elapsed_seconds: 0 })], { next_turn_in_seconds: 30 });
    await passSeconds(29);
    expect(env.refresh).not.toHaveBeenCalled();
    await passSeconds(1);
    expect(env.refresh).toHaveBeenCalledTimes(1);
    wrapper.unmount();
  });

  it("o cancelado não anda: o relógio dele parou no cancelamento", async () => {
    const cancelled = ticket({ pk: 9, status: "cancelled", is_cancelled: true });
    const { api, wrapper } = mountBoard([], { cancelled_tickets: [cancelled] });
    await passSeconds(700);
    expect(api.view.value?.cancelled[0]?.elapsed_seconds).toBe(590);
    expect(api.view.value?.cancelled[0]?.timer_class).toBe("timer-ok");
    wrapper.unmount();
  });
});
