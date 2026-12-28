// Presentation — o leitor de código (modo teclado, HID) em qualquer tela de operador.
//
// O leitor "digita" o código depressa e fecha com Enter. A tela reconhece a
// rajada pelo PREFIXO do código e pela cadência de máquina, e ela não cai no
// campo que está com o foco. A regra é a do leitor da Via Cozinha no PDV
// (`pos-nuxt/app/presentation/ticketScan.ts`), aqui com o prefixo e o formato
// como parâmetro: toda tecla que PODE ser o começo de um código fica retida; se
// o que vem depois não é rajada de leitor (um dedo digitou a letra num nome),
// as teclas retidas são DEVOLVIDAS ao campo, na ordem. Quem digita não perde
// letra; o leitor não suja campo nenhum.
//
// Puro de propósito: o intervalo entre teclas entra como número; o timer de
// silêncio e a devolução ao campo são do composable (`useCodeScanner`).

import { MACHINE_MEDIAN_MAX_MS } from "./operatorLock";

/** Intervalo máximo (ms) entre duas teclas da MESMA rajada (ver `ticketScan`). */
export const SCAN_KEY_GAP_MAX_MS = MACHINE_MEDIAN_MAX_MS * 2;

export interface CodeFormat {
  /** O começo de todo código deste tipo, em maiúsculas (ex.: "VP-"). O código de barras
   *  não tem prefixo nosso: ele se reconhece por começar com `digits` dígitos seguidos. */
  prefix: string | { digits: number };
  /** O código inteiro, em maiúsculas. */
  pattern: RegExp;
  /** Teto de uma rajada: mais que isso não é código nosso. */
  maxLength: number;
}

export interface ScanState {
  /** O que a rajada em curso já trouxe (vazio = nada retido). */
  buffer: string;
  /** A tecla anterior foi um caractere que não é daqui: a rajada em curso é de outro
   *  código (o "1234" de "KT-1234-…"). Esc, Enter e o silêncio encerram isso. */
  foreign?: boolean;
}

export const EMPTY_SCAN: ScanState = { buffer: "" };

export type ScanStep =
  | { kind: "pass" }
  | { kind: "hold" }
  | { kind: "release"; text: string }
  | { kind: "code"; code: string }
  | { kind: "invalid"; text: string };

/** Teclas que o leitor aperta junto (maiúscula) e que não encerram nada. */
const MODIFIERS = new Set(["Shift", "CapsLock", "Control", "Alt", "AltGraph", "Meta"]);

/** Quanto do começo do código `text` já trouxe. */
function opening(format: CodeFormat, text: string): "none" | "partial" | "done" {
  const { prefix } = format;
  if (typeof prefix === "string") {
    const typed = text.toUpperCase();
    if (typed.startsWith(prefix)) return "done";
    return prefix.startsWith(typed) ? "partial" : "none";
  }
  if (!/^[0-9]+$/.test(text.slice(0, prefix.digits))) return "none";
  return text.length < prefix.digits ? "partial" : "done";
}

/** O que fazer com uma tecla. `gapMs` = tempo desde a tecla anterior RETIDA; sem nada
 *  retido, desde a última tecla qualquer (Infinity na primeira). */
export function scanKey(
  format: CodeFormat,
  state: ScanState,
  key: string,
  gapMs: number,
): { state: ScanState; step: ScanStep } {
  const buffer = state.buffer;
  const prefixDone = opening(format, buffer) === "done";
  if (key.length !== 1 && key !== "Enter") {
    // Apagar, Esc, F4 logo depois do dedo: o retido volta antes, para a ordem não inverter.
    if (prefixDone || MODIFIERS.has(key)) return { state, step: { kind: "pass" } };
    return { state: EMPTY_SCAN, step: buffer ? { kind: "release", text: buffer } : { kind: "pass" } };
  }

  if (!buffer) {
    if (key === "Enter") return { state: EMPTY_SCAN, step: { kind: "pass" } };
    const middle = typeof format.prefix !== "string" && state.foreign && gapMs <= SCAN_KEY_GAP_MAX_MS;
    if (middle || opening(format, key) === "none") return { state: { buffer: "", foreign: true }, step: { kind: "pass" } };
    return { state: { buffer: key }, step: { kind: "hold" } };
  }

  if (gapMs > SCAN_KEY_GAP_MAX_MS) return { state: EMPTY_SCAN, step: { kind: "release", text: buffer } };

  if (key === "Enter") {
    if (!prefixDone) return { state: EMPTY_SCAN, step: { kind: "release", text: buffer } };
    const code = buffer.toUpperCase().trim();
    if (format.pattern.test(code)) return { state: EMPTY_SCAN, step: { kind: "code", code } };
    return { state: EMPTY_SCAN, step: { kind: "invalid", text: buffer } };
  }

  if (!prefixDone) {
    if (opening(format, buffer + key) !== "none") return { state: { buffer: buffer + key }, step: { kind: "hold" } };
    return { state: { buffer: "", foreign: true }, step: { kind: "release", text: buffer } };
  }

  if (buffer.length + 1 > format.maxLength) {
    return { state: EMPTY_SCAN, step: { kind: "invalid", text: buffer + key } };
  }
  return { state: { buffer: buffer + key }, step: { kind: "hold" } };
}

/** O silêncio fechou a janela sem Enter: o retido volta ao campo (dedo), ou é
 *  descartado quando já era leitura (prefixo completo). O código de barras fecha aqui
 *  também: há leitor configurado sem o Enter, e a leitura não pode sumir. */
export function scanTimeout(format: CodeFormat, state: ScanState): { state: ScanState; release: string; code: string } {
  if (!state.buffer) return { state, release: "", code: "" };
  if (opening(format, state.buffer) !== "done") return { state: EMPTY_SCAN, release: state.buffer, code: "" };
  const code = state.buffer.toUpperCase().trim();
  const closes = typeof format.prefix !== "string" && format.pattern.test(code);
  return { state: EMPTY_SCAN, release: "", code: closes ? code : "" };
}
