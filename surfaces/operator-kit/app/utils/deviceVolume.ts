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

/** O volume escolhido que o storage recusou (cota cheia, janela privada): vale nesta
 *  tela, para o aviso tocar no número que o controle mostra. */
let unsaved: number | null = null;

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
  if (unsaved !== null) return unsaved;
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
    if (!storage) throw new Error("sem storage");
    storage.setItem(DEVICE_VOLUME_KEY, String(kept));
    unsaved = null;
  } catch {
    // silêncio-deliberado: cota cheia ou janela privada; o volume vale nesta tela (`unsaved`).
    unsaved = kept;
  }
  return kept;
}
