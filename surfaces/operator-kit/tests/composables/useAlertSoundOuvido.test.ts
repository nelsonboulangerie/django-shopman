import { beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { useAlertSound } from "../../app/composables/useAlertSound";

// O aviso que já soou não volta a cada clique ou tecla (DEV-2026-1554). O KDS só cala a
// pendência no Visto, e o gesto que destrava o autoplay repetia a fanfarra a CADA toque
// na tela: 10 cliques e 10 teclas eram 21 reproduções de um ticket só ("o mesmo alarme
// sonoro toda hora", dono, 22/12). O gesto repete só o que ficou mudo.
// O AudioContext falso só entra em "running" num evento que dá ativação, como o navegador.

let activation = false;
const param = () => ({ value: 0, setValueAtTime() {}, exponentialRampToValueAtTime() {} });
const node = () => ({ connect() {}, disconnect() {}, start() {}, stop() {}, type: "", gain: param(), frequency: param(), Q: param(), delayTime: param() });

class FakeAudioContext {
  state: "suspended" | "running" = "suspended";
  currentTime = 0;
  destination = node();
  resume() { if (activation) this.state = "running"; return Promise.resolve(); }
  createGain() { return node(); }
  createBiquadFilter() { return node(); }
  createDelay() { return node(); }
  createOscillator() { return node(); }
}

function gesture(event: Event) {
  activation = true;
  window.dispatchEvent(event);
  activation = false;
}
const click = () => gesture(new PointerEvent("pointerdown", { pointerType: "mouse" }));
const key = () => gesture(new KeyboardEvent("keydown", { key: "a" }));

async function settle() {
  for (let i = 0; i < 5; i++) await nextTick();
}

async function mountSound() {
  let sound!: ReturnType<typeof useAlertSound>;
  const wrapper = await mountSuspended(defineComponent({
    setup() { sound = useAlertSound(`ouvido_${Math.random()}`); return () => h("span"); },
  }));
  await settle();
  return { sound, wrapper };
}

beforeEach(() => {
  activation = false;
  Object.defineProperty(window, "AudioContext", { configurable: true, value: FakeAudioContext });
});

describe("useAlertSound: o aviso ouvido não repete no gesto", () => {
  it("som destravado: o aviso toca uma vez, e 10 cliques e 10 teclas não tocam de novo", async () => {
    const { sound, wrapper } = await mountSound();
    click();
    await vi.waitFor(() => expect(sound.soundBlocked.value).toBe(false));
    sound.startAlert();
    expect(sound.playbackCount.value).toBe(1);
    for (let i = 0; i < 10; i++) { click(); key(); }
    await settle();
    expect(sound.playbackCount.value).toBe(1);
    sound.stopAlert();
    wrapper.unmount();
  });

  it("autoplay bloqueado: o primeiro gesto toca o aviso mudo uma vez, e os seguintes não", async () => {
    const { sound, wrapper } = await mountSound();
    sound.startAlert();
    expect(sound.playbackCount.value).toBe(0);
    click();
    await vi.waitFor(() => expect(sound.playbackCount.value).toBe(1));
    for (let i = 0; i < 5; i++) { click(); key(); }
    await settle();
    expect(sound.playbackCount.value).toBe(1);
    sound.stopAlert();
    wrapper.unmount();
  });
});
