import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { useAlertSound } from "../../app/composables/useAlertSound";

// O gesto que destrava o som (#5275). A política de autoplay só libera o
// AudioContext dentro de um evento que dá "ativação do usuário". Pela
// especificação HTML (activation-triggering input event) são: keydown,
// mousedown, pointerdown com pointerType "mouse", pointerup com pointerType
// diferente de "mouse", e touchend. O `pointerdown` de um TOQUE não ativa: o
// tablet do balcão e da cozinha ficava mudo até alguém clicar.
//
// O AudioContext falso imita o navegador: `resume()` só põe o contexto em
// "running" quando é chamado durante um evento que dá ativação.

let activation = false;
const contexts: FakeAudioContext[] = [];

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
  constructor() {
    contexts.push(this);
  }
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

/** Dispara um evento como o navegador: com ativação só se a especificação der. */
function fire(event: Event, grantsActivation: boolean) {
  activation = grantsActivation;
  window.dispatchEvent(event);
  activation = false;
}

function pointer(type: "pointerdown" | "pointerup", pointerType: "touch" | "mouse" | "pen") {
  const grants = type === "pointerdown" ? pointerType === "mouse" : pointerType !== "mouse";
  fire(new PointerEvent(type, { pointerType, bubbles: true }), grants);
}

async function settle() {
  await Promise.resolve();
  await nextTick();
}

async function mountSound() {
  let sound!: ReturnType<typeof useAlertSound>;
  const wrapper = await mountSuspended(
    defineComponent({
      setup() {
        sound = useAlertSound(`gesture_test_${contexts.length}_${Math.random()}`);
        return () => h("span");
      },
    }),
  );
  await settle();
  return { sound, wrapper };
}

beforeEach(() => {
  contexts.length = 0;
  activation = false;
  Object.defineProperty(window, "AudioContext", { configurable: true, value: FakeAudioContext });
});

afterEach(() => {
  activation = false;
});

describe("useAlertSound: o gesto que destrava o som", () => {
  it("no tablet, um toque (pointerdown e pointerup de dedo) destrava o som", async () => {
    const { sound, wrapper } = await mountSound();
    expect(sound.soundBlocked.value).toBe(true);

    pointer("pointerdown", "touch");
    pointer("pointerup", "touch");

    await vi.waitFor(() => expect(sound.soundBlocked.value).toBe(false));
    expect(contexts[0]?.state).toBe("running");
    wrapper.unmount();
  });

  it("no tablet, o aviso que ficou mudo toca no primeiro toque", async () => {
    const { sound, wrapper } = await mountSound();
    sound.startAlert();
    expect(sound.playbackCount.value).toBe(0);

    pointer("pointerdown", "touch");
    pointer("pointerup", "touch");

    await vi.waitFor(() => expect(sound.playbackCount.value).toBe(1));
    sound.stopAlert();
    wrapper.unmount();
  });

  it("no desktop, um clique destrava e reproduz o aviso pendente uma vez só", async () => {
    const { sound, wrapper } = await mountSound();
    sound.startAlert();

    pointer("pointerdown", "mouse");
    pointer("pointerup", "mouse");

    await vi.waitFor(() => expect(sound.playbackCount.value).toBe(1));
    await settle();
    expect(contexts[0]?.state).toBe("running");
    expect(sound.playbackCount.value).toBe(1);
    sound.stopAlert();
    wrapper.unmount();
  });

  it("uma tecla segue destravando", async () => {
    const { sound, wrapper } = await mountSound();

    fire(new KeyboardEvent("keydown", { key: "a" }), true);

    await vi.waitFor(() => expect(sound.soundBlocked.value).toBe(false));
    wrapper.unmount();
  });

  it("desmontar tira os ouvintes: o toque depois não mexe no contexto", async () => {
    const { wrapper } = await mountSound();
    wrapper.unmount();

    pointer("pointerdown", "touch");
    pointer("pointerup", "touch");
    await settle();

    expect(contexts[0]?.state).toBe("suspended");
  });
});
