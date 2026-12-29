// O código que o leitor passa fora da busca não é quantidade. Este filtro segura dígito e sinal até o
// silêncio dizer se foi gente (seguem, na ordem) ou o leitor (morrem, e a tela diz a saída).
import { toast } from "vue-sonner";
import { SCAN_KEY_GAP_MAX_MS, TICKET_CODE_PREFIX } from "~/presentation/ticketScan";
import { globalKeysBlocked } from "~/utils/keyboardGuard";
/** Quatro teclas, sinal com dígito, ou letra no meio: gente não digita quantidade assim. */
const CODE = /.{4}|\d[+-]|[+-]\d|[^\d+-]/;
const replayed = new WeakSet<Event>();

export function usePosStrayScan(options: { enabled: () => boolean }) {
  const held: Array<{ event: KeyboardEvent; target: Element }> = [];
  /** Já se provou código: o resto da rajada, com o Enter do fim, morre. */
  let refused = false;
  /** O começo de uma Via Cozinha: a rajada é do leitor dela (`useKitchenTicketScanner`). */
  let ticket = "";
  let lastAt = -Infinity;
  let silence: ReturnType<typeof setTimeout> | undefined;
  function release() {
    clearTimeout(silence);
    for (const { event, target } of held.splice(0)) {
      const replay = new KeyboardEvent("keydown", event);
      replayed.add(replay);
      (target.isConnected ? target : document.body).dispatchEvent(replay);
    }
  }
  function refuse() {
    held.length = 0;
    refused = true;
    toast.info("Isso não é quantidade. Para ler um código, toque na busca e passe de novo.", { id: "pos-not-a-quantity" });
  }
  useEventListener("keydown", (event: KeyboardEvent) => {
    const { key, target } = event as KeyboardEvent & { target: Element };
    // O leitor aperta Shift para a maiúscula: sozinhos, os dois não fazem nada na tela.
    if (replayed.has(event) || key === "Shift" || key === "CapsLock") return;
    // A hora da tecla, e não a do tratamento: tela ocupada não transforma gente em leitor.
    if (event.timeStamp - lastAt >= SCAN_KEY_GAP_MAX_MS) {
      release();
      refused = false;
      ticket = "";
    }
    const writes = key.length === 1 && !event.repeat && !event.ctrlKey && !event.altKey && !event.metaKey;
    if (target.closest?.("input, textarea, select, [contenteditable]")) return writes && held.length ? refuse() : release();
    if (!options.enabled() || globalKeysBlocked() || !(writes || (refused && key === "Enter"))) return release();
    lastAt = event.timeStamp;
    ticket = (ticket + key).toUpperCase();
    if (!held.length && !refused) {
      if (ticket.startsWith(TICKET_CODE_PREFIX) || TICKET_CODE_PREFIX.startsWith(ticket)) return;
      ticket = "";
      if (!/[\d+-]/.test(key)) return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (refused) return;
    held.push({ event, target });
    clearTimeout(silence);
    if (CODE.test(held.map((entry) => entry.event.key).join(""))) return refuse();
    silence = setTimeout(release, SCAN_KEY_GAP_MAX_MS);
  }, { capture: true });
  onBeforeUnmount(() => clearTimeout(silence));
}
