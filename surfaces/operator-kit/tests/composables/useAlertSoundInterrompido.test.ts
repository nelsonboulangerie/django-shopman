import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { useAlertSound } from "../../app/composables/useAlertSound";

// No iPhone e no iPad, uma ligação ou o bloqueio da tela para o AudioContext no estado
// "interrupted", que só volta a tocar com `resume()` (MDN, "Resuming interrupted play
// states in iOS Safari"). O kit só religava o "suspended": depois de uma ligação, o
// Gestor e a Cozinha ficavam mudos, e tocar na tela não adiantava.

const contexts: FakeAudioContext[] = [];
const param = () => ({ value: 0, setValueAtTime() {}, exponentialRampToValueAtTime() {} });
const node = () => ({
  connect() {}, disconnect() {}, start() {}, stop() {}, type: "",
  gain: param(), frequency: param(), Q: param(), delayTime: param(),
});

class FakeAudioContext {
  state: "suspended" | "running" | "interrupted" = "suspended";
  onstatechange: (() => void) | null = null;
  onCall = false;
  currentTime = 0;
  destination = node();
  createGain = node;
  createBiquadFilter = node;
  createDelay = node;
  createOscillator = node;
  constructor() {
    contexts.push(this);
  }
  move(state: "running" | "interrupted") {
    this.state = state;
    this.onstatechange?.();
  }
  /** Durante a ligação, o pedido de voltar fica pendente, como no Safari. */
  resume() {
    if (this.onCall) return new Promise<void>(() => {});
    this.move("running");
    return Promise.resolve();
  }
  callComesIn() {
    this.onCall = true;
    this.move("interrupted");
  }
}

async function mountSound() {
  let sound!: ReturnType<typeof useAlertSound>;
  const wrapper = await mountSuspended(
    defineComponent({
      setup() {
        sound = useAlertSound(`interrompido_${Math.random()}`);
        return () => h("span");
      },
    }),
  );
  await vi.waitFor(() => expect(sound.soundBlocked.value).toBe(false));
  return { sound, wrapper, ctx: contexts[0]! };
}

beforeEach(() => {
  contexts.length = 0;
  Object.defineProperty(window, "AudioContext", { configurable: true, value: FakeAudioContext });
});

afterEach(() => vi.restoreAllMocks());

describe("useAlertSound: o som que caiu com a tela aberta", () => {
  it("a tela avisa na hora que o som parou, antes do próximo pedido", async () => {
    const { sound, wrapper, ctx } = await mountSound();

    ctx.callComesIn();
    await nextTick();

    expect(sound.soundBlocked.value).toBe(true);
    wrapper.unmount();
  });

  it("depois da ligação, um toque religa o som e toca o pedido que chegou no meio", async () => {
    const { sound, wrapper, ctx } = await mountSound();
    ctx.callComesIn();
    sound.startAlert();
    expect(sound.playbackCount.value).toBe(0);
    ctx.onCall = false;

    window.dispatchEvent(new PointerEvent("pointerup", { pointerType: "touch", bubbles: true }));

    await vi.waitFor(() => expect(sound.playbackCount.value).toBe(1));
    expect(sound.soundBlocked.value).toBe(false);
    sound.stopAlert();
    wrapper.unmount();
  });

  it("ao voltar à tela, o som religa sem esperar um toque", async () => {
    const { sound, wrapper, ctx } = await mountSound();
    ctx.callComesIn();
    ctx.onCall = false;

    document.dispatchEvent(new Event("visibilitychange"));
    await nextTick();

    expect(ctx.state).toBe("running");
    expect(sound.soundBlocked.value).toBe(false);
    wrapper.unmount();
  });
});
