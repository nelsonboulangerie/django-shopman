import { beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { useAlertSound } from "../../app/composables/useAlertSound";

// O aviso que já soou não volta a cada clique ou tecla (DEV-2026-1554). O dono, no
// teste do caixa (22/12): "o mesmo alarme sonoro ficar sendo acionado toda hora". O
// KDS só cala a pendência no Visto, e o gesto que existe para destravar o autoplay
// repetia a fanfarra a CADA toque na tela enquanto ninguém dava Visto: 10 cliques e
// 10 teclas eram 21 reproduções de um ticket só. O gesto repete o toque só quando a
// última tentativa ficou muda (autoplay bloqueado); a insistência é do `startAlert`.
//
// O AudioContext falso imita o navegador: `resume()` só põe o contexto em "running"
// quando é chamado durante um evento que dá ativação.

let activation = false;

function param() {
  return { value: 0, setValueAtTime() {}, exponentialRampToValueAtTime() {} };
}

function node() {
  return {
    connect() {},
    disconnect() {},
    start() {},
    stop() {},
    type: "",
    gain: param(),
    frequency: param(),
    Q: param(),
    delayTime: param(),
  };
}

class FakeAudioContext {
  state: "suspended" | "running" = "suspended";
  currentTime = 0;
  destination = node();
  resume() {
    if (activation) this.state = "running";
    return Promise.resolve();
  }
  createGain() {
    return node();
  }
  createBiquadFilter() {
    return node();
  }
  createDelay() {
    return node();
  }
  createOscillator() {
    return node();
  }
}

function click() {
  activation = true;
  window.dispatchEvent(new PointerEvent("pointerdown", { pointerType: "mouse", bubbles: true }));
  window.dispatchEvent(new PointerEvent("pointerup", { pointerType: "mouse", bubbles: true }));
  activation = false;
}

function key() {
  activation = true;
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "a" }));
  activation = false;
}

async function settle() {
  for (let i = 0; i < 5; i++) {
    await Promise.resolve();
    await nextTick();
  }
}

async function mountSound() {
  let sound!: ReturnType<typeof useAlertSound>;
  const wrapper = await mountSuspended(
    defineComponent({
      setup() {
        sound = useAlertSound(`ouvido_test_${Math.random()}`);
        return () => h("span");
      },
    }),
  );
  await settle();
  return { sound, wrapper };
}

beforeEach(() => {
  activation = false;
  Object.defineProperty(window, "AudioContext", { configurable: true, value: FakeAudioContext });
});

describe("useAlertSound: o aviso ouvido não repete no gesto", () => {
  it("som já destravado: o aviso toca uma vez, e 10 cliques e 10 teclas não tocam de novo", async () => {
    const { sound, wrapper } = await mountSound();
    click();
    await vi.waitFor(() => expect(sound.soundBlocked.value).toBe(false));

    sound.startAlert();
    expect(sound.playbackCount.value).toBe(1);
    for (let i = 0; i < 10; i++) {
      click();
      key();
    }
    await settle();

    expect(sound.playbackCount.value).toBe(1);
    sound.stopAlert();
    wrapper.unmount();
  });

  it("autoplay bloqueado: o primeiro gesto reproduz o aviso mudo uma vez, e os seguintes não", async () => {
    const { sound, wrapper } = await mountSound();
    sound.startAlert();
    expect(sound.playbackCount.value).toBe(0);

    click();
    await vi.waitFor(() => expect(sound.playbackCount.value).toBe(1));
    for (let i = 0; i < 5; i++) {
      click();
      key();
    }
    await settle();

    expect(sound.playbackCount.value).toBe(1);
    sound.stopAlert();
    wrapper.unmount();
  });
});
