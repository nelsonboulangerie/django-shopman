// As Entregas a partir do PDV. A tela é a do Gestor; aqui moram só o selo do menu e a saída.
import type { Ref } from "vue";
import { toast } from "vue-sonner";

import { deliveriesWaitingBadge, sectionBadge } from "../../../operator-kit/app/presentation/deliveriesWaiting";
import { deliveriesUrl } from "~/presentation/crossAppLinks";

/**
 * O item "Entregas": se aparece, e quantas esperam entregador. A permissão é por sondagem, como em
 * Encomendas: a contagem recusada (401/403) tira o item. Sem conexão some o número, e o item fica.
 */
export function usePosDeliveriesRail(isOnline: Ref<boolean>) {
  const apiPath = useApiPath();
  const ordersUrl = String(useRuntimeConfig().public.ordersUrl || "");
  const { data, error, refresh } = useFetch<{ waiting?: number | null }>(
    () => apiPath("/api/v1/backstage/deliveries/count/"),
    { key: "pos-deliveries-waiting", credentials: "include", server: false, lazy: true },
  );
  const known = useState<boolean>("pos-deliveries-allowed", () => false);
  watch(data, (value) => { if (value && "waiting" in value) known.value = true; }, { immediate: true });
  watch(error, (value) => { if (isDenied(value)) known.value = false; }, { immediate: true });

  const allowed = computed(() => known.value && Boolean(ordersUrl));
  const badge = computed(() =>
    isOnline.value ? sectionBadge(deliveriesWaitingBadge(data.value, Boolean(error.value))) : undefined);
  /** Relê com o aviso de pedidos. Recusa de permissão não se repete. */
  const reread = () => { if (!isDenied(error.value)) void refresh(); };
  return { allowed, badge, reread };
}

/** A venda na tela: quem sabe guardar a comanda antes de dar lugar às Entregas. */
type SaleOnScreen = { editing: Ref<boolean>; leaveSale: (retry: () => void) => Promise<string | null> };
let saleOnScreen: SaleOnScreen | null = null;
export function usePosDeliveriesExit(sale: SaleOnScreen) {
  if (!import.meta.client) return;
  saleOnScreen = sale;
  onScopeDispose(() => { if (saleOnScreen === sale) saleOnScreen = null; });
}

/**
 * "Posso sair para as Entregas?" tem uma resposta só, esta. O menu e o "Tentar de novo" do aviso
 * chamam a mesma função, do começo: conexão, pagamento, edição e venda guardada (`leaveSale`;
 * `null` = não deu, e a venda já disse por quê). Gravar demora: o que mudou no meio se confere de novo.
 */
export function usePosDeliveriesGesture(isOnline: Ref<boolean>) {
  const ordersUrl = String(useRuntimeConfig().public.ordersUrl || "");
  const paymentHold = useState("pos-payment-hold", () => false);
  let leaving = false;

  function free(): boolean {
    if (!isOnline.value) {
      toast.info("As Entregas precisam de internet.", { description: "Sua venda continua aqui. Abra de novo quando a conexão voltar." });
    } else if (paymentHold.value) {
      toast.info("Termine o pagamento, ou saia dele, antes de abrir as Entregas.");
    } else if (saleOnScreen?.editing.value) {
      toast.info("Salve ou descarte as alterações da encomenda antes de abrir as Entregas.");
    } else return true;
    return false;
  }

  return async function open(): Promise<void> {
    if (leaving || !free()) return;
    leaving = true;
    try {
      const tabRef = saleOnScreen ? await saleOnScreen.leaveSale(() => void open()) : "";
      if (tabRef !== null && free()) await navigateTo(deliveriesUrl(ordersUrl, tabRef), { external: true });
    } finally {
      leaving = false;
    }
  };
}
