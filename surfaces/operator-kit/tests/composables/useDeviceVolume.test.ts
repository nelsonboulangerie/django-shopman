import { beforeEach, describe, expect, it } from "vitest";
import { useDeviceVolume } from "../../app/composables/useDeviceVolume";
import { DEVICE_VOLUME_KEY, readDeviceVolume } from "../../app/utils/deviceVolume";

// Os controles de volume do KDS, do Gestor, do PDV e da Central gravam o MESMO valor, o
// que o `useAlertSound` lê na hora de tocar (DEV-2026-1559).

beforeEach(() => {
  localStorage.removeItem(DEVICE_VOLUME_KEY);
});

describe("useDeviceVolume: um valor só para todos os controles", () => {
  it("o controle de qualquer app grava o valor que todo aviso lê", () => {
    const kds = useDeviceVolume();
    const central = useDeviceVolume();
    kds.setVolume(0.5);
    expect(localStorage.getItem(DEVICE_VOLUME_KEY)).toBe("0.5");
    expect(readDeviceVolume()).toBe(0.5);
    expect(central.volume.value).toBe(0.5);
  });

  it("a outra aba do mesmo dispositivo que muda o volume aparece aqui", () => {
    const here = useDeviceVolume();
    localStorage.setItem(DEVICE_VOLUME_KEY, "0.7");
    window.dispatchEvent(new StorageEvent("storage", { key: DEVICE_VOLUME_KEY }));
    expect(here.volume.value).toBe(0.7);
  });
});
