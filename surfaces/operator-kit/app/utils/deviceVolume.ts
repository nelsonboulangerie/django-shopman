// O volume dos avisos NESTE dispositivo (dono, 22/12, DEV-2026-1559): um valor só, no
// `localStorage` da origem. A suíte mora numa origem só (ADR-052: /pdv, /cozinha, /gestor,
// a Central...), então o volume que se acerta no KDS vale para o Gestor, o PDV e a Central
// do mesmo computador ou tablet. Ligar e desligar o som da estação continua no servidor.
//
// 100% é o aviso de hoje, dimensionado para o salão cheio; o piso é 10%, nunca mudo: calar
// é o botão do som, que se vê de longe. Volume zero seria aviso que some sem dizer.

export const DEVICE_VOLUME_KEY = "shopman_alert_volume";
export const DEVICE_VOLUME_DEFAULT = 1;
export const DEVICE_VOLUME_MIN = 0.1;

type VolumeStorage = Pick<Storage, "getItem" | "setItem">;

function browserStorage(): VolumeStorage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    // silêncio-deliberado: sem storage (janela privada), o volume fica no padrão.
    return null;
  }
}

/** Em décimos, entre o piso e 100%. Valor ilegível volta ao padrão. */
export function clampDeviceVolume(value: number): number {
  if (!Number.isFinite(value)) return DEVICE_VOLUME_DEFAULT;
  return Math.min(1, Math.max(DEVICE_VOLUME_MIN, Math.round(value * 10) / 10));
}

export function readDeviceVolume(storage: VolumeStorage | null = browserStorage()): number {
  let raw: string | null = null;
  try {
    raw = storage?.getItem(DEVICE_VOLUME_KEY) ?? null;
  } catch {
    // silêncio-deliberado: storage ilegível, o volume fica no padrão.
  }
  if (raw == null || raw.trim() === "") return DEVICE_VOLUME_DEFAULT;
  return clampDeviceVolume(Number(raw));
}

export function writeDeviceVolume(value: number, storage: VolumeStorage | null = browserStorage()): number {
  const kept = clampDeviceVolume(value);
  try {
    storage?.setItem(DEVICE_VOLUME_KEY, String(kept));
  } catch {
    // silêncio-deliberado: cota cheia ou janela privada; o volume vale até a tela fechar.
  }
  return kept;
}
