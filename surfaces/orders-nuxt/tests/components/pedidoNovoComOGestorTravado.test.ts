// O pedido novo toca também com o Gestor travado pela tela de PIN, e nada dele aparece
// (DEV-2026-1970). A leitura traz só marcas opacas.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { flushPromises, mount } from "@vue/test-utils";
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Alert from "../../app/components/OffBoardOrderAlert.vue";

const DAY = "2026-12-28";

function lockScreen(marks: string[]) {
  const answer = { new_attention: marks, service_day: DAY };
  const playbackCount = ref(0);
  const startAlert = vi.fn(() => { playbackCount.value += 1; });
  const stopAlert = vi.fn();
  const showNotification = vi.fn(async () => {});
  const fetch = vi.fn(async (_url: string) => ({ ...answer }));
  vi.stubGlobal("Notification", { permission: "granted" });
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { getRegistration: async () => ({ showNotification }), ready: new Promise(() => {}) },
  });
  vi.stubGlobal("useState", () => ref({ intake: 0, exit: 0 }));
  vi.stubGlobal("useAlertSound", () => ({ playbackCount, soundBlocked: ref(true), startAlert, stopAlert }));
  vi.stubGlobal("$fetch", fetch);
  for (const [name, value] of Object.entries({ ref, watch, onMounted, onBeforeUnmount })) vi.stubGlobal(name, value);
  const view = mount(Alert, { props: { locked: true } });
  return { answer, fetch, showNotification, startAlert, stopAlert, view };
}

describe("pedido novo com o Gestor travado", () => {
  beforeEach(() => {
    vi.useFakeTimers();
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
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("toca quando chega, uma vez por pedido, e não escreve nada na tela nem no dispositivo", async () => {
    const { answer, fetch, showNotification, startAlert, view } = lockScreen([]);
    await flushPromises();
    answer.new_attention = ["a1b2"];
    await vi.advanceTimersByTimeAsync(15_000);
    await vi.advanceTimersByTimeAsync(15_000);

    expect(startAlert).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith("/api/v1/backstage/orders/locked-alert/");
    expect(view.text()).toBe("");
    expect(showNotification).not.toHaveBeenCalled();
    view.unmount();
  });

  it("quem tocou na tela já ouviu; travar de novo não repete, e a leitura para com a trava", async () => {
    const first = lockScreen(["a1b2"]);
    await flushPromises();
    expect(first.startAlert).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new Event("pointerdown"));
    expect(first.stopAlert).toHaveBeenCalled();
    first.view.unmount();
    const reads = first.fetch.mock.calls.length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(first.fetch).toHaveBeenCalledTimes(reads);

    const again = lockScreen(["a1b2"]);
    await flushPromises();
    expect(again.startAlert).not.toHaveBeenCalled();
    again.view.unmount();
  });

  it("o Gestor monta o aviso junto com a tela de PIN", () => {
    const app = readFileSync(resolve(__dirname, "../../app/app.vue"), "utf8");
    expect(app).toContain('<OffBoardOrderAlert v-if="surface.showLock" locked />');
  });
});
