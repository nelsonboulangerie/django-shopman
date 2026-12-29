// O leitor passado fora da busca não é quantidade. Uma regra só: quatro dígitos ou mais em ritmo de leitor são
// código, e morrem com aviso; menos que isso segue ao painel, na ordem, quando o ritmo para ou a pessoa faz outro
// gesto. Mudança de tela não é gesto. Letra e sinal não são daqui: passam, e o resto da rajada com eles.
import { toast } from "vue-sonner";
import { replayed } from "~/composables/useKitchenTicketScanner";
import { SCAN_KEY_GAP_MAX_MS } from "~/presentation/ticketScan";
import { globalKeysBlocked } from "~/utils/keyboardGuard";
const CODE_DIGITS = 4;
export function usePosStrayScan(enabled: () => boolean) {
  const held: KeyboardEvent[] = [];
  let digits = 0; // da rajada, seguros ou já soltos
  let passing = false; // a rajada não é daqui: segue inteira, como se o filtro não existisse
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
  useEventListener("keydown", (event: KeyboardEvent) => {
    if (replayed.has(event)) return;
    // A hora da tecla, e não a do tratamento: tela ocupada não transforma gente em leitor.
    if (event.timeStamp - lastAt >= SCAN_KEY_GAP_MAX_MS) {
      release();
      digits = 0;
      passing = !enabled() || globalKeysBlocked() || !!(event.target as Element).closest?.("input, textarea, select, [contenteditable]");
    }
    lastAt = event.timeStamp;
    if (passing) return;
    const refused = digits >= CODE_DIGITS;
    const digit = /^\d$/.test(event.key) && !event.repeat && !event.ctrlKey && !event.altKey && !event.metaKey;
    if (!digit && !(refused && event.key === "Enter")) { passing = true; return release(); }
    event.preventDefault(); event.stopPropagation();
    if (refused) return;
    held.push(event);
    clearTimeout(silence);
    if (++digits < CODE_DIGITS) { silence = setTimeout(release, SCAN_KEY_GAP_MAX_MS); return; }
    held.length = 0;
    toast.info("Isso não é quantidade. Para ler um código, toque na busca e passe de novo.", { id: "pos-not-a-quantity" });
  }, { capture: true });
  useEventListener("pointerdown", release, { capture: true });
  onBeforeUnmount(() => clearTimeout(silence));
}
