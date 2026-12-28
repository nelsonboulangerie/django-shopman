// O leitor de código de barras na venda, com o foco fora da busca.
//
// A regra (rajada de leitor ou dedo) é pura e mora em `presentation/productScan`.
// Aqui mora o navegador: o ouvinte na CAPTURA da janela, antes do numpad do carrinho,
// o relógio do silêncio e a devolução das teclas a quem as esperava. Com o foco num
// campo, o leitor segue digitando nele, como sempre.
import { onBeforeUnmount, onMounted } from "vue";

import { scanProductKey, scanProductSilence, type ProductScanStep } from "~/presentation/productScan";
import { SCAN_KEY_GAP_MAX_MS } from "~/presentation/ticketScan";

const replayed = new WeakSet<Event>();

function isField(target: EventTarget | null): boolean {
  return target instanceof HTMLElement
    && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable);
}

export function useProductScanner(options: {
  /** Só com a venda à vista e nada por cima dela. */
  enabled: () => boolean;
  onCode: (code: string) => void;
}) {
  let held = "";
  let lastAt = Number.NEGATIVE_INFINITY;
  let heldTarget: EventTarget | null = null;
  let silence: ReturnType<typeof setTimeout> | undefined;

  /** As teclas retidas voltam a quem as esperava, na ordem, sem passar por aqui de novo. */
  function giveBack(text: string) {
    const target = heldTarget instanceof Node && !heldTarget.isConnected ? document.body : heldTarget;
    for (const key of text) {
      const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
      replayed.add(event);
      target?.dispatchEvent(event);
    }
  }

  function settle(step: ProductScanStep) {
    if (step.kind === "release") giveBack(step.text);
    else if (step.kind === "code" && options.enabled()) options.onCode(step.code);
  }

  function onSilence() {
    const step = scanProductSilence(held);
    held = "";
    settle(step);
  }

  function onKeydown(event: KeyboardEvent) {
    if (replayed.has(event)) return;
    const gapMs = Date.now() - lastAt;
    lastAt = Date.now();
    clearTimeout(silence);
    // Tecla que não pode ser do leitor (campo, atalho, tecla presa, diálogo por cima): só
    // fecha o que estava retido e segue.
    const foreign = isField(event.target) || event.ctrlKey || event.metaKey || event.altKey
      || event.repeat || event.defaultPrevented || !options.enabled();
    const { held: next, step } = foreign
      ? { held: "", step: scanProductSilence(held) }
      : scanProductKey(held, event.key, gapMs);
    if (step.kind === "hold" && !held) heldTarget = event.target;
    held = next;
    if (held) silence = setTimeout(onSilence, SCAN_KEY_GAP_MAX_MS + 10);
    if (!foreign && (step.kind === "hold" || step.kind === "code")) {
      event.preventDefault(); // o Enter do leitor não clica no botão com o foco
      event.stopPropagation();
    }
    settle(step);
  }

  onMounted(() => window.addEventListener("keydown", onKeydown, true));
  onBeforeUnmount(() => {
    window.removeEventListener("keydown", onKeydown, true);
    clearTimeout(silence);
  });
}
