import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { ref } from "vue";
import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useKdsBoard } from "~/composables/useKdsBoard";
import type { KDSTicketProjection } from "~/types/kds";

// O ticket que este dispositivo já anunciou não recomeça o ciclo do aviso (DEV-2026-1555).
// O dono, no teste do caixa (22/12): o mesmo alarme "toda hora", "cada vez que recarrega
// algo". O KDS recarrega sozinho a cada versão nova (`idleReloadPaths: ["*"]`) e cada
// recarga tocava de novo a fanfarra de todo ticket ainda sem Visto: a memória do que já
// tocou vivia só na montagem. E, como ela guardava só a leitura anterior, o ticket que
// ganhava uma mudança e tinha a mudança vista tocava a fanfarra outra vez. A insistência
// (6 toques em 8 s, até o Visto) segue: é dela que este teste não fala.

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: ref({ operator: { id: 42 } }) }));

function ticket(over: Partial<KDSTicketProjection> = {}): KDSTicketProjection {
  return {
    pk: 1,
    order_ref: "WEB-0007",
    channel_icon: "language",
    customer_name: "Ana",
    fulfillment_icon: "storefront",
    created_at_display: "08:00",
    elapsed_seconds: 30,
    target_seconds: 600,
    timer_class: "timer-ok",
    items: [{ sku: "A", name: "Pão", qty: 1, notes: "", stock_warning: "" }],
    status: "pending",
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
  } as KDSTicketProjection;
}

function boardWith(tickets: KDSTicketProjection[]) {
  return {
    board: {
      instance_ref: "bancada",
      instance_name: "Bancada",
      instance_type: "prep",
      tickets,
      counts: { total: tickets.length },
      cancelled_tickets: [],
      recent_done: [],
      density: "cozy",
      sound_enabled: true,
    },
  };
}

interface FakeSound {
  startAlert: ReturnType<typeof vi.fn>;
  playbackCount: { value: number };
}

/** O dispositivo: o `localStorage` dele sobrevive às montagens (é a recarga da tela). */
function device() {
  const storage = new Map<string, string>();
  return {
    storage,
    localStorage: {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => { storage.set(key, value); },
      removeItem: (key: string) => { storage.delete(key); },
      key: (index: number) => [...storage.keys()][index] ?? null,
      get length() { return storage.size; },
    },
  };
}

/** Monta o quadro como o navegador: o aviso que "soa" sobe o `playbackCount`, o mudo não. */
async function mountBoard(phone: ReturnType<typeof device>, data: { value: unknown }, audible = true) {
  env.reset();
  const sounds: FakeSound[] = [];
  let mounted!: () => void;
  vi.stubGlobal("useFetch", () => ({ data, pending: ref(false), error: ref(null), status: ref("success"), refresh: env.refresh }));
  vi.stubGlobal("useAlertSound", () => {
    const playbackCount = ref(0);
    const sound = {
      soundOn: ref(true),
      soundBlocked: ref(!audible),
      alerting: ref(false),
      playbackCount,
      toggleSound: vi.fn(),
      activateSound: vi.fn(async () => true),
      primeAudio: vi.fn(async () => true),
      startAlert: vi.fn(() => { if (audible) playbackCount.value += 1; }),
      stopAlert: vi.fn(),
      beep: vi.fn(),
    };
    sounds.push(sound);
    return sound;
  });
  vi.stubGlobal("onMounted", (callback: () => void) => { mounted = callback; });
  vi.stubGlobal("document", { addEventListener: vi.fn(), removeEventListener: vi.fn(), visibilityState: "visible" });
  vi.stubGlobal("window", { addEventListener: vi.fn(), removeEventListener: vi.fn(), localStorage: phone.localStorage });
  vi.stubGlobal("EventSource", vi.fn(function () { return { addEventListener: vi.fn(), close: vi.fn() }; }));
  useKdsBoard("bancada");
  mounted();
  await flushPromises();
  const [fanfare, change] = sounds;
  return { fanfare: fanfare!, change: change! };
}

afterEach(() => {
  vi.stubGlobal("onMounted", () => {});
});

describe("useKdsBoard: o ticket já anunciado não recomeça o aviso", () => {
  it("recarregar a tela com o mesmo ticket sem Visto não chama startAlert de novo", async () => {
    const phone = device();
    const data = ref(boardWith([ticket()]));
    const first = await mountBoard(phone, data);
    expect(first.fanfare.startAlert).toHaveBeenCalledTimes(1);

    const reloaded = await mountBoard(phone, ref(boardWith([ticket()])));
    expect(reloaded.fanfare.startAlert).not.toHaveBeenCalled();

    // Um ticket NOVO na mesma tela segue tocando.
    const next = await mountBoard(phone, ref(boardWith([ticket(), ticket({ pk: 2 })])));
    expect(next.fanfare.startAlert).toHaveBeenCalledTimes(1);
  });

  it("a fanfarra do mesmo ticket não volta depois da ciência da mudança", async () => {
    const phone = device();
    const data = ref(boardWith([ticket()]));
    const screen = await mountBoard(phone, data);
    expect(screen.fanfare.startAlert).toHaveBeenCalledTimes(1);

    data.value = boardWith([ticket({ changes: [{ kind: "qty", text: "2× Pão" }] as never, change_ticket_pks: [9] })]);
    await flushPromises();
    expect(screen.change.startAlert).toHaveBeenCalledTimes(1);

    data.value = boardWith([ticket()]);
    await flushPromises();
    expect(screen.fanfare.startAlert).toHaveBeenCalledTimes(1);
  });

  it("o aviso que ficou mudo (autoplay bloqueado) ainda toca depois de recarregar", async () => {
    const phone = device();
    const muted = await mountBoard(phone, ref(boardWith([ticket()])), false);
    expect(muted.fanfare.startAlert).toHaveBeenCalledTimes(1);

    const reloaded = await mountBoard(phone, ref(boardWith([ticket()])));
    expect(reloaded.fanfare.startAlert).toHaveBeenCalledTimes(1);
  });
});
