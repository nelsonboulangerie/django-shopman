// O toque do atraso depois do aceite na tela montada (DEV-2026-1383): toca na hora em
// que o pedido passa da meta pelo relógio do servidor (o da Fila), e não toca depois
// que a tela sai.
import { ref } from "vue";
import { afterEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useOrdersBoard } from "../../app/composables/useOrdersBoard";

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: ref({ operator: { id: 1 } }) }));

const SERVER = Date.parse("2026-12-17T15:00:00-03:00");
const DAY = "2026-12-17";

async function mountWithStationOrder() {
  env.reset();
  vi.useFakeTimers();
  // O tablet está uma hora adiantado: só o relógio do servidor diz quando passa da meta.
  vi.setSystemTime(SERVER + 60 * 60_000);
  const data = ref({
    generated_at: new Date(SERVER).toISOString(),
    queue: {
      intake: [], preparing_count: 1, expedition_pickup: [], expedition_delivery: [],
      expedition_delivery_transit: [], expedition_delivery_count: 0, expedition_count: 0, total_count: 1,
      service_day: DAY, service_day_ends_at: "2026-12-18T00:00:00-03:00",
      prep: [{
        ref: "WEB-9", status: "preparing", attention: "station", goal_minutes: 15, goal_label: "meta 15 min",
        attention_since_iso: new Date(SERVER - 10 * 60_000).toISOString(),
      } as never],
    },
  });
  const startAlert = vi.fn();
  const storage = new Map<string, string>();
  let mounted!: () => void;
  let unmount!: () => void;
  vi.stubGlobal("useFetch", () => ({ data, pending: ref(false), error: ref(null), refresh: env.refresh }));
  vi.stubGlobal("useAlertSound", () => ({
    soundOn: ref(true), soundBlocked: ref(false), alerting: ref(false), playbackCount: ref(0),
    toggleSound: vi.fn(), activateSound: vi.fn(async () => true), startAlert, stopAlert: vi.fn(),
  }));
  vi.stubGlobal("onMounted", (callback: () => void) => { mounted = callback; });
  vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmount = callback; });
  vi.stubGlobal("document", { addEventListener: vi.fn(), removeEventListener: vi.fn(), title: "Pedidos", visibilityState: "visible" });
  vi.stubGlobal("window", { addEventListener: vi.fn(), removeEventListener: vi.fn() });
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => { storage.set(key, value); },
  });
  vi.stubGlobal("EventSource", vi.fn(function () { return { addEventListener: vi.fn(), close: vi.fn() }; }));
  vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
  const board = useOrdersBoard();
  mounted();
  await vi.advanceTimersByTimeAsync(0);
  return { board, startAlert, unmount: () => unmount() };
}

describe("useOrdersBoard: o atraso depois do aceite toca na hora certa", () => {
  afterEach(() => { vi.useRealTimers(); });

  // O primeiro toque é o do pedido que pede alguém; o segundo, o do atraso.
  it("pelo relógio do servidor: não toca antes da meta, toca quando ela vence", async () => {
    const view = await mountWithStationOrder();
    try {
      expect(view.startAlert).toHaveBeenCalledTimes(1);
      vi.setSystemTime(Date.now() - 2 * 60 * 60_000); // o relógio civil do tablet é acertado no meio
      await vi.advanceTimersByTimeAsync(4 * 60_000);
      expect(view.startAlert).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(60_000 + 1_000);
      expect(view.startAlert).toHaveBeenCalledTimes(2);
      expect(view.board.attentionRef.value).toBe("WEB-9");
    } finally { view.unmount(); }
  });

  it("a tela que saiu não toca depois", async () => {
    const view = await mountWithStationOrder();
    expect(view.startAlert).toHaveBeenCalledTimes(1);
    view.unmount();
    await vi.advanceTimersByTimeAsync(5 * 60_000 + 1_000);
    expect(view.startAlert).toHaveBeenCalledTimes(1);
  });
});
