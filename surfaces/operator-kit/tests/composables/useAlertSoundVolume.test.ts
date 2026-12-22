import { beforeEach, describe, expect, it } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { useAlertSound } from "../../app/composables/useAlertSound";

// A chave é contrato entre os apps da origem (`app/utils/deviceVolume.ts`): escrita aqui
// por extenso, o aceite prova o volume sem depender do módulo novo.
const DEVICE_VOLUME_KEY = "shopman_alert_volume";

// O volume deste dispositivo vale em todo aviso (DEV-2026-1559). Antes o ganho era fixo
// em 0.6 por superfície e não havia como baixar o som de um tablet sem baixar o do
// computador ao lado ("controle de volume com memória por dispositivo", dono, 22/12).
// O AudioContext falso guarda o pico de cada nota: é o volume que chega ao alto-falante.

let peaks: number[] = [];
const param = () => ({
  value: 0,
  setValueAtTime() {},
  exponentialRampToValueAtTime(value: number) { peaks.push(value); },
});
const node = () => ({ connect() {}, disconnect() {}, start() {}, stop() {}, type: "", gain: param(), frequency: param(), Q: param(), delayTime: param() });

class RunningAudioContext {
  state = "running";
  currentTime = 0;
  destination = node();
  resume() { return Promise.resolve(); }
  createGain() { return node(); }
  createBiquadFilter() { return node(); }
  createDelay() { return node(); }
  createOscillator() { return node(); }
}

async function mountSound() {
  let sound!: ReturnType<typeof useAlertSound>;
  const wrapper = await mountSuspended(defineComponent({
    // Uma nota, um parcial de peso 1: o pico é o volume que chega ao alto-falante.
    setup() { sound = useAlertSound(`volume_${Math.random()}`, { notes: [{ f: 440, t: 0, d: 0.1 }], partials: [{ r: 1, g: 1, d: 1 }] }); return () => h("span"); },
  }));
  for (let i = 0; i < 3; i++) await nextTick();
  return { sound, wrapper };
}

function loudest(): number {
  const top = Math.max(...peaks);
  peaks = [];
  return Math.round(top * 1000) / 1000;
}

beforeEach(() => {
  peaks = [];
  localStorage.removeItem(DEVICE_VOLUME_KEY);
  Object.defineProperty(window, "AudioContext", { configurable: true, value: RunningAudioContext });
});

describe("useAlertSound: o volume deste dispositivo", () => {
  it("sem volume gravado, o aviso toca como hoje", async () => {
    const { sound, wrapper } = await mountSound();
    expect(sound.beep()).toBe(true);
    expect(loudest()).toBe(0.6);
    wrapper.unmount();
  });

  it("o volume gravado vale no aviso e sobrevive à remontagem", async () => {
    localStorage.setItem(DEVICE_VOLUME_KEY, "0.3");
    const first = await mountSound();
    first.sound.beep();
    expect(loudest()).toBe(0.18);
    first.wrapper.unmount();

    const again = await mountSound();
    again.sound.beep();
    expect(loudest()).toBe(0.18);
    again.wrapper.unmount();
  });
});
