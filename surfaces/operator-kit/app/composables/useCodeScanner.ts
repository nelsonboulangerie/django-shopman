// O leitor de código (modo teclado) numa tela de operador: o ouvinte na fase de
// CAPTURA, o timer de silêncio e a devolução das teclas retidas ao
// campo onde elas iam cair. A regra (o que é rajada de leitor, o que é dedo) é
// pura e mora em `presentation/codeScan`; o que fazer com o código é de quem usa.
//
// Mesma técnica do leitor da Via Cozinha no PDV (`useKitchenTicketScanner`).
import { onBeforeUnmount, onMounted } from "vue";

import {
  EMPTY_SCAN,
  SCAN_KEY_GAP_MAX_MS,
  scanKey,
  scanTimeout,
  type CodeFormat,
  type ScanState,
} from "../presentation/codeScan";

type Target = HTMLElement | null;

function isEditable(el: Target): boolean {
  if (!el) return false;
  if (el instanceof HTMLTextAreaElement) return !el.readOnly && !el.disabled;
  if (el instanceof HTMLInputElement) {
    const textual = ["text", "search", "tel", "email", "url", "password", "number", ""].includes(el.type);
    return textual && !el.readOnly && !el.disabled;
  }
  return el.isContentEditable;
}

const replayed = new WeakSet<Event>();

/** Devolve ao campo as teclas que ficaram retidas, onde está o cursor. */
function giveBack(target: Target, text: string): void {
  if (!text || !target) return;
  if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) {
    if (!isEditable(target)) return;
    try {
      const start = target.selectionStart ?? target.value.length;
      const end = target.selectionEnd ?? start;
      target.setRangeText(text, start, end, "end");
    } catch {
      target.value += text;
    }
    target.dispatchEvent(new Event("input", { bubbles: true }));
    return;
  }
  if (target.isContentEditable) {
    document.execCommand("insertText", false, text);
    return;
  }
  // O botão com o foco pode ter saído da tela na espera: a tecla segue para a janela.
  const live = target.isConnected ? target : document.body;
  for (const char of text) {
    const replay = new KeyboardEvent("keydown", { key: char, bubbles: true, cancelable: true });
    replayed.add(replay);
    live.dispatchEvent(replay);
  }
}

export function useCodeScanner(options: {
  format: CodeFormat;
  /** Só escuta quando a tela pode agir (identificada, destravada). */
  enabled: () => boolean;
  /** O leitor fechou um código no formato. */
  onCode: (code: string) => void | Promise<void>;
  /** O leitor fechou uma rajada com o prefixo, fora do formato. */
  onInvalid?: (text: string) => void;
}) {
  let state: ScanState = EMPTY_SCAN;
  let lastAt = 0;
  let heldTarget: Target = null;
  let silence: ReturnType<typeof setTimeout> | null = null;

  function clearSilence() {
    if (silence) clearTimeout(silence);
    silence = null;
  }

  function reset() {
    clearSilence();
    state = EMPTY_SCAN;
    lastAt = 0;
    heldTarget = null;
  }

  /** O silêncio encerrou a rajada: o retido se resolve agora, e nada passa para a
   *  tecla seguinte. */
  function endBurst() {
    const target = heldTarget;
    const { release, code } = scanTimeout(options.format, state);
    reset();
    giveBack(target, release);
    if (code && options.enabled()) void options.onCode(code);
  }

  function armSilence() {
    clearSilence();
    silence = setTimeout(endBurst, SCAN_KEY_GAP_MAX_MS + 10);
  }

  function onKeydown(event: KeyboardEvent) {
    if (replayed.has(event)) return;
    const now = Date.now();
    // Não se espera só pelo relógio: com a tela ocupada ele atrasa, e a tecla chega antes.
    if (state.buffer && now - lastAt > SCAN_KEY_GAP_MAX_MS) endBurst();
    if (!options.enabled()) {
      // Desligado no meio da rajada (o foco entrou num campo): o começo do código vai para
      // onde o resto dele está indo, e o código fica inteiro ali.
      const held = state.buffer;
      reset();
      giveBack(event.target as Target, held);
      return;
    }
    // Tecla presa repete na cadência de máquina, e não é leitor.
    if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
    const gap = state.buffer ? now - lastAt : Number.POSITIVE_INFINITY;
    const target = (event.target as HTMLElement | null) ?? null;
    const { state: next, step } = scanKey(options.format, state, event.key, gap);

    switch (step.kind) {
      case "pass":
        return;
      case "hold":
        if (!state.buffer) heldTarget = target;
        state = next;
        lastAt = now;
        event.preventDefault();
        event.stopPropagation();
        armSilence();
        return;
      case "release": {
        const back = heldTarget;
        reset();
        giveBack(back, step.text);
        return;
      }
      case "code":
        reset();
        event.preventDefault();
        event.stopPropagation();
        void options.onCode(step.code);
        return;
      case "invalid":
        reset();
        event.preventDefault();
        event.stopPropagation();
        options.onInvalid?.(step.text);
    }
  }

  // Quem tem prefixo ouve primeiro, na janela, e retém o código dele inteiro. O código sem
  // prefixo ouve depois, no documento: o "1234" de um "KT-1234-…" nem chega aqui, monte
  // quem montar antes.
  onMounted(() => {
    if (typeof options.format.prefix === "string") window.addEventListener("keydown", onKeydown, true);
    else document.addEventListener("keydown", onKeydown, true);
  });
  onBeforeUnmount(() => {
    window.removeEventListener("keydown", onKeydown, true);
    document.removeEventListener("keydown", onKeydown, true);
    reset();
  });
}
