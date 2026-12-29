// O pedido novo toca também com o Gestor travado pela tela de PIN, e nada dele aparece
// (DEV-2026-1970). A leitura traz só marcas opacas.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { flushPromises, mount } from "@vue/test-utils";
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Alert from "../../app/components/OffBoardOrderAlert.vue";
import { useIdentityCapture } from "../../../operator-kit/app/composables/useIdentityCapture";
type Pad = ReturnType<typeof useIdentityCapture>;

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
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => kept.get(key) ?? null,
      setItem: (key: string, value: string) => void kept.set(key, value),
      removeItem: (key: string) => void kept.delete(key),
      key: (index: number) => [...kept.keys()][index] ?? null,
      get length() { return kept.size; },
    });
  });
  afterEach(() => void (vi.useRealTimers(), vi.unstubAllGlobals()));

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
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetch).toHaveBeenCalledTimes(3); // sem a trava, a leitura para
  });

  // Quem está ali: o toque no pad, o PIN no teclado e o crachá, que a captura consome.
  const key = (k: string) => document.body.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true }));
  const gestures = {
    toque: (pad: Pad) => [..."1234"].forEach((d) => {
      document.body.dispatchEvent(new Event("pointerdown", { bubbles: true })); pad.pressDigit(d);
    }),
    teclado: () => [..."1234"].forEach(key),
    crachá: () => [..."a1b2c3d4e5f6", "Enter"].forEach(key),
  };
  const cases = Object.entries(gestures).flatMap(([name, go]) => [true, false].map((ok) => ({ name, go, ok })));

  it.each(cases)("$name, credencial certa=$ok: cala e grava antes da resposta, e travar de novo não repete", async ({ go, ok }) => {
    const first = lockScreen(["a1b2"]);
    let pad!: Pad;
    const heardBefore: boolean[] = [];
    const answer = () => {
      heardBefore.push(first.stopAlert.mock.calls.length > 0 && localStorage.getItem(`gestor_seen_${DAY}`) === '["a1b2"]');
      if (ok) first.view.unmount();
      else pad.clear();
    };
    const on = { padVisible: () => true, canSubmitEnter: () => true, autoSubmitAt: () => 4, onBadge: answer, onSubmit: answer };
    const lock = mount({ render: () => null, setup() { pad = useIdentityCapture(on); } });
    await flushPromises();
    expect(first.startAlert).toHaveBeenCalledTimes(1);
    go(pad);
    await vi.advanceTimersByTimeAsync(30_000);

    expect(heardBefore).toEqual([true]);
    expect(first.startAlert).toHaveBeenCalledTimes(1);
    if (!ok) first.view.unmount();
    lock.unmount(); // e a tela trava de novo, com o mesmo pedido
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
