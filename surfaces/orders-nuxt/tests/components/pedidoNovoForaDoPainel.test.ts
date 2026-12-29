// O pedido novo toca também com o Gestor noutra tela (detalhe, Entregas, Histórico,
// Catálogo). O som morava só no painel: nessas telas o pedido chegava mudo, com o
// prazo do aceite correndo, e ninguém sabia (DEV-2026-1760).
import { mount } from "@vue/test-utils";
import { nextTick, onBeforeUnmount, onMounted, ref, watch, type Component } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const component = Object.values(
  import.meta.glob<Component>("../../app/components/OffBoardOrderAlert.vue", { eager: true, import: "default" }),
)[0];

const DAY = "2026-12-28";
const read = (...refs: string[]) => ({ intake: refs.length, exit: 0, new_attention: refs, service_day: DAY });

function openElsewhere(first: ReturnType<typeof read> | { intake: number; exit: number }, blocked = false) {
  const counts = ref<Record<string, unknown>>(first);
  const playbackCount = ref(0);
  const startAlert = vi.fn(() => { playbackCount.value += 1; });
  const stopAlert = vi.fn();
  vi.stubGlobal("useState", () => counts);
  vi.stubGlobal("useAlertSound", () => ({ playbackCount, soundBlocked: ref(blocked), startAlert, stopAlert }));
  for (const [name, value] of Object.entries({ watch, onMounted, onBeforeUnmount })) vi.stubGlobal(name, value);
  expect(component, "ninguém toca o pedido novo fora do painel").toBeDefined();
  const view = mount(component!);
  return { counts, startAlert, stopAlert, view };
}

describe("pedido novo com o Gestor noutra tela", () => {
  beforeEach(() => {
    const kept = new Map<string, string>();
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      value: {
        getItem: (key: string) => kept.get(key) ?? null,
        setItem: (key: string, value: string) => void kept.set(key, value),
        removeItem: (key: string) => void kept.delete(key),
        key: (index: number) => [...kept.keys()][index] ?? null,
        get length() { return kept.size; },
      },
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("toca uma vez por pedido que chega, mesmo se outro foi aceito no mesmo instante", async () => {
    const { counts, startAlert, view } = openElsewhere(read());
    expect(startAlert).not.toHaveBeenCalled();

    counts.value = read("WEB-1");
    await nextTick();
    counts.value = read("WEB-1");
    await nextTick();
    expect(startAlert).toHaveBeenCalledTimes(1);

    counts.value = read("WEB-2");
    await nextTick();
    expect(startAlert).toHaveBeenCalledTimes(2);
    view.unmount();
  });

  it("quem tocou na tela depois do som já ouviu: cala, e não toca de novo ao trocar de tela", async () => {
    const { counts, stopAlert, view } = openElsewhere(read("WEB-1"));
    await nextTick();

    window.dispatchEvent(new Event("pointerdown"));

    expect(stopAlert).toHaveBeenCalled();
    view.unmount();
    const again = openElsewhere(counts.value as ReturnType<typeof read>);
    expect(again.startAlert).not.toHaveBeenCalled();
    again.view.unmount();
  });

  it("sem memória no navegador, quem já ouviu não ouve de novo a cada leitura", async () => {
    vi.spyOn(window.localStorage, "setItem").mockImplementation(() => { throw new Error("cota cheia"); });
    const { counts, startAlert, view } = openElsewhere(read("WEB-1"));
    await nextTick();
    window.dispatchEvent(new Event("pointerdown"));
    counts.value = read("WEB-1");
    await nextTick();
    expect(startAlert).toHaveBeenCalledTimes(1);
    view.unmount();
  });

  it("com o som ainda bloqueado pelo navegador, avisa pelo dispositivo", async () => {
    const showNotification = vi.fn(async () => {});
    vi.stubGlobal("Notification", { permission: "granted" });
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: { getRegistration: async () => ({ showNotification }), ready: new Promise(() => {}) },
    });
    const { view } = openElsewhere(read("WEB-1"), true);
    await vi.waitFor(() => expect(showNotification).toHaveBeenCalledTimes(1));
    view.unmount();
  });

  it("o pedido aceito noutro dispositivo cala o som", async () => {
    const { counts, stopAlert, view } = openElsewhere(read("WEB-1"));
    counts.value = read();
    await nextTick();
    expect(stopAlert).toHaveBeenCalled();
    view.unmount();
  });

  it("toca de novo quando o pedido já ouvido entra em negociação, e a notificação abre o pedido", async () => {
    const showNotification = vi.fn(async (..._args: unknown[]) => {});
    vi.stubGlobal("Notification", { permission: "granted" });
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: { getRegistration: async () => ({ showNotification }), ready: new Promise(() => {}) },
    });
    const { counts, startAlert, view } = openElsewhere(read("IFD-1"), true);
    await nextTick();
    window.dispatchEvent(new Event("pointerdown"));
    startAlert.mockClear();
    showNotification.mockClear();

    counts.value = {
      ...read(),
      other_attention: [{ ref: "IFD-1", attention: "negotiation", attention_since_iso: "2026-12-28T15:00:00-03:00" }],
    };
    await nextTick();
    expect(startAlert).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(showNotification).toHaveBeenCalledTimes(1));
    expect(showNotification.mock.calls[0]).toEqual([
      "Pedido para tratar IFD-1",
      expect.objectContaining({ data: { action_url: "/IFD-1" } }),
    ]);
    view.unmount();
  });

  it("sem a leitura do servidor não inventa aviso", () => {
    const { startAlert, view } = openElsewhere({ intake: 3, exit: 0 });
    expect(startAlert).not.toHaveBeenCalled();
    view.unmount();
  });
});
