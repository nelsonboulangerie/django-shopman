import { describe, expect, it } from "vitest";
import {
  clampDeviceVolume,
  DEVICE_VOLUME_DEFAULT,
  DEVICE_VOLUME_KEY,
  DEVICE_VOLUME_MIN,
  readDeviceVolume,
  writeDeviceVolume,
} from "../app/utils/deviceVolume";

function storage(initial: Record<string, string> = {}) {
  const map = new Map(Object.entries(initial));
  return { map, getItem: (k: string) => map.get(k) ?? null, setItem: (k: string, v: string) => { map.set(k, v); } };
}

describe("deviceVolume: um volume só por dispositivo", () => {
  it("sem valor, ilegível ou vazio, o volume é o de hoje (100%)", () => {
    expect(readDeviceVolume(storage())).toBe(DEVICE_VOLUME_DEFAULT);
    expect(readDeviceVolume(storage({ [DEVICE_VOLUME_KEY]: "abc" }))).toBe(DEVICE_VOLUME_DEFAULT);
    expect(readDeviceVolume(storage({ [DEVICE_VOLUME_KEY]: " " }))).toBe(DEVICE_VOLUME_DEFAULT);
    expect(readDeviceVolume(null)).toBe(DEVICE_VOLUME_DEFAULT);
  });

  it("nunca mudo nem acima de 100%, em décimos", () => {
    expect(clampDeviceVolume(0)).toBe(DEVICE_VOLUME_MIN);
    expect(clampDeviceVolume(3)).toBe(1);
    expect(clampDeviceVolume(0.44)).toBe(0.4);
  });

  it("grava o valor já ajustado e o lê de volta", () => {
    const local = storage();
    expect(writeDeviceVolume(0.04, local)).toBe(DEVICE_VOLUME_MIN);
    expect(local.map.get(DEVICE_VOLUME_KEY)).toBe("0.1");
    writeDeviceVolume(0.7, local);
    expect(readDeviceVolume(local)).toBe(0.7);
  });

  it("o storage que recusa a gravação não faz o aviso tocar num volume diferente do mostrado", () => {
    const refusing = { getItem: () => null, setItem: () => { throw new Error("cota"); } };
    expect(writeDeviceVolume(0.3, refusing)).toBe(0.3);
    expect(readDeviceVolume(refusing)).toBe(0.3);
    const local = storage();
    writeDeviceVolume(0.6, local);
    expect(readDeviceVolume(local)).toBe(0.6);
  });
});
