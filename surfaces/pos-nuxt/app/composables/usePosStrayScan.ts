// O código que o leitor passa fora da busca não é quantidade. Este filtro segura dígito e sinal até o
// silêncio dizer se foi gente (seguem, na ordem) ou o leitor (morrem, e a tela diz a saída).
// `screen` é o que o painel da comanda lê: antes de mudar, o que está seguro chega a ele.
import { toast } from "vue-sonner";
import { replayed } from "~/composables/useKitchenTicketScanner";
import { SCAN_KEY_GAP_MAX_MS, TICKET_CODE_PREFIX } from "~/presentation/ticketScan";
import { globalKeysBlocked } from "~/utils/keyboardGuard";
/** Quatro teclas, ou dígito junto do que não é dígito: gente não digita quantidade assim. */
const CODE = /.{4}|\d\D|\D\d/;
export function usePosStrayScan(options: { enabled: () => boolean; screen: () => unknown }) {
  const held: KeyboardEvent[] = [];
  let burst = ""; // toda tecla que escreve desde o último silêncio, segura ou não
  let refused = false; // já se provou código: o resto da rajada, com o Enter do fim, morre
  let lastAt = -Infinity;
  let silence: ReturnType<typeof setTimeout> | undefined;
  function release() {
    clearTimeout(silence);
    for (const event of held.splice(0)) {
      const replay = new KeyboardEvent("keydown", event);
      replayed.add(replay);
      ((event.target as Element).isConnected ? event.target! : document.body).dispatchEvent(replay);
    }
  }
  function refuse() {
    held.length = 0;
    refused = true;
    toast.info("Isso não é quantidade. Para ler um código, toque na busca e passe de novo.", { id: "pos-not-a-quantity" });
  }
  useEventListener("keydown", (event: KeyboardEvent) => {
    const { key, target } = event as KeyboardEvent & { target: Element };
    // Tecla devolvida, daqui ou do leitor da Via Cozinha, já foi contada; a de um código morre com ele.
    if (refused && replayed.has(event)) event.stopPropagation();
    // O leitor aperta Shift para a maiúscula: sozinhos, os dois não fazem nada na tela.
    if (replayed.has(event) || key === "Shift" || key === "CapsLock") return;
    // A hora da tecla, e não a do tratamento: tela ocupada não transforma gente em leitor.
    if (event.timeStamp - lastAt >= SCAN_KEY_GAP_MAX_MS) {
      release();
      refused = false;
      burst = "";
    }
    const writes = key.length === 1 && !event.repeat && !event.ctrlKey && !event.altKey && !event.metaKey;
    if (target.closest?.("input, textarea, select, [contenteditable]")) return writes && held.length ? refuse() : release();
    if (!options.enabled() || globalKeysBlocked() || !(writes || (refused && key === "Enter"))) return release();
    lastAt = event.timeStamp;
    burst = (burst + key).toUpperCase();
    // A Via Cozinha é do leitor dela (`useKitchenTicketScanner`), e só letra é a busca de quem digita.
    const ticket = burst.startsWith(TICKET_CODE_PREFIX) || TICKET_CODE_PREFIX.startsWith(burst);
    if (!refused && (ticket || !/[\d+-]/.test(burst))) return;
    event.preventDefault(); event.stopPropagation();
    clearTimeout(silence);
    if (refused) return;
    if (CODE.test(burst)) return refuse();
    held.push(event);
    silence = setTimeout(release, SCAN_KEY_GAP_MAX_MS);
  }, { capture: true });
  useEventListener(["pointerdown", "click", "focus", "blur"], release, { capture: true });
  watch(options.screen, release, { flush: "sync" });
  onBeforeUnmount(() => clearTimeout(silence));
}
